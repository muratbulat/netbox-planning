from urllib.parse import urlencode

import django_tables2 as tables
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from django_tables2.utils import call_with_appropriate
from netbox.context import current_request
from netbox.tables import NetBoxTable, PrimaryModelTable, columns

from .models import (
    Board,
    MaintenanceImpact,
    MaintenanceWindow,
    Milestone,
    PlannedChange,
    Task,
    TaskObject,
    TaskReference,
    TaskStatus,
)
from .services import planned_changes as planned_change_service
from .services import visibility
from .services.maintenance import deleted_object_label

__all__ = (
    "BoardTable",
    "MaintenanceImpactTable",
    "MaintenanceWindowTable",
    "MilestoneTable",
    "TaskObjectTable",
    "TaskReferenceTable",
    "TaskStatusTable",
    "TaskTable",
)

P = "plugins:netbox_planning"


class OpenTaskCountColumn(columns.LinkedCountColumn):
    """Count of open tasks linked to the task list filtered by ``field`` and ``is_open=True``."""

    def __init__(self, field, **kwargs):
        self.filter_field = field
        super().__init__(viewname=f"{P}:task_list", **kwargs)

    def render(self, record, value):
        if not value:
            return value
        query = urlencode({self.filter_field: record.pk, "is_open": "True"})
        return format_html('<a href="{}?{}">{}</a>', reverse(self.viewname), query, value)


