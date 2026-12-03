from django.urls import include, path
from utilities.urls import get_model_urls

from . import views  # noqa: F401  (registers the model views)

app_name = "netbox_planning"

urlpatterns = [
    path("calendar/", views.CalendarView.as_view(), name="calendar"),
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
