from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from netbox.api.authentication import IsAuthenticatedOrLoginNotRequired
from netbox.api.viewsets import NetBoxModelViewSet
from rest_framework.exceptions import PermissionDenied
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.routers import APIRootView
from rest_framework.views import APIView

from .. import filtersets
from ..models import Board, MaintenanceImpact, MaintenanceWindow, Milestone, Task, TaskObject, TaskReference, TaskStatus
from ..services import calendar
from ..utils.permissions import restricted_count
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


class MaintenanceWindowViewSet(NetBoxModelViewSet):
    queryset = MaintenanceWindow.objects.select_related("provider", "tenant", "created_by")
    serializer_class = serializers.MaintenanceWindowSerializer
    filterset_class = filtersets.MaintenanceWindowFilterSet

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .annotate(impact_count=restricted_count(MaintenanceImpact, "window", self.request.user))
        )

    def perform_create(self, serializer):
        if self.request.user.is_authenticated:
            for item in (
                serializer.validated_data
                if isinstance(serializer.validated_data, list)
                else [serializer.validated_data]
            ):
                item.setdefault("created_by", self.request.user)
        super().perform_create(serializer)


class MaintenanceImpactViewSet(NetBoxModelViewSet):
    # restrict() drops impacts on objects the user cannot view (MaintenanceImpactQuerySet).
    queryset = MaintenanceImpact.objects.all()
    serializer_class = serializers.MaintenanceImpactSerializer
    filterset_class = filtersets.MaintenanceImpactFilterSet


class CalendarContentNegotiation(DefaultContentNegotiation):
    """``format`` selects DRF renderers; ``?format=fullcalendar`` is the documented event-list variant (JSON)."""

    def select_renderer(self, request, renderers, format_suffix=None):
        if request.query_params.get(self.settings.URL_FORMAT_OVERRIDE) == "fullcalendar":
            renderer = JSONRenderer()
            return renderer, renderer.media_type
        return super().select_renderer(request, renderers, format_suffix)


class CalendarView(APIView):
    """
    Calendar JSON feed (API_SPECIFICATION.md section 6): dated tasks and milestones in ``[start, end)``,
    each source restricted by the caller's own view permission. Business logic lives in services.calendar.
    """

    permission_classes = [IsAuthenticatedOrLoginNotRequired]
    content_negotiation_class = CalendarContentNegotiation

    def get_view_name(self):
        return _("Calendar")

    @extend_schema(
        parameters=[
            OpenApiParameter("start", OpenApiTypes.DATE, required=True, description="First day (inclusive)."),
            OpenApiParameter("end", OpenApiTypes.DATE, required=True, description="Last day (exclusive)."),
            OpenApiParameter("kind", OpenApiTypes.STR, many=True, enum=calendar.KINDS),
            OpenApiParameter("board_id", OpenApiTypes.INT, many=True),
            OpenApiParameter("assignee_id", OpenApiTypes.INT, many=True),
            OpenApiParameter("team_id", OpenApiTypes.INT, many=True),
            OpenApiParameter("status_id", OpenApiTypes.INT, many=True),
            OpenApiParameter("format", OpenApiTypes.STR, enum=["json", "fullcalendar"]),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        if not request.user.has_perm("netbox_planning.view_task"):
            raise PermissionDenied(_("You need permission to view tasks."))
        try:
            query = calendar.parse_query(request.query_params)
        except ValidationError as error:
            return Response(error.message_dict, status=400)
        data = calendar.collect(request.user, query)
        if request.query_params.get("format") == "fullcalendar":
            return Response(calendar.fullcalendar_events(data))
        return Response(calendar.json_feed(data))
