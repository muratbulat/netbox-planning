import datetime

from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.generic import View
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.object_actions import AddObject, BulkDelete, BulkExport, BulkImport
from netbox.ui import actions, attrs, layout, panels
from netbox.views import generic
from utilities.forms.utils import restrict_form_fields
from utilities.views import ContentTypePermissionRequiredMixin, GetRelatedModelsMixin, register_model_view

from . import filtersets, forms, tables
from .choices import TaskStatusGroupChoices
from .models import Board, MaintenanceImpact, MaintenanceWindow, Milestone, Task, TaskObject, TaskReference, TaskStatus
from .services import calendar, conflicts
from .utils.permissions import restricted_count

CLOSED = {"status__group__in": TaskStatusGroupChoices.CLOSED}

#
# Detail panels
#


class BoardPanel(panels.ObjectAttributesPanel):
    name = attrs.TextAttr("name")
    slug = attrs.TextAttr("slug")
    tenant = attrs.RelatedObjectAttr("tenant", linkify=True)
    description = attrs.TextAttr("description")


class TaskStatusPanel(panels.ObjectAttributesPanel):
    board = attrs.RelatedObjectAttr("board", linkify=True)
    name = attrs.TextAttr("name")
    group = attrs.ChoiceAttr("group", label=_("Semantic group"))
    color = attrs.ColorAttr("color")
    weight = attrs.NumericAttr("weight")
    description = attrs.TextAttr("description")


class MilestonePanel(panels.ObjectAttributesPanel):
    board = attrs.RelatedObjectAttr("board", linkify=True)
    name = attrs.TextAttr("name")
    due_date = attrs.DateTimeAttr("due_date", spec="date", label=_("Due date"))
    color = attrs.ColorAttr("color")
    weight = attrs.NumericAttr("weight")
    description = attrs.TextAttr("description")


class TaskPanel(panels.ObjectAttributesPanel):
    board = attrs.RelatedObjectAttr("board", linkify=True)
    status = attrs.RelatedObjectAttr("status", linkify=True, colored=True)
    priority = attrs.ChoiceAttr("priority")
    milestone = attrs.RelatedObjectAttr("milestone", linkify=True, colored=True)
    assignees = attrs.RelatedObjectListAttr("assignees", label=_("Assignees"))
    team = attrs.RelatedObjectAttr("team")
    maintenance_window = attrs.RelatedObjectAttr("maintenance_window", linkify=True, label=_("Maintenance window"))


class TaskSchedulePanel(panels.ObjectAttributesPanel):
    start_date = attrs.DateTimeAttr("start_date", spec="date", label=_("Start date"))
    start_time = attrs.TextAttr("start_time", label=_("Start time"))
    due_date = attrs.DateTimeAttr("due_date", spec="date", label=_("Due date"))
    due_time = attrs.TextAttr("due_time", label=_("Due time"))
    closed_at = attrs.DateTimeAttr("closed_at", spec="minutes", label=_("Closed"))
    created_by = attrs.TextAttr("created_by", label=_("Created by"))


class MaintenanceWindowPanel(panels.ObjectAttributesPanel):
    kind = attrs.ChoiceAttr("kind")
    status = attrs.ChoiceAttr("status")
    name = attrs.TextAttr("name")
    change_freeze = attrs.BooleanAttr("change_freeze", label=_("Change freeze"))
    tenant = attrs.RelatedObjectAttr("tenant", linkify=True)
    description = attrs.TextAttr("description")


class MaintenanceSchedulePanel(panels.ObjectAttributesPanel):
    starts_at = attrs.DateTimeAttr("starts_at", spec="minutes", label=_("Starts"))
    ends_at = attrs.DateTimeAttr("ends_at", spec="minutes", label=_("Ends"))
    etr = attrs.DateTimeAttr("etr", spec="minutes", label=_("Estimated restoration"))
    created_by = attrs.TextAttr("created_by", label=_("Created by"))


class MaintenanceProviderPanel(panels.ObjectAttributesPanel):
    provider = attrs.RelatedObjectAttr("provider", linkify=True)
    external_ref = attrs.TextAttr("external_ref", label=_("Provider reference"))


