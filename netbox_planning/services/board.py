"""
Kanban board data (UI_UX_SPECIFICATION 4): columns, permission-aware counts, paginated cards and the per-card
display data. Read-only; moves and quick-add are in services.tasks.

Permissions. Everything starts from ``Task.objects.restrict(user, "view")`` on the board, so a hidden task is
never shown, counted or used to compute a neighbour. On a card, related objects appear only when the viewer may
view them: assignees (``users.view_user``), the team (``users.view_group``), the milestone, the maintenance window,
linked objects (the link and its target) and references. A hidden related object contributes neither its name
nor a count; the only exception is the viewer's own assignment ("assigned to you"), which discloses nothing.

Bounded loading. Each column shows its first ``column_page_size`` cards (one query for all columns, a window
function ranks the tasks per column); "Show more" loads the next page of one column. The number of queries does
not grow with the number of tasks, columns or cards (tests/test_m3_performance.py).
"""

from collections import defaultdict
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db import router, transaction
from django.db.models import Count, Exists, F, Max, OuterRef, Q, Window
from django.db.models.functions import RowNumber
from django.utils.translation import gettext as _
from extras.models import TaggedItem
from netbox.plugins import get_plugin_config
from users.models import Group

from ..choices import TaskStatusGroupChoices
from ..models import MaintenanceWindow, Milestone, Task, TaskObject, TaskReference, TaskStatus
from ..utils.schedule import schedule_label
from . import calendar
from .tasks import etag

__all__ = ("BoardFilters", "Card", "Column", "add_column", "board_columns", "column_page", "decorate", "page_size")

User = get_user_model()

#: Linked-object chips on a card (UI_UX_SPECIFICATION 4.3), then "+N".
MAX_CHIPS = 3
MAX_TAGS = 2
MAX_PEOPLE = 3
# mdi icon per linked model; anything else gets the generic link icon.
OBJECT_ICONS = {
    "dcim.device": "mdi-server",
    "dcim.site": "mdi-domain",
    "dcim.rack": "mdi-server-network",
    "dcim.interface": "mdi-ethernet",
    "circuits.circuit": "mdi-transit-connection-variant",
    "ipam.prefix": "mdi-ip-network",
    "ipam.ipaddress": "mdi-ip",
    "ipam.vlan": "mdi-lan",
    "virtualization.virtualmachine": "mdi-monitor",
}
PRIORITY_ICONS = {
    "urgent": "mdi-chevron-double-up",
    "high": "mdi-chevron-up",
    "medium": "mdi-minus",
    "low": "mdi-chevron-down",
}


def page_size():
    try:
        size = int(get_plugin_config("netbox_planning", "column_page_size") or 100)
    except (TypeError, ValueError):
        size = 100
    return max(1, min(size, 500))


@dataclass
class BoardFilters:
    """Validated board filters (forms.KanbanFilterForm.filters()); empty means "no filter"."""

    q: str = ""
    mine: bool = False
    unassigned: bool = False
    assignees: list = field(default_factory=list)
    teams: list = field(default_factory=list)
    priorities: list = field(default_factory=list)
    statuses: list = field(default_factory=list)
    tags: list = field(default_factory=list)
    milestones: list = field(default_factory=list)
    state: str = "all"  # all, open, closed

    @property
    def active(self):
        return bool(
            self.q
            or self.mine
            or self.unassigned
            or self.assignees
            or self.teams
            or self.priorities
            or self.statuses
            or self.tags
            or self.milestones
            or self.state != "all"
        )

    def apply(self, queryset, user):
        """
        Narrow an already restricted task queryset. Every value was checked against what the user may view.

        Many-to-many conditions (assignees, tags) are EXISTS tests on the through tables, never joins: a task
        cannot be repeated, so the result needs no DISTINCT and no ``pk IN (SELECT ...)`` wrapper, and PostgreSQL
        plans it as one semi-join per condition however large the board is.
        """
        assigned = Task.assignees.through.objects.filter(task_id=OuterRef("pk"))
        if self.q:
            queryset = queryset.filter(Q(title__icontains=self.q) | Q(description__icontains=self.q))
        if self.mine:
            queryset = queryset.filter(Exists(assigned.filter(user_id=user.pk)))
        if self.unassigned:
            # "Nobody the viewer can see" (the viewer included): a hidden assignee must not make a task look assigned.
            people = User.objects.restrict(user, "view").values("pk")
            queryset = queryset.filter(~Exists(assigned.filter(Q(user_id__in=people) | Q(user_id=user.pk))))
        if self.assignees:
            queryset = queryset.filter(Exists(assigned.filter(user_id__in=[obj.pk for obj in self.assignees])))
        if self.teams:
            queryset = queryset.filter(team__in=self.teams)
        if self.priorities:
            queryset = queryset.filter(priority__in=self.priorities)
        if self.statuses:
            queryset = queryset.filter(status__in=self.statuses)
        if self.tags:
            tagged = TaggedItem.objects.filter(
                content_type=ContentType.objects.get_for_model(Task),
                object_id=OuterRef("pk"),
                tag_id__in=[obj.pk for obj in self.tags],
            )
            queryset = queryset.filter(Exists(tagged))
        if self.milestones:
            queryset = queryset.filter(milestone__in=self.milestones)
        if self.state == "open":
            queryset = queryset.open()
        elif self.state == "closed":
            queryset = queryset.closed()
        return queryset


