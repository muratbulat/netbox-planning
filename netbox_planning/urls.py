from django.urls import include, path
from utilities.urls import get_model_urls

from . import alert_views, change_views, feed_token_views, feed_views, kanban_views, my_work_views, views  # noqa: F401

app_name = "netbox_planning"

urlpatterns = [
    path("calendar/", views.CalendarView.as_view(), name="calendar"),
    # Kanban board (M3): fragments and writes used by board.js / drawer.js (and without JavaScript, where noted)
    path(
        "boards/<int:pk>/kanban/column/<int:status_pk>/",
        kanban_views.BoardColumnView.as_view(),
        name="board_column",
    ),
    path("boards/<int:pk>/kanban/quick-add/", kanban_views.BoardQuickAddView.as_view(), name="board_quick_add"),
    path("boards/<int:pk>/kanban/add-column/", kanban_views.BoardAddColumnView.as_view(), name="board_add_column"),
    path("tasks/<int:pk>/card/", kanban_views.TaskCardView.as_view(), name="task_card"),
    path("tasks/<int:pk>/move/", kanban_views.TaskMoveView.as_view(), name="task_move"),
    path("tasks/<int:pk>/drawer/", kanban_views.TaskDrawerView.as_view(), name="task_drawer"),
    path("tasks/<int:pk>/field/<str:group>/", kanban_views.TaskFieldView.as_view(), name="task_field"),
    # M5: my work, overdue alerts, calendar feed tokens and the iCalendar feed
    path("kanban/", kanban_views.KanbanIndexView.as_view(), name="kanban"),
    path("my-work/", my_work_views.MyWorkView.as_view(), name="my_work"),
    path("tasks/<int:pk>/dismiss-overdue/", alert_views.TaskDismissOverdueView.as_view(), name="task_dismiss_overdue"),
    path("feed-tokens/", feed_token_views.FeedTokenListView.as_view(), name="feedtoken_list"),
    path("feed-tokens/add/", feed_token_views.FeedTokenAddView.as_view(), name="feedtoken_add"),
    path("feed-tokens/<int:pk>/revoke/", feed_token_views.FeedTokenRevokeView.as_view(), name="feedtoken_revoke"),
    path("feed-tokens/<int:pk>/created/", feed_token_views.FeedTokenCreatedView.as_view(), name="feedtoken_created"),
    path("calendar.ics", feed_views.CalendarFeedView.as_view(), name="calendar_ics"),
    # M6: planned changes (list and detail are registered model views, below)
    path("planned-changes/plan/", change_views.PlanChangeView.as_view(), name="plannedchange_plan"),
    path("planned-changes/plan/new-task/", change_views.NewTaskView.as_view(), name="plannedchange_new_task"),
    path("planned-changes/<int:pk>/edit/", change_views.PlannedChangeEditView.as_view(), name="plannedchange_edit"),
    path(
        "planned-changes/<int:pk>/delete/", change_views.PlannedChangeDeleteView.as_view(), name="plannedchange_delete"
    ),
    path("planned-changes/<int:pk>/apply/", change_views.PlannedChangeApplyView.as_view(), name="plannedchange_apply"),
    *(
        path(
            f"planned-changes/<int:pk>/{action}/",
            change_views.PlannedChangeActionView.as_view(),
            {"action": action},
            name=f"plannedchange_{action}",
        )
        for action in ("approve", "revoke", "cancel")
    ),
]
for prefix, model in (
    ("boards", "board"),
    ("statuses", "taskstatus"),
    ("milestones", "milestone"),
    ("tasks", "task"),
    ("task-objects", "taskobject"),
    ("task-references", "taskreference"),
    ("maintenance-windows", "maintenancewindow"),
    ("maintenance-impacts", "maintenanceimpact"),
    ("planned-changes", "plannedchange"),
):
    urlpatterns += [
        path(f"{prefix}/", include(get_model_urls(app_name, model, detail=False))),
        path(f"{prefix}/<int:pk>/", include(get_model_urls(app_name, model))),
    ]
