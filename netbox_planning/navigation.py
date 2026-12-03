"""Plugin menu: standard object pages, the calendar (M4) and maintenance (M4). Kanban and My tasks come later."""

from django.utils.translation import gettext_lazy as _
from netbox.plugins import PluginMenu, PluginMenuButton, PluginMenuItem

P = "plugins:netbox_planning"
APP = "netbox_planning"


def item(model, text, add=True, bulk_import=True):
    buttons = []
    if add:
        buttons.append(
            PluginMenuButton(f"{P}:{model}_add", _("Add"), "mdi mdi-plus-thick", permissions=[f"{APP}.add_{model}"])
        )
    if bulk_import:
        buttons.append(
            PluginMenuButton(
                f"{P}:{model}_bulk_import", _("Import"), "mdi mdi-upload", permissions=[f"{APP}.add_{model}"]
            )
        )
    return PluginMenuItem(
        link=f"{P}:{model}_list", link_text=text, permissions=[f"{APP}.view_{model}"], buttons=buttons
    )


menu = PluginMenu(
    label=_("Planning"),
    icon_class="mdi mdi-calendar-check",
    groups=(
        (
            _("Work"),
            (
                item("task", _("Tasks")),
                PluginMenuItem(
                    link=f"{P}:calendar", link_text=_("Calendar"), permissions=[f"{APP}.view_task"], buttons=()
                ),
                item("board", _("Boards")),
                item("milestone", _("Milestones")),
            ),
        ),
        (
            _("Maintenance"),
            (
                item("maintenancewindow", _("Maintenance Windows")),
                item("maintenanceimpact", _("Impacts"), bulk_import=False),
            ),
        ),
        (
            _("Configuration"),
            (
                item("taskstatus", _("Statuses")),
                item("taskobject", _("Linked Objects"), bulk_import=False),
                item("taskreference", _("References")),
            ),
        ),
    ),
)
