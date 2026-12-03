from circuits.api.serializers import ProviderSerializer
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from netbox.api.fields import ChoiceField, ContentTypeField, SerializedPKRelatedField
from netbox.api.gfk_fields import GFKSerializerField
from netbox.api.serializers import (
    ChangeLogMessageSerializer,
    NetBoxModelSerializer,
    PrimaryModelSerializer,
    ValidatedModelSerializer,
)
from rest_framework import serializers
from tenancy.api.serializers import TenantSerializer
from users.api.serializers import GroupSerializer, UserSerializer
from users.models import User

from ..choices import (
    ImpactLevelChoices,
    MaintenanceKindChoices,
    MaintenanceStatusChoices,
    TaskPriorityChoices,
    TaskReferenceSchemeChoices,
    TaskStatusGroupChoices,
)
from ..models import (
    Board,
    MaintenanceImpact,
    MaintenanceWindow,
    Milestone,
    Task,
    TaskObject,
    TaskReference,
    TaskStatus,
)
from ..utils.object_types import linkable_object_types
from ..utils.permissions import can_view_object

__all__ = (
    "BoardSerializer",
    "MaintenanceImpactSerializer",
    "MaintenanceWindowSerializer",
    "MilestoneSerializer",
    "TaskObjectSerializer",
    "TaskReferenceSerializer",
    "TaskSerializer",
    "TaskStatusSerializer",
)

# Marked for extraction here and translated when raised, so the constants stay language-independent.
NOT_FOUND = gettext_noop("Related object not found using the provided attributes: {id}")
CANNOT_LINK = gettext_noop("You can't link an object you can't view.")
CANNOT_IMPACT = gettext_noop("You can't record an impact on an object you can't view.")


class ReferenceAccessMixin:
    """
    Refuse references to objects the requesting user may not view.

    NetBox resolves nested related objects given by numeric ID without a permission check
    (utilities.api.get_related_object_by_attrs), so without this a user could attach a task to a
    board, status, milestone, user or group they cannot see. The error matches the one for a
    missing object so the response does not confirm that a hidden object exists.
    """

    def validate(self, data):
        user = getattr(self.context.get("request"), "user", None)
        if user is not None:
            for name, value in data.items():
                values = value if isinstance(value, (list, tuple, set)) else [value]
                for obj in values:
                    if not isinstance(obj, models.Model) or isinstance(obj, ContentType):
                        continue
                    if not can_view_object(user, obj):
                        raise serializers.ValidationError({name: _(NOT_FOUND).format(id=obj.pk)})
        return super().validate(data)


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


class MaintenanceWindowSerializer(ReferenceAccessMixin, PrimaryModelSerializer):
    kind = ChoiceField(choices=MaintenanceKindChoices, required=False)
    status = ChoiceField(choices=MaintenanceStatusChoices, required=False)
    provider = ProviderSerializer(nested=True, required=False, allow_null=True, default=None)
    tenant = TenantSerializer(nested=True, required=False, allow_null=True, default=None)
    created_by = UserSerializer(nested=True, read_only=True)
    is_open = serializers.BooleanField(read_only=True)
    # Annotated by the viewset with a permission-restricted count.
    impact_count = serializers.IntegerField(read_only=True, default=None)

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
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        read_only_fields = ("closed_at",)
        brief_fields = ("id", "url", "display", "title", "status", "priority", "due_date")


class TaskObjectSerializer(ChangeLogMessageSerializer, ValidatedModelSerializer):
    task = TaskSerializer(nested=True)
    object_type = ContentTypeField(queryset=ContentType.objects.all())
    # Only links whose target the requester may view are ever serialized (TaskObjectQuerySet.restrict).
    object = GFKSerializerField(read_only=True, allow_missing_serializer=True)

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
        user = getattr(self.context.get("request"), "user", None)
        task = data.get("task")
        if task is not None and (user is None or not user.has_perm("netbox_planning.change_task", task)):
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


class MaintenanceImpactSerializer(ReferenceAccessMixin, ChangeLogMessageSerializer, ValidatedModelSerializer):
    window = MaintenanceWindowSerializer(nested=True)
    object_type = ContentTypeField(queryset=ContentType.objects.all())
    # Only impacts whose target the requester may view are ever serialized (MaintenanceImpactQuerySet.restrict).
    object = GFKSerializerField(read_only=True, allow_missing_serializer=True)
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
        user = getattr(self.context.get("request"), "user", None)
        object_type, object_id = data.get("object_type"), data.get("object_id")
        if object_type is not None and object_id is not None:
            model = object_type.model_class()
            target = model.objects.filter(pk=object_id).first() if model is not None else None
            # Missing and invisible targets get the same message.
            if target is None or user is None or not can_view_object(user, target):
                raise serializers.ValidationError({"object_id": _(CANNOT_IMPACT)})
        return super().validate(data)