@dataclass
class Card:
    """What a card shows, all of it visible to the viewer."""

    editable: bool
    etag: str
    schedule: object  # utils.schedule.ScheduleLabel or None
    people: list  # [(initials, display name)] of visible assignees, at most MAX_PEOPLE
    people_more: int
    assigned_to_me: bool
    team: object  # Group or None
    milestone: object
    maintenance_window: object
    tags: list
    tags_more: int
    chips: list  # [(icon, display, url)]
    chips_more: int
    references: list  # ["CVE-…", …] identifiers of visible references
    priority_icon: str
    has_description: bool


@dataclass
class Column:
    status: TaskStatus
    count: int
    cards: list
    has_more: bool
    next_offset: int

    @property
    def is_closed(self):
        return self.status.group in TaskStatusGroupChoices.CLOSED

    @property
    def is_cancelled(self):
        return self.status.group == TaskStatusGroupChoices.CANCELLED


def initials(user):
    name = (user.get_full_name() or user.username or "?").split()
    return "".join(part[0] for part in name[:2]).upper()


def card_queryset(queryset):
    return queryset.select_related("status", "milestone", "team", "maintenance_window").prefetch_related(
        "assignees", "tags"
    )


def decorate(user, tasks):
    """Attach ``task.card`` (Card) to each task. A fixed number of queries for any number of tasks."""
    tasks = list(tasks)
    if not tasks:
        return tasks
    ids = [task.pk for task in tasks]
    now = calendar.local_now(user)
    today, now_time = now.date(), now.time()
    zone = calendar.get_timezone(user)
    editable = set(Task.objects.restrict(user, "change").filter(pk__in=ids).values_list("pk", flat=True))
    assignee_ids = {person.pk for task in tasks for person in task.assignees.all()}
    visible_people = set(User.objects.restrict(user, "view").filter(pk__in=assignee_ids).values_list("pk", flat=True))
    teams = {task.team_id for task in tasks if task.team_id}
    visible_teams = set(Group.objects.restrict(user, "view").filter(pk__in=teams).values_list("pk", flat=True))
    milestones = {task.milestone_id for task in tasks if task.milestone_id}
    visible_milestones = set(
        Milestone.objects.restrict(user, "view").filter(pk__in=milestones).values_list("pk", flat=True)
    )
    windows = {task.maintenance_window_id for task in tasks if task.maintenance_window_id}
    visible_windows = set(
        MaintenanceWindow.objects.restrict(user, "view").filter(pk__in=windows).values_list("pk", flat=True)
    )
    links = defaultdict(list)
    for link in (
        TaskObject.objects.restrict(user, "view")
        .filter(task_id__in=ids)
        .select_related("object_type")
        .prefetch_related("object")
        .order_by("task_id", "pk")
    ):
        if link.object is not None:
            links[link.task_id].append(link)
    # Done or Cancelled only for statuses the viewer may view (otherwise "Closed"); no query without closed tasks.
    closed_statuses = {task.status_id for task in tasks if task.is_closed}
    visible_closed = (
        set(TaskStatus.objects.restrict(user, "view").filter(pk__in=closed_statuses).values_list("pk", flat=True))
        if closed_statuses
        else set()
    )
    references = defaultdict(list)
    for task_id, identifier in (
        TaskReference.objects.restrict(user, "view")
        .filter(task_id__in=ids)
        .order_by("task_id", "pk")
        .values_list("task_id", "identifier")
    ):
        references[task_id].append(identifier)

    for task in tasks:
        people = [person for person in task.assignees.all() if person.pk in visible_people]
        task_links = links[task.pk]
        tags = list(task.tags.all())
        closed_on = task.closed_at.astimezone(zone).date() if task.closed_at else None
        task.card = Card(
            editable=task.pk in editable,
            etag=etag(task),
            schedule=schedule_label(task, today, now_time, closed_on, task.status_id in visible_closed),
            people=[(initials(person), person.get_full_name() or person.username) for person in people[:MAX_PEOPLE]],
            people_more=max(0, len(people) - MAX_PEOPLE),
            assigned_to_me=any(person.pk == user.pk for person in task.assignees.all()),
            team=task.team if task.team_id in visible_teams else None,
            milestone=task.milestone if task.milestone_id in visible_milestones else None,
            maintenance_window=task.maintenance_window if task.maintenance_window_id in visible_windows else None,
            tags=tags[:MAX_TAGS],
            tags_more=max(0, len(tags) - MAX_TAGS),
            chips=[
                (
                    OBJECT_ICONS.get(f"{link.object_type.app_label}.{link.object_type.model}", "mdi-link-variant"),
                    str(link.object),
                    link.object.get_absolute_url() if hasattr(link.object, "get_absolute_url") else "",
                )
                for link in task_links[:MAX_CHIPS]
            ],
            chips_more=max(0, len(task_links) - MAX_CHIPS),
            references=references[task.pk],
            priority_icon=PRIORITY_ICONS.get(task.priority, ""),
            has_description=bool(task.description.strip()),
        )
    return tasks


