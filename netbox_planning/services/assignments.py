"""
Assignment is not visibility (docs/workspaces.md "Assignment"): assigning a task never lets anyone see it. So the
plugin refuses an assignment the recipient could not use:

* a user may be newly assigned only if *that user's own* permissions let them view the task (board included);
* a task's team must belong to the audience of the board's owner (one of its groups) when the board has an owner.

Both rules apply to changes only: an existing assignment that became invalid (the user left the team, the board
moved to another workspace) is kept, never removed silently, and is shown to those who may change the task
(:func:`stale_assignees`, the task page and ``planning_access_audit``). Unrelated edits of such a task still save.
The user rule runs for requests (UI, REST, GraphQL, bulk edit, import); writes outside a request are trusted.
"""

from django.contrib.auth import get_user_model
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from netbox.context import current_request
from users.models import Owner
from utilities.exceptions import AbortRequest

from .visibility import visible_user_ids

__all__ = ("check_form_assignees", "guard_assignees", "invisible_to", "stale_assignees", "team_error")

User = get_user_model()

CANNOT_VIEW_NAMED = gettext_noop("These users may not view this task, so they cannot be assigned to it: {names}.")
CANNOT_VIEW = gettext_noop("A selected user may not view this task, so they cannot be assigned to it.")
TEAM_OUTSIDE = gettext_noop("This team is not part of the board's workspace, so its members may not see the task.")


def invisible_to(task, user_ids):
    """The ids in ``user_ids`` of users who may not view ``task`` (inactive users included). One query per user."""
    from ..models import Task

    user_ids = set(user_ids)
    users = list(User.objects.filter(pk__in=user_ids))
    hidden = user_ids - {user.pk for user in users}  # unknown ids
    for user in users:
        if not user.is_active or not Task.objects.restrict(user, "view").filter(pk=task.pk).exists():
            hidden.add(user.pk)
    return hidden


def _refuse(actor, hidden):
    names = []
    if actor is not None:
        visible = visible_user_ids(actor, hidden)
        names = sorted(str(user) for user in User.objects.filter(pk__in=visible))
    if names and len(names) == len(hidden):
        raise AbortRequest(_(CANNOT_VIEW_NAMED).format(names=", ".join(names)))
    raise AbortRequest(_(CANNOT_VIEW))


def check_form_assignees(task, users):
    """
    For a form's cleaned ``assignees`` of an existing task: raise ValidationError (a field error) for newly added
    users who may not view the task. New tasks are checked when the assignees are saved (:func:`guard_assignees`).
    """
    from django.core.exceptions import ValidationError

    if task is None or task.pk is None:
        return
    new = {user.pk for user in users or ()} - set(task.assignees.values_list("pk", flat=True))
    hidden = invisible_to(task, new) if new else set()
    if not hidden:
        return
    request = current_request.get()
    try:
        _refuse(getattr(request, "user", None), hidden)
    except AbortRequest as error:
        raise ValidationError(error.message) from None


def guard_assignees(sender, instance, action, reverse, model, pk_set, **kwargs):
    """m2m_changed pre_add on Task.assignees: refuse users who may not view the task (requests only)."""
    if action != "pre_add" or not pk_set:
        return
    request = current_request.get()
    if request is None:
        return
    actor = getattr(request, "user", None)
    from ..models import Task

    if not reverse:
        hidden = invisible_to(instance, pk_set)
        if hidden:
            _refuse(actor, hidden)
        return
    # user.planning_tasks.add(...): one user, several tasks.
    for task in Task.objects.filter(pk__in=pk_set):
        if invisible_to(task, {instance.pk}):
            _refuse(actor, {instance.pk})


def team_error(task):
    """
    The message refusing ``task``'s team, or None. Checked only when the team or the board changes (a new task, a
    move, a new team), so an existing mismatch does not block unrelated edits.
    """
    if not task.team_id or not task.board_id:
        return None
    if task.pk is not None:
        stored = type(task).objects.filter(pk=task.pk).values_list("team_id", "board_id").first()
        if stored == (task.team_id, task.board_id):
            return None
    owner_id = task.board.owner_id
    if owner_id is None:
        return None
    if Owner.user_groups.through.objects.filter(owner_id=owner_id, group_id=task.team_id).exists():
        return None
    return _(TEAM_OUTSIDE)


def stale_assignees(viewer, task):
    """
    Assignees of ``task`` who may no longer view it, limited to those ``viewer`` may see (a hidden user is not named
    or counted), and the team when it is outside the board's workspace. For people who may change the task.
    """
    assigned = set(task.assignees.values_list("pk", flat=True))
    hidden = invisible_to(task, assigned) if assigned else set()
    shown = visible_user_ids(viewer, hidden)
    users = list(User.objects.filter(pk__in=shown).order_by("username"))
    team_outside = False
    if task.team_id and task.board.owner_id is not None:
        team_outside = not Owner.user_groups.through.objects.filter(
            owner_id=task.board.owner_id, group_id=task.team_id
        ).exists()
    return users, team_outside
