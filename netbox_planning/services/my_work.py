"""
My work (M5; UI_UX 2 and 10, API_SPECIFICATION 3.3): the user's open tasks grouped by due moment, the overdue
warning on object pages and its dismissal.

"My work" is ``TaskQuerySet.for_user``: tasks assigned to the user, or queued on one of the user's teams with nobody
assigned. Every query starts from ``Task.objects.restrict(user, "view")``, so a hidden task
is never listed, counted or warned about. "Today" and "now" are in the user's calendar time zone
(``services.calendar.local_now``).
"""

import datetime
from dataclasses import dataclass, field

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Case, CharField, Count, F, IntegerField, Q, Value, When, Window
from django.db.models.functions import RowNumber
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from netbox.plugins import get_plugin_config

from ..choices import TaskPriorityChoices
from ..models import Task, TaskObject, TaskOverdueDismissal
from . import board as board_service
from . import calendar, visibility

SCOPES = ("mine", "assigned", "team")
DEFAULT_SCOPE = "mine"
BUCKET_LIMIT = 50
#: Most tasks returned by ``GET tasks/overdue/`` (API_SPECIFICATION 3.3).
OVERDUE_LIMIT = 200

BUCKET_LABELS = {
    "overdue": gettext_lazy("Overdue"),
    "today": gettext_lazy("Due today"),
    "upcoming": gettext_lazy("Due soon"),
    "later": gettext_lazy("Later"),
    "undated": gettext_lazy("No due date"),
}


@dataclass
class Bucket:
    key: str
    label: str
    tasks: list  # decorated with services.board.decorate (task.card) and task.board_visible / task.status_visible
    total: int

    @property
    def more(self):
        return max(0, self.total - len(self.tasks))


@dataclass
class MyWork:
    scope: str
    today: datetime.date
    lookahead_days: int
    buckets: list = field(default_factory=list)

    @property
    def total(self):
        return sum(bucket.total for bucket in self.buckets)

    @property
    def counts(self):
        return {bucket.key: bucket.total for bucket in self.buckets}


def lookahead_days():
    try:
        return max(1, int(get_plugin_config("netbox_planning", "reminder_lookahead_days") or 7))
    except (TypeError, ValueError):
        return 7


def scope_queryset(user, scope=DEFAULT_SCOPE):
    """Open tasks the user may view, limited to ``scope`` (``mine``, ``assigned`` or ``team``)."""
    visible = Task.objects.restrict(user, "view").open()
    if user is None or not user.is_authenticated:
        return visible.none()
    if scope == "assigned":
        return visible.filter(assignees=user)
    if scope == "team":
        return visible.filter(team_id__in=user.groups.values("pk"))
    return visible.for_user(user)


def ordered(queryset):
    """Due date (undated last), due time (date-only first within a day), then priority, title, pk."""
    rank = Case(
        *(When(priority=value, then=Value(position)) for value, position in TaskPriorityChoices.RANK.items()),
        default=Value(len(TaskPriorityChoices.RANK)),
        output_field=IntegerField(),
    )
    return queryset.annotate(_priority_rank=rank).order_by(
        F("due_date").asc(nulls_last=True), F("due_time").asc(nulls_first=True), "_priority_rank", "title", "pk"
    )


def bucket_filters(today, now_time, days):
    soon = today + datetime.timedelta(days=days)
    overdue = Q(due_date__lt=today) | Q(due_date=today, due_time__isnull=False, due_time__lte=now_time)
    return {
        "overdue": overdue,
        "today": Q(due_date=today) & ~overdue,
        "upcoming": Q(due_date__gt=today, due_date__lte=soon),
        "later": Q(due_date__gt=soon),
        "undated": Q(due_date__isnull=True),
    }


#: The workspace filter of My work: every board, or only boards of one workspace kind (services.workspaces).
WORKSPACES = ("all", "personal", "team", "shared")
DEFAULT_WORKSPACE = "all"