class MaintenanceImpactPanel(panels.ObjectAttributesPanel):
    window = attrs.RelatedObjectAttr("window", linkify=True)
    object_type = attrs.TextAttr("object_type", label=_("Object type"))
    object = attrs.GenericForeignKeyAttr("object", linkify=True, label=_("Object"))
    level = attrs.ChoiceAttr("level")
    note = attrs.TextAttr("note")


class ScheduleWarningsPanel(panels.Panel):
    """Schedule conflicts of the window (services.conflicts); rendered only when there are any."""

    template_name = "netbox_planning/panels/schedule_warnings.html"
    title = _("Schedule warnings")

    def get_context(self, context):
        ctx = super().get_context(context)
        window = ctx["object"]
        ctx["conflicts"] = conflicts.window_conflicts(ctx["request"].user, [window]).get(window.pk, [])
        ctx["unavailable_checks"] = conflicts.UNAVAILABLE_CHECKS
        return ctx

    def should_render(self, context):
        return bool(context["conflicts"])


class TaskIntegrationPanel(panels.ObjectAttributesPanel):
    source = attrs.TextAttr("source")
    external_id = attrs.TextAttr("external_id", label=_("External ID"))


class TaskObjectPanel(panels.ObjectAttributesPanel):
    task = attrs.RelatedObjectAttr("task", linkify=True)
    object_type = attrs.TextAttr("object_type", label=_("Object type"))
    object = attrs.GenericForeignKeyAttr("object", linkify=True, label=_("Object"))
    note = attrs.TextAttr("note")


class TaskReferencePanel(panels.ObjectAttributesPanel):
    task = attrs.RelatedObjectAttr("task", linkify=True)
    scheme = attrs.ChoiceAttr("scheme")
    identifier = attrs.TextAttr("identifier")
    link = attrs.TextAttr("link")
    note = attrs.TextAttr("note")


def _pk(ctx):
    return ctx["object"].pk


#
# Boards
#


class BoardQuerysetMixin:
    def get_queryset(self, request):
        user = request.user
        return (
            super()
            .get_queryset(request)
            .annotate(
                status_count=restricted_count(TaskStatus, "board", user),
                milestone_count=restricted_count(Milestone, "board", user),
                task_count=restricted_count(Task, "board", user),
                open_task_count=restricted_count(Task, "board", user, exclude=CLOSED),
            )
        )


@register_model_view(Board, "list", path="", detail=False)
class BoardListView(BoardQuerysetMixin, generic.ObjectListView):
    queryset = Board.objects.select_related("tenant")
    filterset = filtersets.BoardFilterSet
    filterset_form = forms.BoardFilterForm
    table = tables.BoardTable


@register_model_view(Board)
class BoardView(GetRelatedModelsMixin, generic.ObjectView):
    queryset = Board.objects.select_related("tenant")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[BoardPanel(), TagsPanel()],
        right_panels=[panels.RelatedObjectsPanel(), CustomFieldsPanel(), panels.CommentsPanel()],
        bottom_panels=[
            panels.ObjectsTablePanel(
                "netbox_planning.task",
                filters={"board_id": _pk, "is_open": "True"},
                title=_("Open tasks"),
                actions=[actions.AddObject("netbox_planning.task", url_params={"board": _pk}, label=_("Add task"))],
            ),
            panels.ObjectsTablePanel(
                "netbox_planning.taskstatus",
                filters={"board_id": _pk},
                title=_("Statuses"),
                actions=[
                    actions.AddObject("netbox_planning.taskstatus", url_params={"board": _pk}, label=_("Add status"))
                ],
            ),
            panels.ObjectsTablePanel(
                "netbox_planning.milestone",
                filters={"board_id": _pk},
                title=_("Milestones"),
                actions=[
                    actions.AddObject("netbox_planning.milestone", url_params={"board": _pk}, label=_("Add milestone"))
                ],
            ),
        ],
    )

    def get_extra_context(self, request, instance):
        return {"related_models": self.get_related_models(request, instance)}


@register_model_view(Board, "add", detail=False)
@register_model_view(Board, "edit")
class BoardEditView(generic.ObjectEditView):
    queryset = Board.objects.all()
    form = forms.BoardForm


@register_model_view(Board, "delete")
class BoardDeleteView(generic.ObjectDeleteView):
    queryset = Board.objects.all()


@register_model_view(Board, "bulk_import", path="import", detail=False)
class BoardBulkImportView(generic.BulkImportView):
    queryset = Board.objects.all()
    model_form = forms.BoardImportForm


