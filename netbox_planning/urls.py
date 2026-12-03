from django.urls import include, path
from utilities.urls import get_model_urls

from . import kanban_views, views  # noqa: F401  (registers the model views)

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
):
    urlpatterns += [
        path(f"{prefix}/", include(get_model_urls(app_name, model, detail=False))),
        path(f"{prefix}/<int:pk>/", include(get_model_urls(app_name, model))),
    ]
