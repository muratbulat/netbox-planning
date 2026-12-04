from django.urls import path
from netbox.api.routers import NetBoxRouter

from . import feed_views, views

router = NetBoxRouter()
router.APIRootView = views.NetBoxPlanningRootView
router.register("boards", views.BoardViewSet)
router.register("statuses", views.TaskStatusViewSet)
router.register("milestones", views.MilestoneViewSet)
router.register("tasks", views.TaskViewSet)
router.register("task-objects", views.TaskObjectViewSet)
router.register("task-references", views.TaskReferenceViewSet)
router.register("maintenance-windows", views.MaintenanceWindowViewSet)
router.register("maintenance-impacts", views.MaintenanceImpactViewSet)
router.register("planned-changes", views.PlannedChangeViewSet)
router.register("feed-tokens", feed_views.FeedTokenViewSet, basename="feedtoken")

urlpatterns = [
    path("calendar/", views.CalendarView.as_view(), name="calendar"),
    *router.urls,
]
