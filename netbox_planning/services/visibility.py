"""
Which people and teams a viewer may see on a task (the M3 card rule, shared by the task page and the task list).

Assignees and the task's creator are shown only if the viewer may view them (``users.view_user``), the team only if
the viewer may view it (``users.view_group``); the viewer always sees themself, which discloses nothing. A hidden
user or group contributes neither a name nor a count. Every lookup is one query for any number of ids.
"""

from django.contrib.auth import get_user_model
from users.models import Group

__all__ = ("annotate_task", "mark_board_status", "visible_group_ids", "visible_ids", "visible_user_ids")

User = get_user_model()


def _authenticated(viewer):
    return viewer is not None and getattr(viewer, "is_authenticated", False) and viewer.is_active


def visible_user_ids(viewer, ids):
    """The subset of the user ``ids`` that ``viewer`` may see (always including the viewer)."""
    ids = {pk for pk in ids if pk is not None}
    if not ids or not _authenticated(viewer):
        return set()
    visible = set(User.objects.restrict(viewer, "view").filter(pk__in=ids).values_list("pk", flat=True))
    if viewer.pk in ids:
        visible.add(viewer.pk)
    return visible


def visible_group_ids(viewer, ids):
    """The subset of the group ``ids`` that ``viewer`` may see."""
    ids = {pk for pk in ids if pk is not None}
    if not ids or not _authenticated(viewer):
        return set()
    return set(Group.objects.restrict(viewer, "view").filter(pk__in=ids).values_list("pk", flat=True))


def visible_ids(viewer, model, ids):
    """The subset of ``ids`` of ``model`` that ``viewer`` may view (one query; inactive viewers see nothing)."""
    ids = {pk for pk in ids if pk is not None}
    if not ids or not _authenticated(viewer):
        return set()
    return set(model.objects.restrict(viewer, "view").filter(pk__in=ids).values_list("pk", flat=True))


def mark_board_status(viewer, tasks):
    """
    Set ``task.board_visible`` and ``task.status_visible`` on each task (two queries for any number of tasks):
    a board or status the viewer may not view must not be named (SECURITY_AND_PERMISSIONS 2b).
    """
    from ..models import Board, TaskStatus

    tasks = list(tasks)
    boards = visible_ids(viewer, Board, {task.board_id for task in tasks})
    statuses = visible_ids(viewer, TaskStatus, {task.status_id for task in tasks})
    for task in tasks:
        task.board_visible = task.board_id in boards
        task.status_visible = task.status_id in statuses
    return tasks


def annotate_task(viewer, task):
    """
    Set ``task.visible_assignees`` (list), ``task.visible_team``, ``task.visible_created_by``, ``task.visible_board``,
    ``task.visible_status``, ``task.visible_milestone`` and ``task.visible_maintenance_window`` (object or None) for
    ``viewer``. Idempotent per task instance (the task page renders two panels from one object).
    """
    if getattr(task, "_nbp_visibility_for", object()) == getattr(viewer, "pk", None):
        return task
    assignees = list(task.assignees.all())
    people = visible_user_ids(viewer, {person.pk for person in assignees} | {task.created_by_id})
    teams = visible_group_ids(viewer, {task.team_id})
    task.visible_assignees = [person for person in assignees if person.pk in people]
    task.visible_created_by = task.created_by if task.created_by_id in people else None
    task.visible_team = task.team if task.team_id in teams else None
    # M7: the board, status, milestone and maintenance window are named only if the viewer may view them.
    from ..models import Board, MaintenanceWindow, Milestone, TaskStatus

    for name, model in (
        ("board", Board),
        ("status", TaskStatus),
        ("milestone", Milestone),
        ("maintenance_window", MaintenanceWindow),
    ):
        pk = getattr(task, f"{name}_id")
        setattr(task, f"visible_{name}", getattr(task, name) if pk in visible_ids(viewer, model, {pk}) else None)
    task._nbp_visibility_for = getattr(viewer, "pk", None)
    return task
