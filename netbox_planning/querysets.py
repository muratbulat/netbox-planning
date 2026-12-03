from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.db.models.functions import Coalesce
from utilities.querysets import RestrictedQuerySet

from .choices import TaskStatusGroupChoices

__all__ = ("TaskObjectQuerySet", "TaskQuerySet")


class TaskQuerySet(RestrictedQuerySet):
    def open(self):
        """Tasks whose status is not in a closed group."""
        return self.exclude(status__group__in=TaskStatusGroupChoices.CLOSED)

    def closed(self):
        return self.filter(status__group__in=TaskStatusGroupChoices.CLOSED)

    def for_user(self, user):
        """
        "My work" (Danbyte planning/viewsets.py _mine_q): tasks assigned to the user, or queued on
        one of the user's teams with nobody assigned yet.
        """
        if user is None or not user.is_authenticated:
            return self.none()
        team_ids = list(user.groups.values_list("pk", flat=True))
        query = Q(assignees=user)
        if team_ids:
            query |= Q(team_id__in=team_ids, assignees__isnull=True)
        return self.filter(query).distinct()

    def overdue(self, today, now_time=None):
        """
        Open tasks past due. A date-only task due today is not overdue; a task due today with a
        due time is overdue once that time has passed (Danbyte viewsets.py:180-187).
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
        Tasks whose scheduled span overlaps the half-open date range [start, end) (Danbyte calendar
        overlap rule). The span runs from the start date to the due date, both inclusive; a task with
        only one of the two dates occupies that single day.
        """
        span_start = Coalesce("start_date", "due_date")
        span_end = Coalesce("due_date", "start_date")
        return (
            self.scheduled()
            .annotate(_span_start=span_start, _span_end=span_end)
            .filter(_span_start__lt=end, _span_end__gte=start)
        )


class TaskObjectQuerySet(RestrictedQuerySet):
    """
    Links are only visible together with their target: restrict() additionally drops links
    whose target object the user may not view. Every NetBox code path (list, detail, edit,
    bulk, export, REST API, related-object counts, table panels) filters through restrict(),
    so no path can disclose that a hidden object exists or is linked to a task.
    """

    def restrict(self, user, action="view"):
        queryset = super().restrict(user, action)
        if user is not None and user.is_active and user.is_superuser:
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
