from contextlib import contextmanager

from circuits.models import Provider
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Prefetch, Q
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from netbox.api.authentication import IsAuthenticatedOrLoginNotRequired, TokenPermissions
from netbox.api.viewsets import NetBoxModelViewSet
from netbox.api.viewsets.mixins import discard_events_on_rollback
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.exceptions import ValidationError as APIValidationError
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.routers import APIRootView
from rest_framework.views import APIView
from utilities.exceptions import PreconditionFailed

from .. import filtersets
from ..models import (
    Board,
    MaintenanceImpact,
    MaintenanceWindow,
    Milestone,
    PlannedChange,
    Task,
    TaskObject,
    TaskReference,
    TaskStatus,
)
from ..services import calendar, linking, maintenance, my_work
from ..services import planned_changes as change_service
from ..services import tasks as task_service
from ..services.tasks import default_status, lock_source_key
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


class _PostActionPermission(TokenPermissions):
    """
    Explicit permissions for a POST action (SECURITY_AND_PERMISSIONS 1.1): NetBox maps a POST ``@action`` to
    ``add_<model>`` by default. Token write ability and authentication are enforced as for every write.
    """

    post_permissions = ()

    def get_required_permissions(self, method, model_cls):
        if method == "POST":
            return list(self.post_permissions)
        return super().get_required_permissions(method, model_cls)


class TaskLinkPermission(_PostActionPermission):
    post_permissions = ("netbox_planning.change_task", "netbox_planning.add_taskobject")


class TaskUpsertPermission(_PostActionPermission):
    post_permissions = ("netbox_planning.add_task", "netbox_planning.change_task")


class TaskMovePermission(_PostActionPermission):
    post_permissions = ("netbox_planning.change_task",)


class TaskQuickAddPermission(_PostActionPermission):
    post_permissions = ("netbox_planning.add_task",)


class TaskDismissOverduePermission(_PostActionPermission):
    """
    Dismissing one's own overdue warning changes no task, so the POST needs no model permission: the view looks the
    task up through ``restrict(user, "view")`` (404 otherwise) and checks that it is the caller's work (403). An
    authenticated user is required, and an API token must be write-enabled (TokenPermissions).
    """

    post_permissions = ()

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return super().has_permission(request, view)


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = gettext_noop("Conflict.")
    default_code = "conflict"


@contextmanager
def service_errors(field):
    """Report the services' Django exceptions as API errors (400 under ``field``, or 403) with their messages."""
    try:
        yield
    except ValidationError as e:
        raise APIValidationError({field: e.messages}) from e
    except DjangoPermissionDenied as e:
        raise PermissionDenied(str(e) or None) from e


def _specs(serializer_class, raw, field, context):
    if raw is None:
        return []
    items = serializer_class(data=raw, many=True, context=context)
    if not items.is_valid():
        raise APIValidationError({field: items.errors})
    return [serializer_class.to_spec(item) for item in items.validated_data]


