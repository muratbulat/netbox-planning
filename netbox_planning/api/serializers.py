from circuits.api.serializers import ProviderSerializer
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from netbox.api.exceptions import SerializerNotFound
from netbox.api.fields import ChoiceField, ContentTypeField, SerializedPKRelatedField
from netbox.api.gfk_fields import GFKSerializerField
from netbox.api.serializers import (
    ChangeLogMessageSerializer,
    NetBoxModelSerializer,
    PrimaryModelSerializer,
    ValidatedModelSerializer,
)
from rest_framework import serializers
from rest_framework.fields import SkipField
from tenancy.api.serializers import TenantSerializer
from users.api.serializers import GroupSerializer, UserSerializer
from users.models import User

from ..choices import (
    ImpactLevelChoices,
    MaintenanceKindChoices,
    MaintenanceStatusChoices,
    PlannedChangeKindChoices,
    PlannedChangeStateChoices,
    TaskPriorityChoices,
    TaskReferenceSchemeChoices,
    TaskStatusGroupChoices,
)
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
from ..services import linking, maintenance, visibility, workspaces
from ..utils.object_types import linkable_object_types
from ..utils.permissions import can_view_object

__all__ = (
    "BoardSerializer",
    "PlannedChangeSerializer",
    "TaskMoveSerializer",
    "TaskQuickAddSerializer",
    "ImpactSpecSerializer",
    "LinkSpecSerializer",
    "MaintenanceImpactSerializer",
    "MaintenanceWindowSerializer",
    "MilestoneSerializer",
    "ReferenceSpecSerializer",
    "TaskLinkRequestSerializer",
    "TaskLinkResultSerializer",
    "TaskLinkSerializer",
    "TaskObjectSerializer",
    "TaskReferenceItemSerializer",
    "TaskReferenceSerializer",
    "TaskSerializer",
    "TaskStatusSerializer",
    "TaskUpsertSerializer",
    "WindowImpactSerializer",
)

# Marked for extraction here and translated when raised, so the constants stay language-independent.
NOT_FOUND = gettext_noop("Related object not found using the provided attributes: {id}")
CANNOT_LINK = gettext_noop("You do not have permission to view this object, so it cannot be linked.")
CANNOT_IMPACT = gettext_noop("You do not have permission to view this object, so no impact can be recorded on it.")


class ReferenceAccessMixin:
    # Refuse references to objects the requesting user may not view.
    #
    # NetBox resolves nested related objects given by numeric ID without a permission check
    # (utilities.api.get_related_object_by_attrs), so without this a user could attach a task to a
    # board, status, milestone, user or group they cannot see. The error matches the one for a
    # missing object so the response does not confirm that a hidden object exists.
    # (A comment, not a docstring: drf-spectacular would publish a docstring as every component's description.)

    def validate(self, data):
        if getattr(self, "nested", False):  # NetBox < 4.7.4 also validates a nested reference (data is the object)
            return data
        user = getattr(self.context.get("request"), "user", None)
        if user is not None:
            for name, value in data.items():
                values = value if isinstance(value, (list, tuple, set)) else [value]
                for obj in values:
                    if not isinstance(obj, models.Model) or isinstance(obj, ContentType):
                        continue
                    if not self.may_reference(user, name, obj):
                        raise serializers.ValidationError({name: _(NOT_FOUND).format(id=obj.pk)})
        return super().validate(data)

    def may_reference(self, user, name, obj):
        return can_view_object(user, obj)


