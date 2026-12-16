import django_filters
from circuits.models import Provider
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils.translation import gettext_lazy as _
from netbox.filtersets import ChangeLoggedModelFilterSet, NetBoxModelFilterSet, PrimaryModelFilterSet
from tenancy.models import Tenant
from users.models import User
from utilities.filters import ContentTypeFilter, MultiValueCharFilter, MultiValueNumberFilter
from utilities.filtersets import register_filterset

from .choices import (
    ImpactLevelChoices,
    MaintenanceKindChoices,
    MaintenanceStatusChoices,
    PlannedChangeKindChoices,
    PlannedChangeStateChoices,
    TaskPriorityChoices,
    TaskReferenceSchemeChoices,
    TaskStatusGroupChoices,
    WorkspaceChoices,
)
from .models import (
    Board,
    MaintenanceImpact,
    MaintenanceWindow,
    Milestone,
    PlannedChange,
    Task,
    TaskObject,
    TaskReference,
    TaskStatus,
)

__all__ = (
    "BoardFilterSet",
    "MaintenanceImpactFilterSet",
    "MaintenanceWindowFilterSet",
    "PlannedChangeFilterSet",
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


def filter_workspace(queryset, value, prefix=""):
    """Boards or tasks whose board's owner is of one of the workspace kinds in ``value`` (services.workspaces)."""
    from .services import workspaces

    if not value:
        return queryset
    query = Q()
    for kind in value:
        query |= workspaces.board_filter(kind, prefix)
    return queryset.filter(query)


@register_filterset
class BoardFilterSet(PrimaryModelFilterSet):
    workspace = django_filters.MultipleChoiceFilter(
        choices=WorkspaceChoices, method="filter_workspace", label=_("Workspace")
    )
    tenant_id = django_filters.ModelMultipleChoiceFilter(queryset=Tenant.objects.all(), label=_("Tenant (ID)"))
    tenant = django_filters.ModelMultipleChoiceFilter(
        field_name="tenant__slug", queryset=Tenant.objects.all(), to_field_name="slug", label=_("Tenant (slug)")
    )

    class Meta:
        model = Board
        fields = ("id", "name", "slug", "description")

    def filter_workspace(self, queryset, name, value: list[str]):
        return filter_workspace(queryset, value)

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
    workspace = django_filters.MultipleChoiceFilter(
        choices=WorkspaceChoices, method="filter_workspace", label=_("Workspace")
    )
    status_id = django_filters.ModelMultipleChoiceFilter(queryset=TaskStatus.objects.all(), label=_("Status (ID)"))
    status_group = django_filters.MultipleChoiceFilter(
        field_name="status__group", choices=TaskStatusGroupChoices, label=_("Status group")
    )
    is_open = django_filters.BooleanFilter(method="filter_is_open", label=_("Open"))
    priority = django_filters.MultipleChoiceFilter(choices=TaskPriorityChoices)
    milestone_id = django_filters.ModelMultipleChoiceFilter(queryset=Milestone.objects.all(), label=_("Milestone (ID)"))
    maintenance_window_id = django_filters.ModelMultipleChoiceFilter(
        queryset=MaintenanceWindow.objects.all(), label=_("Maintenance window (ID)")
    )
    # Assignee and team filters match only users and groups the requester may view (the requester always): filtering
    # by a hidden user's ID or username must not tell whether that user is assigned to tasks you can see (M7).
    assignee_id = MultiValueNumberFilter(method="filter_assignee_id", label=_("Assignee (ID)"))
    # "me" is the requester's work (TaskQuerySet.for_user: assigned to them, or queued on one of their teams with
    # nobody assigned); other values are usernames of assignees. Several values match any of them.
    assignee = MultiValueCharFilter(method="filter_assignee", label=_("Assignee (username, or “me” for my work)"))
    # Open and past due in the requester's calendar time zone (a task due today with a time is overdue once that
    # time has passed).
    overdue = django_filters.BooleanFilter(method="filter_overdue", label=_("Overdue"))
    unassigned = django_filters.BooleanFilter(field_name="assignees", lookup_expr="isnull", label=_("Unassigned"))
    team_id = MultiValueNumberFilter(method="filter_team_id", label=_("Team (ID)"))
    tenant_id = django_filters.ModelMultipleChoiceFilter(
        field_name="board__tenant", queryset=Tenant.objects.all(), label=_("Tenant (ID)")
    )
    due_before = django_filters.DateFilter(field_name="due_date", lookup_expr="lte", label=_("Due on or before"))
    due_after = django_filters.DateFilter(field_name="due_date", lookup_expr="gte", label=_("Due on or after"))
    has_due_date = django_filters.BooleanFilter(
        field_name="due_date", lookup_expr="isnull", exclude=True, label=_("Has due date")
    )
    source = django_filters.CharFilter(label=_("Source"))
    # Permission-aware: only links and references the requester may view count (filter_linked, filter_reference).
    object_type = ContentTypeFilter(method="filter_linked", label=_("Linked object type"))
    object_id = django_filters.NumberFilter(method="filter_linked", label=_("Linked object ID"))
    reference = django_filters.CharFilter(method="filter_reference", label=_("Reference"))
    reference_scheme = django_filters.MultipleChoiceFilter(
        field_name="references__scheme",  # for the OpenAPI type; filtering is done by filter_reference
        method="filter_reference",
        choices=TaskReferenceSchemeChoices,
        label=_("Reference scheme"),
    )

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

    def filter_workspace(self, queryset, name, value: list[str]):
        return filter_workspace(queryset, value, "board__")

    def _user(self):
        return getattr(self.request, "user", None)

    def _visible_users(self):
        from .services.visibility import visible_user_ids

        user = self._user()
        return user, (lambda ids: visible_user_ids(user, ids))

    def filter_assignee_id(self, queryset, name, value):
        ids = {int(v) for v in value or () if str(v).isdigit()}
        if not ids:
            return queryset
        _user, visible = self._visible_users()
        return queryset.filter(assignees__in=visible(ids)).distinct()

    def filter_team_id(self, queryset, name, value):
        from .services.visibility import visible_group_ids

        ids = {int(v) for v in value or () if str(v).isdigit()}
        if not ids:
            return queryset
        user = self._user()
        visible = visible_group_ids(user, ids)
        if user is not None and user.is_authenticated:  # your own teams always count
            visible |= ids & set(user.groups.values_list("pk", flat=True))
        return queryset.filter(team_id__in=visible)

    def filter_assignee(self, queryset, name, value):
        values = {item.strip() for item in value or () if item and item.strip()}
        if not values:
            return queryset
        user = self._user()
        usernames = values - {"me"}
        visible_names = set()
        if usernames and user is not None and user.is_authenticated:
            visible_names = set(
                User.objects.restrict(user, "view").filter(username__in=usernames).values_list("username", flat=True)
            )
            if user.username in usernames:
                visible_names.add(user.username)
        query = Q(pk__in=Task.objects.filter(assignees__username__in=visible_names).values("pk"))
        if "me" in values:
            user = self._user()
            if user is not None and user.is_authenticated:
                query |= Q(pk__in=Task.objects.for_user(user).values("pk"))
        return queryset.filter(query)

    def filter_overdue(self, queryset, name, value):
        if value is None:
            return queryset
        from .services import calendar

        local = calendar.local_now(self._user())
        overdue = Task.objects.overdue(local.date(), local.time()).values("pk")
        return queryset.filter(pk__in=overdue) if value else queryset.exclude(pk__in=overdue)

    def filter_linked(self, queryset, name, value):
        # Tasks linked to an object. Applied once for object_type and object_id together. Only links the
        # requester may view count (TaskObjectQuerySet.restrict also needs view on the target), so the filter
        # cannot confirm that a hidden object is linked. A malformed type gives an empty list.
        if getattr(self, "_linked_done", False):
            return queryset
        self._linked_done = True
        user = self._user()
        if user is None:
            return queryset.none()
        object_type = self.form.cleaned_data.get("object_type")
        object_id = self.form.cleaned_data.get("object_id")
        links = TaskObject.objects.restrict(user, "view")
        if object_type:
            try:
                app_label, model = object_type.lower().split(".")
                links = links.filter(object_type=ContentType.objects.get_by_natural_key(app_label, model))
            except (ValueError, ContentType.DoesNotExist):
                return queryset.none()
        if object_id is not None:
            links = links.filter(object_id=object_id)
        return queryset.filter(pk__in=links.values("task_id"))

    def filter_reference(self, queryset, name, value):
        # Tasks with a reference (identifier, any scheme, case-insensitive) and/or of a scheme. Applied once for
        # both. Only references the requester may view count.
        if getattr(self, "_reference_done", False):
            return queryset
        self._reference_done = True
        user = self._user()
        if user is None:
            return queryset.none()
        identifier = (self.form.cleaned_data.get("reference") or "").strip()
        schemes = self.form.cleaned_data.get("reference_scheme")
        if not identifier and not schemes:
            return queryset
        references = TaskReference.objects.restrict(user, "view")
        if identifier:
            references = references.filter(identifier__iexact=identifier)
        if schemes:
            references = references.filter(scheme__in=schemes)
        return queryset.filter(pk__in=references.values("task_id"))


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


@register_filterset
class MaintenanceWindowFilterSet(PrimaryModelFilterSet):
    kind = django_filters.MultipleChoiceFilter(choices=MaintenanceKindChoices)
    status = django_filters.MultipleChoiceFilter(choices=MaintenanceStatusChoices)
    open = django_filters.BooleanFilter(method="filter_open", label=_("Open"))
    provider_id = django_filters.ModelMultipleChoiceFilter(queryset=Provider.objects.all(), label=_("Provider (ID)"))
    provider = django_filters.ModelMultipleChoiceFilter(
        field_name="provider__slug", queryset=Provider.objects.all(), to_field_name="slug", label=_("Provider (slug)")
    )
    internal = django_filters.BooleanFilter(field_name="provider", lookup_expr="isnull", label=_("Internal"))
    tenant_id = django_filters.ModelMultipleChoiceFilter(queryset=Tenant.objects.all(), label=_("Tenant (ID)"))
    tenant = django_filters.ModelMultipleChoiceFilter(
        field_name="tenant__slug", queryset=Tenant.objects.all(), to_field_name="slug", label=_("Tenant (slug)")
    )
    object_type = ContentTypeFilter(method="filter_impacted", label=_("Impacted object type"))
    object_id = django_filters.NumberFilter(method="filter_impacted", label=_("Impacted object ID"))
    active_at = django_filters.IsoDateTimeFilter(method="filter_active_at", label=_("Active at"))

    class Meta:
        model = MaintenanceWindow
        fields = ("id", "name", "starts_at", "ends_at", "etr", "external_ref", "change_freeze", "description")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value)
            | Q(external_ref__icontains=value)
            | Q(description__icontains=value)
            | Q(comments__icontains=value)
        )

    def filter_open(self, queryset, name, value):
        if value is None:
            return queryset
        return queryset.open() if value else queryset.exclude(pk__in=queryset.open().values("pk"))

    def filter_active_at(self, queryset, name, value):
        if not value:
            return queryset
        return queryset.with_effective_end().filter(starts_at__lte=value, _effective_end__gt=value)

    def filter_impacted(self, queryset, name, value):
        # Applied once for object_type and object_id together. Only impacts the requester may view count,
        # so the filter cannot confirm that a window impacts a hidden object.
        if getattr(self, "_impacted_done", False):
            return queryset
        self._impacted_done = True
        object_type = self.form.cleaned_data.get("object_type")
        object_id = self.form.cleaned_data.get("object_id")
        user = getattr(self.request, "user", None)
        if user is None:
            return queryset.none()
        impacts = MaintenanceImpact.objects.restrict(user, "view")
        if object_type:
            try:
                app_label, model = object_type.lower().split(".")
                impacts = impacts.filter(object_type=ContentType.objects.get_by_natural_key(app_label, model))
            except (ValueError, ContentType.DoesNotExist):
                return queryset.none()
        if object_id is not None:
            impacts = impacts.filter(object_id=object_id)
        return queryset.filter(pk__in=impacts.values("window_id"))


