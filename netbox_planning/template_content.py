"""
Object-page integration (UI_UX_SPECIFICATION.md section 8).

M4: the *Upcoming maintenance* panel on the object types configured in ``object_tab_models``: open maintenance
windows and outages that impact the object and have not ended yet. Only windows and impacts the viewer may see
are listed (MaintenanceImpactQuerySet.restrict also requires view on the target); schedule warnings come from
services.conflicts.

M2: an *Add task* button on the same object types; the new task is linked to the object (forms.TaskForm). Shown
only when the type is linkable and the viewer may add tasks, change tasks and add links. The *Tasks* tab itself is
a registered model view (views.ObjectTasksView).

M6: *Plan change* next to *Add task* (add_plannedchange and a plannable type) and the planned-changes badge as an
alert: "N planned changes · next <date> · <task>", counting only changes the viewer may see.

M5: the *overdue* alert on the same object types: the viewer's own overdue tasks linked to the object through a link
the viewer may see (services.my_work.overdue_for), minus those dismissed for their current due moment, each with a
*Dismiss* button (alert_views.TaskDismissOverdueView). Nothing is queried for viewers who cannot view tasks.
"""

from urllib.parse import urlencode

from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone
from netbox.plugins import PluginTemplateExtension, get_plugin_config
from utilities.views import get_viewname

from .models import MaintenanceImpact, MaintenanceWindow
from .services import calendar, conflicts, my_work

__all__ = (
    "AddTaskButton",
    "AssignmentAlert",
    "OverdueAlert",
    "PlannedChangesAlert",
    "UpcomingMaintenancePanel",
    "template_extensions",
)

#: Windows listed on an object page; the panel links to the full filtered list.
PANEL_LIMIT = 5


class UpcomingMaintenancePanel(PluginTemplateExtension):
    models = list(get_plugin_config("netbox_planning", "object_tab_models") or [])

    def right_page(self):
        obj = self.context.get("object")
        request = self.context.get("request")
        if obj is None or request is None or obj.pk is None:
            return ""
        user = request.user
        if not user.has_perm("netbox_planning.view_maintenancewindow"):
            return ""

        object_type = ContentType.objects.get_for_model(obj)
        # Filtered in the database: an object's ended windows (its whole history) are never loaded.
        visible_impacts = MaintenanceImpact.objects.restrict(user, "view").filter(
            object_type=object_type, object_id=obj.pk
        )
        windows = (
            MaintenanceWindow.objects.restrict(user, "view")
            .open()
            .with_effective_end()
            .filter(pk__in=visible_impacts.values("window_id"), _effective_end__gt=timezone.now())
            .select_related("provider")
            .order_by("starts_at", "pk")
        )
        total = windows.count()
        if not total:
            return ""
        shown = list(windows[:PANEL_LIMIT])
        impacts = {impact.window_id: impact for impact in visible_impacts.filter(window_id__in=[w.pk for w in shown])}
        warnings = conflicts.window_conflicts(user, shown)
        now = timezone.now()
        rows = [
            {
                "window": window,
                "impact": impacts[window.pk],
                "active": window.starts_at <= now,
                "warnings": [c.message for c in warnings.get(window.pk, [])],
            }
            for window in shown
        ]
        return self.render(
            "netbox_planning/inc/upcoming_maintenance.html",
            extra_context={
                "rows": rows,
                "total": total,
                "more": total - len(shown),
                "filter_query": f"object_type={object_type.app_label}.{object_type.model}&object_id={obj.pk}&open=true",
            },
        )


ADD_TASK_PERMISSIONS = ("netbox_planning.add_task", "netbox_planning.change_task", "netbox_planning.add_taskobject")