class VisibleUsersMixin:
    # Null the nested users of ``USER_FIELDS`` that the requester may not view (users.view_user; the requester
    # always sees themself), like the task's creator and assignees (SECURITY_AND_PERMISSIONS 2b). The visible ids are
    # computed once for every row of a list response.
    USER_FIELDS = ()

    def _visible_user_ids(self, instance):
        cache = self.context.setdefault(f"_nbp_users_{type(self).__name__}", {"rows": set(), "ids": set()})
        if instance.pk in cache["rows"]:
            return cache["ids"]
        parent_instance = getattr(getattr(self, "parent", None), "instance", None)
        rows = [instance]
        if parent_instance is not None and not isinstance(parent_instance, models.Model):
            rows = [row for row in list(parent_instance) if isinstance(row, type(instance))] or rows
        user = getattr(self.context.get("request"), "user", None)
        ids = {getattr(row, f"{name}_id") for row in rows for name in self.USER_FIELDS}
        cache["ids"] |= visibility.visible_user_ids(user, ids)
        cache["rows"].update(row.pk for row in rows)
        return cache["ids"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = getattr(self.context.get("request"), "user", None)
        if user is not None and user.is_active and user.is_superuser:
            return data
        present = [name for name in self.USER_FIELDS if data.get(name) is not None]
        if present:
            visible = self._visible_user_ids(instance)
            for name in present:
                if getattr(instance, f"{name}_id") not in visible:
                    data[name] = None
        return data


class BoardSerializer(ReferenceAccessMixin, PrimaryModelSerializer):
    tenant = TenantSerializer(nested=True, required=False, allow_null=True, default=None)

    class Meta:
        model = Board
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "name",
            "slug",
            "tenant",
            "description",
            "owner",
            "comments",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "name", "slug", "description")

    def may_reference(self, user, name, obj):
        # A board's owner is its workspace: one the user may give boards (services.workspaces) is accepted without
        # NetBox's view permission on owners, and the board's current owner is always accepted (it is unchanged).
        # The workspace receiver checks the saved board again.
        if name == "owner":
            if self.instance is not None and getattr(self.instance, "owner_id", None) == obj.pk:
                return True
            if obj.pk in workspaces.assignable_owners(user):
                return True
        return super().may_reference(user, name, obj)


class TaskStatusSerializer(ReferenceAccessMixin, NetBoxModelSerializer):
    board = BoardSerializer(nested=True, required=False, allow_null=True, default=None)
    group = ChoiceField(choices=TaskStatusGroupChoices, required=False)

    class Meta:
        model = TaskStatus
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "board",
            "name",
            "group",
            "color",
            "weight",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "name", "group", "color")


class MilestoneSerializer(ReferenceAccessMixin, NetBoxModelSerializer):
    board = BoardSerializer(nested=True)

    class Meta:
        model = Milestone
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "board",
            "name",
            "due_date",
            "color",
            "weight",
            "description",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "name", "due_date")


class ImpactSpecSerializer(serializers.Serializer):
    """One entry of ``impacts`` on window create and ingest (API_SPECIFICATION section 5)."""

    object_type = ContentTypeField(queryset=ContentType.objects.all())
    object_id = serializers.IntegerField(min_value=0)
    level = ChoiceField(choices=ImpactLevelChoices, required=False)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)

    def get_fields(self):
        fields = super().get_fields()
        fields["object_type"].queryset = linkable_object_types()
        return fields

    def to_spec(self, data):
        return maintenance.ImpactSpec(
            object_type=data["object_type"],
            object_id=data["object_id"],
            level=data.get("level"),
            note=data.get("note"),
        )


#: Window responses that carry the full ``impacts`` list (single-object reads and writes).
DETAIL_ACTIONS = {"retrieve", "create", "update", "partial_update", "ingest"}


def _request_user(context):
    return getattr(context.get("request"), "user", None)