class TaskViewSet(NetBoxModelViewSet):
    queryset = Task.objects.all()
    serializer_class = serializers.TaskSerializer
    filterset_class = filtersets.TaskFilterSet

    @extend_schema(
        request=serializers.TaskUpsertSerializer,
        responses={200: serializers.TaskSerializer, 201: serializers.TaskSerializer},
    )
    @action(detail=False, methods=["post"], url_path="upsert", permission_classes=[TaskUpsertPermission])
    def upsert(self, request):
        """
        Create or update the task identified by (``source``, ``external_id``). On create, ``board`` and ``title``
        are required and ``status`` defaults to the board's first open column; on update only the fields given
        change. ``object_links`` and ``references`` are added, never removed. 201 created, 200 updated.
        """
        user = request.user
        if not isinstance(request.data, dict):
            raise APIValidationError({"detail": _("Expected a single object.")})
        data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        source = str(data.get("source") or "").strip()
        external_id = str(data.get("external_id") or "").strip()
        errors = {}
        if not source:
            errors["source"] = [_("An upsert needs the task's source.")]
        if not external_id:
            errors["external_id"] = [_("An upsert needs the task's external ID.")]
        if errors:
            raise APIValidationError(errors)
        data["source"], data["external_id"] = source, external_id
        context = self.get_serializer_context()
        link_specs = _specs(serializers.LinkSpecSerializer, data.pop("object_links", None), "object_links", context)
        reference_specs = _specs(
            serializers.ReferenceSpecSerializer, data.pop("references", None), "references", context
        )

        using = router.db_for_write(Task)
        with transaction.atomic(using=using), discard_events_on_rollback(self, using=using):
            # Concurrent upserts of one pair wait here, then find the task the first one created.
            lock_source_key(source, external_id)
            existing = Task.objects.select_for_update().filter(source=source, external_id=external_id).first()
            if existing is not None:
                if not Task.objects.restrict(user, "change").filter(pk=existing.pk).exists():
                    raise PermissionDenied(_("You can't change the task for this source and external ID."))
                existing.snapshot()
                serializer = self.get_serializer(existing, data=data, partial=True)
            else:
                if data.get("board") is not None and not data.get("status"):
                    status_ = self._default_status(user, data["board"])
                    if status_ is not None:
                        data["status"] = status_.pk
                serializer = self.get_serializer(data=data)
            if not serializer.is_valid():
                raise APIValidationError(serializer.errors)
            try:
                with transaction.atomic(using=using):
                    task = serializer.save() if existing else serializer.save(created_by=user)
            except IntegrityError:
                # Only a plain create racing outside the lock can get here.
                raise APIValidationError(
                    {"external_id": [_("A task with this source and external ID already exists.")]}
                ) from None
            if not Task.objects.restrict(user, "change" if existing else "add").filter(pk=task.pk).exists():
                raise PermissionDenied()
            with service_errors("object_links"):
                if link_specs:
                    linking.link_objects(user, task, link_specs)
            with service_errors("references"):
                if reference_specs:
                    linking.add_references(user, task, reference_specs)

        task = Task.objects.restrict(user, "view").get(pk=task.pk)
        return Response(
            self.get_serializer(task).data, status=status.HTTP_200_OK if existing else status.HTTP_201_CREATED
        )

    @staticmethod
    def _default_status(user, board):
        """The default column of the board given in an upsert body (ID, or nested attributes), if visible."""
        boards = Board.objects.restrict(user, "view")
        if isinstance(board, dict):
            lookup = {key: board[key] for key in ("id", "slug", "name") if key in board}
            board = boards.filter(**lookup).first() if lookup else None
        else:
            text = str(board).strip()
            board = boards.filter(pk=int(text)).first() if text.isdigit() else None
        return default_status(board) if board is not None else None

    @extend_schema(request=serializers.TaskLinkRequestSerializer, responses={200: serializers.TaskLinkResultSerializer})
    @action(detail=True, methods=["post"], url_path="link", permission_classes=[TaskLinkPermission])
    def link(self, request, pk=None):
        """
        Link the task to several objects at once. All or nothing: an object of a type that cannot be linked, a
        missing object or one you cannot view refuses the whole request. Objects already linked are skipped and
        their links kept unchanged; existing links are never removed.
        """
        user = request.user
        task = Task.objects.restrict(user, "view").filter(pk=int(pk)).first() if str(pk).isdigit() else None
        if task is None:
            raise NotFound()
        body = serializers.TaskLinkRequestSerializer(data=request.data, context=self.get_serializer_context())
        if not body.is_valid():
            raise APIValidationError(body.errors)
        specs = [serializers.LinkSpecSerializer.to_spec(item) for item in body.validated_data["objects"]]
        using = router.db_for_write(TaskObject)
        with transaction.atomic(using=using), discard_events_on_rollback(self, using=using), service_errors("objects"):
            result = linking.link_objects(user, task, specs)
        # In the order of the request (first occurrence of each object), new and existing links alike.
        position = {}
        for spec in specs:
            position.setdefault((spec.object_type.pk, int(spec.object_id)), len(position))
        links = TaskObject.objects.filter(pk__in=[link.pk for link in result.links])
        links = sorted(
            links.select_related("object_type").prefetch_related("object"),
            key=lambda link: position.get((link.object_type_id, link.object_id), len(position)),
        )
        for link in links:
            link.task = task  # for display, without loading the task once per link
        context = self.get_serializer_context()
        return Response(
            {
                "created": len(result.created),
                "skipped": len(result.existing),
                "links": serializers.TaskLinkSerializer(links, many=True, context=context).data,
            }
        )

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "object_type",
                OpenApiTypes.STR,
                required=False,
                description="Only tasks linked to an object: its type (`app_label.model` or content type ID).",
            ),
            OpenApiParameter(
                "object_id", OpenApiTypes.INT, required=False, description="The linked object's ID (with object_type)."
            ),
        ],
        responses={200: serializers.TaskSerializer(many=True)},
    )
    @action(detail=False, methods=["get"], url_path="overdue", pagination_class=None, filter_backends=[])
    def overdue(self, request):
        """
        Your own overdue work (assigned to you, or queued on one of your teams with nobody assigned), minus the
        warnings you dismissed for the task's current due moment; with ``object_type`` and ``object_id``, only tasks
        linked to that object through a link you may view. "Overdue" is in your calendar time zone. Not paginated: at
        most 200 tasks, the earliest due first. ``object_type`` is one of the models with a Tasks tab
        (``object_tab_models``); an unknown type, a missing object and one you may not view all give an empty list.
        """
        user = request.user
        raw_type = (request.query_params.get("object_type") or "").strip()
        raw_id = (request.query_params.get("object_id") or "").strip()
        obj = None
        if raw_type or raw_id:
            if not raw_type or not raw_id:
                raise APIValidationError({"object_type": [_("object_type and object_id go together.")]})
            obj = self._linked_object(user, raw_type, raw_id)
            if obj is None:
                # Malformed, unknown or hidden: an empty list, as the task filters do (no oracle).
                return Response([])
        tasks = my_work.overdue_for(user, obj, limit=my_work.OVERDUE_LIMIT)
        if tasks:
            ids = [task.pk for task in tasks]
            order = {pk: position for position, pk in enumerate(ids)}
            tasks = sorted(self.get_queryset().filter(pk__in=ids), key=lambda task: order[task.pk])
        return Response(self.get_serializer(tasks, many=True).data)

    @staticmethod
    def _linked_object(user, raw_type, raw_id):
        """
        The object named by ``object_type`` (one of the ``object_tab_models``, as ``app_label.model`` or its content
        type id) and ``object_id``, fetched through ``restrict(user, "view")``; None for anything else.
        """
        from django.contrib.contenttypes.models import ContentType
        from netbox.plugins import get_plugin_config

        if not raw_id.isdigit() or len(raw_id) > 18 or len(raw_type) > 100:
            return None
        query = Q(pk__in=[])
        for label in get_plugin_config("netbox_planning", "object_tab_models") or ():
            app_label, _dot, model = str(label).lower().partition(".")
            if app_label and model:
                query |= Q(app_label=app_label, model=model)
        content_types = {f"{ct.app_label}.{ct.model}": ct for ct in ContentType.objects.filter(query)}
        if raw_type.isdigit():
            content_type = next((ct for ct in content_types.values() if ct.pk == int(raw_type)), None)
        else:
            content_type = content_types.get(raw_type.lower())
        if content_type is None:
            return None
        model_class = content_type.model_class()
        if model_class is None or not hasattr(model_class.objects, "restrict"):
            return None
        return model_class.objects.restrict(user, "view").filter(pk=int(raw_id)).first()

    @extend_schema(request=None, responses={204: None})
    @action(
        detail=True, methods=["post"], url_path="dismiss-overdue", permission_classes=[TaskDismissOverduePermission]
    )
    def dismiss_overdue(self, request, pk=None):
        """
        Dismiss the overdue warning of one of your tasks for its current due moment (it warns again when the task
        is rescheduled). 204 dismissed; 400 the task has no due date; 403 not your work; 404 task not visible.
        """
        user = request.user
        task = Task.objects.restrict(user, "view").filter(pk=int(pk)).first() if str(pk).isdigit() else None
        if task is None:
            raise NotFound()
        try:
            my_work.dismiss_overdue(user, task)
        except ValidationError as e:
            raise APIValidationError({"detail": e.messages}) from e
        except DjangoPermissionDenied as e:
            raise PermissionDenied(str(e) or None) from e
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_create(self, serializer):
        if self.request.user.is_authenticated:
            for item in (
                serializer.validated_data
                if isinstance(serializer.validated_data, list)
                else [serializer.validated_data]
            ):
                item.setdefault("created_by", self.request.user)
        super().perform_create(serializer)

    @extend_schema(
        request=serializers.TaskMoveSerializer,
        responses={200: serializers.TaskSerializer, 204: None},
        parameters=[
            OpenApiParameter(
                "If-Match",
                OpenApiTypes.STR,
                OpenApiParameter.HEADER,
                required=False,
                description="The task's ETag: refuse the move (412) if the task changed since it was read.",
            )
        ],
    )
    @action(detail=True, methods=["post"], url_path="move", permission_classes=[TaskMovePermission])
    def move(self, request, pk=None):
        """
        Move the task to a column of its board and place it directly after ``after`` or before ``before`` (IDs of
        tasks in that column), or at the bottom. 400: status of another board or invalid; 403: no change
        permission (before or after the move); 404: task not visible; 409: a neighbour is no longer in that
        column; 412: ``If-Match`` does not match the task's ETag; 204: moved, but the task is no longer visible to the
        caller. Only the moved task is change-logged.
        """
        user = request.user
        task = Task.objects.restrict(user, "view").filter(pk=int(pk)).first() if str(pk).isdigit() else None
        if task is None:
            raise NotFound()
        body = serializers.TaskMoveSerializer(data=request.data)
        if not body.is_valid():
            raise APIValidationError(body.errors)
        data = body.validated_data
        using = router.db_for_write(Task)
        try:
            with transaction.atomic(using=using), discard_events_on_rollback(self, using=using):
                task = task_service.move(
                    user,
                    task,
                    data["status"],
                    before=data.get("before"),
                    after=data.get("after"),
                    expected_etag=self._get_if_match(request),
                )
        except Task.DoesNotExist:
            raise NotFound() from None
        except task_service.TaskConflict as e:
            if e.stale:
                raise PreconditionFailed(etag=e.etag) from None
            raise Conflict(e.message) from None
        except ValidationError as e:
            raise APIValidationError(e.message_dict if hasattr(e, "message_dict") else {"detail": e.messages}) from e
        except DjangoPermissionDenied as e:
            raise PermissionDenied(str(e) or None) from e
        # The move may have left the task outside what the caller may view (constraints): answer without a body.
        task = Task.objects.restrict(user, "view").filter(pk=task.pk).first()
        if task is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        response = Response(self.get_serializer(task).data)
        response["ETag"] = task_service.etag(task)
        return response

    @extend_schema(request=serializers.TaskQuickAddSerializer, responses={201: serializers.TaskSerializer})
    @action(detail=False, methods=["post"], url_path="quick-add", permission_classes=[TaskQuickAddPermission])
    def quick_add(self, request):
        """
        Create a task from a title at the bottom of a column (kanban quick-add). The board and the status must be
        visible and the status must belong to the board. 201 created; 400 invalid; 403 not permitted.
        """
        body = serializers.TaskQuickAddSerializer(data=request.data)
        if not body.is_valid():
            raise APIValidationError(body.errors)
        data = body.validated_data
        using = router.db_for_write(Task)
        try:
            with transaction.atomic(using=using), discard_events_on_rollback(self, using=using):
                task = task_service.quick_add(request.user, data["board"], data["status"], data["title"])
        except Board.DoesNotExist:
            raise APIValidationError({"board": [_("Select a valid board.")]}) from None
        except ValidationError as e:
            raise APIValidationError(e.message_dict if hasattr(e, "message_dict") else {"detail": e.messages}) from e
        except DjangoPermissionDenied as e:
            raise PermissionDenied(str(e) or None) from e
        created = Task.objects.restrict(request.user, "view").filter(pk=task.pk).first()
        if created is None:  # added, but outside what the caller may view: confirm without a body
            return Response(status=status.HTTP_201_CREATED)
        return Response(self.get_serializer(created).data, status=status.HTTP_201_CREATED)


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
                    # M7: hidden and unchangeable windows get the answer the unique constraint gives on create, so
                    # ingest tells no more than the constraint already does (that the reference is taken).
                    raise APIValidationError(
                        {"external_ref": [_("This provider already has a window with this reference.")]}
                    )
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