def collect(user, scope=DEFAULT_SCOPE, *, now=None, limit=BUCKET_LIMIT, workspace=DEFAULT_WORKSPACE):
    """
    The user's work in five buckets, each with its total and its first ``limit`` tasks. A fixed number of queries
    for any number of tasks: one for all totals, one for the first rows of every bucket (a window function numbers
    the tasks per bucket), then the card data (services.board.decorate) and the board/status visibility.
    """
    if scope not in SCOPES:
        scope = DEFAULT_SCOPE
    local = calendar.local_now(user, now)
    days = lookahead_days()
    work = MyWork(scope=scope, today=local.date(), lookahead_days=days)
    filters = bucket_filters(local.date(), local.time(), days)
    base = scope_queryset(user, scope)
    if workspace in WORKSPACES and workspace != DEFAULT_WORKSPACE:
        from .workspaces import board_filter

        base = base.filter(board_filter(workspace, "board__"))
    totals = base.aggregate(**{key: Count("pk", filter=condition) for key, condition in filters.items()})
    grouped = {key: [] for key in filters}
    if any(totals.values()) and limit > 0:
        bucket = Case(
            *(When(condition, then=Value(key)) for key, condition in filters.items()),
            default=Value(""),
            output_field=CharField(),
        )
        ranked = (
            ordered(base)
            .annotate(_bucket=bucket)
            .annotate(
                _position=Window(
                    RowNumber(),
                    partition_by=[F("_bucket")],
                    order_by=[
                        F("due_date").asc(nulls_last=True),
                        F("due_time").asc(nulls_first=True),
                        F("_priority_rank").asc(),
                        F("title").asc(),
                        F("pk").asc(),
                    ],
                )
            )
            .filter(_position__lte=limit)
        )
        for task in board_service.card_queryset(ranked).select_related("board"):
            if task._bucket in grouped:
                grouped[task._bucket].append(task)
    shown = []
    for key in filters:
        tasks = sorted(grouped[key], key=lambda task: task._position)
        work.buckets.append(Bucket(key=key, label=str(BUCKET_LABELS[key]), tasks=tasks, total=totals[key]))
        shown.extend(tasks)
    if shown:
        board_service.decorate(user, shown)
        visibility.mark_board_status(user, shown)
    return work


def _object_task_ids(user, obj):
    content_type = ContentType.objects.get_for_model(obj)
    return (
        TaskObject.objects.restrict(user, "view").filter(object_type=content_type, object_id=obj.pk).values("task_id")
    )


def overdue_for(user, obj=None, *, now=None, limit=None):
    """The shown tasks of overdue_page (see _overdue)."""
    return overdue_page(user, obj, now=now, limit=limit)[0]


def overdue_page(user, obj=None, *, now=None, limit=None):
    """``(tasks, total)``: like overdue_for, plus the number of overdue tasks before ``limit``. Only the shown
    tasks are loaded as objects (Phase 5: the alert does not fetch more than it shows)."""
    if user is None or not user.is_authenticated:
        return [], 0
    tasks, total = _overdue(user, obj, now=now, limit=limit)
    return tasks, total


def _overdue(user, obj=None, *, now=None, limit=None):
    """
    The user's own overdue tasks (``for_user``), minus those dismissed for their current due moment; only tasks
    linked to ``obj`` (through a link the user may view) when ``obj`` is given. Ordered like My work, at most
    ``limit`` tasks. Each task carries ``board_visible`` and ``status_visible`` (services.visibility).
    """
    local = calendar.local_now(user, now)
    queryset = scope_queryset(user, "mine").overdue(local.date(), local.time())
    if obj is not None:
        queryset = queryset.filter(pk__in=_object_task_ids(user, obj))
    rows = list(ordered(queryset).values_list("pk", "due_date", "due_time"))
    dismissed = dict(
        TaskOverdueDismissal.objects.filter(user=user, task_id__in=[pk for pk, _date, _time in rows]).values_list(
            "task_id", "due_key"
        )
    )
    ids = [
        pk for pk, due_date, due_time in rows if dismissed.get(pk) != Task(due_date=due_date, due_time=due_time).due_key
    ]
    total = len(ids)
    if limit is not None:
        ids = ids[:limit]
    position = {pk: index for index, pk in enumerate(ids)}
    tasks = sorted(Task.objects.filter(pk__in=ids).select_related("status", "board"), key=lambda t: position[t.pk])
    return visibility.mark_board_status(user, tasks), total


def is_users_work(user, task):
    return scope_queryset(user, "mine").filter(pk=task.pk).exists()


def dismiss_overdue(user, task):
    """
    Dismiss the overdue warning of ``task`` for its current due moment (a later reschedule warns again). The caller
    has already fetched ``task`` through ``restrict(user, "view")`` (404 otherwise). Raises ``PermissionDenied``
    when the task is not the user's work and ``ValidationError`` when it has no due date.
    """
    if not task.due_date:
        raise ValidationError(_("There is no due date on this task."))
    if not is_users_work(user, task):
        raise PermissionDenied(_("Only assignees of this task can dismiss the warning."))
    dismissal, _created = TaskOverdueDismissal.objects.update_or_create(
        user=user, task=task, defaults={"due_key": task.due_key}
    )
    return dismissal