class WorkspaceColumn(tables.Column):
    """The board's workspace label (services.workspaces); kinds are classified once per render for the shown rows."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("accessor", "pk")  # not "owner_id": NetBox would try to prefetch it
        kwargs.setdefault("orderable", False)
        kwargs.setdefault("default", "")
        super().__init__(*args, **kwargs)

    def _kind(self, record, table):
        if not hasattr(table, "_nbp_workspaces"):
            from .services import workspaces

            page = getattr(table, "page", None)
            rows = [row.record for row in (page.object_list if page is not None else table.rows)]
            table._nbp_workspaces = {board.pk: board.workspace_kind for board in workspaces.annotate_boards(rows)}
        return table._nbp_workspaces.get(record.pk) or record.workspace_kind

    def render(self, value, record, table):
        from .templatetags.nbp_workspace import workspace_badge

        return render_to_string("netbox_planning/inc/workspace_badge.html", workspace_badge(self._kind(record, table)))

    def value(self, value, record, table):
        from .services import workspaces

        return str(workspaces.workspace_label(self._kind(record, table)))


class BoardTable(PrimaryModelTable):
    name = tables.Column(verbose_name=_("Name"), linkify=True)
    workspace = WorkspaceColumn(verbose_name=_("Workspace"))
    tenant = tables.Column(verbose_name=_("Tenant"), linkify=True)
    # Counts are annotated from the viewer's restricted querysets (see views.BoardQuerysetMixin).
    status_count = columns.LinkedCountColumn(
        viewname=f"{P}:taskstatus_list", url_params={"board_id": "pk"}, verbose_name=_("Statuses")
    )
    milestone_count = columns.LinkedCountColumn(
        viewname=f"{P}:milestone_list", url_params={"board_id": "pk"}, verbose_name=_("Milestones")
    )
    task_count = columns.LinkedCountColumn(
        viewname=f"{P}:task_list", url_params={"board_id": "pk"}, verbose_name=_("Tasks")
    )
    open_task_count = OpenTaskCountColumn("board_id", verbose_name=_("Open tasks"))
    tags = columns.TagColumn(url_name=f"{P}:board_list")

    class Meta(PrimaryModelTable.Meta):
        model = Board
        fields = (
            "pk",
            "id",
            "name",
            "slug",
            "workspace",
            "tenant",
            "status_count",
            "milestone_count",
            "task_count",
            "open_task_count",
            "description",
            "owner",
            "comments",
            "tags",
            "created",
            "last_updated",
        )
        default_columns = (
            "pk",
            "name",
            "workspace",
            "tenant",
            "open_task_count",
            "task_count",
            "milestone_count",
            "description",
        )


class TaskStatusTable(NetBoxTable):
    name = tables.Column(verbose_name=_("Name"), linkify=True)
    board = tables.Column(verbose_name=_("Board"), linkify=True, default=_("Default (template)"))
    group = columns.ChoiceFieldColumn(verbose_name=_("Semantic group"))
    color = columns.ColorColumn(verbose_name=_("Color"))
    task_count = columns.LinkedCountColumn(
        viewname=f"{P}:task_list", url_params={"status_id": "pk"}, verbose_name=_("Tasks")
    )
    tags = columns.TagColumn(url_name=f"{P}:taskstatus_list")

    class Meta(NetBoxTable.Meta):
        model = TaskStatus
        fields = (
            "pk",
            "id",
            "board",
            "name",
            "group",
            "color",
            "weight",
            "task_count",
            "description",
            "tags",
            "created",
            "last_updated",
        )
        default_columns = ("pk", "board", "name", "group", "color", "weight", "task_count")


class MilestoneTable(NetBoxTable):
    name = tables.Column(verbose_name=_("Name"), linkify=True)
    board = tables.Column(verbose_name=_("Board"), linkify=True)
    due_date = columns.DateColumn(verbose_name=_("Due date"))
    color = columns.ColorColumn(verbose_name=_("Color"))
    task_count = columns.LinkedCountColumn(
        viewname=f"{P}:task_list", url_params={"milestone_id": "pk"}, verbose_name=_("Tasks")
    )
    open_task_count = OpenTaskCountColumn("milestone_id", verbose_name=_("Open tasks"))
    tags = columns.TagColumn(url_name=f"{P}:milestone_list")

    class Meta(NetBoxTable.Meta):
        model = Milestone
        fields = (
            "pk",
            "id",
            "board",
            "name",
            "due_date",
            "color",
            "weight",
            "task_count",
            "open_task_count",
            "description",
            "tags",
            "created",
            "last_updated",
        )
        default_columns = ("pk", "board", "name", "due_date", "open_task_count", "task_count")


class VisibleAssigneesColumn(columns.ManyToManyColumn):
    """Assignees the viewer may see (TaskTable.visible_people); the viewer always sees themself."""

    _visible = frozenset()

    def filter(self, qs):
        return [person for person in super().filter(qs) if person.pk in self._visible]

    def render(self, value, table):
        self._visible = table.visible_people()
        return super().render(value)

    def value(self, value, table):
        self._visible = table.visible_people()
        return super().value(value)


class VisibleCreatorColumn(tables.Column):
    """The task's creator, only if the viewer may see them (TaskTable.visible_people)."""

    def render(self, value, record, table):
        if record.created_by_id not in table.visible_people():
            return self.default
        return value

    def value(self, value, record, table):
        return value if record.created_by_id in table.visible_people() else ""


class VisibleTeamColumn(tables.Column):
    """The team, only if the viewer may see it (TaskTable.visible_teams)."""

    def render(self, value, record, table):
        if record.team_id not in table.visible_teams():
            return self.default
        return value

    def value(self, value, record, table):
        return value if record.team_id in table.visible_teams() else ""


class VisibleRelatedMixin:
    """
    A related object's column that names it only if the viewer may view it (M7): ``table.visible_related(field)``
    holds the visible ids for the shown rows (one query per field and render).
    """

    related_field = None

    def _hidden(self, record, table):
        return getattr(record, f"{self.related_field}_id") not in table.visible_related(self.related_field)

    def render(self, **kwargs):
        if self._hidden(kwargs["record"], kwargs["table"]):
            return self.default
        return call_with_appropriate(super().render, kwargs)

    def value(self, **kwargs):
        if self._hidden(kwargs["record"], kwargs["table"]):
            return ""
        return call_with_appropriate(super().value, kwargs)


class VisibleColumn(VisibleRelatedMixin, tables.Column):
    def __init__(self, related_field, *args, **kwargs):
        self.related_field = related_field
        super().__init__(*args, **kwargs)


class VisibleColoredLabelColumn(VisibleRelatedMixin, columns.ColoredLabelColumn):
    def __init__(self, related_field, *args, **kwargs):
        self.related_field = related_field
        super().__init__(*args, **kwargs)


