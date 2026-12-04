"""
My work page (M5; UI_UX_SPECIFICATION 2 and 10, IMPLEMENTATION_ROADMAP M5). Owner: frontend.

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
from django.views import View

from . import kanban_views
from .services import my_work

__all__ = ("MyWorkView", "more_url", "scope_tabs")


def scope_tabs(current):
    labels = {"mine": _("My work"), "assigned": _("Assigned to me"), "team": _("My teams")}
    base = reverse("plugins:netbox_planning:my_work")
    return [
        {"scope": scope, "label": labels[scope], "url": f"{base}?scope={scope}", "active": scope == current}
        for scope in my_work.SCOPES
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


def more_url(user, scope, key, today, days):
    """The task list showing the whole bucket (the page shows its first ``BUCKET_LIMIT`` rows)."""
    params = [*_scope_params(user, scope), ("is_open", "true"), *_bucket_params(key, today, days)]
    return f"{reverse('plugins:netbox_planning:task_list')}?{urlencode(params)}"


class MyWorkView(LoginRequiredMixin, View):
    template_name = "netbox_planning/my_work.html"

    def get(self, request):
        user = request.user
        scope = request.GET.get("scope")
        if scope not in my_work.SCOPES:
            scope = my_work.DEFAULT_SCOPE
        can_view = user.has_perm("netbox_planning.view_task")
        work = my_work.collect(user, scope) if can_view else None
        buckets = []
        if work is not None:
            for bucket in work.buckets:
                bucket.more_url = (
                    more_url(user, scope, bucket.key, work.today, work.lookahead_days) if bucket.more else ""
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
                "tabs": scope_tabs(scope),
                "can_view": can_view,
                "calendar_url": reverse("plugins:netbox_planning:calendar") if can_view else "",
                "feeds_url": reverse("plugins:netbox_planning:feedtoken_list"),
                "preferences_url": reverse("account:preferences"),
                "drawer_config": kanban_views.drawer_config(request),
                "page_config": {"openTask": open_task if open_task.isdigit() else ""},
            },
        )