@register_model_view(Board, "bulk_edit", path="edit", detail=False)
class BoardBulkEditView(generic.BulkEditView):
    queryset = Board.objects.all()
    filterset = filtersets.BoardFilterSet
    table = tables.BoardTable
    form = forms.BoardBulkEditForm


@register_model_view(Board, "bulk_delete", path="delete", detail=False)
class BoardBulkDeleteView(generic.BulkDeleteView):
    queryset = Board.objects.all()
    filterset = filtersets.BoardFilterSet
    table = tables.BoardTable


#
# Statuses
#


class TaskStatusQuerysetMixin:
    def get_queryset(self, request):
        return super().get_queryset(request).annotate(task_count=restricted_count(Task, "status", request.user))


@register_model_view(TaskStatus, "list", path="", detail=False)
class TaskStatusListView(TaskStatusQuerysetMixin, generic.ObjectListView):
    queryset = TaskStatus.objects.select_related("board")
    filterset = filtersets.TaskStatusFilterSet
    filterset_form = forms.TaskStatusFilterForm
    table = tables.TaskStatusTable


@register_model_view(TaskStatus)
class TaskStatusView(GetRelatedModelsMixin, generic.ObjectView):
    queryset = TaskStatus.objects.select_related("board")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[TaskStatusPanel(), TagsPanel()],
        right_panels=[panels.RelatedObjectsPanel(), CustomFieldsPanel()],
        bottom_panels=[
            panels.ObjectsTablePanel("netbox_planning.task", filters={"status_id": _pk}, title=_("Tasks")),
        ],
    )

    def get_extra_context(self, request, instance):
        return {"related_models": self.get_related_models(request, instance)}


@register_model_view(TaskStatus, "add", detail=False)
@register_model_view(TaskStatus, "edit")
class TaskStatusEditView(generic.ObjectEditView):
    queryset = TaskStatus.objects.all()
    form = forms.TaskStatusForm


@register_model_view(TaskStatus, "delete")
class TaskStatusDeleteView(generic.ObjectDeleteView):
    queryset = TaskStatus.objects.all()


@register_model_view(TaskStatus, "bulk_import", path="import", detail=False)
class TaskStatusBulkImportView(generic.BulkImportView):
    queryset = TaskStatus.objects.all()
    model_form = forms.TaskStatusImportForm


@register_model_view(TaskStatus, "bulk_edit", path="edit", detail=False)
class TaskStatusBulkEditView(TaskStatusQuerysetMixin, generic.BulkEditView):
    queryset = TaskStatus.objects.all()
    filterset = filtersets.TaskStatusFilterSet
    table = tables.TaskStatusTable
    form = forms.TaskStatusBulkEditForm


@register_model_view(TaskStatus, "bulk_delete", path="delete", detail=False)
class TaskStatusBulkDeleteView(TaskStatusQuerysetMixin, generic.BulkDeleteView):
    queryset = TaskStatus.objects.all()
    filterset = filtersets.TaskStatusFilterSet
    table = tables.TaskStatusTable


#
# Milestones
#


class MilestoneQuerysetMixin:
    def get_queryset(self, request):
        user = request.user
        return (
            super()
            .get_queryset(request)
            .annotate(
                task_count=restricted_count(Task, "milestone", user),
                open_task_count=restricted_count(Task, "milestone", user, exclude=CLOSED),
            )
        )


@register_model_view(Milestone, "list", path="", detail=False)
class MilestoneListView(MilestoneQuerysetMixin, generic.ObjectListView):
    queryset = Milestone.objects.select_related("board")
    filterset = filtersets.MilestoneFilterSet
    filterset_form = forms.MilestoneFilterForm
    table = tables.MilestoneTable


@register_model_view(Milestone)
class MilestoneView(GetRelatedModelsMixin, generic.ObjectView):
    queryset = Milestone.objects.select_related("board")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[MilestonePanel(), TagsPanel()],
        right_panels=[panels.RelatedObjectsPanel(), CustomFieldsPanel()],
        bottom_panels=[
            panels.ObjectsTablePanel(
                "netbox_planning.task",
                filters={"milestone_id": _pk},
                title=_("Tasks"),
                actions=[
                    actions.AddObject(
                        "netbox_planning.task",
                        url_params={"board": lambda ctx: ctx["object"].board_id, "milestone": _pk},
                        label=_("Add task"),
                    )
                ],
            ),
        ],
    )

    def get_extra_context(self, request, instance):
        return {"related_models": self.get_related_models(request, instance)}


