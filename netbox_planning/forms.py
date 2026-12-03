from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from netbox.forms import (
    NetBoxModelBulkEditForm,
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
    PrimaryModelBulkEditForm,
    PrimaryModelFilterSetForm,
    PrimaryModelForm,
    PrimaryModelImportForm,
)
from netbox.forms.mixins import ChangelogMessageMixin
from tenancy.models import Tenant
from users.models import Group, User
from utilities.forms import BOOLEAN_WITH_BLANK_CHOICES, add_blank_choice
from utilities.forms.fields import (
    ColorField,
    CommentField,
    CSVChoiceField,
    CSVModelChoiceField,
    CSVModelMultipleChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    GenericObjectChoiceField,
    SlugField,
    TagFilterField,
)
from utilities.forms.forms import CSVModelForm
from utilities.forms.mixins import GenericObjectFormMixin
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import DatePicker, TimePicker

from .choices import TaskPriorityChoices, TaskReferenceSchemeChoices, TaskStatusGroupChoices
from .models import Board, Milestone, Task, TaskObject, TaskReference, TaskStatus
from .utils.object_types import linkable_object_types
from .utils.permissions import can_view_object

#
# Boards
#


class BoardForm(PrimaryModelForm):
    slug = SlugField()
    tenant = DynamicModelChoiceField(label=_("Tenant"), queryset=Tenant.objects.all(), required=False)

    fieldsets = (FieldSet("name", "slug", "tenant", "description", "tags", name=_("Board")),)

    class Meta:
        model = Board
        fields = ("name", "slug", "tenant", "description", "owner", "comments", "tags")


class BoardImportForm(PrimaryModelImportForm):
    tenant = CSVModelChoiceField(label=_("Tenant"), queryset=Tenant.objects.all(), required=False, to_field_name="name")

    class Meta:
        model = Board
        fields = ("name", "slug", "tenant", "description", "owner", "comments", "tags")


class BoardBulkEditForm(PrimaryModelBulkEditForm):
    tenant = DynamicModelChoiceField(label=_("Tenant"), queryset=Tenant.objects.all(), required=False)

    model = Board
    fieldsets = (FieldSet("tenant", "description"),)
    nullable_fields = ("tenant", "description", "comments")


class BoardFilterForm(PrimaryModelFilterSetForm):
    model = Board
    fieldsets = (FieldSet("q", "filter_id", "tag"), FieldSet("tenant_id", name=_("Tenancy")))
    tenant_id = DynamicModelMultipleChoiceField(queryset=Tenant.objects.all(), required=False, label=_("Tenant"))
    tag = TagFilterField(model)


#
# Statuses
#


class TaskStatusForm(NetBoxModelForm):
    board = DynamicModelChoiceField(
        label=_("Board"),
        queryset=Board.objects.all(),
        required=False,
        help_text=_("Leave empty to create a default status that is copied to new boards."),
    )
    color = ColorField(label=_("Color"))

    fieldsets = (FieldSet("board", "name", "group", "color", "weight", "description", "tags", name=_("Status")),)

    class Meta:
        model = TaskStatus
        fields = ("board", "name", "group", "color", "weight", "description", "tags")


class ModelDefaultsMixin:
    """CSV imports: empty optional columns fall back to the model field defaults."""

    default_fields = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.default_fields:
            if name in self.fields:
                self.fields[name].required = False

    def clean(self):
        cleaned = super().clean()
        for name in self.default_fields:
            if name in self.fields and cleaned.get(name) in (None, ""):
                if self.instance.pk:
                    cleaned[name] = getattr(self.instance, name)
                else:
                    cleaned[name] = self._meta.model._meta.get_field(name).get_default()
        return cleaned


class TaskStatusImportForm(ModelDefaultsMixin, NetBoxModelImportForm):
    default_fields = ("color", "weight")

    board = CSVModelChoiceField(
        label=_("Board"),
        queryset=Board.objects.all(),
        required=False,
        to_field_name="slug",
        help_text=_("Board slug; leave empty for a default status"),
    )
    group = CSVChoiceField(label=_("Semantic group"), choices=TaskStatusGroupChoices)

    class Meta:
        model = TaskStatus
        fields = ("board", "name", "group", "color", "weight", "description", "tags")


class TaskStatusBulkEditForm(NetBoxModelBulkEditForm):
    group = forms.ChoiceField(
        label=_("Semantic group"), choices=add_blank_choice(TaskStatusGroupChoices), required=False
    )
    color = ColorField(label=_("Color"), required=False)
    weight = forms.IntegerField(label=pgettext_lazy("netbox_planning", "Weight"), min_value=0, required=False)
    description = forms.CharField(label=_("Description"), max_length=200, required=False)

    model = TaskStatus
    fieldsets = (FieldSet("group", "color", "weight", "description"),)
    nullable_fields = ("description",)


