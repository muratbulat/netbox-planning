"""
Dashboard widgets (M5; UI_UX_SPECIFICATION 10): ``MyTasksWidget``. Imported by PluginConfig.ready(). Owner: frontend.

The widget's registry name is ``netbox_planning.MyTasksWidget`` and is stored in users' dashboards: do not rename
the class or move it out of this module. Its ``default_title`` is a plain string (NETBOX_EXTENSION_POINTS finding 9:
a lazy translation is not JSON-serialisable in the dashboard at NetBox 4.7.6).
"""

from django import forms
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from extras.dashboard.utils import register_widget
from extras.dashboard.widgets import DashboardWidget, WidgetConfigForm

from .models import Board, Task, TaskStatus
from .services import board as board_service
from .services import my_work

__all__ = ("MyTasksWidget",)

MAX_ROWS_DEFAULT = 10
MAX_ROWS_LIMIT = 50


def my_tasks(user, *, max_rows=MAX_ROWS_DEFAULT, include_team=True):
    """
    The user's open tasks for the widget, ordered like My work, and their total. ``include_team`` uses the my-work
    rule (assigned, or queued on one of the user's teams with nobody assigned); otherwise assigned tasks only.
    Rows are decorated like the My work rows (``task.card``, ``task.board_visible``, ``task.status_visible``).
    """
    if user is None or not user.is_authenticated or not user.has_perm("netbox_planning.view_task"):
        return [], 0
    ids = my_work.scope_queryset(user, "mine" if include_team else "assigned").values("pk")
    queryset = Task.objects.filter(pk__in=ids)
    tasks = list(board_service.card_queryset(my_work.ordered(queryset)).select_related("board")[:max_rows])
    total = len(tasks) if len(tasks) < max_rows else queryset.count()
    board_service.decorate(user, tasks)
    boards = set(
        Board.objects.restrict(user, "view").filter(pk__in={t.board_id for t in tasks}).values_list("pk", flat=True)
    )
    statuses = set(
        TaskStatus.objects.restrict(user, "view")
        .filter(pk__in={t.status_id for t in tasks})
        .values_list("pk", flat=True)
    )
    for task in tasks:
        task.board_visible = task.board_id in boards
        task.status_visible = task.status_id in statuses
    return tasks, total


def _config_int(value, default, low, high):
    try:
        return max(low, min(int(value), high))
    except (TypeError, ValueError):
        return default


@register_widget
class MyTasksWidget(DashboardWidget):
    default_title = "My tasks"  # plain string: finding 9
    description = _("Your open planning tasks, overdue and due first.")
    template_name = "netbox_planning/widgets/my_tasks.html"
    default_config = {"max_rows": MAX_ROWS_DEFAULT, "include_team": True}
    width = 6
    height = 4

    class ConfigForm(WidgetConfigForm):
        max_rows = forms.IntegerField(
            label=_("Maximum rows"), min_value=1, max_value=MAX_ROWS_LIMIT, initial=MAX_ROWS_DEFAULT
        )
        include_team = forms.BooleanField(
            label=_("Include team-queued tasks"),
            required=False,
            initial=True,
            help_text=_("Unassigned tasks queued on one of your teams."),
        )

    def render(self, request):
        config = self.config or {}
        max_rows = _config_int(config.get("max_rows"), MAX_ROWS_DEFAULT, 1, MAX_ROWS_LIMIT)
        include_team = bool(config.get("include_team", True))
        user = request.user
        tasks, total = my_tasks(user, max_rows=max_rows, include_team=include_team)
        scope = "mine" if include_team else "assigned"
        return render_to_string(
            self.template_name,
            {
                "tasks": tasks,
                "total": total,
                "more": max(0, total - len(tasks)),
                "my_work_url": f"{reverse('plugins:netbox_planning:my_work')}?scope={scope}",
            },
            request=request,
        )