class VisibleChoiceFieldColumn(VisibleRelatedMixin, columns.ChoiceFieldColumn):
    def __init__(self, related_field, *args, **kwargs):
        self.related_field = related_field
        super().__init__(*args, **kwargs)


class TaskTable(NetBoxTable):
    title = tables.Column(verbose_name=_("Title"), linkify=True)
    board = VisibleColumn("board", verbose_name=_("Board"), linkify=True)
    status = VisibleColoredLabelColumn("status", verbose_name=_("Status"))
    status_group = VisibleChoiceFieldColumn(
        "status", accessor="status__group", verbose_name=_("Status group"), orderable=False
    )
    priority = columns.ChoiceFieldColumn(verbose_name=_("Priority"))
    milestone = VisibleColumn("milestone", verbose_name=_("Milestone"), linkify=True)
    # People and teams follow the board/drawer rule (services.visibility); the visible ids are computed once per
    # table render for the rows being shown (no query per row).
    assignees = VisibleAssigneesColumn(verbose_name=_("Assignees"))
    team = VisibleTeamColumn(verbose_name=_("Team"))
    start_date = columns.DateColumn(verbose_name=pgettext_lazy("netbox_planning", "Start"))
    due_date = columns.DateColumn(verbose_name=_("Due"))
    due_time = tables.Column(verbose_name=_("Due time"))
    created_by = VisibleCreatorColumn(verbose_name=_("Created by"))
    closed_at = columns.DateTimeColumn(verbose_name=_("Closed"))
    description = columns.MarkdownColumn(verbose_name=_("Description"))
    tags = columns.TagColumn(url_name=f"{P}:task_list")

    class Meta(NetBoxTable.Meta):
        model = Task
        fields = (
            "pk",
            "id",
            "title",
            "board",
            "status",
            "status_group",
            "priority",
            "milestone",
            "assignees",
            "team",
            "start_date",
            "start_time",
            "due_date",
            "due_time",
            "weight",
            "created_by",
            "closed_at",
            "source",
            "external_id",
            "description",
            "tags",
            "created",
            "last_updated",
        )
        default_columns = ("pk", "title", "board", "status", "priority", "assignees", "team", "milestone", "due_date")

    def configure(self, request):
        self._nbp_viewer = request.user
        super().configure(request)

    def _viewer(self):
        viewer = getattr(self, "_nbp_viewer", None)
        if viewer is None:
            request = getattr(self, "request", None) or current_request.get()
            viewer = getattr(request, "user", None)
        return viewer

    def _shown_records(self):
        page = getattr(self, "page", None)
        rows = page.object_list if page is not None else self.rows
        return [row.record for row in rows]

    def visible_people(self):
        if not hasattr(self, "_nbp_people"):
            ids = {person.pk for record in self._shown_records() for person in record.assignees.all()}
            ids |= {record.created_by_id for record in self._shown_records()}
            self._nbp_people = visibility.visible_user_ids(self._viewer(), ids)
        return self._nbp_people

    def visible_teams(self):
        if not hasattr(self, "_nbp_teams"):
            ids = {record.team_id for record in self._shown_records()}
            self._nbp_teams = visibility.visible_group_ids(self._viewer(), ids)
        return self._nbp_teams

    def visible_related(self, field):
        cache = self.__dict__.setdefault("_nbp_related", {})
        if field not in cache:
            model = Task._meta.get_field(field).related_model
            ids = {getattr(record, f"{field}_id") for record in self._shown_records()}
            cache[field] = visibility.visible_ids(self._viewer(), model, ids)
        return cache[field]


class TaskObjectTable(NetBoxTable):
    task = tables.Column(verbose_name=_("Task"), linkify=True)
    object_type = columns.ContentTypeColumn(verbose_name=_("Object type"))
    # Only links whose target the viewer may see reach this table (TaskObjectQuerySet.restrict).
    object = tables.Column(verbose_name=_("Object"), linkify=True, orderable=False)
    actions = columns.ActionsColumn(actions=("edit", "delete"))

    class Meta(NetBoxTable.Meta):
        model = TaskObject
        fields = ("pk", "id", "task", "object_type", "object", "note", "created", "last_updated", "actions")
        default_columns = ("pk", "task", "object_type", "object", "note")