class TaskStatusFilterForm(NetBoxModelFilterSetForm):
    model = TaskStatus
    fieldsets = (FieldSet("q", "filter_id", "tag"), FieldSet("board_id", "group", "is_template", name=_("Status")))
    board_id = DynamicModelMultipleChoiceField(queryset=Board.objects.all(), required=False, label=_("Board"))
    group = forms.MultipleChoiceField(choices=TaskStatusGroupChoices, required=False, label=_("Semantic group"))
    is_template = forms.NullBooleanField(
        required=False, label=_("Default status"), widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    tag = TagFilterField(model)


#
# Milestones
#


class MilestoneForm(NetBoxModelForm):
    board = DynamicModelChoiceField(label=_("Board"), queryset=Board.objects.all())
    color = ColorField(label=_("Color"), required=False)

    fieldsets = (FieldSet("board", "name", "due_date", "color", "weight", "description", "tags", name=_("Milestone")),)

    class Meta:
        model = Milestone
        fields = ("board", "name", "due_date", "color", "weight", "description", "tags")
        widgets = {"due_date": DatePicker()}


class MilestoneImportForm(ModelDefaultsMixin, NetBoxModelImportForm):
    default_fields = ("weight",)

    board = CSVModelChoiceField(label=_("Board"), queryset=Board.objects.all(), to_field_name="slug")

    class Meta:
        model = Milestone
        fields = ("board", "name", "due_date", "color", "weight", "description", "tags")


class MilestoneBulkEditForm(NetBoxModelBulkEditForm):
    due_date = forms.DateField(label=_("Due date"), required=False, widget=DatePicker())
    color = ColorField(label=_("Color"), required=False)
    weight = forms.IntegerField(label=pgettext_lazy("netbox_planning", "Weight"), min_value=0, required=False)
    description = forms.CharField(label=_("Description"), max_length=200, required=False)

    model = Milestone
    fieldsets = (FieldSet("due_date", "color", "weight", "description"),)
    nullable_fields = ("due_date", "color", "description")


class MilestoneFilterForm(NetBoxModelFilterSetForm):
    model = Milestone
    fieldsets = (FieldSet("q", "filter_id", "tag"), FieldSet("board_id", name=_("Milestone")))
    board_id = DynamicModelMultipleChoiceField(queryset=Board.objects.all(), required=False, label=_("Board"))
    tag = TagFilterField(model)


#
# Tasks
#


class TaskForm(NetBoxModelForm):
    board = DynamicModelChoiceField(label=_("Board"), queryset=Board.objects.all(), selector=True)
    status = DynamicModelChoiceField(
        label=_("Status"), queryset=TaskStatus.objects.all(), query_params={"board_id": "$board"}
    )
    milestone = DynamicModelChoiceField(
        label=_("Milestone"), queryset=Milestone.objects.all(), required=False, query_params={"board_id": "$board"}
    )
    assignees = DynamicModelMultipleChoiceField(label=_("Assignees"), queryset=User.objects.all(), required=False)
    team = DynamicModelChoiceField(label=_("Team"), queryset=Group.objects.all(), required=False)
    description = CommentField(label=_("Description"), required=False)

    fieldsets = (
        FieldSet("board", "title", "status", "priority", "milestone", "tags", name=_("Task")),
        # Fields outside a FieldSet are not rendered by NetBox (M1 browser verification, D1).
        FieldSet("description", name=_("Description")),
        FieldSet("assignees", "team", name=pgettext_lazy("netbox_planning", "Assignment")),
        FieldSet("start_date", "start_time", "due_date", "due_time", name=_("Schedule")),
    )

    class Meta:
        model = Task
        fields = (
            "board",
            "title",
            "status",
            "priority",
            "milestone",
            "assignees",
            "team",
            "start_date",
            "start_time",
            "due_date",
            "due_time",
            "description",
            "tags",
        )
        widgets = {
            "start_date": DatePicker(),
            "due_date": DatePicker(),
            "start_time": TimePicker(),
            "due_time": TimePicker(),
        }


class TaskImportForm(NetBoxModelImportForm):
    board = CSVModelChoiceField(label=_("Board"), queryset=Board.objects.all(), to_field_name="slug")
    status = CSVModelChoiceField(
        label=_("Status"),
        queryset=TaskStatus.objects.all(),
        to_field_name="name",
        help_text=_("Status name on the board"),
    )
    priority = CSVChoiceField(label=_("Priority"), choices=TaskPriorityChoices, required=False)
    milestone = CSVModelChoiceField(
        label=_("Milestone"), queryset=Milestone.objects.all(), to_field_name="name", required=False
    )
    assignees = CSVModelMultipleChoiceField(
        label=_("Assignees"),
        queryset=User.objects.all(),
        to_field_name="username",
        required=False,
        help_text=_("Comma-separated usernames"),
    )
    team = CSVModelChoiceField(label=_("Team"), queryset=Group.objects.all(), to_field_name="name", required=False)

    class Meta:
        model = Task
        fields = (
            "board",
            "title",
            "status",
            "priority",
            "milestone",
            "assignees",
            "team",
            "start_date",
            "start_time",
            "due_date",
            "due_time",
            "description",
            "source",
            "external_id",
            "tags",
        )

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(data, *args, **kwargs)
        # Status and milestone names are unique per board only: scope them to the given board.
        if data and (board_slug := data.get("board")):
            self.fields["status"].queryset = self.fields["status"].queryset.filter(board__slug=board_slug)
            self.fields["milestone"].queryset = self.fields["milestone"].queryset.filter(board__slug=board_slug)


class TaskBulkEditForm(NetBoxModelBulkEditForm):
    board = DynamicModelChoiceField(label=_("Board"), queryset=Board.objects.all(), required=False)
    status = DynamicModelChoiceField(
        label=_("Status"), queryset=TaskStatus.objects.all(), required=False, query_params={"board_id": "$board"}
    )
    priority = forms.ChoiceField(label=_("Priority"), choices=add_blank_choice(TaskPriorityChoices), required=False)
    milestone = DynamicModelChoiceField(
        label=_("Milestone"), queryset=Milestone.objects.all(), required=False, query_params={"board_id": "$board"}
    )
    team = DynamicModelChoiceField(label=_("Team"), queryset=Group.objects.all(), required=False)
    add_assignees = DynamicModelMultipleChoiceField(
        label=_("Add assignees"), queryset=User.objects.all(), required=False
    )
    remove_assignees = DynamicModelMultipleChoiceField(
        label=_("Remove assignees"), queryset=User.objects.all(), required=False
    )
    start_date = forms.DateField(label=_("Start date"), required=False, widget=DatePicker())
    due_date = forms.DateField(label=_("Due date"), required=False, widget=DatePicker())

    model = Task
    fieldsets = (
        FieldSet("board", "status", "priority", "milestone", name=_("Task")),
        FieldSet("team", "add_assignees", "remove_assignees", name=pgettext_lazy("netbox_planning", "Assignment")),
        FieldSet("start_date", "due_date", name=_("Schedule")),
    )
    nullable_fields = ("milestone", "team", "start_date", "due_date")


class TaskFilterForm(NetBoxModelFilterSetForm):
    model = Task
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("board_id", "status_id", "status_group", "is_open", "priority", "milestone_id", name=_("Task")),
        FieldSet("assignee_id", "unassigned", "team_id", name=pgettext_lazy("netbox_planning", "Assignment")),
        FieldSet("due_after", "due_before", "has_due_date", name=_("Schedule")),
        FieldSet("tenant_id", "source", name=_("Other")),
    )
    board_id = DynamicModelMultipleChoiceField(queryset=Board.objects.all(), required=False, label=_("Board"))
    status_id = DynamicModelMultipleChoiceField(
        queryset=TaskStatus.objects.all(), required=False, label=_("Status"), query_params={"board_id": "$board_id"}
    )
    status_group = forms.MultipleChoiceField(choices=TaskStatusGroupChoices, required=False, label=_("Status group"))
    is_open = forms.NullBooleanField(
        required=False, label=_("Open"), widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    priority = forms.MultipleChoiceField(choices=TaskPriorityChoices, required=False, label=_("Priority"))
    milestone_id = DynamicModelMultipleChoiceField(
        queryset=Milestone.objects.all(),
        required=False,
        label=_("Milestone"),
        query_params={"board_id": "$board_id"},
    )
    assignee_id = DynamicModelMultipleChoiceField(queryset=User.objects.all(), required=False, label=_("Assignee"))
    unassigned = forms.NullBooleanField(
        required=False, label=_("Unassigned"), widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    team_id = DynamicModelMultipleChoiceField(queryset=Group.objects.all(), required=False, label=_("Team"))
    due_after = forms.DateField(required=False, label=_("Due on or after"), widget=DatePicker())
    due_before = forms.DateField(required=False, label=_("Due on or before"), widget=DatePicker())
    has_due_date = forms.NullBooleanField(
        required=False, label=_("Has due date"), widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    tenant_id = DynamicModelMultipleChoiceField(queryset=Tenant.objects.all(), required=False, label=_("Tenant"))
    source = forms.CharField(required=False, label=_("Source"))
    tag = TagFilterField(model)


#
# Linked objects
#


class TaskObjectForm(ChangelogMessageMixin, GenericObjectFormMixin, forms.ModelForm):
    task = DynamicModelChoiceField(label=_("Task"), queryset=Task.objects.all(), selector=True)
    object = GenericObjectChoiceField(
        label=_("Object"),
        content_type_queryset=linkable_object_types(),
        required=True,
        selector=True,
        hx_target_id="task-object",
    )

    fieldsets = (FieldSet("task", "object", "note", name=_("Linked object"), html_id="task-object"),)

    class Meta:
        model = TaskObject
        fields = ("task", "note")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The linkable set is evaluated per request (plugin settings, newly installed plugins).
        self.fields["object"].content_type_field.queryset = linkable_object_types()
        if self.instance.pk:
            # Links are immutable apart from the note (delete and re-add to retarget).
            for name in ("task", "object"):
                self.fields[name].disabled = True

    def clean(self):
        super().clean()
        user = getattr(self.instance, "_planning_user", None)
        target = self.cleaned_data.get("object")
        task = self.cleaned_data.get("task")
        if self.instance.pk:
            return self.cleaned_data
        if target is not None:
            # Danbyte wording; also reported for objects that do not exist so nothing is disclosed.
            if user is None or not can_view_object(user, target):
                raise ValidationError({"object": _("You can't link an object you can't view.")})
            self.instance.object = target
        if task is not None and (user is None or not user.has_perm("netbox_planning.change_task", task)):
            raise ValidationError({"task": _("You need permission to change this task to link objects to it.")})
        return self.cleaned_data


class TaskObjectFilterForm(NetBoxModelFilterSetForm):
    model = TaskObject
    fieldsets = (FieldSet("q", "filter_id"), FieldSet("task_id", "board_id", "object_type_id", name=_("Link")))
    task_id = DynamicModelMultipleChoiceField(queryset=Task.objects.all(), required=False, label=_("Task"))
    board_id = DynamicModelMultipleChoiceField(queryset=Board.objects.all(), required=False, label=_("Board"))
    object_type_id = forms.ModelMultipleChoiceField(
        queryset=linkable_object_types(), required=False, label=_("Object type")
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object_type_id"].queryset = linkable_object_types()


#
# References
#


class TaskReferenceForm(ChangelogMessageMixin, forms.ModelForm):
    task = DynamicModelChoiceField(label=_("Task"), queryset=Task.objects.all(), selector=True)

    fieldsets = (FieldSet("task", "scheme", "identifier", "link", "note", name=_("Reference")),)

    class Meta:
        model = TaskReference
        fields = ("task", "scheme", "identifier", "link", "note")


class TaskReferenceImportForm(CSVModelForm):
    task = CSVModelChoiceField(label=_("Task"), queryset=Task.objects.all(), to_field_name="pk")
    scheme = CSVChoiceField(label=_("Scheme"), choices=TaskReferenceSchemeChoices)

    class Meta:
        model = TaskReference
        fields = ("task", "scheme", "identifier", "link", "note")


class TaskReferenceFilterForm(NetBoxModelFilterSetForm):
    model = TaskReference
    fieldsets = (FieldSet("q", "filter_id"), FieldSet("task_id", "board_id", "scheme", name=_("Reference")))
    task_id = DynamicModelMultipleChoiceField(queryset=Task.objects.all(), required=False, label=_("Task"))
    board_id = DynamicModelMultipleChoiceField(queryset=Board.objects.all(), required=False, label=_("Board"))
    scheme = forms.MultipleChoiceField(choices=TaskReferenceSchemeChoices, required=False, label=_("Scheme"))


#
# Calendar
#


class CalendarFilterForm(forms.Form):
    """Calendar toolbar filters (GET). Choices come from NetBox's REST API, so they are permission-restricted."""

    board_id = DynamicModelMultipleChoiceField(queryset=Board.objects.all(), required=False, label=_("Board"))
    status_id = DynamicModelMultipleChoiceField(
        queryset=TaskStatus.objects.all(), required=False, label=_("Status"), query_params={"board_id": "$board_id"}
    )
    assignee_id = DynamicModelMultipleChoiceField(queryset=User.objects.all(), required=False, label=_("Assignee"))
    team_id = DynamicModelMultipleChoiceField(queryset=Group.objects.all(), required=False, label=_("Team"))
    kind = forms.MultipleChoiceField(
        choices=(("task", _("Tasks")), ("milestone", _("Milestones"))),
        required=False,
        label=_("Show"),
        widget=forms.CheckboxSelectMultiple,
    )