@register_model_view(Milestone, "add", detail=False)
@register_model_view(Milestone, "edit")
class MilestoneEditView(generic.ObjectEditView):
    queryset = Milestone.objects.all()
    form = forms.MilestoneForm


@register_model_view(Milestone, "delete")
class MilestoneDeleteView(generic.ObjectDeleteView):
    queryset = Milestone.objects.all()


@register_model_view(Milestone, "bulk_import", path="import", detail=False)
class MilestoneBulkImportView(generic.BulkImportView):
    queryset = Milestone.objects.all()
    model_form = forms.MilestoneImportForm


@register_model_view(Milestone, "bulk_edit", path="edit", detail=False)
class MilestoneBulkEditView(MilestoneQuerysetMixin, generic.BulkEditView):
    queryset = Milestone.objects.all()
    filterset = filtersets.MilestoneFilterSet
    table = tables.MilestoneTable
    form = forms.MilestoneBulkEditForm


@register_model_view(Milestone, "bulk_delete", path="delete", detail=False)
class MilestoneBulkDeleteView(MilestoneQuerysetMixin, generic.BulkDeleteView):
    queryset = Milestone.objects.all()
    filterset = filtersets.MilestoneFilterSet
    table = tables.MilestoneTable


#
# Tasks
#

TASK_QUERYSET = Task.objects.select_related(
    "board", "status", "milestone", "team", "created_by", "maintenance_window"
).prefetch_related("assignees", "tags")


@register_model_view(Task, "list", path="", detail=False)
class TaskListView(generic.ObjectListView):
    queryset = TASK_QUERYSET
    filterset = filtersets.TaskFilterSet
    filterset_form = forms.TaskFilterForm
    table = tables.TaskTable


@register_model_view(Task)
class TaskView(GetRelatedModelsMixin, generic.ObjectView):
    queryset = TASK_QUERYSET
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            TaskPanel(),
            panels.CommentsPanel(field_name="description", title=_("Description")),
            TagsPanel(),
        ],
        right_panels=[
            TaskSchedulePanel(title=_("Schedule")),
            panels.RelatedObjectsPanel(),
            TaskIntegrationPanel(title=_("Integration")),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            panels.ObjectsTablePanel(
                "netbox_planning.taskobject",
                filters={"task_id": _pk},
                title=_("Linked objects"),
                exclude_columns=["task"],
                actions=[
                    actions.AddObject("netbox_planning.taskobject", url_params={"task": _pk}, label=_("Link object"))
                ],
            ),
            panels.ObjectsTablePanel(
                "netbox_planning.taskreference",
                filters={"task_id": _pk},
                title=_("References"),
                exclude_columns=["task"],
                actions=[
                    actions.AddObject(
                        "netbox_planning.taskreference", url_params={"task": _pk}, label=_("Add reference")
                    )
                ],
            ),
        ],
    )

    def get_extra_context(self, request, instance):
        return {"related_models": self.get_related_models(request, instance)}


@register_model_view(Task, "add", detail=False)
@register_model_view(Task, "edit")
class TaskEditView(generic.ObjectEditView):
    queryset = Task.objects.all()
    form = forms.TaskForm

    def alter_object(self, obj, request, url_args, url_kwargs):
        if obj.pk is None and request.user.is_authenticated:
            obj.created_by = request.user
        return obj


@register_model_view(Task, "delete")
class TaskDeleteView(generic.ObjectDeleteView):
    queryset = Task.objects.all()


@register_model_view(Task, "bulk_import", path="import", detail=False)
class TaskBulkImportView(generic.BulkImportView):
    queryset = Task.objects.all()
    model_form = forms.TaskImportForm

    def save_object(self, object_form, request):
        if object_form.instance.pk is None and request.user.is_authenticated:
            object_form.instance.created_by = request.user
        return super().save_object(object_form, request)


@register_model_view(Task, "bulk_edit", path="edit", detail=False)
class TaskBulkEditView(generic.BulkEditView):
    queryset = TASK_QUERYSET
    filterset = filtersets.TaskFilterSet
    table = tables.TaskTable
    form = forms.TaskBulkEditForm

    def post_save_operations(self, form, obj):
        super().post_save_operations(form, obj)
        if add := form.cleaned_data.get("add_assignees"):
            obj.assignees.add(*add)
        if remove := form.cleaned_data.get("remove_assignees"):
            obj.assignees.remove(*remove)


