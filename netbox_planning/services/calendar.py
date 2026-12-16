"""
Calendar service (ARCHITECTURE.md 4.3).

The only place that decides which dated records appear on the calendar, how the request is validated, how
records are filtered and restricted by NetBox object permissions, and how they are serialised: as the documented
JSON feed and as FullCalendar event objects. The REST endpoint and the calendar page both call it.

Time semantics (API_SPECIFICATION.md section 6):

- Ranges are half-open date ranges ``[start, end)``, as FullCalendar requests them.
- A task occupies the days from its start date to its due date, both inclusive; with only one of the two
  dates it occupies that day. Date-only events get an exclusive end (``due_date + 1 day``) in FullCalendar
  form; the documented feed keeps the inclusive model fields.
- Task dates and times are wall-clock values without a time zone (the model stores plain ``DateField`` and
  ``TimeField``). They are never converted, so they read the same in every time zone and across daylight-saving
  changes. The calendar's time zone (the user's ``timezone`` preference, else NetBox ``TIME_ZONE``) decides
  what "today" and "now" are.
- Maintenance windows and outages store real instants (``DateTimeField``). The requested dates are midnights in
  the calendar time zone, and window times are converted to that zone (DST-aware via zoneinfo) before they are
  sent as wall-clock values, so they line up with the task times. The documented feed keeps ISO 8601 with offset.
- Filters on fields a source lacks exclude that source: assignee, team and status filters leave out milestones
  and maintenance; a board filter leaves out maintenance (windows belong to no board).
- Schedule warnings come from services.conflicts and are attached to the windows they concern.
"""

import datetime
import re
import zoneinfo
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from netbox.api.viewsets import ETagMixin
from netbox.plugins import get_plugin_config

from ..models import Board, MaintenanceImpact, MaintenanceWindow, Milestone, PlannedChange, Task, TaskStatus
from ..utils.permissions import restricted_count
from . import conflicts, visibility

__all__ = (
    "AVAILABLE_KINDS",
    "KINDS",
    "CalendarData",
    "CalendarQuery",
    "collect",
    "fullcalendar_events",
    "get_timezone",
    "json_feed",
    "local_now",
    "parse_query",
)

KIND_TASK = "task"
KIND_MILESTONE = "milestone"
KIND_CHANGE = "change"
KIND_MAINTENANCE = "maintenance"
#: Kinds accepted by the documented API.
KINDS = (KIND_TASK, KIND_MILESTONE, KIND_CHANGE, KIND_MAINTENANCE)
#: Kinds whose models exist (all of them since M6). ``maintenance`` covers maintenance windows and outages.
AVAILABLE_KINDS = (KIND_TASK, KIND_MILESTONE, KIND_CHANGE, KIND_MAINTENANCE)
#: Planned changes shown on the calendar: open ones and applied ones (cancelled changes are left out).
CHANGE_STATES = ("planned", "approved", "failed", "applied")

#: Event colours (UI_UX_SPECIFICATION section 7: maintenance amber, outage red).
WINDOW_COLORS = {"maintenance": "f59e0b", "outage": "ef4444"}

TIMEZONE_PREFERENCE = "plugins.netbox_planning.timezone"
#: At most this many planned changes per calendar request (T12: bounded work per request).
MAX_CHANGES = 1000
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_FILTERS = ("board_id", "assignee_id", "team_id", "status_id")


def get_timezone(user):
    """The user's calendar time zone: the plugin's ``timezone`` preference, else NetBox ``TIME_ZONE``."""
    name = None
    if user is not None and getattr(user, "is_authenticated", False):
        name = user.config.get(TIMEZONE_PREFERENCE)
    for candidate in (name, settings.TIME_ZONE, "UTC"):
        if not candidate:
            continue
        try:
            return zoneinfo.ZoneInfo(candidate)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            continue
    return datetime.UTC


def local_now(user, now=None):
    """Current time as a wall-clock datetime in the user's calendar time zone (naive)."""
    return (now or timezone.now()).astimezone(get_timezone(user)).replace(tzinfo=None)