class AddTaskButton(PluginTemplateExtension):
    models = list(get_plugin_config("netbox_planning", "object_tab_models") or [])

    def buttons(self):
        obj = self.context.get("object")
        request = self.context.get("request")
        if obj is None or request is None or obj.pk is None:
            return ""
        if not all(request.user.has_perm(perm) for perm in ADD_TASK_PERMISSIONS):
            return ""
        from .utils.object_types import is_linkable

        object_type = ContentType.objects.get_for_model(obj)
        if not is_linkable(object_type):
            return ""
        query = urlencode({"link_object_type": object_type.pk, "link_object_id": obj.pk, "return_url": request.path})
        return self.render(
            "netbox_planning/inc/add_task_button.html",
            extra_context={"add_task_url": f"{reverse('plugins:netbox_planning:task_add')}?{query}"},
        )


class PlanChangeButton(PluginTemplateExtension):
    models = list(get_plugin_config("netbox_planning", "object_tab_models") or [])

    def buttons(self):
        obj = self.context.get("object")
        request = self.context.get("request")
        if obj is None or request is None or obj.pk is None:
            return ""
        if not request.user.has_perm("netbox_planning.add_plannedchange"):
            return ""
        from .change_views import plan_change_url
        from .utils.object_types import is_plannable

        if not is_plannable(ContentType.objects.get_for_model(obj)):
            return ""
        return self.render(
            "netbox_planning/inc/plan_change_button.html",
            extra_context={"plan_url": plan_change_url(obj, request.path)},
        )


class PlannedChangesAlert(PluginTemplateExtension):
    models = list(get_plugin_config("netbox_planning", "object_tab_models") or [])

    def alerts(self):
        obj = self.context.get("object")
        request = self.context.get("request")
        if obj is None or request is None or obj.pk is None:
            return ""
        if not request.user.has_perm("netbox_planning.view_plannedchange"):
            return ""
        from .services import planned_changes

        summary = planned_changes.object_summary(request.user, obj)
        if not summary["count"]:
            return ""
        return self.render(
            "netbox_planning/inc/planned_changes_alert.html",
            extra_context={
                "summary": summary,
                "tab_url": reverse(get_viewname(obj, "planned_changes"), kwargs={"pk": obj.pk}),
            },
        )


#: Overdue tasks listed in the alert; the alert links to My work for the rest.
ALERT_LIMIT = 5


class OverdueAlert(PluginTemplateExtension):
    models = list(get_plugin_config("netbox_planning", "object_tab_models") or [])

    def alerts(self):
        obj = self.context.get("object")
        request = self.context.get("request")
        if obj is None or request is None or obj.pk is None:
            return ""
        user = request.user
        if not user.is_authenticated or not user.has_perm("netbox_planning.view_task"):
            return ""
        tasks, total = my_work.overdue_page(user, obj, limit=ALERT_LIMIT)
        if not tasks:
            return ""
        today = calendar.local_now(user).date()
        return self.render(
            "netbox_planning/inc/overdue_alert.html",
            extra_context={
                "tasks": [
                    {"task": task, "days": (today - task.due_date).days if task.due_date else 0} for task in tasks
                ],
                "total": total,
                "more": max(0, total - ALERT_LIMIT),
                "return_url": request.get_full_path(),
            },
        )


class AssignmentAlert(PluginTemplateExtension):
    """
    On a task page, for those who may change the task: assignees who may no longer view it, and a team outside the
    board's workspace (services.assignments.stale_assignees). They are kept, never removed silently; this alert lets
    someone fix them. Hidden users are neither named nor counted.
    """

    models = ["netbox_planning.task"]

    def alerts(self):
        task = self.context.get("object")
        request = self.context.get("request")
        if task is None or request is None or task.pk is None:
            return ""
        from .models import Task
        from .services.assignments import stale_assignees

        user = request.user
        if not Task.objects.restrict(user, "change").filter(pk=task.pk).exists():
            return ""
        users, team_outside = stale_assignees(user, task)
        if not users and not team_outside:
            return ""
        return self.render(
            "netbox_planning/inc/assignment_alert.html",
            extra_context={"stale_users": users, "team_outside": team_outside, "task": task},
        )


template_extensions = [
    UpcomingMaintenancePanel,
    AddTaskButton,
    PlanChangeButton,
    OverdueAlert,
    PlannedChangesAlert,
    AssignmentAlert,
]