class TaskReferenceTable(NetBoxTable):
    identifier = tables.Column(verbose_name=_("Identifier"), linkify=True)
    task = tables.Column(verbose_name=_("Task"), linkify=True)
    scheme = columns.ChoiceFieldColumn(verbose_name=_("Scheme"))
    link = tables.URLColumn(verbose_name=_("Link"))

    class Meta(NetBoxTable.Meta):
        model = TaskReference
        fields = ("pk", "id", "task", "scheme", "identifier", "link", "note", "created", "last_updated")
        default_columns = ("pk", "task", "scheme", "identifier", "link", "note")


class MaintenanceWindowTable(PrimaryModelTable):
    name = tables.Column(verbose_name=_("Name"), linkify=True)
    kind = columns.ChoiceFieldColumn(verbose_name=_("Kind"))
    status = columns.ChoiceFieldColumn(verbose_name=_("Status"))
    starts_at = columns.DateTimeColumn(verbose_name=_("Starts"), timespec="minutes")
    ends_at = columns.DateTimeColumn(verbose_name=_("Ends"), timespec="minutes")
    etr = columns.DateTimeColumn(verbose_name=_("ETR"), timespec="minutes")
    provider = tables.Column(verbose_name=_("Provider"), linkify=True, default=_("Internal"))
    external_ref = tables.Column(verbose_name=_("Reference"))
    change_freeze = columns.BooleanColumn(verbose_name=_("Change freeze"))
    tenant = tables.Column(verbose_name=_("Tenant"), linkify=True)
    impact_count = columns.LinkedCountColumn(
        viewname=f"{P}:maintenanceimpact_list", url_params={"window_id": "pk"}, verbose_name=_("Impacts")
    )
    task_count = columns.LinkedCountColumn(
        viewname=f"{P}:task_list", url_params={"maintenance_window_id": "pk"}, verbose_name=_("Tasks")
    )
    tags = columns.TagColumn(url_name=f"{P}:maintenancewindow_list")

    class Meta(NetBoxTable.Meta):
        model = MaintenanceWindow
        fields = (
            "pk",
            "id",
            "name",
            "kind",
            "status",
            "starts_at",
            "ends_at",
            "etr",
            "provider",
            "external_ref",
            "change_freeze",
            "tenant",
            "impact_count",
            "task_count",
            "description",
            "comments",
            "tags",
            "created",
            "last_updated",
        )
        default_columns = (
            "pk",
            "kind",
            "name",
            "status",
            "provider",
            "starts_at",
            "ends_at",
            "etr",
            "impact_count",
            "external_ref",
            "task_count",
            "tenant",
        )


class MaintenanceImpactTable(NetBoxTable):
    window = tables.Column(verbose_name=_("Window"), linkify=True)
    object_type = columns.ContentTypeColumn(verbose_name=_("Object type"))
    # Only impacts whose target the viewer may see reach this table (MaintenanceImpactQuerySet.restrict).
    object = tables.Column(verbose_name=_("Object"), linkify=True, orderable=False, empty_values=())
    level = columns.ChoiceFieldColumn(verbose_name=_("Level"))
    actions = columns.ActionsColumn(actions=("edit", "delete"))

    class Meta(NetBoxTable.Meta):
        model = MaintenanceImpact
        fields = ("pk", "id", "window", "object_type", "object", "level", "note", "created", "last_updated", "actions")
        default_columns = ("pk", "window", "object_type", "object", "level", "note")

    def render_object(self, record, value):
        # Only superusers get here without a target (restrict() hides the row from everyone else): the type and
        # ID of the deleted object, never a name.
        # The column links the value (the target, else the impact itself).
        return deleted_object_label(record) if value is None else str(value)