def visible_statuses(user, board, filters):
    statuses = TaskStatus.objects.restrict(user, "view").filter(board=board).order_by("weight", "name", "pk")
    if filters.statuses:
        statuses = statuses.filter(pk__in=[status.pk for status in filters.statuses])
    return list(statuses)


def board_columns(user, board, filters, size=None):
    """
    The board's columns (statuses the user may view, by weight then name) with their first page of cards.
    Returns (columns, shown, total): ``shown`` tasks match the filters, out of ``total`` visible on the board.
    """
    size = size or page_size()
    visible = Task.objects.restrict(user, "view").filter(board=board)
    # Statuses the viewer may not see hide their tasks everywhere on the board, the total included.
    seen = TaskStatus.objects.restrict(user, "view").filter(board=board).values("pk")
    total = visible.filter(status_id__in=seen).count()
    statuses = visible_statuses(user, board, filters)
    status_ids = [status.pk for status in statuses]
    matching = (filters.apply(visible, user) if filters.active else visible).filter(status_id__in=status_ids)
    counts = dict(matching.order_by().values("status_id").annotate(n=Count("pk")).values_list("status_id", "n"))
    # The window ranks the restricted, filtered rows only (it runs after the WHERE clause).
    ranked = (
        matching.annotate(
            position=Window(RowNumber(), partition_by=[F("status_id")], order_by=[F("weight").asc(), F("pk").asc()])
        )
        .filter(position__lte=size)
        .order_by("status_id", "weight", "pk")
    )
    cards = defaultdict(list)
    for task in decorate(user, card_queryset(ranked)):
        cards[task.status_id].append(task)
    columns = [
        Column(
            status=status,
            count=counts.get(status.pk, 0),
            cards=cards[status.pk],
            has_more=counts.get(status.pk, 0) > len(cards[status.pk]),
            next_offset=len(cards[status.pk]),
        )
        for status in statuses
    ]
    return columns, sum(counts.values()), total


def column_page(user, board, status, filters, offset, size=None):
    """The next cards of one column after ``offset`` (same order and filters as the board). (cards, has_more)."""
    size = size or page_size()
    visible = Task.objects.restrict(user, "view").filter(board=board, status=status)
    matching = filters.apply(visible, user) if filters.active else visible
    page = list(card_queryset(matching.order_by("weight", "pk"))[offset : offset + size + 1])
    has_more = len(page) > size
    return decorate(user, page[:size]), has_more


def add_column(user, board, name):
    """
    Add a column to the board: a status in group *unstarted* after the last one. Needs ``add_taskstatus`` on the
    board's statuses (constraints included). Raises ValidationError or PermissionDenied; returns the status.
    """
    if not user.has_perm("netbox_planning.add_taskstatus"):
        raise PermissionDenied(_("You don't have permission to add this column."))
    with transaction.atomic(using=router.db_for_write(TaskStatus)):
        weight = (TaskStatus.objects.filter(board=board).aggregate(m=Max("weight"))["m"] or 0) + 100
        status = TaskStatus(board=board, name=name, group=TaskStatusGroupChoices.UNSTARTED, weight=min(weight, 32767))
        status.full_clean()
        status.save()
        if not TaskStatus.objects.restrict(user, "add").filter(pk=status.pk).exists():
            raise PermissionDenied(_("You don't have permission to add this column."))
    return status
