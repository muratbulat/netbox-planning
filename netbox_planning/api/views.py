from django.utils.translation import gettext as _
from netbox.api.viewsets import NetBoxModelViewSet
from rest_framework.routers import APIRootView

from .. import filtersets
from ..models import Board, Milestone, Task, TaskObject, TaskReference, TaskStatus
from . import serializers


class NetBoxPlanningRootView(APIRootView):
    def get_view_name(self):
        return _("Planning")


class BoardViewSet(NetBoxModelViewSet):
    queryset = Board.objects.all()
    serializer_class = serializers.BoardSerializer
    filterset_class = filtersets.BoardFilterSet


class TaskStatusViewSet(NetBoxModelViewSet):
    queryset = TaskStatus.objects.all()
    serializer_class = serializers.TaskStatusSerializer
    filterset_class = filtersets.TaskStatusFilterSet


class MilestoneViewSet(NetBoxModelViewSet):
    queryset = Milestone.objects.all()
    serializer_class = serializers.MilestoneSerializer
    filterset_class = filtersets.MilestoneFilterSet


class TaskViewSet(NetBoxModelViewSet):
    queryset = Task.objects.all()
    serializer_class = serializers.TaskSerializer
    filterset_class = filtersets.TaskFilterSet

    def perform_create(self, serializer):
        if self.request.user.is_authenticated:
            for item in (
                serializer.validated_data
                if isinstance(serializer.validated_data, list)
                else [serializer.validated_data]
            ):
                item.setdefault("created_by", self.request.user)
        super().perform_create(serializer)


class TaskObjectViewSet(NetBoxModelViewSet):
    # restrict() drops links to objects the user cannot view (TaskObjectQuerySet).
    queryset = TaskObject.objects.all()
    serializer_class = serializers.TaskObjectSerializer
    filterset_class = filtersets.TaskObjectFilterSet


class TaskReferenceViewSet(NetBoxModelViewSet):
    queryset = TaskReference.objects.all()
    serializer_class = serializers.TaskReferenceSerializer
    filterset_class = filtersets.TaskReferenceFilterSet