@dataclass(frozen=True)
class CalendarQuery:
    start: datetime.date
    end: datetime.date
    kinds: frozenset
    board_ids: tuple = ()
    assignee_ids: tuple = ()
    team_ids: tuple = ()
    status_ids: tuple = ()

    @property
    def task_field_filters(self):
        """Filters on fields only tasks have. Milestones cannot match them and are left out while any is set."""
        return bool(self.assignee_ids or self.team_ids or self.status_ids)


def _values(params, name):
    if hasattr(params, "getlist"):
        raw = params.getlist(name)
    else:
        raw = params.get(name, [])
        raw = raw if isinstance(raw, (list, tuple)) else [raw]
    values = []
    for item in raw:
        values.extend(part.strip() for part in str(item).split(",") if part.strip())
    return values


def _date(params, name, errors):
    values = _values(params, name)
    if not values:
        errors[name] = _("This field is required.")
        return None
    if len(values) != 1 or not DATE_RE.match(values[0]):
        errors[name] = _("Expected YYYY-MM-DD.")
        return None
    try:
        return datetime.date.fromisoformat(values[0])
    except ValueError:
        errors[name] = _("Expected YYYY-MM-DD.")
        return None


def parse_query(params):
    """Validate calendar request parameters; raise ValidationError({param: message}) on bad input."""
    errors = {}
    start = _date(params, "start", errors)
    end = _date(params, "end", errors)
    if start and end:
        max_days = get_plugin_config("netbox_planning", "calendar_max_days")
        if end < start:
            errors["end"] = _("End is before start.")
        elif end == start:
            errors["end"] = _("End must be after start.")
        elif (end - start).days > max_days:
            errors["end"] = _("The range is limited to {days} days.").format(days=max_days)

    kinds = _values(params, "kind") or list(KINDS)
    unknown = [kind for kind in kinds if kind not in KINDS]
    if unknown:
        errors["kind"] = _("Unknown kind: {kind}.").format(kind=", ".join(unknown))

    ids = {}
    for name in ID_FILTERS:
        try:
            ids[name] = tuple(sorted({int(value) for value in _values(params, name)}))
        except ValueError:
            errors[name] = _("Expected a list of IDs.")
        else:
            if any(value <= 0 for value in ids[name]):
                errors[name] = _("Expected a list of IDs.")

    if errors:
        raise ValidationError(errors)
    return CalendarQuery(
        start=start,
        end=end,
        kinds=frozenset(kinds),
        board_ids=ids["board_id"],
        assignee_ids=ids["assignee_id"],
        team_ids=ids["team_id"],
        status_ids=ids["status_id"],
    )


@dataclass
class CalendarData:
    query: CalendarQuery
    tasks: list
    milestones: list
    editable_tasks: frozenset
    editable_milestones: frozenset
    timezone: datetime.tzinfo
    windows: list = ()
    window_conflicts: dict = None
    # What the viewer may see on the records (SECURITY_AND_PERMISSIONS 2b): ids of visible boards, statuses and
    # users (the viewer included). Hidden ones give null names and are left out of the assignees.
    visible_boards: frozenset = frozenset()
    visible_statuses: frozenset = frozenset()
    visible_users: frozenset = frozenset()
    changes: list = ()