class PlannedChangeChangePermission(_PostActionPermission):
    post_permissions = ("netbox_planning.change_plannedchange",)


class PlannedChangeApprovePermission(_PostActionPermission):
    post_permissions = ("netbox_planning.approve_plannedchange",)


class PlannedChangeViewSet(NetBoxModelViewSet):
    """
    Planned changes (API_SPECIFICATION 4). Every write goes through ``services.planned_changes``: create
    validates against the target's serializer, update accepts only ``note`` and ``planned_for``, delete only open
    plans; bulk update is refused and bulk delete goes through the service one change at a time.
    """

    queryset = PlannedChange.objects.select_related(
        "task__status", "object_type", "created_by", "approved_by", "applied_by"
    )
    serializer_class = serializers.PlannedChangeSerializer
    filterset_class = filtersets.PlannedChangeFilterSet

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["checks"] = getattr(self, "_checks", None)
        return context

    def get_object(self):
        """
        Look a change up among the changes the user may *view* for every method. NetBox restricts a POST action's
        queryset with ``add``, which does not filter by task and target: a hidden change must be a 404 there
        too, never a 403 that confirms it exists. The service checks the action's own permission.
        """
        queryset = PlannedChange.objects.restrict(self.request.user, "view").select_related(
            "task", "object_type", "created_by", "approved_by", "applied_by"
        )
        obj = queryset.filter(pk=_int(self.kwargs.get(self.lookup_url_kwarg or self.lookup_field))).first()
        if obj is None:
            raise NotFound()
        self.check_object_permissions(self.request, obj)
        return obj

    def _with_checks(self, changes):
        self._checks = change_service.checks(self.request.user, changes)

    def _respond(self, change, status_code=status.HTTP_200_OK):
        change = PlannedChange.objects.restrict(self.request.user, "view").get(pk=change.pk)
        self._with_checks([change])
        return Response(self.get_serializer(change).data, status=status_code)

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        self._with_checks([instance])
        return Response(self.get_serializer(instance).data)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        rows = page if page is not None else list(queryset)
        if request.query_params.get("with_checks", "").lower() in ("1", "true", "yes", "on"):
            self._with_checks(rows)
        data = self.get_serializer(rows, many=True).data
        return self.get_paginated_response(data) if page is not None else Response(data)

    def create(self, request, *args, **kwargs):
        if isinstance(request.data, list):
            raise APIValidationError(_("Create planned changes one at a time."))
        data = request.data
        task = Task.objects.restrict(request.user, "view").filter(pk=_int(data.get("task"))).first()
        if task is None:
            raise APIValidationError({"task": _(serializers.NOT_FOUND).format(id=data.get("task"))})
        planned_for = _date(data.get("planned_for"), "planned_for")
        with service_errors("payload"):
            change = change_service.plan(
                request.user,
                task,
                object_type=data.get("object_type"),
                object_id=data.get("object_id"),
                payload=data.get("payload"),
                kind=data.get("kind"),
                planned_for=planned_for,
                note=data.get("note") or "",
            )
        return self._respond(change, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        fields = {}
        for name in request.data:
            if name not in ("note", "planned_for"):
                raise APIValidationError({name: _(change_service.REWRITE)})
        if "note" in request.data:
            fields["note"] = request.data.get("note") or ""
        if "planned_for" in request.data:
            fields["planned_for"] = _date(request.data.get("planned_for"), "planned_for")
        with service_errors("detail"):
            change = change_service.update(request.user, instance, **fields)
        return self._respond(change)

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        with service_errors("detail"):
            change_service.delete(request.user, instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def bulk_update(self, request, *args, **kwargs):
        raise APIValidationError(_("Planned changes are edited one at a time."))

    def bulk_partial_update(self, request, *args, **kwargs):
        return self.bulk_update(request, *args, **kwargs)

    def bulk_destroy(self, request, *args, **kwargs):
        ids = [_int(item.get("id") if isinstance(item, dict) else None) for item in (request.data or [])]
        changes = list(self.get_queryset().filter(pk__in=[i for i in ids if i]))
        if len(changes) != len(ids):
            raise NotFound()
        with transaction.atomic(using=router.db_for_write(PlannedChange)), service_errors("detail"):
            for change in changes:
                change_service.delete(request.user, change)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"], url_path="preview")
    def preview(self, request, pk=None):
        change = self.get_object()
        checks = change_service.checks(request.user, [change])[change.pk]
        target = change.object if change.object_id else None
        live = change_service.live_values(target, list(change.payload)) if target is not None else {}
        return Response({"live": live, "diff": change_service.display_rows(request.user, change), **checks})

    @action(detail=True, methods=["post"], url_path="approve", permission_classes=[PlannedChangeApprovePermission])
    def approve(self, request, pk=None):
        change = self.get_object()
        with service_errors("detail"):
            change = change_service.approve(request.user, change, str(request.data.get("comment") or ""))
        return self._respond(change)

    @action(detail=True, methods=["post"], url_path="revoke", permission_classes=[PlannedChangeApprovePermission])
    def revoke(self, request, pk=None):
        change = self.get_object()
        with service_errors("detail"):
            change = change_service.revoke(request.user, change)
        return self._respond(change)

    @action(detail=True, methods=["post"], url_path="apply", permission_classes=[PlannedChangeChangePermission])
    def apply(self, request, pk=None):
        change = self.get_object()
        confirm = request.data.get("confirm") in (True, "true", "1", 1, "on")
        overwrite = request.data.get("overwrite") in (True, "true", "1", 1, "on")
        try:
            with service_errors("detail"):
                change = change_service.apply(request.user, change, confirm=confirm, overwrite=overwrite)
        except change_service.ApplyStale as stale:
            return Response(
                {
                    "detail": _(change_service.STALE),
                    "stale": True,
                    "stale_fields": stale.fields,
                    "current_display": stale.current,
                },
                status=status.HTTP_409_CONFLICT,
            )
        response = self._respond(change)
        if change.failure and change.state == "failed":
            response.status_code = status.HTTP_400_BAD_REQUEST
        return response

    @action(detail=True, methods=["post"], url_path="cancel", permission_classes=[PlannedChangeChangePermission])
    def cancel(self, request, pk=None):
        change = self.get_object()
        with service_errors("detail"):
            change = change_service.cancel(request.user, change, str(request.data.get("reason") or ""))
        return self._respond(change)

    @extend_schema(
        parameters=[OpenApiParameter("object_type", OpenApiTypes.STR, description="app_label.model")],
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=False, methods=["get"], url_path="map", pagination_class=None, filter_backends=[])
    def map(self, request):
        content_type = None
        raw = request.query_params.get("object_type")
        if raw:
            with service_errors("object_type"):
                content_type = change_service.resolve_type(raw)
        return Response(change_service.target_map(request.user, content_type))


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _date(value, field):
    if value in (None, ""):
        return None
    import datetime

    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        raise APIValidationError({field: _("Enter a valid date (YYYY-MM-DD).")}) from None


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
