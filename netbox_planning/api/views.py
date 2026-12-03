from circuits.models import Provider
from django.core.exceptions import ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Prefetch
from django.utils.translation import gettext as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from netbox.api.authentication import IsAuthenticatedOrLoginNotRequired
from netbox.api.viewsets import NetBoxModelViewSet
from netbox.api.viewsets.mixins import discard_events_on_rollback
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as APIValidationError
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.routers import APIRootView
from rest_framework.views import APIView

from .. import filtersets
from ..models import Board, MaintenanceImpact, MaintenanceWindow, Milestone, Task, TaskObject, TaskReference, TaskStatus
from ..services import calendar, maintenance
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


class _LostRace(Exception):
    """A concurrent ingest created the window for the same provider and reference first."""


class MaintenanceWindowViewSet(NetBoxModelViewSet):
    queryset = MaintenanceWindow.objects.select_related("provider", "tenant", "created_by")
    serializer_class = serializers.MaintenanceWindowSerializer
    filterset_class = filtersets.MaintenanceWindowFilterSet

    def get_queryset(self):
        user = self.request.user
        return self._annotate(super().get_queryset(), user)

    @staticmethod
    def _annotate(queryset, user):
        visible_tasks = Task.objects.restrict(user, "view").select_related("status")
        return queryset.annotate(impact_count=restricted_count(MaintenanceImpact, "window", user)).prefetch_related(
            Prefetch("tasks", queryset=visible_tasks, to_attr="visible_tasks")
        )

    @extend_schema(
        request=serializers.MaintenanceWindowSerializer,
        responses={200: serializers.MaintenanceWindowSerializer, 201: serializers.MaintenanceWindowSerializer},
    )
    @action(detail=False, methods=["post"], url_path="ingest")
    def ingest(self, request):
        """
        Create or update the window of a provider notice, matched by (provider, external_ref). ``provider``
        accepts an ID or slug; ``impacts``, when present, replaces the visible impacts. 201 new, 200 updated.
        """
        user = request.user
        if not (
            user.has_perm("netbox_planning.add_maintenancewindow")
            and user.has_perm("netbox_planning.change_maintenancewindow")
        ):
            raise PermissionDenied(_("Ingesting notices needs permission to add and change maintenance windows."))
        if not isinstance(request.data, dict):
            raise APIValidationError({"detail": _("Expected a single object.")})
        # A form-encoded body (QueryDict) maps to one value per key, like JSON.
        data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        raw_impacts = data.pop("impacts", None)

        provider = self._ingest_provider(user, data.get("provider"))
        data["provider"] = provider.pk
        external_ref = str(data.get("external_ref") or "").strip()
        if not external_ref:
            raise APIValidationError({"external_ref": [_("A provider notice needs its reference.")]})
        data["external_ref"] = external_ref

        specs = None
        if raw_impacts is not None:
            context = self.get_serializer_context()
            impacts = serializers.ImpactSpecSerializer(data=raw_impacts, many=True, context=context)
            if not impacts.is_valid():
                raise APIValidationError({"impacts": impacts.errors})
            specs = [serializers.ImpactSpecSerializer().to_spec(spec) for spec in impacts.validated_data]

        # A first notice can race another one for the same reference: both find nothing and create. The unique
        # constraint keeps one window; the loser rolls back completely and runs once more as an update.
        for attempt in (1, 2):
            try:
                window, created = self._ingest_write(user, provider, external_ref, data, specs)
                break
            except _LostRace:
                if attempt == 2:
                    raise APIValidationError(
                        {"external_ref": [_("This provider already has a window with this reference.")]}
                    ) from None

        window = self._annotate(MaintenanceWindow.objects.restrict(user, "view"), user).get(pk=window.pk)
        return Response(
            self.get_serializer(window).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )

    def _ingest_write(self, user, provider, external_ref, data, specs):
        """Create or update the window and its impacts in one transaction; raise _LostRace on a concurrent create."""
        using = router.db_for_write(MaintenanceWindow)
        with transaction.atomic(using=using), discard_events_on_rollback(self, using=using):
            existing = (
                MaintenanceWindow.objects.select_for_update()
                .filter(pk=getattr(maintenance.find_by_reference(provider, external_ref), "pk", None))
                .first()
            )
            if existing is not None:
                if not MaintenanceWindow.objects.restrict(user, "change").filter(pk=existing.pk).exists():
                    raise PermissionDenied(_("You can't change the window for this reference."))
                existing.snapshot()
                serializer = self.get_serializer(existing, data=data, partial=True)
            else:
                serializer = self.get_serializer(data=data)
            if not serializer.is_valid():
                # The validation error of a window created since the lookup above.
                if existing is None and maintenance.find_by_reference(provider, external_ref) is not None:
                    raise _LostRace()
                raise APIValidationError(serializer.errors)
            try:
                with transaction.atomic(using=using):
                    window = serializer.save() if existing else serializer.save(created_by=user)
            except IntegrityError:
                # The window was created between validation and this INSERT.
                if existing is None and maintenance.find_by_reference(provider, external_ref) is None:
                    raise
                raise _LostRace() from None
            action_name = "change" if existing else "add"
            if not MaintenanceWindow.objects.restrict(user, action_name).filter(pk=window.pk).exists():
                raise PermissionDenied()
            if specs is not None:
                try:
                    maintenance.replace_impacts(user, window, specs)
                except ValidationError as e:
                    raise APIValidationError({"impacts": e.messages}) from e
        return window, existing is None

    @staticmethod
    def _ingest_provider(user, value):
        if isinstance(value, dict):
            value = value.get("id", value.get("slug"))
        if value in (None, ""):
            raise APIValidationError({"provider": [_("A provider notice needs its provider.")]})
        providers = Provider.objects.restrict(user, "view")
        text = str(value).strip()
        provider = providers.filter(pk=int(text)).first() if text.isdigit() else providers.filter(slug=text).first()
        if provider is None:
            # Unknown and hidden providers give the same answer; nothing is created.
            raise APIValidationError({"provider": [_("Unknown provider: {value}.").format(value=text)]})
        return provider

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