class WindowImpactsField(serializers.Field):
    """
    ``impacts`` of a maintenance window (schema: api/schema.py).

    Write, on create only: a list of ImpactSpecSerializer entries. Read: the impacts the requester may view, on
    single-object responses only; omitted from lists, brief and nested representations.

    ``source="*"`` keeps NetBox from deriving ``prefetch_related("impacts")`` from the field name: that would load
    every impact of every listed window (unrestricted, and never serialized).
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs["source"] = "*"
        super().__init__(**kwargs)

    def get_attribute(self, instance):
        view = self.context.get("view")
        if (
            getattr(self.parent, "nested", False)
            or getattr(view, "action", None) not in DETAIL_ACTIONS
            or getattr(view, "brief", False)
        ):
            raise SkipField()
        return instance

    def to_representation(self, window):
        user = _request_user(self.context)
        impacts = (
            MaintenanceImpact.objects.restrict(user, "view").filter(window=window).select_related("object_type")
            if user is not None
            else MaintenanceImpact.objects.none()
        )
        return WindowImpactSerializer(impacts, many=True, context=self.context).data

    def to_internal_value(self, data):
        specs = ImpactSpecSerializer(data=data, many=True, context=self.context)
        if not specs.is_valid():
            raise serializers.ValidationError(specs.errors)
        return {"impacts": specs.validated_data}  # merged into validated_data (source="*")


class WindowTasksField(serializers.Field):
    """
    Tasks scheduled in a window that the requester may view, brief (schema: api/schema.py). The viewset prefetches
    the restricted set as ``visible_tasks``; ``source="*"`` keeps NetBox from adding an unrestricted ``tasks``
    prefetch.
    """

    def __init__(self, **kwargs):
        kwargs["read_only"] = True
        kwargs["source"] = "*"
        super().__init__(**kwargs)

    def get_attribute(self, instance):
        return instance

    def to_representation(self, window):
        tasks = getattr(window, "visible_tasks", None)  # prefetched by MaintenanceWindowViewSet
        if tasks is None:
            user = _request_user(self.context)
            tasks = window.tasks.restrict(user, "view") if user is not None else window.tasks.none()
        return TaskSerializer(tasks, many=True, nested=True, context=self.context).data


class MaintenanceWindowSerializer(VisibleUsersMixin, ReferenceAccessMixin, PrimaryModelSerializer):
    USER_FIELDS = ("created_by",)
    kind = ChoiceField(choices=MaintenanceKindChoices, required=False)
    status = ChoiceField(choices=MaintenanceStatusChoices, required=False)
    provider = ProviderSerializer(nested=True, required=False, allow_null=True, default=None)
    tenant = TenantSerializer(nested=True, required=False, allow_null=True, default=None)
    created_by = UserSerializer(nested=True, read_only=True)
    is_open = serializers.BooleanField(read_only=True)
    # Annotated by the viewset with a permission-restricted count.
    impact_count = serializers.IntegerField(read_only=True, default=None)
    impacts = WindowImpactsField(
        help_text="Write: impacts created with the window (create only). Read: the impacts you may view, in "
        "single-window responses only (absent from lists)."
    )
    tasks = WindowTasksField(help_text="Tasks scheduled in this window that you may view.")

    class Meta:
        model = MaintenanceWindow
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "name",
            "kind",
            "status",
            "starts_at",
            "ends_at",
            "etr",
            "provider",
            "external_ref",
            "tenant",
            "raw_notification",
            "change_freeze",
            "is_open",
            "impact_count",
            "impacts",
            "tasks",
            "created_by",
            "description",
            "owner",
            "comments",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "name", "kind", "status", "starts_at")

    def _user(self):
        return _request_user(self.context)

    def validate(self, data):
        if getattr(self, "nested", False):  # NetBox < 4.7.4 also validates a nested reference (data is the object)
            return data
        impacts = data.pop("impacts", None)
        if impacts is not None and self.instance is not None:
            raise serializers.ValidationError(
                {"impacts": _("Impacts are given on create; change them through maintenance-impacts/.")}
            )
        data = super().validate(data)
        if impacts is not None:
            data["impacts"] = impacts
        return data

    def create(self, validated_data):
        specs = validated_data.pop("impacts", None)
        window = super().create(validated_data)
        if specs:
            # Runs inside the viewset's transaction: a refusal rolls the window back too.
            try:
                maintenance.add_impacts(self._user(), window, [ImpactSpecSerializer().to_spec(spec) for spec in specs])
            except DjangoValidationError as e:
                raise serializers.ValidationError({"impacts": e.messages}) from e
        return window


#: Task responses that carry ``object_links`` and ``references`` (single-object reads and writes).
TASK_DETAIL_ACTIONS = {"retrieve", "create", "update", "partial_update", "upsert", "link"}


class _TaskDetailListField(serializers.Field):
    """
    A read-only list shown on single-task responses only; omitted from lists, brief and nested representations
    (schema: api/schema.py). ``source="*"`` keeps NetBox from deriving an unrestricted prefetch from the name.
    """

    def __init__(self, **kwargs):
        kwargs["read_only"] = True
        kwargs["source"] = "*"
        super().__init__(**kwargs)

    def get_attribute(self, instance):
        view = self.context.get("view")
        if (
            getattr(self.parent, "nested", False)
            or getattr(view, "action", None) not in TASK_DETAIL_ACTIONS
            or getattr(view, "brief", False)
        ):
            raise SkipField()
        return instance


def _with_task(rows, task):
    """The rows with their (already loaded) task attached, so ``display`` does not load it once per row."""
    rows = list(rows)
    for row in rows:
        row.task = task
    return rows


class TaskLinksField(_TaskDetailListField):
    """The task's linked objects that the requester may view (target included)."""

    def to_representation(self, task):
        user = _request_user(self.context)
        if user is None:
            return []
        links = (
            TaskObject.objects.restrict(user, "view")
            .filter(task=task)
            .select_related("object_type")
            .prefetch_related("object")
        )
        return TaskLinkSerializer(_with_task(links, task), many=True, context=self.context).data


