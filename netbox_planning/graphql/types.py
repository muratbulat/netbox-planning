"""
GraphQL types (API_SPECIFICATION.md section 8). Read-only, like NetBox core GraphQL.

Names: Python classes follow NetBox's ``<Model>Type`` convention; the GraphQL names carry a ``Planning`` prefix
(AD-16) so they cannot collide with core or other plugins.

Permissions. Every object is restricted by the viewer's ``view`` permission, constraints included:

- Top-level queries and list relations (a board's ``tasks``, a task's ``assignees``, ``object_links`` and
  ``references``, a window's ``impacts`` and ``tasks``) go through the target type's ``get_queryset``
  (NetBox's ``BaseObjectType`` calls ``restrict(user, "view")``). Links and impacts additionally require view
  permission on their target object (TaskObjectQuerySet / MaintenanceImpactQuerySet).
- Single related objects (a task's ``board``, ``status``, ``milestone``, ``team``, ``maintenance_window``,
  ``created_by``; a window's ``provider`` and ``tenant``; ...) are resolved here, not by attribute access, so a
  related object the viewer may not see is returned as ``null``. Each is loaded for all rows at once with a
  restricted prefetch; where the optimizer cannot apply it the resolver looks the object up, again restricted.
- Generic targets of links and impacts are exposed as ``object_type`` and ``object_id`` only.

Users are core's ``UserType``, so a task's assignees and creator appear only to viewers who may view users.
"""

from typing import TYPE_CHECKING, Annotated

import strawberry
import strawberry_django
from netbox.graphql.types import NetBoxObjectType, ObjectType, PrimaryObjectType, register_type
from strawberry.scalars import JSON
from utilities.querysets import RestrictedPrefetch

from .. import models
from .filters import (
    BoardFilter,
    MaintenanceImpactFilter,
    MaintenanceWindowFilter,
    MilestoneFilter,
    PlannedChangeFilter,
    TaskFilter,
    TaskObjectFilter,
    TaskReferenceFilter,
    TaskStatusFilter,
)

if TYPE_CHECKING:
    from circuits.graphql.types import ProviderType
    from netbox.graphql.types import ContentTypeType
    from tenancy.graphql.types import TenantType
    from users.graphql.types import GroupType, UserType

__all__ = (
    "BoardType",
    "MaintenanceImpactType",
    "MaintenanceWindowType",
    "MilestoneType",
    "PlannedChangeType",
    "TaskObjectType",
    "TaskReferenceType",
    "TaskStatusType",
    "TaskType",
)

LAZY = "netbox_planning.graphql.types"


def _user(info):
    return info.context.request.user


def _attr(name):
    return f"_nbp_{name}"


def restricted_fk(name, related_model):
    """
    Field hints for a single related object: prefetch it for all rows, restricted to what the viewer may see,
    into a private attribute (a hidden object becomes None).
    """
    return {
        "only": [name],
        "prefetch_related": [
            lambda info: RestrictedPrefetch(
                name, _user(info), "view", queryset=related_model().objects.all(), to_attr=_attr(name)
            )
        ],
    }


def resolve_fk(obj, info, name, related_model):
    """The related object if the viewer may see it, else None (from the restricted prefetch when present)."""
    attr = _attr(name)
    if hasattr(obj, attr):
        return getattr(obj, attr)
    pk = getattr(obj, f"{name}_id", None)
    if pk is None:
        return None
    return related_model().objects.restrict(_user(info), "view").filter(pk=pk).first()


def _model(label):
    def get():
        from django.apps import apps

        return apps.get_model(label)

    return get


BOARD, STATUS, MILESTONE, TASK, WINDOW = (
    _model("netbox_planning.Board"),
    _model("netbox_planning.TaskStatus"),
    _model("netbox_planning.Milestone"),
    _model("netbox_planning.Task"),
    _model("netbox_planning.MaintenanceWindow"),
)
TENANT, PROVIDER, USER, GROUP = (
    _model("tenancy.Tenant"),
    _model("circuits.Provider"),
    _model("users.User"),
    _model("users.Group"),
)