@register_filterset
class MaintenanceImpactFilterSet(ChangeLoggedModelFilterSet):
    window_id = django_filters.ModelMultipleChoiceFilter(
        queryset=MaintenanceWindow.objects.all(), label=_("Window (ID)")
    )
    object_type = ContentTypeFilter()
    object_type_id = django_filters.ModelMultipleChoiceFilter(
        queryset=ContentType.objects.all(), label=_("Object type (ID)")
    )
    level = django_filters.MultipleChoiceFilter(choices=ImpactLevelChoices)

    class Meta:
        model = MaintenanceImpact
        fields = ("id", "object_id", "note")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(note__icontains=value) | Q(window__name__icontains=value))


@register_filterset
class PlannedChangeFilterSet(NetBoxModelFilterSet):
    """
    Planned changes (API_SPECIFICATION 4, UI_UX 6.1). The queryset is already restricted to visible changes;
    related objects are filtered by ID only, and user IDs without validation, so a filter cannot probe for hidden
    tasks, boards or users.
    """

    task_id = MultiValueNumberFilter(field_name="task_id", label=_("Task (ID)"))
    board_id = MultiValueNumberFilter(field_name="task__board_id", label=_("Board (ID)"))
    kind = django_filters.MultipleChoiceFilter(choices=PlannedChangeKindChoices)
    state = django_filters.MultipleChoiceFilter(choices=PlannedChangeStateChoices)
    open = django_filters.BooleanFilter(method="filter_open", label=_("Open"))
    object_type = ContentTypeFilter()
    object_type_id = MultiValueNumberFilter(field_name="object_type_id", label=_("Object type (ID)"))
    created_by_id = MultiValueNumberFilter(field_name="created_by_id", label=_("Planned by (ID)"))
    approved_by_id = MultiValueNumberFilter(field_name="approved_by_id", label=_("Approved by (ID)"))
    applied_by_id = MultiValueNumberFilter(field_name="applied_by_id", label=_("Applied by (ID)"))
    # Date range on the effective date (planned for, else the task's due date; UI_UX 6 "date range"). A change
    # with neither date has no effective date and matches no bound.
    effective_date_after = django_filters.DateFilter(
        method="filter_effective_date", label=_("Effective date from"), lookup_expr="gte"
    )
    effective_date_before = django_filters.DateFilter(
        method="filter_effective_date", label=_("Effective date until"), lookup_expr="lte"
    )

    class Meta:
        model = PlannedChange
        fields = ("id", "object_id", "planned_for", "note", "request_id", "created_object_id")

    def filter_effective_date(self, queryset, name, value):
        if value is None:
            return queryset
        lookup = "gte" if name == "effective_date_after" else "lte"
        return queryset.annotate(_effective_date=Coalesce("planned_for", "task__due_date")).filter(
            **{f"_effective_date__{lookup}": value}
        )

    def filter_open(self, queryset, name, value):
        if value is None:
            return queryset
        if value:
            return queryset.filter(state__in=PlannedChangeStateChoices.OPEN)
        return queryset.exclude(state__in=PlannedChangeStateChoices.OPEN)

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(note__icontains=value) | Q(task__title__icontains=value))