class TaskReferencesField(_TaskDetailListField):
    """The task's references that the requester may view."""

    def to_representation(self, task):
        user = _request_user(self.context)
        if user is None:
            return []
        references = TaskReference.objects.restrict(user, "view").filter(task=task)
        return TaskReferenceItemSerializer(_with_task(references, task), many=True, context=self.context).data


class LinkSpecSerializer(serializers.Serializer):
    """One object to link (``link`` and ``upsert`` actions)."""

    object_type = ContentTypeField(queryset=ContentType.objects.all())
    object_id = serializers.IntegerField(min_value=0)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)

    def get_fields(self):
        fields = super().get_fields()
        fields["object_type"].queryset = linkable_object_types()
        return fields

    @staticmethod
    def to_spec(data):
        return linking.LinkSpec(object_type=data["object_type"], object_id=data["object_id"], note=data.get("note", ""))


class ReferenceSpecSerializer(serializers.Serializer):
    """One reference to add (``upsert`` action)."""

    scheme = ChoiceField(choices=TaskReferenceSchemeChoices)
    identifier = serializers.CharField(max_length=100)
    link = serializers.URLField(max_length=500, required=False, allow_blank=True)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)

    @staticmethod
    def to_spec(data):
        return linking.ReferenceSpec(
            scheme=data["scheme"],
            identifier=data["identifier"],
            link=data.get("link", ""),
            note=data.get("note", ""),
        )


class TaskLinkRequestSerializer(serializers.Serializer):
    """Body of ``POST tasks/{id}/link/``."""

    objects = LinkSpecSerializer(many=True, allow_empty=False)


class TaskMoveSerializer(serializers.Serializer):
    """Body of ``POST tasks/{id}/move/`` (kanban drag and drop, services.tasks.move)."""

    status = serializers.IntegerField(help_text="ID of the target column (a status of the task's board).")
    after = serializers.IntegerField(
        required=False, allow_null=True, help_text="Place the task directly after this task of the target column."
    )
    before = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="Place the task directly before this task of the target column (used when `after` is not given).",
    )


class TaskQuickAddSerializer(serializers.Serializer):
    """Body of ``POST tasks/quick-add/`` (services.tasks.quick_add)."""

    board = serializers.IntegerField()
    status = serializers.IntegerField()
    title = serializers.CharField(max_length=255)


