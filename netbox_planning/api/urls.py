from netbox.api.routers import NetBoxRouter

from . import views

router = NetBoxRouter()
router.APIRootView = views.NetBoxPlanningRootView
router.register("boards", views.BoardViewSet)
router.register("statuses", views.TaskStatusViewSet)
router.register("milestones", views.MilestoneViewSet)
router.register("tasks", views.TaskViewSet)
router.register("task-objects", views.TaskObjectViewSet)
router.register("task-references", views.TaskReferenceViewSet)

urlpatterns = router.urls