@register_model_view(Task, "bulk_delete", path="delete", detail=False)
class TaskBulkDeleteView(generic.BulkDeleteView):
    queryset = TASK_QUERYSET
    filterset = filtersets.TaskFilterSet
    table = tables.TaskTable


#
# Linked objects (TaskObjectQuerySet.restrict hides links to objects the user cannot view)
#


@register_model_view(TaskObject, "list", path="", detail=False)
class TaskObjectListView(generic.ObjectListView):
    queryset = TaskObject.objects.select_related("task", "object_type").prefetch_related("object")
    filterset = filtersets.TaskObjectFilterSet
    filterset_form = forms.TaskObjectFilterForm
    table = tables.TaskObjectTable
    actions = (AddObject, BulkExport, BulkDelete)


@register_model_view(TaskObject)
class TaskObjectView(generic.ObjectView):
    queryset = TaskObject.objects.select_related("task", "object_type")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(left_panels=[TaskObjectPanel()], right_panels=[])


@register_model_view(TaskObject, "add", detail=False)
@register_model_view(TaskObject, "edit")
class TaskObjectEditView(generic.ObjectEditView):
    queryset = TaskObject.objects.all()
    form = forms.TaskObjectForm

    def alter_object(self, obj, request, url_args, url_kwargs):
        # The form needs the user to refuse targets the user cannot view (forms.TaskObjectForm.clean).
        obj._planning_user = request.user
        return obj


@register_model_view(TaskObject, "delete")
class TaskObjectDeleteView(generic.ObjectDeleteView):
    queryset = TaskObject.objects.all()


@register_model_view(TaskObject, "bulk_delete", path="delete", detail=False)
class TaskObjectBulkDeleteView(generic.BulkDeleteView):
    queryset = TaskObject.objects.all()
    filterset = filtersets.TaskObjectFilterSet
    table = tables.TaskObjectTable


#
# References
#


@register_model_view(TaskReference, "list", path="", detail=False)
class TaskReferenceListView(generic.ObjectListView):
    queryset = TaskReference.objects.select_related("task")
    filterset = filtersets.TaskReferenceFilterSet
    filterset_form = forms.TaskReferenceFilterForm
    table = tables.TaskReferenceTable
    actions = (AddObject, BulkImport, BulkExport, BulkDelete)


@register_model_view(TaskReference)
class TaskReferenceView(generic.ObjectView):
    queryset = TaskReference.objects.select_related("task")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(left_panels=[TaskReferencePanel()], right_panels=[])


@register_model_view(TaskReference, "add", detail=False)
@register_model_view(TaskReference, "edit")
class TaskReferenceEditView(generic.ObjectEditView):
    queryset = TaskReference.objects.all()
    form = forms.TaskReferenceForm


@register_model_view(TaskReference, "delete")
class TaskReferenceDeleteView(generic.ObjectDeleteView):
    queryset = TaskReference.objects.all()


@register_model_view(TaskReference, "bulk_import", path="import", detail=False)
class TaskReferenceBulkImportView(generic.BulkImportView):
    queryset = TaskReference.objects.all()
    model_form = forms.TaskReferenceImportForm


@register_model_view(TaskReference, "bulk_delete", path="delete", detail=False)
class TaskReferenceBulkDeleteView(generic.BulkDeleteView):
    queryset = TaskReference.objects.all()
    filterset = filtersets.TaskReferenceFilterSet
    table = tables.TaskReferenceTable


#
# Maintenance windows
#


class MaintenanceWindowQuerysetMixin:
    def get_queryset(self, request):
        user = request.user
        return (
            super()
            .get_queryset(request)
            .annotate(
                impact_count=restricted_count(MaintenanceImpact, "window", user),
                task_count=restricted_count(Task, "maintenance_window", user),
            )
        )


@register_model_view(MaintenanceWindow, "list", path="", detail=False)
class MaintenanceWindowListView(MaintenanceWindowQuerysetMixin, generic.ObjectListView):
    queryset = MaintenanceWindow.objects.select_related("provider", "tenant")
    filterset = filtersets.MaintenanceWindowFilterSet
    filterset_form = forms.MaintenanceWindowFilterForm
    table = tables.MaintenanceWindowTable