def collect(user, query):
    """
    Dated records in the query's range that ``user`` may view, each source restricted by its own view
    permission (constraints included), plus the subset the user may change.
    """
    tasks, milestones = [], []
    if KIND_TASK in query.kinds:
        queryset = (
            Task.objects.restrict(user, "view")
            .in_range(query.start, query.end)
            .select_related("board", "status", "milestone", "team")
            .prefetch_related("assignees")
        )
        if query.board_ids:
            queryset = queryset.filter(board_id__in=query.board_ids)
        # A status, team or person the viewer may not view filters like an unknown id (no match), so the filters
        # cannot tell which tasks a hidden user, team or status has (SECURITY_AND_PERMISSIONS T23).
        if query.status_ids:
            queryset = queryset.filter(status_id__in=visibility.visible_ids(user, TaskStatus, query.status_ids))
        if query.team_ids:
            queryset = queryset.filter(team_id__in=visibility.visible_group_ids(user, query.team_ids))
        if query.assignee_ids:
            queryset = queryset.filter(assignees__in=visibility.visible_user_ids(user, query.assignee_ids)).distinct()
        tasks = list(queryset.order_by("_span_start", "pk"))

    if KIND_MILESTONE in query.kinds and not query.task_field_filters:
        queryset = (
            Milestone.objects.restrict(user, "view")
            .filter(due_date__gte=query.start, due_date__lt=query.end)
            .select_related("board")
        )
        if query.board_ids:
            queryset = queryset.filter(board_id__in=query.board_ids)
        milestones = list(queryset.order_by("due_date", "pk"))

    editable_tasks = frozenset(
        Task.objects.restrict(user, "change").filter(pk__in=[t.pk for t in tasks]).values_list("pk", flat=True)
    )
    editable_milestones = frozenset(
        Milestone.objects.restrict(user, "change")
        .filter(pk__in=[m.pk for m in milestones])
        .values_list("pk", flat=True)
    )

    tz = get_timezone(user)
    windows, window_conflicts = [], {}
    if KIND_MAINTENANCE in query.kinds and not query.task_field_filters and not query.board_ids:
        range_start = datetime.datetime.combine(query.start, datetime.time(), tzinfo=tz)
        range_end = datetime.datetime.combine(query.end, datetime.time(), tzinfo=tz)
        windows = list(
            MaintenanceWindow.objects.restrict(user, "view")
            .overlapping(range_start, range_end)
            .select_related("provider", "tenant")
            .annotate(impact_count=restricted_count(MaintenanceImpact, "window", user))
            .order_by("starts_at", "pk")
        )
        window_conflicts = conflicts.window_conflicts(user, windows)
    changes = []
    if KIND_CHANGE in query.kinds and not query.task_field_filters:
        # Effective date = planned_for, else the task's due date (DATA_MODEL 4.10). Visible changes only: the
        # queryset also requires view on the task and the target.
        in_range = Q(planned_for__gte=query.start, planned_for__lt=query.end) | Q(
            planned_for__isnull=True, task__due_date__gte=query.start, task__due_date__lt=query.end
        )
        queryset = (
            PlannedChange.objects.restrict(user, "view")
            .filter(in_range, state__in=CHANGE_STATES)
            .select_related("task", "object_type")
        )
        if query.board_ids:
            queryset = queryset.filter(task__board_id__in=query.board_ids)
        changes = sorted(queryset[:MAX_CHANGES], key=lambda c: (c.effective_date, c.pk))

    visible_boards = visibility.visible_ids(user, Board, {t.board_id for t in tasks} | {m.board_id for m in milestones})
    visible_statuses = visibility.visible_ids(user, TaskStatus, {t.status_id for t in tasks})
    visible_users = visibility.visible_user_ids(user, {person.pk for t in tasks for person in t.assignees.all()})
    return CalendarData(
        query,
        tasks,
        milestones,
        editable_tasks,
        editable_milestones,
        tz,
        windows,
        window_conflicts,
        frozenset(visible_boards),
        frozenset(visible_statuses),
        frozenset(visible_users),
        changes,
    )


def _etag(obj):
    # Identical to the ETag NetBox's REST API validates for If-Match on PATCH (conflict detection).
    return ETagMixin._get_etag(obj)


def _wall(date, time):
    return datetime.datetime.combine(date, time).strftime("%Y-%m-%dT%H:%M:%S")


