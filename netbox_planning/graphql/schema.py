"""
GraphQL query fields (API_SPECIFICATION.md section 8), loaded by NetBox when it assembles the schema.

Every field is prefixed ``planning_`` (AD-16). A single-object query for an object the viewer may not see answers
exactly as for one that does not exist.
"""

import strawberry
import strawberry_django

from .types import (
    BoardType,
    MaintenanceImpactType,
    MaintenanceWindowType,
    MilestoneType,
    PlannedChangeType,
    TaskObjectType,
    TaskReferenceType,
    TaskStatusType,
    TaskType,
)

__all__ = ("PlanningQuery", "schema")


@strawberry.type(name="Query")
class PlanningQuery:
    planning_board: BoardType = strawberry_django.field()
    planning_board_list: list[BoardType] = strawberry_django.field()

    planning_task_status: TaskStatusType = strawberry_django.field()
    planning_task_status_list: list[TaskStatusType] = strawberry_django.field()

    planning_milestone: MilestoneType = strawberry_django.field()
    planning_milestone_list: list[MilestoneType] = strawberry_django.field()

    planning_task: TaskType = strawberry_django.field()
    planning_task_list: list[TaskType] = strawberry_django.field()

    planning_task_object: TaskObjectType = strawberry_django.field()
    planning_task_object_list: list[TaskObjectType] = strawberry_django.field()

    planning_task_reference: TaskReferenceType = strawberry_django.field()
    planning_task_reference_list: list[TaskReferenceType] = strawberry_django.field()

    planning_maintenance_window: MaintenanceWindowType = strawberry_django.field()
    planning_maintenance_window_list: list[MaintenanceWindowType] = strawberry_django.field()

    planning_maintenance_impact: MaintenanceImpactType = strawberry_django.field()
    planning_maintenance_impact_list: list[MaintenanceImpactType] = strawberry_django.field()

    planning_planned_change: PlannedChangeType = strawberry_django.field()
    planning_planned_change_list: list[PlannedChangeType] = strawberry_django.field()


schema = [PlanningQuery]
