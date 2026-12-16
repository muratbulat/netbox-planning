import datetime

from django.contrib.contenttypes.models import ContentType
from django.db.models import DateTimeField, Exists, ExpressionWrapper, F, OuterRef, Q
from django.db.models.functions import Coalesce
from utilities.querysets import RestrictedQuerySet

from .choices import MaintenanceStatusChoices, TaskStatusGroupChoices

__all__ = (
    "BoardScopedQuerySet",
    "MaintenanceImpactQuerySet",
    "MaintenanceWindowQuerySet",
    "TaskObjectQuerySet",
    "TaskQuerySet",
    "TaskReferenceQuerySet",
    "TaskStatusQuerySet",
    "parent_scope",
    "unrestricted",
)

#: Display length of a window without an end or ETR (DATA_MODEL 4.8 ``effective_end``).
DEFAULT_WINDOW_LENGTH = datetime.timedelta(hours=1)


def _superuser(user):
    return user is not None and getattr(user, "is_active", False) and getattr(user, "is_superuser", False)


def unrestricted(user, model, action):
    """
    True if ``model.objects.restrict(user, action)`` would return every row: a superuser, an exempt view permission,
    or a grant without constraints. Reads only NetBox's per-user permission cache (no query once it is filled).
    """
    from utilities.permissions import get_permission_for_model, permission_is_exempt

    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_superuser:
        return True
    permission = get_permission_for_model(model, action)
    if permission_is_exempt(permission):
        return True
    if permission not in user.get_all_permissions():
        return False
    return any(not constraint for constraint in user._object_perm_cache.get(permission, ()))


def parent_scope(queryset, user, lookup, parent, parent_action="view", nullable=False, ancestors=()):
    """
    Narrow ``queryset`` to rows whose parent (``lookup``, e.g. "board" or "task") is in
    ``parent.objects.restrict(user, parent_action)`` (SECURITY_AND_PERMISSIONS 1.4). A subquery, so the rule is applied
    by the database before pagination, counts and prefetches, with no per-row permission check. Superusers keep
    their native unrestricted access; ``nullable`` keeps rows without a parent (template statuses) under their own
    native permission. The parent rule only ever removes rows: it never grants an action.
    """
    # The shortcut must hold for the whole chain: Task.restrict() also scopes tasks to their boards, so a child of a
    # task skips the filter only when neither the task permission nor the board view permission has constraints.
    if unrestricted(user, parent, parent_action) and all(unrestricted(user, *ancestor) for ancestor in ancestors):
        return queryset
    allowed = Q(**{f"{lookup}__in": parent.objects.restrict(user, parent_action).values("pk")})
    if nullable:
        allowed |= Q(**{f"{lookup}__isnull": True})
    return queryset.filter(allowed)


class BoardScopedQuerySet(RestrictedQuerySet):
    """
    Board-owned rows (statuses, milestones): the native permission for the action AND view on the parent board, so a
    direct permission on the child never reaches a board the user may not view.
    """

    board_nullable = False

    def restrict(self, user, action="view"):
        from .models import Board

        return parent_scope(super().restrict(user, action), user, "board", Board, nullable=self.board_nullable)


class TaskStatusQuerySet(BoardScopedQuerySet):
    """Template statuses (no board) are governed by the native status permission alone."""

    board_nullable = True


class TaskQuerySet(BoardScopedQuerySet):
    def open(self):
        """Tasks whose status is not in a closed group."""
        return self.exclude(status__group__in=TaskStatusGroupChoices.CLOSED)

    def closed(self):
        return self.filter(status__group__in=TaskStatusGroupChoices.CLOSED)

    def for_user(self, user):
        """
        "My work": tasks assigned to the user, or queued on
        one of the user's teams with nobody assigned yet.
        """
        if user is None or not user.is_authenticated:
            return self.none()
        team_ids = list(user.groups.values_list("pk", flat=True))
        # EXISTS instead of LEFT JOIN + DISTINCT: a task has one row per assignee, so there are no duplicates, and the
        # result can be filtered, ordered and aggregated without wrapping it in pk__in (see services.my_work).
        through = self.model.assignees.through.objects.filter(task_id=OuterRef("pk"))
        query = Q(Exists(through.filter(user_id=user.pk)))
        if team_ids:
            query |= Q(~Exists(through), team_id__in=team_ids)
        return self.filter(query)

    def overdue(self, today, now_time=None):
        """
        Open tasks past due. A date-only task due today is not overdue; a task due today with a
        due time is overdue once that time has passed.
        """
        query = Q(due_date__lt=today)
        if now_time is not None:
            query |= Q(due_date=today, due_time__isnull=False, due_time__lte=now_time)
        return self.open().filter(query)

    def scheduled(self):
        """Tasks with a start date or a due date (undated tasks never appear on the calendar)."""
        return self.filter(Q(start_date__isnull=False) | Q(due_date__isnull=False))

    def in_range(self, start, end):
        """
        Tasks whose scheduled span overlaps the half-open date range [start, end).
        The span runs from the start date to the due date, both inclusive; a task with
        only one of the two dates occupies that single day.
        """
        span_start = Coalesce("start_date", "due_date")
        span_end = Coalesce("due_date", "start_date")
        return (
            self.scheduled()
            .annotate(_span_start=span_start, _span_end=span_end)
            .filter(_span_start__lt=end, _span_end__gte=start)
        )


