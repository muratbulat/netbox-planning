import django_filters
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from netbox.filtersets import ChangeLoggedModelFilterSet, NetBoxModelFilterSet, PrimaryModelFilterSet
from tenancy.models import Tenant
from users.models import Group, User
from utilities.filters import ContentTypeFilter
from utilities.filtersets import register_filterset

from .choices import TaskPriorityChoices, TaskReferenceSchemeChoices, TaskStatusGroupChoices
from .models import Board, Milestone, Task, TaskObject, TaskReference, TaskStatus

__all__ = (
    "BoardFilterSet",
    "MilestoneFilterSet",
    "TaskFilterSet",
    "TaskObjectFilterSet",
    "TaskReferenceFilterSet",
    "TaskStatusFilterSet",
)


class BoardChildFilterMixin(django_filters.FilterSet):
    board_id = django_filters.ModelMultipleChoiceFilter(queryset=Board.objects.all(), label=_("Board (ID)"))
    board = django_filters.ModelMultipleChoiceFilter(
        field_name="board__slug", queryset=Board.objects.all(), to_field_name="slug", label=_("Board (slug)")
    )


@register_filterset
class BoardFilterSet(PrimaryModelFilterSet):
    tenant_id = django_filters.ModelMultipleChoiceFilter(queryset=Tenant.objects.all(), label=_("Tenant (ID)"))
    tenant = django_filters.ModelMultipleChoiceFilter(
        field_name="tenant__slug", queryset=Tenant.objects.all(), to_field_name="slug", label=_("Tenant (slug)")
    )

    class Meta:
        model = Board
        fields = ("id", "name", "slug", "description")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value)
            | Q(slug__icontains=value)
            | Q(description__icontains=value)
            | Q(comments__icontains=value)
        )


@register_filterset
class TaskStatusFilterSet(BoardChildFilterMixin, NetBoxModelFilterSet):
    group = django_filters.MultipleChoiceFilter(choices=TaskStatusGroupChoices)
    is_template = django_filters.BooleanFilter(
        field_name="board", lookup_expr="isnull", label=_("Default status (no board)")
    )

    class Meta:
        model = TaskStatus
        fields = ("id", "name", "color", "weight", "description")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class MilestoneFilterSet(BoardChildFilterMixin, NetBoxModelFilterSet):
    class Meta:
        model = Milestone
        fields = ("id", "name", "due_date", "color", "weight", "description")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))


@register_filterset
class TaskFilterSet(BoardChildFilterMixin, NetBoxModelFilterSet):
    status_id = django_filters.ModelMultipleChoiceFilter(queryset=TaskStatus.objects.all(), label=_("Status (ID)"))
    status_group = django_filters.MultipleChoiceFilter(
        field_name="status__group", choices=TaskStatusGroupChoices, label=_("Status group")
    )
    is_open = django_filters.BooleanFilter(method="filter_is_open", label=_("Open"))
    priority = django_filters.MultipleChoiceFilter(choices=TaskPriorityChoices)
    milestone_id = django_filters.ModelMultipleChoiceFilter(queryset=Milestone.objects.all(), label=_("Milestone (ID)"))
    assignee_id = django_filters.ModelMultipleChoiceFilter(
        field_name="assignees", queryset=User.objects.all(), label=_("Assignee (ID)")
    )
    assignee = django_filters.ModelMultipleChoiceFilter(
        field_name="assignees__username",
        queryset=User.objects.all(),
        to_field_name="username",
        label=_("Assignee (username)"),
    )
    unassigned = django_filters.BooleanFilter(field_name="assignees", lookup_expr="isnull", label=_("Unassigned"))
    team_id = django_filters.ModelMultipleChoiceFilter(queryset=Group.objects.all(), label=_("Team (ID)"))
    tenant_id = django_filters.ModelMultipleChoiceFilter(
        field_name="board__tenant", queryset=Tenant.objects.all(), label=_("Tenant (ID)")
    )
    due_before = django_filters.DateFilter(field_name="due_date", lookup_expr="lte", label=_("Due on or before"))
    due_after = django_filters.DateFilter(field_name="due_date", lookup_expr="gte", label=_("Due on or after"))
    has_due_date = django_filters.BooleanFilter(
        field_name="due_date", lookup_expr="isnull", exclude=True, label=_("Has due date")
    )
    source = django_filters.CharFilter(label=_("Source"))

    class Meta:
        model = Task
        fields = (
            "id",
            "title",
            "priority",
            "start_date",
            "due_date",
            "weight",
            "external_id",
            "closed_at",
        )

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(title__icontains=value) | Q(description__icontains=value) | Q(external_id__iexact=value.strip())
        )

    def filter_is_open(self, queryset, name, value):
        if value is None:
            return queryset
        return queryset.open() if value else queryset.closed()


@register_filterset
class TaskObjectFilterSet(ChangeLoggedModelFilterSet):
    task_id = django_filters.ModelMultipleChoiceFilter(queryset=Task.objects.all(), label=_("Task (ID)"))
    board_id = django_filters.ModelMultipleChoiceFilter(
        field_name="task__board", queryset=Board.objects.all(), label=_("Board (ID)")
    )
    object_type = ContentTypeFilter()
    object_type_id = django_filters.ModelMultipleChoiceFilter(
        queryset=ContentType.objects.all(), label=_("Object type (ID)")
    )

    class Meta:
        model = TaskObject
        fields = ("id", "object_id", "note")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(note__icontains=value) | Q(task__title__icontains=value))


@register_filterset
class TaskReferenceFilterSet(ChangeLoggedModelFilterSet):
    task_id = django_filters.ModelMultipleChoiceFilter(queryset=Task.objects.all(), label=_("Task (ID)"))
    board_id = django_filters.ModelMultipleChoiceFilter(
        field_name="task__board", queryset=Board.objects.all(), label=_("Board (ID)")
    )
    scheme = django_filters.MultipleChoiceFilter(choices=TaskReferenceSchemeChoices)

    class Meta:
        model = TaskReference
        fields = ("id", "identifier", "link", "note")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(identifier__icontains=value) | Q(note__icontains=value) | Q(task__title__icontains=value)
        )
