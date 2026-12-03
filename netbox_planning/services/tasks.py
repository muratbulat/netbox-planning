"""
Task services shared by the REST API, the kanban board, the task drawer and the Python integration API.

``move`` and ``quick_add`` (M3) are the only places that decide a task's column and its position in it; the REST
``move``/``quick-add`` actions, the board's drag and drop, its keyboard "Move to" menu, the drawer's status field
and quick-add all call them.

``lock_source_key`` serialises concurrent upserts of one (source, external ID) pair with a PostgreSQL
transaction-level advisory lock: the second caller waits for the first to commit and then finds the task, so a
pair is never created twice and no caller sees a duplicate error. The unique constraint on Task stays the last
line of defence.
"""

import hashlib

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections, router, transaction
from django.db.models import Case, Max, Q, Value, When
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from netbox.api.viewsets import ETagMixin

from ..choices import TaskStatusGroupChoices
from ..constants import WEIGHT_STEP
from ..models import Board, Task, TaskStatus

NOT_ALLOWED_TO_CHANGE = gettext_noop("You don't have permission to make this change.")

__all__ = (
    "TaskConflict",
    "default_status",
    "etag",
    "lock_source_key",
    "move",
    "neighbour",
    "quick_add",
    "update_fields",
)

# Marked for extraction here, translated where raised (gettext at call time).
NOT_ALLOWED_TO_MOVE = gettext_noop("You don't have permission to move this task.")
NOT_ALLOWED_TO_ADD = gettext_noop("You don't have permission to add tasks to this board.")
OTHER_BOARD = gettext_noop("Status belongs to a different board.")
MOVED_MEANWHILE = gettext_noop("The task was changed by someone else in the meantime. Reload and try again.")
NEIGHBOUR_MOVED = gettext_noop(
    "The board changed in the meantime: the task next to the drop position is no longer there."
)


class TaskConflict(Exception):
    """The task (or the column around it) changed since the caller loaded it; ``etag`` is the task's current one."""

    def __init__(self, message, etag=None, stale=False):
        super().__init__(message)
        self.message = message
        self.etag = etag
        # True: the task itself changed (the caller's ETag is stale); False: its column changed.
        self.stale = stale


def etag(task):
    """The task's weak ETag, identical to the one NetBox's REST API sends and checks (``If-Match``)."""
    return ETagMixin._get_etag(task)


def default_status(board):
    """The column a new task lands in when none is given: the first unstarted, else the first open, else any."""
    statuses = TaskStatus.objects.filter(board=board).order_by("weight", "name", "pk")
    return (
        statuses.filter(group=TaskStatusGroupChoices.UNSTARTED).first()
        or statuses.exclude(group__in=TaskStatusGroupChoices.CLOSED).first()
        or statuses.first()
    )


def _advisory_key(source, external_id):
    digest = hashlib.sha256(f"netbox_planning.task\0{source}\0{external_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def lock_source_key(source, external_id):
    """Take the advisory lock for the pair until the current transaction ends. Call inside transaction.atomic()."""
    connection = connections[router.db_for_write(Task)]
    if connection.vendor != "postgresql":  # NetBox supports PostgreSQL only; kept for safety
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_advisory_key(source, external_id)])


def _can(user, action, task_id):
    return Task.objects.restrict(user, action).filter(pk=task_id).exists()


def _active(user):
    return user is not None and getattr(user, "is_authenticated", False) and getattr(user, "is_active", False)


def bottom_weight(status_id, exclude_pk=None):
    current = Task.objects.filter(status_id=status_id).exclude(pk=exclude_pk).aggregate(m=Max("weight"))["m"]
    return (current or 0) + WEIGHT_STEP


def _renumber(status_id, exclude_pk):
    """
    Spread the weights of a column again (steps of WEIGHT_STEP, same order: weight, then pk). Every task of the
    column is renumbered, visible to the caller or not, so the relative order of hidden and filtered-out tasks is
    preserved. Only ``weight`` changes, in one UPDATE: renumbering is an ordering adjustment, not an edit of those
    tasks, so it is neither change-logged nor does it touch ``last_updated`` (their ETags stay valid).
    """
    ids = list(
        Task.objects.filter(status_id=status_id)
        .exclude(pk=exclude_pk)
        .order_by("weight", "pk")
        .values_list("pk", flat=True)
    )
    if ids:
        Task.objects.filter(pk__in=ids).update(
            weight=Case(*[When(pk=pk, then=Value((n + 1) * WEIGHT_STEP)) for n, pk in enumerate(ids)])
        )