class VisibleTargetQuerySet(RestrictedQuerySet):
    """
    Rows pointing at a generic target (object_type/object_id) are only visible together with
    their target: restrict() additionally drops rows whose target the user may not view.
    """

    def restrict(self, user, action="view"):
        queryset = super().restrict(user, action)
        if user is not None and user.is_active and user.is_superuser:
            return queryset
        if action == "add":
            # The target filter is built from the target types present when restrict() is called. NetBox restricts
            # a view's queryset before the new row is saved, so the first row of a type would fail its post-save
            # "add" check. Every add path (forms, serializers, services) refuses a target the user cannot view
            # before saving, so the "add" check needs only the constraints on the row itself.
            return queryset
        return queryset.filter(self.visible_targets_q(user))

    def visible_targets_q(self, user):
        type_ids = self.model.objects.values_list("object_type_id", flat=True).distinct().order_by()
        query = Q(pk__in=[])
        for content_type in ContentType.objects.filter(pk__in=list(type_ids)):
            model = content_type.model_class()
            if model is None or not hasattr(model.objects, "restrict"):
                continue
            visible = model.objects.restrict(user, "view").values("pk")
            query |= Q(object_type=content_type, object_id__in=visible)
        return query


class TaskScopedMixin:
    """
    Task-owned rows (links, references): the native permission for the action AND the parent task, itself scoped to
    its board. Seeing a row needs view on the task; adding, changing or deleting one needs change on the task, so a
    view-only user cannot attach or remove links or references (SECURITY_AND_PERMISSIONS 1.4).
    """

    def restrict(self, user, action="view"):
        from .models import Board, Task

        queryset = super().restrict(user, action)
        parent_action = "view" if action == "view" else "change"
        return parent_scope(queryset, user, "task", Task, parent_action, ancestors=((Board, "view"),))


class TaskObjectQuerySet(TaskScopedMixin, VisibleTargetQuerySet):
    """
    Links are only visible together with their target and their task. Every NetBox code path (list, detail, edit,
    bulk, export, REST API, related-object counts, table panels) filters through restrict(), so no
    path can disclose that a hidden object exists or is linked to a task.
    """


class TaskReferenceQuerySet(TaskScopedMixin, RestrictedQuerySet):
    """External references are visible with their task, and changed only by those who may change the task."""


class MaintenanceImpactQuerySet(VisibleTargetQuerySet):
    """Impacts are only visible together with their target object (as task links)."""


class MaintenanceWindowQuerySet(RestrictedQuerySet):
    def open(self):
        return self.exclude(status__in=MaintenanceStatusChoices.CLOSED)

    def with_effective_end(self):
        """Annotate ``_effective_end`` = ends_at, else ETR, else starts_at + 1 hour (DATA_MODEL 4.8)."""
        fallback = ExpressionWrapper(F("starts_at") + DEFAULT_WINDOW_LENGTH, output_field=DateTimeField())
        return self.annotate(_effective_end=Coalesce("ends_at", "etr", fallback))

    def overlapping(self, start, end):
        """
        Windows whose span [starts_at, effective end) overlaps the half-open range [start, end). A
        zero-length window (ends_at == starts_at) counts at its start instant.
        """
        return self.with_effective_end().filter(
            Q(_effective_end__gt=start) | Q(starts_at__gte=start), starts_at__lt=end
        )


class PlannedChangeQuerySet(VisibleTargetQuerySet):
    """
    A planned change is visible with its task and its target (SECURITY_AND_PERMISSIONS T6): restrict() also drops
    changes whose task the user may not view, and updates whose target the user may not view. A ``create``
    change has no target until applied; it is then visible like an update of the created object (its
    ``created_object_id``).
    """

    def restrict(self, user, action="view"):
        from .models import Board, Task

        queryset = RestrictedQuerySet.restrict(self, user, action)
        if _superuser(user):
            return queryset
        # The task (and through it the board) bounds every action, "add" included: a subquery, so it holds for the
        # post-save check of a new change as well.
        queryset = parent_scope(queryset, user, "task", Task, ancestors=((Board, "view"),))
        if action == "add":
            return queryset  # every add path checks the target before saving (see VisibleTargetQuerySet)
        unapplied_create = Q(object_id__isnull=True, created_object_id__isnull=True)
        return queryset.filter(unapplied_create | self.visible_targets_q(user))

    def visible_targets_q(self, user):
        """
        As for links, plus changes whose target was deleted: history stays visible (it reveals no object). The
        target is ``object_id`` for an update and ``created_object_id`` for an applied create (DATA_MODEL 4.10).
        """
        type_ids = self.model.objects.values_list("object_type_id", flat=True).distinct().order_by()
        query = Q(pk__in=[])
        for content_type in ContentType.objects.filter(pk__in=list(type_ids)):
            model = content_type.model_class()
            if model is None or not hasattr(model.objects, "restrict"):
                continue
            visible = model.objects.restrict(user, "view").values("pk")
            existing = model.objects.values("pk")
            for name in ("object_id", "created_object_id"):
                shown = Q(**{f"{name}__in": visible}) | ~Q(**{f"{name}__in": existing})
                query |= Q(object_type=content_type, **{f"{name}__isnull": False}) & shown
        return query
