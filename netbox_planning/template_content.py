"""
Object-page integration (UI_UX_SPECIFICATION.md section 8).

M4: the *Upcoming maintenance* panel on the object types configured in ``object_tab_models``: open maintenance
windows and outages that impact the object and have not ended yet. Only windows and impacts the viewer may see
are listed (MaintenanceImpactQuerySet.restrict also requires view on the target); schedule warnings come from
services.conflicts.

M2: an *Add task* button on the same object types; the new task is linked to the object (forms.TaskForm). Shown
only when the type is linkable and the viewer may add tasks, change tasks and add links. The *Tasks* tab itself is
a registered model view (views.ObjectTasksView). Alerts and planned-change buttons come with later milestones.
"""

from urllib.parse import urlencode

from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone
from netbox.plugins import PluginTemplateExtension, get_plugin_config

from .models import MaintenanceImpact, MaintenanceWindow
from .services import conflicts

__all__ = ("AddTaskButton", "UpcomingMaintenancePanel", "template_extensions")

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


template_extensions = [UpcomingMaintenancePanel, AddTaskButton]
