"""
GraphQL filters, mirroring the REST filtersets (API_SPECIFICATION.md sections 3.2 and 8).

Related objects are filtered by ID only (``board_id``, ``status_id``, ...), not by their attributes, so a filter
cannot be used to probe a related object the viewer may not see. The linked-object and reference filters count
only links and references the viewer may view, like their REST counterparts.
"""

import strawberry
import strawberry_django
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from netbox.graphql.filters import (
    ChangeLoggedModelFilter,
    NetBoxModelFilter,
    PrimaryModelFilter,
    register_filter,
)
from strawberry import ID
from strawberry_django import ComparisonFilterLookup, DateFilterLookup, DatetimeFilterLookup, StrFilterLookup

from .. import models
from ..choices import TaskStatusGroupChoices

__all__ = (
    "BoardFilter",
    "MaintenanceImpactFilter",
    "PlannedChangeFilter",
    "MaintenanceWindowFilter",
    "MilestoneFilter",
    "PlanningLinkedObjectInput",
    "TaskFilter",
    "TaskObjectFilter",
    "TaskReferenceFilter",
    "TaskStatusFilter",
)


@strawberry.input(name="PlanningLinkedObjectInput")
class PlanningLinkedObjectInput:
    """A NetBox object given by type (``app_label.model``, e.g. ``dcim.device``) and, optionally, ID."""

    object_type: str
    object_id: ID | None = None