class TaskSerializer(ReferenceAccessMixin, NetBoxModelSerializer):
    board = BoardSerializer(nested=True)
    status = TaskStatusSerializer(nested=True)
    priority = ChoiceField(choices=TaskPriorityChoices, required=False)
    milestone = MilestoneSerializer(nested=True, required=False, allow_null=True, default=None)
    assignees = SerializedPKRelatedField(
        queryset=User.objects.all(), serializer=UserSerializer, nested=True, required=False, many=True
    )
    team = GroupSerializer(nested=True, required=False, allow_null=True, default=None)
    maintenance_window = MaintenanceWindowSerializer(nested=True, required=False, allow_null=True, default=None)
    created_by = UserSerializer(nested=True, read_only=True)
    is_closed = serializers.BooleanField(read_only=True)
    object_links = TaskLinksField(
        help_text="Linked objects you may view, in single-task responses only (absent from lists)."
    )
    references = TaskReferencesField(
        help_text="References you may view, in single-task responses only (absent from lists)."
    )

    class Meta:
        model = Task
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "board",
            "status",
            "title",
            "description",
            "priority",
            "milestone",
            "assignees",
            "team",
            "maintenance_window",
            "start_date",
            "start_time",
            "due_date",
            "due_time",
            "weight",
            "is_closed",
            "closed_at",
            "created_by",
            "source",
            "external_id",
            "object_links",
            "references",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        read_only_fields = ("closed_at",)
        brief_fields = ("id", "url", "display", "title", "status", "priority", "due_date")

    # M7 (nested REST review): related objects and people follow the rule of the task page, board and calendar:
    # a board, status, milestone, window, team or person the requester may not view is null (people: left out).
    # Visibility is computed once for all rows of a list page (one query per related model).
    _VISIBLE_FKS = ("board", "status", "milestone", "maintenance_window")

    def _visible_sets(self, instance):
        from ..models import Board, MaintenanceWindow, Milestone, TaskStatus

        cache = self.context.setdefault("_nbp_task_visibility", {"rows": set()})
        if instance.pk in cache["rows"]:
            return cache
        parent = getattr(self, "parent", None)
        rows = [instance]
        if parent is not None and isinstance(getattr(parent, "instance", None), (list, tuple)):
            rows = [row for row in parent.instance if isinstance(row, Task)] or rows
        elif parent is not None and hasattr(getattr(parent, "instance", None), "__iter__"):
            rows = [row for row in list(parent.instance) if isinstance(row, Task)] or rows
        user = getattr(self.context.get("request"), "user", None)
        models_by_field = {
            "board": Board,
            "status": TaskStatus,
            "milestone": Milestone,
            "maintenance_window": MaintenanceWindow,
        }
        for name, model in models_by_field.items():
            ids = {getattr(row, f"{name}_id") for row in rows}
            cache.setdefault(name, set()).update(visibility.visible_ids(user, model, ids))
        cache.setdefault("team", set()).update(visibility.visible_group_ids(user, {row.team_id for row in rows}))
        people = {row.created_by_id for row in rows}
        for row in rows:
            people |= {person.pk for person in row.assignees.all()}
        cache.setdefault("users", set()).update(visibility.visible_user_ids(user, people))
        cache["rows"].update(row.pk for row in rows)
        return cache

    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = getattr(self.context.get("request"), "user", None)
        if user is not None and user.is_active and user.is_superuser:
            return data
        visible = self._visible_sets(instance)
        for name in (*self._VISIBLE_FKS, "team"):
            if data.get(name) is not None and getattr(instance, f"{name}_id") not in visible[name]:
                data[name] = None
        if data.get("created_by") is not None and instance.created_by_id not in visible["users"]:
            data["created_by"] = None
        if isinstance(data.get("assignees"), list):
            people = visible["users"]
            data["assignees"] = [a for a in data["assignees"] if isinstance(a, dict) and a.get("id") in people]
        return data


class OptionalGFKSerializerField(GFKSerializerField):
    """A GFK field that renders null for a model without a REST API serializer.

    Newer NetBox releases offer the ``allow_missing_serializer`` option of ``GFKSerializerField`` for this
    (NetBox #23280), but NetBox 4.7.0 rejects that keyword, so the plugin handles ``SerializerNotFound`` itself
    on every supported release.
    """

    def to_representation(self, instance, **kwargs):
        try:
            return super().to_representation(instance, **kwargs)
        except SerializerNotFound:
            return None


class TaskObjectSerializer(ChangeLogMessageSerializer, ValidatedModelSerializer):
    task = TaskSerializer(nested=True)
    object_type = ContentTypeField(queryset=ContentType.objects.all())
    # Only links whose target the requester may view are ever serialized (TaskObjectQuerySet.restrict).
    object = OptionalGFKSerializerField(read_only=True)

    class Meta:
        model = TaskObject
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "task",
            "object_type",
            "object_id",
            "object",
            "note",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "object_type", "object_id")

    def get_fields(self):
        fields = super().get_fields()
        fields["object_type"].queryset = linkable_object_types()
        if isinstance(self.instance, TaskObject):
            # Links are immutable apart from the note (delete and re-add to retarget).
            for name in ("task", "object_type", "object_id"):
                fields[name].read_only = True
        return fields

    def validate(self, data):
        if getattr(self, "nested", False):  # NetBox < 4.7.4 also validates a nested reference (data is the object)
            return data
        user = getattr(self.context.get("request"), "user", None)
        task = data.get("task")
        if task is not None and (user is None or not Task.objects.restrict(user, "change").filter(pk=task.pk).exists()):
            # Same message for invisible and unchangeable tasks.
            raise serializers.ValidationError({"task": _(NOT_FOUND).format(id=task.pk)})
        object_type, object_id = data.get("object_type"), data.get("object_id")
        if object_type is not None and object_id is not None:
            model = object_type.model_class()
            target = model.objects.filter(pk=object_id).first() if model is not None else None
            # Missing and invisible targets get the same message.
            if target is None or user is None or not can_view_object(user, target):
                raise serializers.ValidationError({"object_id": _(CANNOT_LINK)})
        return super().validate(data)