def task_span(task):
    """FullCalendar ``start``/``end``/``allDay`` for a dated task (see the module docstring)."""
    first = task.start_date or task.due_date
    last = task.due_date or task.start_date
    if task.start_date and task.due_date:
        timed = bool(task.start_time and task.due_time)
    else:
        timed = bool(task.start_time if task.start_date else task.due_time)
    if not timed:
        return {"start": first.isoformat(), "end": (last + datetime.timedelta(days=1)).isoformat(), "allDay": True}
    if task.start_date and task.due_date:
        start = datetime.datetime.combine(task.start_date, task.start_time)
        end = datetime.datetime.combine(task.due_date, task.due_time)
        return {
            "start": _wall(task.start_date, task.start_time),
            "end": _wall(task.due_date, task.due_time) if end > start else None,
            "allDay": False,
        }
    time = task.start_time if task.start_date else task.due_time
    return {"start": _wall(first, time), "end": None, "allDay": False}


def _time(value):
    return value.strftime("%H:%M:%S") if value else None


def _date_str(value):
    return value.isoformat() if value else None


#: Event colour of a task whose status the viewer may not view (the status colour is not disclosed).
HIDDEN_STATUS_COLOR = "9e9e9e"


def _task_record(task, editable, data):
    board_visible = task.board_id in data.visible_boards
    status_visible = task.status_id in data.visible_statuses
    return {
        "id": task.pk,
        "url": task.get_absolute_url(),
        "api_url": reverse("plugins-api:netbox_planning-api:task-detail", args=[task.pk]),
        "board": task.board_id,
        "board_name": task.board.name if board_visible else None,
        "title": task.title,
        "status_name": task.status.name if status_visible else None,
        "status_color": task.status.color if status_visible else None,
        "status_group": task.status.group if status_visible else None,  # M7: no group for a hidden status
        "priority": task.priority,
        "start_date": _date_str(task.start_date),
        "start_time": _time(task.start_time),
        "due_date": _date_str(task.due_date),
        "due_time": _time(task.due_time),
        "milestone": task.milestone_id,
        "assignees": [user.username for user in task.assignees.all() if user.pk in data.visible_users],
        "is_closed": task.is_closed,
        "editable": editable,
        "etag": _etag(task),
    }


def _milestone_record(milestone, editable, data):
    return {
        "id": milestone.pk,
        "url": milestone.get_absolute_url(),
        "api_url": reverse("plugins-api:netbox_planning-api:milestone-detail", args=[milestone.pk]),
        "board": milestone.board_id,
        "board_name": milestone.board.name if milestone.board_id in data.visible_boards else None,
        "name": milestone.name,
        "color": milestone.color,
        "due_date": _date_str(milestone.due_date),
        "editable": editable,
        "etag": _etag(milestone),
    }


def _aware(value, tz):
    return value.astimezone(tz).isoformat() if value else None


def _local(value, tz):
    return value.astimezone(tz).strftime("%Y-%m-%dT%H:%M:%S") if value else None


def _window_record(window, data):
    tz = data.timezone
    return {
        "id": window.pk,
        "url": window.get_absolute_url(),
        "kind": window.kind,
        "kind_label": str(window.get_kind_display()),
        "status": window.status,
        "status_label": str(window.get_status_display()),
        "status_color": window.get_status_color(),
        "name": window.name,
        "provider_name": window.provider.name if window.provider else None,
        "starts_at": _aware(window.starts_at, tz),
        "ends_at": _aware(window.ends_at, tz),
        "etr": _aware(window.etr, tz),
        "is_open": window.is_open,
        "change_freeze": window.change_freeze,
        "impact_count": window.impact_count,
        "warnings": [c.as_dict() for c in (data.window_conflicts or {}).get(window.pk, [])],
    }


def json_feed(data):
    """The documented calendar JSON (API_SPECIFICATION.md section 6)."""
    return {
        "start": data.query.start.isoformat(),
        "end": data.query.end.isoformat(),
        "timezone": str(data.timezone),
        "tasks": [_task_record(task, task.pk in data.editable_tasks, data) for task in data.tasks],
        "milestones": [_milestone_record(m, m.pk in data.editable_milestones, data) for m in data.milestones],
        "changes": [_change_record(c) for c in data.changes],
        "maintenance": [_window_record(w, data) for w in data.windows],
        "unavailable_kinds": [kind for kind in KINDS if kind not in AVAILABLE_KINDS],
        "unavailable_checks": list(conflicts.UNAVAILABLE_CHECKS),
    }