@register_model_view(MaintenanceWindow)
class MaintenanceWindowView(GetRelatedModelsMixin, generic.ObjectView):
    queryset = MaintenanceWindow.objects.select_related("provider", "tenant", "created_by")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[MaintenanceWindowPanel(title=_("Window")), ScheduleWarningsPanel(), TagsPanel()],
        right_panels=[
            MaintenanceSchedulePanel(title=_("Schedule")),
            MaintenanceProviderPanel(title=_("Provider")),
            panels.RelatedObjectsPanel(),
            CustomFieldsPanel(),
            panels.CommentsPanel(),
        ],
        bottom_panels=[
            panels.ObjectsTablePanel(
                "netbox_planning.maintenanceimpact",
                filters={"window_id": _pk},
                title=_("Impacts"),
                exclude_columns=["window"],
                actions=[
                    actions.AddObject(
                        "netbox_planning.maintenanceimpact", url_params={"window": _pk}, label=_("Add impact")
                    )
                ],
            ),
            panels.ObjectsTablePanel(
                "netbox_planning.task",
                filters={"maintenance_window_id": _pk},
                title=_("Tasks"),
            ),
        ],
    )

    def get_extra_context(self, request, instance):
        return {"related_models": self.get_related_models(request, instance)}


@register_model_view(MaintenanceWindow, "add", detail=False)
@register_model_view(MaintenanceWindow, "edit")
class MaintenanceWindowEditView(generic.ObjectEditView):
    queryset = MaintenanceWindow.objects.all()
    form = forms.MaintenanceWindowForm

    def alter_object(self, obj, request, url_args, url_kwargs):
        if obj.pk is None and request.user.is_authenticated:
            obj.created_by = request.user
        # Affected objects on create are checked against this user (forms.MaintenanceWindowForm.save).
        obj._planning_user = request.user
        return obj


@register_model_view(MaintenanceWindow, "delete")
class MaintenanceWindowDeleteView(generic.ObjectDeleteView):
    queryset = MaintenanceWindow.objects.all()


@register_model_view(MaintenanceWindow, "bulk_import", path="import", detail=False)
class MaintenanceWindowBulkImportView(generic.BulkImportView):
    queryset = MaintenanceWindow.objects.all()
    model_form = forms.MaintenanceWindowImportForm

    def save_object(self, object_form, request):
        if object_form.instance.pk is None and request.user.is_authenticated:
            object_form.instance.created_by = request.user
        return super().save_object(object_form, request)


@register_model_view(MaintenanceWindow, "bulk_edit", path="edit", detail=False)
class MaintenanceWindowBulkEditView(MaintenanceWindowQuerysetMixin, generic.BulkEditView):
    queryset = MaintenanceWindow.objects.select_related("provider", "tenant")
    filterset = filtersets.MaintenanceWindowFilterSet
    table = tables.MaintenanceWindowTable
    form = forms.MaintenanceWindowBulkEditForm


@register_model_view(MaintenanceWindow, "bulk_delete", path="delete", detail=False)
class MaintenanceWindowBulkDeleteView(MaintenanceWindowQuerysetMixin, generic.BulkDeleteView):
    queryset = MaintenanceWindow.objects.select_related("provider", "tenant")
    filterset = filtersets.MaintenanceWindowFilterSet
    table = tables.MaintenanceWindowTable


#
# Impacts (MaintenanceImpactQuerySet.restrict hides impacts on objects the user cannot view)
#


@register_model_view(MaintenanceImpact, "list", path="", detail=False)
class MaintenanceImpactListView(generic.ObjectListView):
    queryset = MaintenanceImpact.objects.select_related("window", "object_type").prefetch_related("object")
    filterset = filtersets.MaintenanceImpactFilterSet
    filterset_form = forms.MaintenanceImpactFilterForm
    table = tables.MaintenanceImpactTable
    actions = (AddObject, BulkExport, BulkDelete)


@register_model_view(MaintenanceImpact)
class MaintenanceImpactView(generic.ObjectView):
    queryset = MaintenanceImpact.objects.select_related("window", "object_type")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(left_panels=[MaintenanceImpactPanel()], right_panels=[])