class PlannedChangeTable(NetBoxTable):
    """Planned changes (UI_UX 6.1). Rows are visible changes only (PlannedChangeQuerySet.restrict)."""

    id = tables.Column(verbose_name=_("ID"), linkify=True)
    task = tables.Column(verbose_name=_("Task"), linkify=True)
    kind = columns.ChoiceFieldColumn(verbose_name=_("Kind"))
    object_type = columns.ContentTypeColumn(verbose_name=_("Object type"))
    # render_object builds the link itself (the target may be the object an applied create made).
    object = tables.Column(verbose_name=_("Object"), orderable=False, empty_values=())
    fields = tables.Column(verbose_name=_("Fields"), accessor="display", orderable=False)
    planned_for = tables.DateColumn(verbose_name=_("Planned for"))
    effective_date = tables.DateColumn(verbose_name=_("Effective date"), orderable=False)
    # A context: NetBox core translates "State" as a geographic state.
    state = columns.ChoiceFieldColumn(verbose_name=pgettext_lazy("planned change", "State"))
    created_by = tables.Column(verbose_name=_("Planned by"), orderable=False)
    approved_by = tables.Column(verbose_name=_("Approved by"), orderable=False)
    applied_by = tables.Column(verbose_name=_("Applied by"), orderable=False)
    stale = tables.Column(
        verbose_name=_("Stale"),
        orderable=False,
        empty_values=(),
        accessor="pk",
    )
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = PlannedChange
        fields = (
            "pk",
            "id",
            "task",
            "kind",
            "object_type",
            "object",
            "fields",
            "planned_for",
            "effective_date",
            "state",
            "stale",
            "note",
            "created_by",
            "approved_by",
            "approved_at",
            "applied_by",
            "applied_at",
            "created",
            "last_updated",
        )
        default_columns = ("pk", "id", "task", "object_type", "object", "fields", "effective_date", "state")

    def configure(self, request):
        super().configure(request)
        # Asking for the checks shows the column that carries them, whatever the user's column selection.
        if request.GET.get("with_checks") == "1" and "stale" in self.columns.names():
            self.columns.show("stale")

    def _checks(self):
        """Stale checks for the rows of the current page, only when the request asks for them (``?with_checks=1``)."""
        if hasattr(self, "_nbp_checks"):
            return self._nbp_checks
        self._nbp_checks = {}
        request = current_request.get()
        user = getattr(request, "user", None)
        if request is not None and user is not None and request.GET.get("with_checks") == "1":
            page = getattr(self, "page", None)
            rows = [row.record for row in page.object_list] if page is not None else [r.record for r in self.rows]
            self._nbp_checks = planned_change_service.checks(user, rows)
        return self._nbp_checks

    def render_stale(self, record):
        info = self._checks().get(record.pk)
        if info is None:
            return ""
        if info["stale"]:
            return format_html('<span class="badge text-bg-warning">{}</span>', _("Stale"))
        return "—"

    def render_object(self, record):
        target = record.object if record.object_id else None
        if target is None and record.created_object_id:
            model = record.object_type.model_class()
            # The row is visible only with its created object (PlannedChangeQuerySet); restrict here as well.
            user = getattr(current_request.get(), "user", None)
            manager = model.objects if model else None
            target = (
                manager.restrict(user, "view").filter(pk=record.created_object_id).first()
                if user is not None and manager is not None and hasattr(manager, "restrict")
                else None
            )
        if target is None:
            return _("New object") if not record.object_id else "—"
        url = target.get_absolute_url() if hasattr(target, "get_absolute_url") else None
        return format_html('<a href="{}">{}</a>', url, target) if url else str(target)

    def render_fields(self, value):
        return ", ".join(str(row.get("label") or row.get("field")) for row in value or []) or "—"

    def _user(self, value):
        request = current_request.get()
        viewer = getattr(request, "user", None)
        if value is None:
            return "—"
        ids = visibility.visible_user_ids(viewer, [value.pk]) if viewer is not None else set()
        return value.username if value.pk in ids else _("Restricted user")

    def render_created_by(self, value):
        return self._user(value)

    def render_approved_by(self, value):
        return self._user(value)

    def render_applied_by(self, value):
        return self._user(value)