class TaskReferenceSerializer(ReferenceAccessMixin, ChangeLogMessageSerializer, ValidatedModelSerializer):
    task = TaskSerializer(nested=True)
    scheme = ChoiceField(choices=TaskReferenceSchemeChoices)

    class Meta:
        model = TaskReference
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "task",
            "scheme",
            "identifier",
            "link",
            "note",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "scheme", "identifier")


class TaskLinkSerializer(TaskObjectSerializer):
    """A link as listed in its task's ``object_links`` (the task itself omitted)."""

    class Meta(TaskObjectSerializer.Meta):
        fields = ("id", "url", "display", "object_type", "object_id", "object", "note")


class TaskReferenceItemSerializer(TaskReferenceSerializer):
    """A reference as listed in its task's ``references`` (the task itself omitted)."""

    class Meta(TaskReferenceSerializer.Meta):
        fields = ("id", "url", "display", "scheme", "identifier", "link", "note")


class TaskLinkResultSerializer(serializers.Serializer):
    """Answer of ``POST tasks/{id}/link/``: counts and the links of the requested objects (new and existing)."""

    created = serializers.IntegerField(help_text="Links created.")
    skipped = serializers.IntegerField(help_text="Objects that were already linked; their links are unchanged.")
    links = TaskLinkSerializer(many=True, help_text="The links of the requested objects, new and existing.")


class TaskUpsertSerializer(TaskSerializer):
    """
    Body of ``POST tasks/upsert/`` (OpenAPI and input validation of the two lists). The task fields are those of a
    task create (all optional on update); ``source`` and ``external_id`` identify the task. ``object_links`` and
    ``references`` are added, never removed.
    """

    object_links = LinkSpecSerializer(many=True, required=False, write_only=True)
    references = ReferenceSpecSerializer(many=True, required=False, write_only=True)


class MaintenanceImpactSerializer(ReferenceAccessMixin, ChangeLogMessageSerializer, ValidatedModelSerializer):
    window = MaintenanceWindowSerializer(nested=True)
    object_type = ContentTypeField(queryset=ContentType.objects.all())
    # Only impacts whose target the requester may view are ever serialized (MaintenanceImpactQuerySet.restrict).
    object = OptionalGFKSerializerField(read_only=True)
    level = ChoiceField(choices=ImpactLevelChoices, required=False)

    class Meta:
        model = MaintenanceImpact
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "window",
            "object_type",
            "object_id",
            "object",
            "level",
            "note",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "object_type", "object_id", "level")

    def get_fields(self):
        fields = super().get_fields()
        fields["object_type"].queryset = linkable_object_types()
        if isinstance(self.instance, MaintenanceImpact):
            # Impacts are immutable apart from level and note (remove and re-add to retarget).
            for name in ("window", "object_type", "object_id"):
                fields[name].read_only = True
        return fields

    def validate(self, data):
        if getattr(self, "nested", False):  # NetBox < 4.7.4 also validates a nested reference (data is the object)
            return data
        user = getattr(self.context.get("request"), "user", None)
        object_type, object_id = data.get("object_type"), data.get("object_id")
        if object_type is not None and object_id is not None:
            model = object_type.model_class()
            target = model.objects.filter(pk=object_id).first() if model is not None else None
            # Missing and invisible targets get the same message.
            if target is None or user is None or not can_view_object(user, target):
                raise serializers.ValidationError({"object_id": _(CANNOT_IMPACT)})
        return super().validate(data)


class WindowImpactSerializer(MaintenanceImpactSerializer):
    """An impact as listed in its window's ``impacts`` (the window itself omitted)."""

    class Meta(MaintenanceImpactSerializer.Meta):
        fields = ("id", "url", "display", "object_type", "object_id", "object", "level", "note")


from . import schema  # noqa: E402,F401  (registers the OpenAPI extensions for the fields above)