@register_type(
    models.Board,
    name="PlanningBoardType",
    fields=["id", "name", "slug", "description", "comments"],
    filters=BoardFilter,
    pagination=True,
)
class BoardType(PrimaryObjectType):
    statuses: list[Annotated["TaskStatusType", strawberry.lazy(LAZY)]]
    milestones: list[Annotated["MilestoneType", strawberry.lazy(LAZY)]]
    tasks: list[Annotated["TaskType", strawberry.lazy(LAZY)]]

    @strawberry_django.field(**restricted_fk("tenant", TENANT))
    def tenant(self, info: strawberry.Info) -> Annotated["TenantType", strawberry.lazy("tenancy.graphql.types")] | None:
        return resolve_fk(self, info, "tenant", TENANT)


@register_type(
    models.TaskStatus,
    name="PlanningTaskStatusType",
    fields=["id", "name", "group", "color", "weight", "description"],
    filters=TaskStatusFilter,
    pagination=True,
)
class TaskStatusType(NetBoxObjectType):
    color: str
    tasks: list[Annotated["TaskType", strawberry.lazy(LAZY)]]

    @strawberry_django.field(**restricted_fk("board", BOARD))
    def board(self, info: strawberry.Info) -> Annotated["BoardType", strawberry.lazy(LAZY)] | None:
        """The board, or null for a template status (or a board you may not view)."""
        return resolve_fk(self, info, "board", BOARD)