@register_model_view(MaintenanceImpact, "add", detail=False)
@register_model_view(MaintenanceImpact, "edit")
class MaintenanceImpactEditView(generic.ObjectEditView):
    queryset = MaintenanceImpact.objects.all()
    form = forms.MaintenanceImpactForm

    def alter_object(self, obj, request, url_args, url_kwargs):
        # The form refuses targets the user cannot view (forms.MaintenanceImpactForm.clean).
        obj._planning_user = request.user
        return obj


@register_model_view(MaintenanceImpact, "delete")
class MaintenanceImpactDeleteView(generic.ObjectDeleteView):
    queryset = MaintenanceImpact.objects.all()


@register_model_view(MaintenanceImpact, "bulk_delete", path="delete", detail=False)
class MaintenanceImpactBulkDeleteView(generic.BulkDeleteView):
    queryset = MaintenanceImpact.objects.all()
    filterset = filtersets.MaintenanceImpactFilterSet
    table = tables.MaintenanceImpactTable


#
# Calendar
#


class CalendarView(ContentTypePermissionRequiredMixin, View):
    """Month/week/day/agenda calendar of dated tasks and milestones (UI_UX_SPECIFICATION.md section 7)."""

    template_name = "netbox_planning/calendar.html"
    VIEWS = ("dayGridMonth", "timeGridWeek", "timeGridDay", "listWeek")
    FILTER_PERMISSIONS = {"assignee_id": "users.view_user", "team_id": "users.view_group"}

    def get_required_permission(self):
        return "netbox_planning.view_task"

    def get(self, request):
        form = forms.CalendarFilterForm(request.GET)
        restrict_form_fields(form, request.user)
        for name, permission in self.FILTER_PERMISSIONS.items():
            if not request.user.has_perm(permission):
                del form.fields[name]

        initial_view = request.GET.get("view")
        if initial_view not in self.VIEWS:
            initial_view = self.VIEWS[0]
        try:
            initial_date = datetime.date.fromisoformat(request.GET.get("date", "")).isoformat()
        except ValueError:
            initial_date = None

        can_add = request.user.has_perm("netbox_planning.add_task")
        config = {
            "eventsUrl": reverse("plugins-api:netbox_planning-api:calendar"),
            "locale": translation.get_language() or "en",
            "timeZone": str(calendar.get_timezone(request.user)),
            "now": calendar.local_now(request.user).strftime("%Y-%m-%dT%H:%M:%S"),
            "initialView": initial_view,
            "initialDate": initial_date,
            "addTaskUrl": reverse("plugins:netbox_planning:task_add") if can_add else None,
            "csrfToken": get_token(request),
            "filterParams": ["board_id", "status_id", "assignee_id", "team_id", "kind"],
            "strings": {
                "agenda": gettext("Agenda"),
                "confirmTitle": gettext("Reschedule?"),
                "confirmBody": gettext("Move “{title}” to {when}?"),
                "confirmOk": gettext("Reschedule"),
                "confirmCancel": gettext("Cancel"),
                "saved": gettext("Rescheduled “{title}” to {when}."),
                "cancelled": gettext("Rescheduling cancelled; nothing was changed."),
                "conflict": gettext(
                    "“{title}” was changed by someone else in the meantime. The calendar has been refreshed; "
                    "check the new dates and try again."
                ),
                "forbidden": gettext("You don't have permission to change “{title}”. Nothing was changed."),
                "gone": gettext("“{title}” no longer exists or is no longer visible to you."),
                "invalid": gettext("“{title}” could not be rescheduled: {errors}"),
                "allDaySwitch": gettext(
                    "Moving between all-day and timed slots is not supported. Edit the task instead."
                ),
                "network": gettext("The server could not be reached. Nothing was changed."),
                "loadFailed": gettext("Calendar events could not be loaded."),
                "readOnly": gettext("Read-only: you can't change this item."),
                "addTaskOn": gettext("Add task due {date}"),
                "counts": gettext(
                    "Tasks: {tasks} · Milestones: {milestones} · Maintenance: {maintenance} · Warnings: {warnings}"
                ),
                "changeFreeze": gettext("Change freeze"),
            },
        }
        return render(
            request,
            self.template_name,
            {
                "form": form,
                "config": config,
                "timezone": config["timeZone"],
                "unavailable_kinds": [k for k in calendar.KINDS if k not in calendar.AVAILABLE_KINDS],
            },
        )