def _change_record(change):
    return {
        "id": change.pk,
        "url": change.get_absolute_url(),
        "date": change.effective_date.isoformat(),
        "state": change.state,
        "state_label": str(change.get_state_display()),
        "kind_label": str(change.get_kind_display()),
        "task_id": change.task_id,
        "fields": [str(row.get("label") or row.get("field")) for row in change.display or []],
        "editable": False,
    }


def fullcalendar_events(data):
    """The same records as FullCalendar event objects (``?format=fullcalendar``)."""
    events = []
    for change in data.changes:
        record = _change_record(change)
        classes = ["nbp-event", "nbp-change", f"nbp-change-{change.state}"]
        if change.state == "applied":
            classes.append("nbp-closed")
        events.append(
            {
                "id": f"change-{change.pk}",
                "title": ", ".join(record["fields"]) or record["kind_label"],
                "start": record["date"],
                "end": (change.effective_date + datetime.timedelta(days=1)).isoformat(),
                "allDay": True,
                "url": record["url"],
                "backgroundColor": "#8b5cf633",
                "borderColor": "#8b5cf6",
                "classNames": classes,
                # Planned changes are rescheduled on their own page (a new date revokes an approval).
                "editable": False,
                "startEditable": False,
                "durationEditable": False,
                "extendedProps": {**record, "kind": KIND_CHANGE},
            }
        )
    for task in data.tasks:
        record = _task_record(task, task.pk in data.editable_tasks, data)
        color = record["status_color"] or HIDDEN_STATUS_COLOR
        editable = record["editable"]
        events.append(
            {
                "id": f"task-{task.pk}",
                "title": task.title,
                **task_span(task),
                "url": record["url"],
                "backgroundColor": f"#{color}2b",
                "borderColor": f"#{color}80",
                "classNames": ["nbp-event", "nbp-task"] + (["nbp-closed"] if task.is_closed else []),
                "editable": editable,
                "startEditable": editable,
                # Resizing changes the due date, which needs a start date to stretch from.
                "durationEditable": editable and bool(task.start_date and task.due_date),
                "extendedProps": {"kind": KIND_TASK, **record},
            }
        )
    for milestone in data.milestones:
        record = _milestone_record(milestone, milestone.pk in data.editable_milestones, data)
        events.append(
            {
                "id": f"milestone-{milestone.pk}",
                "title": milestone.name,
                "start": record["due_date"],
                "end": (milestone.due_date + datetime.timedelta(days=1)).isoformat(),
                "allDay": True,
                "url": record["url"],
                "backgroundColor": f"#{milestone.color}",
                "borderColor": f"#{milestone.color}",
                "classNames": ["nbp-event", "nbp-milestone"],
                "editable": record["editable"],
                "startEditable": record["editable"],
                "durationEditable": False,
                "extendedProps": {"kind": KIND_MILESTONE, **record},
            }
        )
    for window in data.windows:
        record = _window_record(window, data)
        color = WINDOW_COLORS.get(window.kind, WINDOW_COLORS["maintenance"])
        classes = ["nbp-event", "nbp-window", f"nbp-{window.kind}"]
        if not window.is_open:
            classes.append("nbp-closed")
        if window.change_freeze:
            classes.append("nbp-freeze")
        if record["warnings"]:
            classes.append("nbp-has-warning")
        events.append(
            {
                "id": f"maintenance-{window.pk}",
                "title": window.name,
                "start": _local(window.starts_at, data.timezone),
                "end": _local(window.effective_end, data.timezone),
                "allDay": False,
                "url": record["url"],
                "backgroundColor": f"#{color}33",
                "borderColor": f"#{color}",
                "classNames": classes,
                # Windows are rescheduled on their own page, not by dragging.
                "editable": False,
                "startEditable": False,
                "durationEditable": False,
                "extendedProps": {**record, "kind": KIND_MAINTENANCE, "window_kind": window.kind, "editable": False},
            }
        )
    return events
