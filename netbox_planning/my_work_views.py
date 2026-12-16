"""
My work page (M5; UI_UX_SPECIFICATION 2 and 10, IMPLEMENTATION_ROADMAP M5).

The page lists the viewer's open work in five buckets (``services.my_work.collect``): overdue, due today, due soon,
later and undated, each with its total and its first ``BUCKET_LIMIT`` tasks, and a link to the filtered task list
for the rest. Everything shown comes from ``collect``, which starts from ``Task.objects.restrict(user, "view")``;
a row shows the board and the status only when the viewer may view them (``task.board_visible`` /
``task.status_visible``) and people and team only as ``services.board.decorate`` exposes them (``task.card``).

Permission: any signed-in user may open the page (the menu entry is "authenticated"). Without
``netbox_planning.view_task`` nothing can be listed, so the page shows its empty state without querying tasks.
"""

import datetime
from urllib.parse import urlencode

from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import pgettext_lazy
from django.views import View

from . import kanban_views
from .services import my_work

__all__ = ("MyWorkView", "more_url", "scope_tabs", "workspace_links")


def _page_url(scope, workspace):
    params = {"scope": scope}
    if workspace != my_work.DEFAULT_WORKSPACE:
        params["workspace"] = workspace
    return f"{reverse('plugins:netbox_planning:my_work')}?{urlencode(params)}"


def scope_tabs(current, workspace=my_work.DEFAULT_WORKSPACE):
    labels = {"mine": _("My work"), "assigned": _("Assigned to me"), "team": _("My teams")}
    return [
        {"scope": scope, "label": labels[scope], "url": _page_url(scope, workspace), "active": scope == current}
        for scope in my_work.SCOPES
    ]


def workspace_links(scope, current):
    """The workspace filter (All, Personal, Team, Shared): boards by the kind of their owner (services.workspaces)."""
    labels = {
        "all": pgettext_lazy("workspace", "All"),
        "personal": pgettext_lazy("workspace", "Personal"),
        "team": pgettext_lazy("workspace", "Team"),
        "shared": pgettext_lazy("workspace", "Shared"),
    }
    return [
        {"workspace": value, "label": labels[value], "url": _page_url(scope, value), "active": value == current}
        for value in my_work.WORKSPACES
    ]


def _scope_params(user, scope):
    """Task-list filters for the scope: ``assignee=me`` is the my-work rule (assigned, or queued on my team)."""
    if scope == "assigned":
        return [("assignee_id", user.pk)]
    if scope == "team":
        return [("team_id", pk) for pk in user.groups.order_by("pk").values_list("pk", flat=True)]
    return [("assignee", "me")]


def _bucket_params(key, today, days):
    soon = today + datetime.timedelta(days=days)
    one = datetime.timedelta(days=1)
    return {
        "overdue": [("overdue", "true")],
        "today": [("due_after", today.isoformat()), ("due_before", today.isoformat())],
        "upcoming": [("due_after", (today + one).isoformat()), ("due_before", soon.isoformat())],
        "later": [("due_after", (soon + one).isoformat())],
        "undated": [("has_due_date", "false")],
    }[key]


def more_url(user, scope, key, today, days, workspace=my_work.DEFAULT_WORKSPACE):
    """The task list showing the whole bucket (the page shows its first ``BUCKET_LIMIT`` rows)."""
    params = [*_scope_params(user, scope), ("is_open", "true"), *_bucket_params(key, today, days)]
    if workspace != my_work.DEFAULT_WORKSPACE:
        params.append(("workspace", workspace))
    return f"{reverse('plugins:netbox_planning:task_list')}?{urlencode(params)}"


class MyWorkView(LoginRequiredMixin, View):
    template_name = "netbox_planning/my_work.html"

    def get(self, request):
        user = request.user
        scope = request.GET.get("scope")
        if scope not in my_work.SCOPES:
            scope = my_work.DEFAULT_SCOPE
        workspace = request.GET.get("workspace")
        if workspace not in my_work.WORKSPACES:
            workspace = my_work.DEFAULT_WORKSPACE
        can_view = user.has_perm("netbox_planning.view_task")
        work = my_work.collect(user, scope, workspace=workspace) if can_view else None
        buckets = []
        if work is not None:
            for bucket in work.buckets:
                bucket.more_url = (
                    more_url(user, scope, bucket.key, work.today, work.lookahead_days, workspace) if bucket.more else ""
                )
                buckets.append(bucket)
        open_task = request.GET.get("task", "")
        return render(
            request,
            self.template_name,
            {
                "work": work,
                "buckets": buckets,
                "total": work.total if work is not None else 0,
                "scope": scope,
                "tabs": scope_tabs(scope, workspace),
                "workspace": workspace,
                "workspaces": workspace_links(scope, workspace),
                "can_view": can_view,
                "calendar_url": reverse("plugins:netbox_planning:calendar") if can_view else "",
                "feeds_url": reverse("plugins:netbox_planning:feedtoken_list"),
                "preferences_url": reverse("account:preferences"),
                "drawer_config": kanban_views.drawer_config(request),
                "page_config": {"openTask": open_task if open_task.isdigit() else ""},
            },
        )