@register_type(
    models.Milestone,
    name="PlanningMilestoneType",
    fields=["id", "name", "due_date", "color", "weight", "description"],
    filters=MilestoneFilter,
    pagination=True,
)
class MilestoneType(NetBoxObjectType):
    color: str
    tasks: list[Annotated["TaskType", strawberry.lazy(LAZY)]]

    @strawberry_django.field(**restricted_fk("board", BOARD))
    def board(self, info: strawberry.Info) -> Annotated["BoardType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "board", BOARD)


@register_type(
    models.Task,
    name="PlanningTaskType",
    fields=[
        "id",
        "title",
        "description",
        "priority",
        "start_date",
        "start_time",
        "due_date",
        "due_time",
        "weight",
        "closed_at",
        "source",
        "external_id",
    ],
    filters=TaskFilter,
    pagination=True,
)
class TaskType(NetBoxObjectType):
    assignees: list[Annotated["UserType", strawberry.lazy("users.graphql.types")]]
    object_links: list[Annotated["TaskObjectType", strawberry.lazy(LAZY)]]
    references: list[Annotated["TaskReferenceType", strawberry.lazy(LAZY)]]

    @strawberry_django.field(only=["status__group"], select_related=["status"])
    def is_closed(self) -> bool:
        return self.is_closed

    @strawberry_django.field(**restricted_fk("board", BOARD))
    def board(self, info: strawberry.Info) -> Annotated["BoardType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "board", BOARD)

    @strawberry_django.field(**restricted_fk("status", STATUS))
    def status(self, info: strawberry.Info) -> Annotated["TaskStatusType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "status", STATUS)

    @strawberry_django.field(**restricted_fk("milestone", MILESTONE))
    def milestone(self, info: strawberry.Info) -> Annotated["MilestoneType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "milestone", MILESTONE)

    @strawberry_django.field(**restricted_fk("maintenance_window", WINDOW))
    def maintenance_window(
        self, info: strawberry.Info
    ) -> Annotated["MaintenanceWindowType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "maintenance_window", WINDOW)

    @strawberry_django.field(**restricted_fk("team", GROUP))
    def team(self, info: strawberry.Info) -> Annotated["GroupType", strawberry.lazy("users.graphql.types")] | None:
        return resolve_fk(self, info, "team", GROUP)

    @strawberry_django.field(**restricted_fk("created_by", USER))
    def created_by(self, info: strawberry.Info) -> Annotated["UserType", strawberry.lazy("users.graphql.types")] | None:
        return resolve_fk(self, info, "created_by", USER)


@register_type(
    models.TaskObject,
    name="PlanningTaskObjectType",
    fields=["id", "object_id", "note"],
    filters=TaskObjectFilter,
    pagination=True,
)
class TaskObjectType(ObjectType):
    """A link from a task to a NetBox object, listed only when you may view the object."""

    object_type: Annotated["ContentTypeType", strawberry.lazy("netbox.graphql.types")]

    @strawberry_django.field(**restricted_fk("task", TASK))
    def task(self, info: strawberry.Info) -> Annotated["TaskType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "task", TASK)


@register_type(
    models.TaskReference,
    name="PlanningTaskReferenceType",
    fields=["id", "scheme", "identifier", "link", "note"],
    filters=TaskReferenceFilter,
    pagination=True,
)
class TaskReferenceType(ObjectType):
    @strawberry_django.field(**restricted_fk("task", TASK))
    def task(self, info: strawberry.Info) -> Annotated["TaskType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "task", TASK)


@register_type(
    models.MaintenanceWindow,
    name="PlanningMaintenanceWindowType",
    fields=[
        "id",
        "name",
        "kind",
        "status",
        "starts_at",
        "ends_at",
        "etr",
        "external_ref",
        "raw_notification",
        "change_freeze",
        "description",
        "comments",
    ],
    filters=MaintenanceWindowFilter,
    pagination=True,
)
class MaintenanceWindowType(PrimaryObjectType):
    impacts: list[Annotated["MaintenanceImpactType", strawberry.lazy(LAZY)]]
    tasks: list[Annotated["TaskType", strawberry.lazy(LAZY)]]

    @strawberry_django.field(**restricted_fk("provider", PROVIDER))
    def provider(
        self, info: strawberry.Info
    ) -> Annotated["ProviderType", strawberry.lazy("circuits.graphql.types")] | None:
        return resolve_fk(self, info, "provider", PROVIDER)

    @strawberry_django.field(**restricted_fk("tenant", TENANT))
    def tenant(self, info: strawberry.Info) -> Annotated["TenantType", strawberry.lazy("tenancy.graphql.types")] | None:
        return resolve_fk(self, info, "tenant", TENANT)

    @strawberry_django.field(**restricted_fk("created_by", USER))
    def created_by(self, info: strawberry.Info) -> Annotated["UserType", strawberry.lazy("users.graphql.types")] | None:
        return resolve_fk(self, info, "created_by", USER)


@register_type(
    models.MaintenanceImpact,
    name="PlanningMaintenanceImpactType",
    fields=["id", "object_id", "level", "note"],
    filters=MaintenanceImpactFilter,
    pagination=True,
)
class MaintenanceImpactType(ObjectType):
    """An impact of a window on a NetBox object, listed only when you may view the object."""

    object_type: Annotated["ContentTypeType", strawberry.lazy("netbox.graphql.types")]

    @strawberry_django.field(**restricted_fk("window", WINDOW))
    def window(self, info: strawberry.Info) -> Annotated["MaintenanceWindowType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "window", WINDOW)


@register_type(
    models.PlannedChange,
    name="PlanningPlannedChangeType",
    fields=[
        "id",
        "kind",
        "object_id",
        "payload",
        "before",
        "planned_for",
        "state",
        "note",
        "approved_at",
        "applied_at",
        "created_object_id",
        "request_id",
        "failure",
    ],
    filters=PlannedChangeFilter,
    pagination=True,
)
class PlannedChangeType(NetBoxObjectType):
    """A planned change, listed only when you may view its task and its target (PlannedChangeQuerySet.restrict)."""

    object_type: Annotated["ContentTypeType", strawberry.lazy("netbox.graphql.types")]

    @strawberry_django.field(only=["display"])
    def display(self, info: strawberry.Info) -> JSON:
        """The diff rows; related objects are named only if you may view them."""
        from ..services.planned_changes import display_rows

        return display_rows(_user(info), self)

    @strawberry_django.field(**restricted_fk("task", TASK))
    def task(self, info: strawberry.Info) -> Annotated["TaskType", strawberry.lazy(LAZY)] | None:
        return resolve_fk(self, info, "task", TASK)

    @strawberry_django.field(**restricted_fk("created_by", USER))
    def created_by(self, info: strawberry.Info) -> Annotated["UserType", strawberry.lazy("users.graphql.types")] | None:
        return resolve_fk(self, info, "created_by", USER)

    @strawberry_django.field(**restricted_fk("approved_by", USER))
    def approved_by(
        self, info: strawberry.Info
    ) -> Annotated["UserType", strawberry.lazy("users.graphql.types")] | None:
        return resolve_fk(self, info, "approved_by", USER)

    @strawberry_django.field(**restricted_fk("applied_by", USER))
    def applied_by(self, info: strawberry.Info) -> Annotated["UserType", strawberry.lazy("users.graphql.types")] | None:
        return resolve_fk(self, info, "applied_by", USER)