class PlannedChangeSerializer(VisibleUsersMixin, NetBoxModelSerializer):
    USER_FIELDS = ("created_by", "approved_by", "applied_by")
    """
    Planned changes (API_SPECIFICATION 4.1). Representation only: creates and updates go through
    ``services.planned_changes`` in the viewset (validation against the target's serializer, secret stripping,
    permissions). Only changes whose task and target the requester may view are serialized
    (PlannedChangeQuerySet.restrict). ``stale``, ``stale_fields`` and ``conflicts`` come from the view's context.
    """

    task = TaskSerializer(nested=True, read_only=True)
    kind = ChoiceField(choices=PlannedChangeKindChoices, read_only=True)
    state = ChoiceField(choices=PlannedChangeStateChoices, read_only=True)
    object_type = serializers.SerializerMethodField()
    object = serializers.SerializerMethodField()
    display_diff = serializers.SerializerMethodField()
    effective_date = serializers.DateField(read_only=True)
    created_by = UserSerializer(nested=True, read_only=True)
    approved_by = UserSerializer(nested=True, read_only=True)
    applied_by = UserSerializer(nested=True, read_only=True)
    stale = serializers.SerializerMethodField()
    stale_fields = serializers.SerializerMethodField()
    conflicts = serializers.SerializerMethodField()

    class Meta:
        model = PlannedChange
        fields = (
            "id",
            "url",
            "display_url",
            "display",
            "task",
            "kind",
            "object_type",
            "object_id",
            "object",
            "payload",
            "before",
            "display_diff",
            "planned_for",
            "effective_date",
            "state",
            "stale",
            "stale_fields",
            "conflicts",
            "note",
            "created_by",
            "approved_by",
            "approved_at",
            "applied_by",
            "applied_at",
            "created_object_id",
            "request_id",
            "failure",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "kind", "state", "object_type", "object_id")
        read_only_fields = (
            "payload",
            "before",
            "object_id",
            "approved_at",
            "applied_at",
            "created_object_id",
            "request_id",
            "failure",
        )

    def get_object_type(self, obj) -> str:
        return f"{obj.object_type.app_label}.{obj.object_type.model}"

    def get_display_diff(self, obj) -> list[dict]:
        # Related objects are named only if the requester may view them.
        from ..services.planned_changes import display_rows

        user = getattr(self.context.get("request"), "user", None)
        return display_rows(user, obj)

    def get_object(self, obj) -> dict | None:
        target_id = obj.object_id or obj.created_object_id
        model = obj.object_type.model_class()
        if not target_id or model is None:
            return None
        user = getattr(self.context.get("request"), "user", None)
        if user is None:
            return None
        target = self._visible_targets(obj, user).get((obj.object_type_id, target_id))
        if target is None:
            return None
        url = target.get_absolute_url() if hasattr(target, "get_absolute_url") else None
        request = self.context.get("request")
        return {
            "id": target.pk,
            "display": str(target),
            "url": request.build_absolute_uri(url) if request is not None and url else url,
        }

    def _visible_targets(self, obj, user):
        """Targets the user may view, keyed by (type id, pk); resolved once per page, one query per type."""
        cache = self.context.setdefault("_nbp_pc_targets", {"done": set(), "found": {}})
        if obj.pk in cache["done"]:
            return cache["found"]
        rows = [obj]
        parent_rows = getattr(getattr(self, "parent", None), "instance", None)
        if parent_rows is not None and not isinstance(parent_rows, PlannedChange):
            rows = [row for row in parent_rows if isinstance(row, PlannedChange)] or rows
        wanted = {}
        for row in rows:
            target_id = row.object_id or row.created_object_id
            if target_id:
                wanted.setdefault(row.object_type_id, set()).add(target_id)
        for type_id, pks in wanted.items():
            model = ContentType.objects.get_for_id(type_id).model_class()
            if model is None:
                continue
            manager = model.objects
            queryset = manager.restrict(user, "view") if hasattr(manager, "restrict") else manager.none()
            for target in queryset.filter(pk__in=pks):
                cache["found"][(type_id, target.pk)] = target
        cache["done"].update(row.pk for row in rows)
        return cache["found"]

    def _checks(self, obj):
        return (self.context.get("checks") or {}).get(obj.pk)

    def get_stale(self, obj) -> bool | None:
        entry = self._checks(obj)
        return entry["stale"] if entry else None

    def get_stale_fields(self, obj) -> list[str] | None:
        entry = self._checks(obj)
        return entry["stale_fields"] if entry else None

    def get_conflicts(self, obj) -> list[dict] | None:
        entry = self._checks(obj)
        return entry["conflicts"] if entry else None