def _neighbours(column, anchor, below):
    """The weights around the drop position: directly after ``anchor`` (below=False) or before it."""
    if below:  # anchor is the task below the drop position
        lower = (
            column.filter(Q(weight__lt=anchor.weight) | Q(weight=anchor.weight, pk__lt=anchor.pk))
            .order_by("-weight", "-pk")
            .first()
        )
        return (lower.weight if lower else 0), anchor.weight
    upper = (
        column.filter(Q(weight__gt=anchor.weight) | Q(weight=anchor.weight, pk__gt=anchor.pk))
        .order_by("weight", "pk")
        .first()
    )
    return anchor.weight, (upper.weight if upper else None)


def neighbour(user, task, direction):
    """The visible task directly above (``direction="up"``) or below (``"down"``) ``task`` in its column, or None."""
    column = Task.objects.restrict(user, "view").filter(status_id=task.status_id).exclude(pk=task.pk)
    if direction == "up":
        before = Q(weight__lt=task.weight) | Q(weight=task.weight, pk__lt=task.pk)
        return column.filter(before).order_by("-weight", "-pk").first()
    after = Q(weight__gt=task.weight) | Q(weight=task.weight, pk__gt=task.pk)
    return column.filter(after).order_by("weight", "pk").first()


def move(user, task, status, *, before=None, after=None, expected_etag=None):
    """
    Move ``task`` to the column ``status`` (on the same board) and place it directly after the task ``after``, or
    directly before the task ``before``, or at the bottom of the column when neither is given. ``before``/``after``
    are the visible neighbours at the drop position (IDs); tasks the caller cannot see or that a board filter hides
    keep their relative order. Returns the saved task.

    Raises Task.DoesNotExist (task not visible), ValidationError (status missing, not visible or of another
    board), PermissionDenied (no change permission, before or after the move: constraints included) and
    TaskConflict (``expected_etag`` does not match, or a neighbour is no longer in that column). Nothing is
    written unless the move succeeds; the moved task's change is change-logged under the caller (within a request,
    by NetBox's change logging).
    """
    if not _active(user):
        raise PermissionDenied(_(NOT_ALLOWED_TO_MOVE))
    task_id = task.pk if isinstance(task, Task) else int(task)
    status_id = status.pk if isinstance(status, TaskStatus) else int(status)
    with transaction.atomic(using=router.db_for_write(Task)):
        # Lock order: the source and the target column (both, in primary-key order, FOR NO KEY UPDATE so that a
        # concurrent save of a task that merely points at the column is not blocked by its foreign-key share
        # lock), then the task. Two moves between the same columns queue on the columns, whatever their
        # direction, so renumbering can never wait for rows another move holds.
        source_id = Task.objects.filter(pk=task_id).values_list("status_id", flat=True).first()
        if source_id is None:
            raise Task.DoesNotExist()
        list(
            TaskStatus.objects.select_for_update(of=("self",), no_key=True)
            .filter(pk__in={source_id, status_id})
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        target = TaskStatus.objects.restrict(user, "view").filter(pk=status_id).first()
        if target is None:
            raise ValidationError({"status": _("Select a valid status.")})
        locked = Task.objects.restrict(user, "view").select_for_update(of=("self",)).filter(pk=task_id).first()
        if locked is None:
            raise Task.DoesNotExist()
        if locked.status_id != source_id:  # moved by someone else between reading the column and locking the task
            raise TaskConflict(_(MOVED_MEANWHILE), etag(locked), stale=True)
        if not _can(user, "change", task_id):
            raise PermissionDenied(_(NOT_ALLOWED_TO_MOVE))
        expected = [expected_etag] if isinstance(expected_etag, str) else list(expected_etag or [])
        if expected and etag(locked) not in expected:
            raise TaskConflict(_(MOVED_MEANWHILE), etag(locked), stale=True)
        if target.board_id != locked.board_id:
            raise ValidationError({"status": _(OTHER_BOARD)})

        column = Task.objects.filter(status_id=target.pk).exclude(pk=task_id)
        visible = Task.objects.restrict(user, "view").filter(status_id=target.pk).exclude(pk=task_id)
        anchors = {}
        for name, value in (("after", after), ("before", before)):
            if value in (None, ""):
                continue
            anchor = visible.filter(pk=int(value)).first()
            if anchor is None:
                raise TaskConflict(_(NEIGHBOUR_MOVED), etag(locked))
            anchors[name] = anchor
        if "after" in anchors and "before" in anchors:
            a, b = anchors["after"], anchors["before"]
            if (a.weight, a.pk) >= (b.weight, b.pk):
                raise TaskConflict(_(NEIGHBOUR_MOVED), etag(locked))

        def bounds():
            if "after" in anchors:
                return _neighbours(column, anchors["after"], below=False)
            if "before" in anchors:
                return _neighbours(column, anchors["before"], below=True)
            top = column.aggregate(m=Max("weight"))["m"]
            return (top or 0), None

        lower, upper = bounds()
        if locked.status_id == target.pk and lower < locked.weight and (upper is None or locked.weight < upper):
            return locked  # already there: nothing to save, nothing to log
        if upper is not None and upper - lower < 2:
            _renumber(target.pk, task_id)
            for anchor in anchors.values():
                anchor.refresh_from_db(fields=["weight"])
            lower, upper = bounds()
        weight = lower + WEIGHT_STEP if upper is None else (lower + upper) // 2

        locked.snapshot()
        locked.status = target
        locked.weight = weight
        locked.full_clean()
        locked.save()
        if not _can(user, "change", task_id):
            # The move would take the task out of what the caller may change (e.g. a status constraint).
            raise PermissionDenied(_(NOT_ALLOWED_TO_MOVE))
    return locked


def quick_add(user, board, status, title):
    """
    Create a task from a title at the bottom of a column (kanban quick-add). The board and status must be visible
    to the user and the status must belong to the board; the new task must satisfy the user's ``add`` constraints.
    Raises PermissionDenied, ValidationError (field errors) or Board.DoesNotExist. Returns the task.
    """
    if not _active(user) or not user.has_perm("netbox_planning.add_task"):
        raise PermissionDenied(_(NOT_ALLOWED_TO_ADD))
    board_id = board.pk if isinstance(board, Board) else int(board)
    board = Board.objects.restrict(user, "view").filter(pk=board_id).first()
    if board is None:
        raise Board.DoesNotExist()
    try:
        status_id = status.pk if isinstance(status, TaskStatus) else int(status)
    except (TypeError, ValueError):
        raise ValidationError({"status": _("Select a valid status.")}) from None
    status = TaskStatus.objects.restrict(user, "view").filter(pk=status_id).first()
    if status is None:
        raise ValidationError({"status": _("Select a valid status.")})
    if status.board_id != board.pk:
        raise ValidationError({"status": _(OTHER_BOARD)})
    title = (title or "").strip()
    if not title:
        raise ValidationError({"title": _("Enter a title.")})
    with transaction.atomic(using=router.db_for_write(Task)):
        task = Task(board=board, status=status, title=title, created_by=user)
        task.full_clean()
        task.save()
        if not Task.objects.restrict(user, "add").filter(pk=task.pk).exists():
            raise PermissionDenied(_(NOT_ALLOWED_TO_ADD))
    return task


def update_fields(user, task, build_form, *, expected_etag=None):
    """
    Save one group of a task's fields from a drawer form (the one place that does it). ``build_form(instance)``
    returns the bound form for the locked instance. The task is locked, checked against ``expected_etag`` and
    snapshotted *before* the form touches it (a ModelForm writes the new values into its instance while
    validating), so the change log gets the true pre-change state. Returns ``(task, form)``: when the form is not
    valid nothing was written and ``form.errors`` says why. Raises Task.DoesNotExist, PermissionDenied (also when
    the saved task is no longer one the caller may change) and TaskConflict.
    """
    if not _active(user):
        raise PermissionDenied(_(NOT_ALLOWED_TO_CHANGE))
    task_id = task.pk if isinstance(task, Task) else int(task)
    with transaction.atomic(using=router.db_for_write(Task)):
        locked = Task.objects.restrict(user, "view").select_for_update(of=("self",)).filter(pk=task_id).first()
        if locked is None:
            raise Task.DoesNotExist()
        if not _can(user, "change", task_id):
            raise PermissionDenied(_(NOT_ALLOWED_TO_CHANGE))
        if expected_etag and expected_etag != etag(locked):
            raise TaskConflict(_(MOVED_MEANWHILE), etag(locked), stale=True)
        locked.snapshot()
        form = build_form(locked)
        if not form.is_valid():
            return locked, form
        locked = form.save()
        if not _can(user, "change", task_id):
            raise PermissionDenied(_(NOT_ALLOWED_TO_CHANGE))
    return locked, form