@register_filter(models.Board, name="PlanningBoardFilter", lookups=True)
class BoardFilter(PrimaryModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    slug: StrFilterLookup | None = strawberry_django.filter_field()
    tenant_id: ID | None = strawberry_django.filter_field()


@register_filter(models.TaskStatus, name="PlanningTaskStatusFilter", lookups=True)
class TaskStatusFilter(NetBoxModelFilter):
    board_id: ID | None = strawberry_django.filter_field()
    name: StrFilterLookup | None = strawberry_django.filter_field()
    group: StrFilterLookup | None = strawberry_django.filter_field()
    description: StrFilterLookup | None = strawberry_django.filter_field()


@register_filter(models.Milestone, name="PlanningMilestoneFilter", lookups=True)
class MilestoneFilter(NetBoxModelFilter):
    board_id: ID | None = strawberry_django.filter_field()
    name: StrFilterLookup | None = strawberry_django.filter_field()
    due_date: DateFilterLookup | None = strawberry_django.filter_field()
    description: StrFilterLookup | None = strawberry_django.filter_field()


def _visible(info, model):
    return model.objects.restrict(info.context.request.user, "view")


@register_filter(models.Task, name="PlanningTaskFilter", lookups=True)
class TaskFilter(NetBoxModelFilter):
    board_id: ID | None = strawberry_django.filter_field()
    status_id: ID | None = strawberry_django.filter_field()
    milestone_id: ID | None = strawberry_django.filter_field()
    maintenance_window_id: ID | None = strawberry_django.filter_field()
    team_id: ID | None = strawberry_django.filter_field()
    title: StrFilterLookup | None = strawberry_django.filter_field()
    description: StrFilterLookup | None = strawberry_django.filter_field()
    priority: StrFilterLookup | None = strawberry_django.filter_field()
    source: StrFilterLookup | None = strawberry_django.filter_field()
    external_id: StrFilterLookup | None = strawberry_django.filter_field()
    start_date: DateFilterLookup | None = strawberry_django.filter_field()
    due_date: DateFilterLookup | None = strawberry_django.filter_field()
    weight: ComparisonFilterLookup[int] | None = strawberry_django.filter_field()

    @strawberry_django.filter_field
    def is_open(self, value: bool, prefix: str) -> Q:
        closed = Q(**{f"{prefix}status__group__in": TaskStatusGroupChoices.CLOSED})
        return ~closed if value else closed

    @strawberry_django.filter_field
    def linked_object(self, info: strawberry.Info, value: PlanningLinkedObjectInput, prefix: str) -> Q:
        """Tasks linked to the object. Only links you may view count (they also need view on the object)."""
        try:
            app_label, model = value.object_type.lower().split(".")
            content_type = ContentType.objects.get_by_natural_key(app_label, model)
        except (ValueError, ContentType.DoesNotExist):
            return Q(**{f"{prefix}pk__in": []})
        links = _visible(info, models.TaskObject).filter(object_type=content_type)
        if value.object_id is not None:
            try:
                links = links.filter(object_id=int(value.object_id))
            except (TypeError, ValueError):
                return Q(**{f"{prefix}pk__in": []})
        return Q(**{f"{prefix}pk__in": links.values("task_id")})

    @strawberry_django.filter_field
    def reference(self, info: strawberry.Info, value: str, prefix: str) -> Q:
        """Tasks with this reference identifier (any scheme, case-insensitive). Only references you may view count."""
        references = _visible(info, models.TaskReference).filter(identifier__iexact=value.strip())
        return Q(**{f"{prefix}pk__in": references.values("task_id")})

    @strawberry_django.filter_field
    def reference_scheme(self, info: strawberry.Info, value: str, prefix: str) -> Q:
        """Tasks with a reference of this scheme (e.g. ``cve``). Only references you may view count."""
        references = _visible(info, models.TaskReference).filter(scheme=value.strip())
        return Q(**{f"{prefix}pk__in": references.values("task_id")})


@register_filter(models.TaskObject, name="PlanningTaskObjectFilter", lookups=True)
class TaskObjectFilter(ChangeLoggedModelFilter):
    task_id: ID | None = strawberry_django.filter_field()
    object_type_id: ID | None = strawberry_django.filter_field()
    object_id: ID | None = strawberry_django.filter_field()
    note: StrFilterLookup | None = strawberry_django.filter_field()


@register_filter(models.TaskReference, name="PlanningTaskReferenceFilter", lookups=True)
class TaskReferenceFilter(ChangeLoggedModelFilter):
    task_id: ID | None = strawberry_django.filter_field()
    scheme: StrFilterLookup | None = strawberry_django.filter_field()
    identifier: StrFilterLookup | None = strawberry_django.filter_field()


@register_filter(models.MaintenanceWindow, name="PlanningMaintenanceWindowFilter", lookups=True)
class MaintenanceWindowFilter(PrimaryModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    kind: StrFilterLookup | None = strawberry_django.filter_field()
    status: StrFilterLookup | None = strawberry_django.filter_field()
    external_ref: StrFilterLookup | None = strawberry_django.filter_field()
    provider_id: ID | None = strawberry_django.filter_field()
    tenant_id: ID | None = strawberry_django.filter_field()
    starts_at: DatetimeFilterLookup | None = strawberry_django.filter_field()
    ends_at: DatetimeFilterLookup | None = strawberry_django.filter_field()
    change_freeze: bool | None = strawberry_django.filter_field()


@register_filter(models.MaintenanceImpact, name="PlanningMaintenanceImpactFilter", lookups=True)
class MaintenanceImpactFilter(ChangeLoggedModelFilter):
    window_id: ID | None = strawberry_django.filter_field()
    object_type_id: ID | None = strawberry_django.filter_field()
    object_id: ID | None = strawberry_django.filter_field()
    level: StrFilterLookup | None = strawberry_django.filter_field()


@register_filter(models.PlannedChange, name="PlanningPlannedChangeFilter", lookups=True)
class PlannedChangeFilter(ChangeLoggedModelFilter):
    task_id: ID | None = strawberry_django.filter_field()
    object_type_id: ID | None = strawberry_django.filter_field()
    object_id: ID | None = strawberry_django.filter_field()
    kind: StrFilterLookup | None = strawberry_django.filter_field()
    state: StrFilterLookup | None = strawberry_django.filter_field()
    planned_for: DateFilterLookup | None = strawberry_django.filter_field()
