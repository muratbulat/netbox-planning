from circuits.models import Provider
from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db.models import Q
from django.forms.models import ModelChoiceIterator
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from extras.models import Tag
from netbox.context import current_request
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
from users.models import Group, Owner, User
from utilities.exceptions import AbortRequest
from utilities.forms import BOOLEAN_WITH_BLANK_CHOICES, add_blank_choice
from utilities.forms.fields import (
    ColorField,
    CommentField,
    ContentTypeChoiceField,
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
from utilities.forms.widgets import DatePicker, DateTimePicker, HTMXSelect, TimePicker
from utilities.templatetags.builtins.filters import bettertitle

from .choices import (
    ImpactLevelChoices,
    MaintenanceKindChoices,
    MaintenanceStatusChoices,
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
    Task,
    TaskObject,
    TaskReference,
    TaskStatus,
)
from .services import assignments as assignment_service
from .services import linking as linking_service
from .services import maintenance as maintenance_service
from .services import workspaces as workspace_service
from .utils.object_types import linkable_object_types
from .utils.permissions import can_view_object

#
# Boards
#


WORKSPACE_GROUP_LABELS = {
    workspace_service.PERSONAL: pgettext_lazy("workspace", "Personal"),
    workspace_service.TEAM: pgettext_lazy("workspace", "Team"),
    workspace_service.SHARED: pgettext_lazy("workspace", "Shared"),
    workspace_service.CUSTOM: _("Other owners"),
    workspace_service.EMPTY: _("Other owners"),
}


class BoardForm(PrimaryModelForm):
    """
    The board's owner is chosen as a *workspace* (services.workspaces): only the workspaces the user may give a board
    are offered, whoever may view the Owner objects. NetBox's own owner and owner group fields are replaced, so the
    choice is not limited to (or widened by) the user's permission to view owners. The services.workspaces receiver
    checks the saved board again, so the form is a convenience, not the guard.
    """

    slug = SlugField()
    tenant = DynamicModelChoiceField(label=_("Tenant"), queryset=Tenant.objects.all(), required=False)
    owner_group = None
    owner = None
    workspace = forms.ChoiceField(
        label=_("Workspace"),
        required=False,
        help_text=_(
            "The owner whose members the board is for. Who may open the board is decided by the permissions your "
            "administrator configured for this owner."
        ),
    )

    fieldsets = (
        FieldSet("name", "slug", "tenant", "description", "tags", name=_("Board")),
        FieldSet("workspace", name=_("Workspace")),
    )

    class Meta:
        model = Board
        fields = ("name", "slug", "tenant", "description", "comments", "tags")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = current_request.get()
        self._user = getattr(request, "user", None)
        self._personal = False
        editing = self.instance.pk is not None
        current = self.instance.owner_id if editing else None
        entries = workspace_service.workspace_choices(self._user, current, editing=editing)
        self._values = {value for value, _label, _kind in entries}
        grouped, flat = {}, []
        for value, label, kind in entries:
            if value == "current":
                label = _("Current owner ({kind})").format(kind=workspace_service.workspace_label(kind))
            if value in ("", "current"):
                flat.append((value, label))
            else:
                grouped.setdefault(WORKSPACE_GROUP_LABELS.get(kind, _("Other owners")), []).append((value, label))
        field = self.fields["workspace"]
        field.choices = [*([("", "---------")] if "" not in self._values else []), *flat, *grouped.items()]
        field.required = "" not in self._values
        if editing:
            if current is None:
                field.initial = ""
            elif "personal" in self._values and current == workspace_service.personal_owner_id(self._user):
                field.initial = "personal"
            else:
                field.initial = f"owner:{current}" if f"owner:{current}" in self._values else "current"
            if not workspace_service.may_transfer(self._user) and not getattr(self._user, "is_superuser", False):
                field.disabled = True
                field.help_text = _("Changing the workspace of an existing board needs the transfer permission.")
        else:
            selectable = [value for value in self._values if value not in ("", "current")]
            if len(selectable) == 1:
                field.initial = selectable[0]
        if not editing and not self._values:
            field.help_text = _("You have no workspace to create boards in. Ask your administrator for access.")

    def clean_workspace(self):
        value = self.cleaned_data.get("workspace") or ""
        if self.fields["workspace"].disabled:
            return value
        if value not in self._values:
            raise ValidationError(_(workspace_service.NOT_FOUND))
        if value == "personal":
            try:
                workspace_service.personal_owner(self._user, create=False)
            except workspace_service.AmbiguousPersonalOwner:
                raise ValidationError(_(workspace_service.AMBIGUOUS)) from None
        return value

    def clean(self):
        super().clean()
        if self.fields["workspace"].disabled or "workspace" not in self.cleaned_data:
            return self.cleaned_data
        value = self.cleaned_data["workspace"]
        self._personal = value == "personal"
        if value.startswith("owner:"):
            self.instance.owner = Owner.objects.get(pk=int(value.split(":", 1)[1]))
        elif value == "":
            self.instance.owner = None
        return self.cleaned_data

    def save(self, *args, **kwargs):
        if self._personal:
            try:
                self.instance.owner = workspace_service.personal_owner(self._user)
            except workspace_service.AmbiguousPersonalOwner:
                raise AbortRequest(_(workspace_service.AMBIGUOUS)) from None
            except workspace_service.PersonalOwnerConfigError:
                raise AbortRequest(_(workspace_service.NO_GROUP)) from None
        return super().save(*args, **kwargs)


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
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("workspace", name=_("Workspace")),
        FieldSet("tenant_id", name=_("Tenancy")),
    )
    workspace = forms.MultipleChoiceField(choices=WorkspaceChoices, required=False, label=_("Workspace"))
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
    maintenance_window = DynamicModelChoiceField(
        label=_("Maintenance window"), queryset=MaintenanceWindow.objects.all(), required=False
    )
    description = CommentField(label=_("Description"), required=False)
    # Add task from an object page (Tasks tab): the new task is linked to this object in the same transaction.
    link_object_type = forms.IntegerField(required=False, widget=forms.HiddenInput)
    link_object_id = forms.IntegerField(required=False, widget=forms.HiddenInput)
    link_object = forms.CharField(label=_("Object"), required=False, disabled=True)

    fieldsets = (
        FieldSet("board", "title", "status", "priority", "milestone", "tags", name=_("Task")),
        # Fields outside a FieldSet are not rendered by NetBox (M1 browser verification, D1).
        FieldSet("description", name=_("Description")),
        FieldSet("assignees", "team", name=pgettext_lazy("netbox_planning", "Assignment")),
        FieldSet("start_date", "start_time", "due_date", "due_time", "maintenance_window", name=_("Schedule")),
    )
    # The hidden fields are rendered by NetBox's form template outside the fieldsets.
    LINK_FIELDSET = FieldSet("link_object", name=_("Linked object"))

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
            "maintenance_window",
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._link_target = None
        if self.instance.pk is not None:
            for name in ("link_object_type", "link_object_id", "link_object"):
                del self.fields[name]
            return
        target = self._resolve_link_target()
        if target is not None or self._link_requested():
            self.fieldsets = (*self.fieldsets, self.LINK_FIELDSET)
        if target is not None:
            self.fields["link_object"].initial = f"{bettertitle(target._meta.verbose_name)}: {target}"
        else:
            del self.fields["link_object"]

    def _link_value(self, name):
        source = self.data if self.is_bound else self.initial
        return source.get(name)

    def _link_requested(self):
        return bool(self._link_value("link_object_type") or self._link_value("link_object_id"))

    def _resolve_link_target(self):
        """The object to link, if it exists, is linkable and the user may view it; else None."""
        user = getattr(self.instance, "_planning_user", None)
        try:
            type_id = int(self._link_value("link_object_type"))
            object_id = int(self._link_value("link_object_id"))
            content_type = linkable_object_types().get(pk=type_id)
        except (TypeError, ValueError, linkable_object_types().model.DoesNotExist):
            return None
        model = content_type.model_class()
        if model is None or user is None:
            return None
        self._link_type = content_type
        return model.objects.restrict(user, "view").filter(pk=object_id).first()

    def clean_assignees(self):
        users = self.cleaned_data.get("assignees")
        assignment_service.check_form_assignees(self.instance, users)
        return users

    def clean(self):
        super().clean()
        if self.instance.pk is not None or not self._link_requested():
            return self.cleaned_data
        user = getattr(self.instance, "_planning_user", None)
        target = self._resolve_link_target()
        if target is None:
            # Missing, unlinkable and hidden objects get the same answer.
            raise ValidationError(_("You do not have permission to view this object, so it cannot be linked."))
        if user is None or not (
            user.has_perm("netbox_planning.add_taskobject") and user.has_perm("netbox_planning.change_task")
        ):
            raise ValidationError(_("You need permission to change tasks and add linked objects to link this object."))
        self._link_target = target
        return self.cleaned_data

    def save(self, *args, **kwargs):
        creating = self.instance.pk is None
        task = super().save(*args, **kwargs)
        if creating and self._link_target is not None:
            spec = linking_service.LinkSpec(object_type=self._link_type, object_id=self._link_target.pk)
            try:
                # Runs inside the edit view's transaction: a refusal also rolls back the new task.
                linking_service.link_objects(getattr(self.instance, "_planning_user", None), task, [spec])
            except (PermissionDenied, ValidationError) as e:
                messages = e.messages if isinstance(e, ValidationError) else [str(e)]
                raise AbortRequest(" ".join(messages)) from e
        return task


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
    workspace = forms.MultipleChoiceField(choices=WorkspaceChoices, required=False, label=_("Workspace"))
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet(
            "board_id", "workspace", "status_id", "status_group", "is_open", "priority", "milestone_id", name=_("Task")
        ),
        FieldSet("assignee_id", "unassigned", "team_id", name=pgettext_lazy("netbox_planning", "Assignment")),
        FieldSet("due_after", "due_before", "has_due_date", "maintenance_window_id", name=_("Schedule")),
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
    maintenance_window_id = DynamicModelMultipleChoiceField(
        queryset=MaintenanceWindow.objects.all(), required=False, label=_("Maintenance window")
    )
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
            # Links are immutable apart from the note (delete and re-add to retarget). Disabled fields take their
            # value from initial, which core seeds only for unbound forms: seed the object for a submitted edit too.
            for name in ("task", "object"):
                self.fields[name].disabled = True
            if self.is_bound:
                self.initial.setdefault("object", [self.instance.object_type_id, self.instance.object_id])

    def clean(self):
        super().clean()
        user = getattr(self.instance, "_planning_user", None)
        target = self.cleaned_data.get("object")
        task = self.cleaned_data.get("task")
        if self.instance.pk:
            return self.cleaned_data
        if target is not None:
            # Also reported for objects that do not exist, so nothing is disclosed.
            if user is None or not can_view_object(user, target):
                raise ValidationError(
                    {"object": _("You do not have permission to view this object, so it cannot be linked.")}
                )
            self.instance.object = target
        if task is not None and (user is None or not Task.objects.restrict(user, "change").filter(pk=task.pk).exists()):
            raise ValidationError({"task": _("You need permission to change this task to link objects to it.")})
        return self.cleaned_data


LINK_FIELDSET_ID = "task-link-objects"


class TaskObjectLinkForm(ChangelogMessageMixin, forms.ModelForm):
    """
    Link one task to several objects of one type at once (the *Add* view of linked objects). Pick the type (the
    objects selector is rebuilt for it over HTMX), then any number of objects. Links are written by
    services.linking: all or nothing, objects already linked are skipped, existing links are never removed. The
    form checks the same rules first so problems are reported on the fields.
    """

    task = DynamicModelChoiceField(label=_("Task"), queryset=Task.objects.all(), selector=True)
    object_type = ContentTypeChoiceField(
        label=_("Object type"),
        queryset=linkable_object_types(),
        widget=HTMXSelect(hx_target_id=LINK_FIELDSET_ID),
    )
    objects = DynamicModelMultipleChoiceField(
        label=_("Objects"),
        # Placeholder until an object type is chosen (see __init__).
        queryset=Task.objects.none(),
        required=False,
        disabled=True,
        help_text=_("Choose an object type first."),
    )
    note = forms.CharField(label=_("Note"), max_length=200, required=False, help_text=_("Stored on each new link."))

    fieldsets = (
        FieldSet("task", "object_type", "objects", "note", name=_("Linked objects"), html_id=LINK_FIELDSET_ID),
    )

    class Meta:
        model = TaskObject
        fields = ("task",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.link_result = None
        self.fields["object_type"].queryset = linkable_object_types()
        object_type = self._object_type()
        if object_type is not None:
            field = self.fields["objects"]
            field.queryset = object_type.model_class().objects.all()
            field.disabled = False
            field.help_text = _("Objects already linked to the task are skipped.")

    def _object_type(self):
        value = self.data.get("object_type") if self.is_bound else self.initial.get("object_type")
        try:
            return linkable_object_types().get(pk=int(value))
        except (TypeError, ValueError, linkable_object_types().model.DoesNotExist):
            return None

    def _user(self):
        return getattr(self.instance, "_planning_user", None)

    def clean(self):
        super().clean()
        user = self._user()
        task = self.cleaned_data.get("task")
        objects = self.cleaned_data.get("objects")
        if self.is_bound and not objects and "objects" not in self.errors:
            self.add_error("objects", _("Choose at least one object."))
        if task is not None and (user is None or not Task.objects.restrict(user, "change").filter(pk=task.pk).exists()):
            raise ValidationError({"task": _("You need permission to change this task to link objects to it.")})
        if objects and (user is None or any(not can_view_object(user, obj) for obj in objects)):
            # Also reported for objects that do not exist, so nothing is disclosed.
            raise ValidationError(
                {"objects": _("You do not have permission to view this object, so it cannot be linked.")}
            )
        return self.cleaned_data

    def _post_clean(self):
        # The links are validated and written by services.linking (save), not through the form's instance.
        pass

    def save(self, commit=True):
        object_type = self._object_type()
        specs = [
            linking_service.LinkSpec(object_type=object_type, object_id=obj.pk, note=self.cleaned_data.get("note", ""))
            for obj in self.cleaned_data["objects"]
        ]
        try:
            # Runs inside the edit view's transaction: a refusal writes nothing.
            self.link_result = linking_service.link_objects(
                self._user(),
                self.cleaned_data["task"],
                specs,
                changelog_message=getattr(self.instance, "_changelog_message", ""),
            )
        except (PermissionDenied, ValidationError) as e:
            messages = e.messages if isinstance(e, ValidationError) else [str(e)]
            raise AbortRequest(" ".join(messages)) from e
        return self.link_result.links[0]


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
        choices=(("task", _("Tasks")), ("milestone", _("Milestones")), ("maintenance", _("Maintenance and outages"))),
        required=False,
        label=_("Show"),
        widget=forms.CheckboxSelectMultiple,
    )


#
# Maintenance windows
#


AFFECTED_FIELDSET_ID = "maintenance-affected"
AFFECTED_FIELDS = ("impact_object_type", "impact_objects", "impact_level")


class MaintenanceWindowForm(PrimaryModelForm):
    """
    Window form. On create, an *Affected objects* fieldset records impacts in the same transaction: pick an object
    type (the objects selector is rebuilt for it over HTMX), then the objects and their impact level. Impacts are
    written by services.maintenance (view permission on each target, add permission and constraints); edits use
    the window's impact table instead.
    """

    provider = DynamicModelChoiceField(label=_("Provider"), queryset=Provider.objects.all(), required=False)
    tenant = DynamicModelChoiceField(label=_("Tenant"), queryset=Tenant.objects.all(), required=False)
    impact_object_type = ContentTypeChoiceField(
        label=_("Object type"),
        queryset=linkable_object_types(),
        required=False,
        widget=HTMXSelect(hx_target_id=AFFECTED_FIELDSET_ID),
    )
    impact_objects = DynamicModelMultipleChoiceField(
        label=_("Objects"),
        # Placeholder until an object type is chosen (see __init__).
        queryset=MaintenanceWindow.objects.none(),
        required=False,
        disabled=True,
        help_text=_("Choose an object type first."),
    )
    impact_level = forms.ChoiceField(
        label=_("Impact level"), choices=ImpactLevelChoices, initial=ImpactLevelChoices.OUTAGE, required=False
    )

    fieldsets = (
        FieldSet("kind", "status", "name", "description", "change_freeze", "tags", name=_("Window")),
        FieldSet("starts_at", "ends_at", "etr", name=_("Schedule")),
        FieldSet("provider", "external_ref", "raw_notification", name=_("Provider")),
        FieldSet(*AFFECTED_FIELDS, name=_("Affected objects"), html_id=AFFECTED_FIELDSET_ID),
        FieldSet("tenant", name=_("Tenancy")),
    )

    class Meta:
        model = MaintenanceWindow
        fields = (
            "name",
            "kind",
            "status",
            "starts_at",
            "ends_at",
            "etr",
            "provider",
            "external_ref",
            "raw_notification",
            "change_freeze",
            "tenant",
            "description",
            "owner",
            "comments",
            "tags",
        )
        widgets = {"starts_at": DateTimePicker(), "ends_at": DateTimePicker(), "etr": DateTimePicker()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            for name in AFFECTED_FIELDS:
                del self.fields[name]
            self.fieldsets = [fs for fs in self.fieldsets if getattr(fs, "html_id", None) != AFFECTED_FIELDSET_ID]
            return
        self.fields["impact_object_type"].queryset = linkable_object_types()
        object_type = self._impact_object_type()
        if object_type is not None:
            field = self.fields["impact_objects"]
            field.queryset = object_type.model_class().objects.all()
            field.disabled = False
            field.help_text = ""

    def _impact_object_type(self):
        value = self.data.get("impact_object_type") if self.is_bound else self.initial.get("impact_object_type")
        try:
            return linkable_object_types().get(pk=int(value))
        except (TypeError, ValueError, linkable_object_types().model.DoesNotExist):
            return None

    def clean(self):
        super().clean()
        if self.instance.pk is None and self.cleaned_data.get("impact_objects") and not self._impact_object_type():
            raise ValidationError({"impact_object_type": _("Choose the type of the affected objects.")})
        return self.cleaned_data

    def save(self, *args, **kwargs):
        creating = self.instance.pk is None
        window = super().save(*args, **kwargs)
        objects = self.cleaned_data.get("impact_objects") if creating else None
        if objects:
            object_type = self._impact_object_type()
            level = self.cleaned_data.get("impact_level") or None
            specs = [
                maintenance_service.ImpactSpec(object_type=object_type, object_id=obj.pk, level=level)
                for obj in objects
            ]
            try:
                # Runs inside the edit view's transaction: a refusal also rolls back the window.
                maintenance_service.add_impacts(
                    getattr(self.instance, "_planning_user", None),
                    window,
                    specs,
                    message="You do not have permission to view this object, so no impact can be recorded on it.",
                )
            except (PermissionDenied, ValidationError) as e:
                messages = e.messages if isinstance(e, ValidationError) else [str(e)]
                raise AbortRequest(" ".join(messages)) from e
        return window


class MaintenanceWindowImportForm(PrimaryModelImportForm):
    kind = CSVChoiceField(label=_("Kind"), choices=MaintenanceKindChoices, required=False)
    status = CSVChoiceField(label=_("Status"), choices=MaintenanceStatusChoices, required=False)
    provider = CSVModelChoiceField(
        label=_("Provider"), queryset=Provider.objects.all(), required=False, to_field_name="slug"
    )
    tenant = CSVModelChoiceField(label=_("Tenant"), queryset=Tenant.objects.all(), required=False, to_field_name="name")

    class Meta:
        model = MaintenanceWindow
        fields = (
            "name",
            "kind",
            "status",
            "starts_at",
            "ends_at",
            "etr",
            "provider",
            "external_ref",
            "change_freeze",
            "tenant",
            "description",
            "owner",
            "comments",
            "tags",
        )

    def clean(self):
        # Model defaults for omitted choice columns of new rows (CSV forms otherwise send blanks). Updates keep
        # only the columns present in the CSV.
        for name in ("kind", "status"):
            if self.instance.pk is None and name in self.fields and not self.cleaned_data.get(name):
                self.cleaned_data[name] = MaintenanceWindow._meta.get_field(name).default
        return super().clean()


class MaintenanceWindowBulkEditForm(PrimaryModelBulkEditForm):
    status = forms.ChoiceField(label=_("Status"), choices=add_blank_choice(MaintenanceStatusChoices), required=False)
    change_freeze = forms.NullBooleanField(
        label=_("Change freeze"), required=False, widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    provider = DynamicModelChoiceField(label=_("Provider"), queryset=Provider.objects.all(), required=False)
    tenant = DynamicModelChoiceField(label=_("Tenant"), queryset=Tenant.objects.all(), required=False)

    model = MaintenanceWindow
    fieldsets = (FieldSet("status", "change_freeze", "provider", "tenant", "description"),)
    nullable_fields = ("provider", "tenant", "description", "comments")


class MaintenanceWindowFilterForm(PrimaryModelFilterSetForm):
    model = MaintenanceWindow
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("kind", "status", "open", "change_freeze", name=_("Window")),
        FieldSet("active_at", "starts_at__gte", "starts_at__lte", name=_("Schedule")),
        FieldSet("provider_id", "internal", "tenant_id", name=_("Provider")),
    )
    kind = forms.MultipleChoiceField(choices=MaintenanceKindChoices, required=False, label=_("Kind"))
    status = forms.MultipleChoiceField(choices=MaintenanceStatusChoices, required=False, label=_("Status"))
    open = forms.NullBooleanField(
        required=False, label=_("Open"), widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    change_freeze = forms.NullBooleanField(
        required=False, label=_("Change freeze"), widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    active_at = forms.DateTimeField(required=False, label=_("Active at"), widget=DateTimePicker())
    starts_at__gte = forms.DateTimeField(required=False, label=_("Starts on or after"), widget=DateTimePicker())
    starts_at__lte = forms.DateTimeField(required=False, label=_("Starts on or before"), widget=DateTimePicker())
    provider_id = DynamicModelMultipleChoiceField(queryset=Provider.objects.all(), required=False, label=_("Provider"))
    internal = forms.NullBooleanField(
        required=False, label=_("Internal"), widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES)
    )
    tenant_id = DynamicModelMultipleChoiceField(queryset=Tenant.objects.all(), required=False, label=_("Tenant"))
    tag = TagFilterField(model)


class MaintenanceImpactForm(ChangelogMessageMixin, GenericObjectFormMixin, forms.ModelForm):
    window = DynamicModelChoiceField(label=_("Window"), queryset=MaintenanceWindow.objects.all(), selector=True)
    object = GenericObjectChoiceField(
        label=_("Object"),
        content_type_queryset=linkable_object_types(),
        required=True,
        selector=True,
        hx_target_id="maintenance-impact",
    )

    fieldsets = (FieldSet("window", "object", "level", "note", name=_("Impact"), html_id="maintenance-impact"),)

    class Meta:
        model = MaintenanceImpact
        fields = ("window", "level", "note")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object"].content_type_field.queryset = linkable_object_types()
        if self.instance.pk:
            # Impacts are immutable apart from level and note (remove and re-add to retarget).
            for name in ("window", "object"):
                self.fields[name].disabled = True

    def clean(self):
        super().clean()
        if self.instance.pk:
            return self.cleaned_data
        user = getattr(self.instance, "_planning_user", None)
        target = self.cleaned_data.get("object")
        if target is not None:
            # SECURITY_AND_PERMISSIONS 1.2: recording an impact needs view on the target.
            if user is None or not can_view_object(user, target):
                raise ValidationError(
                    {"object": _("You do not have permission to view this object, so no impact can be recorded on it.")}
                )
            self.instance.object = target
        return self.cleaned_data


class MaintenanceImpactFilterForm(NetBoxModelFilterSetForm):
    model = MaintenanceImpact
    fieldsets = (FieldSet("q", "filter_id"), FieldSet("window_id", "object_type_id", "level", name=_("Impact")))
    window_id = DynamicModelMultipleChoiceField(
        queryset=MaintenanceWindow.objects.all(), required=False, label=_("Window")
    )
    object_type_id = forms.ModelMultipleChoiceField(
        queryset=linkable_object_types(), required=False, label=_("Object type")
    )
    level = forms.MultipleChoiceField(choices=ImpactLevelChoices, required=False, label=_("Level"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object_type_id"].queryset = linkable_object_types()


#
# Kanban board (M3): filters, quick-add, add column, the drawer's field editors and the keyboard move menu
#


#: Options rendered for the board's and the drawer's user, team and tag selects. Validation still accepts any
#: object the viewer may view (the queryset is not sliced), so a bigger installation can still filter by a URL
#: parameter; only the rendered list is bounded (selected values beyond the cap are not pre-selected).
CHOICE_CAP = 500


class _CappedChoices(ModelChoiceIterator):
    def __iter__(self):
        if self.field.empty_label is not None:
            yield "", self.field.empty_label
        for obj in self.queryset[:CHOICE_CAP]:
            yield self.choice(obj)


class _CappedChoiceField(forms.ModelChoiceField):
    iterator = _CappedChoices


class _CappedMultipleChoiceField(forms.ModelMultipleChoiceField):
    iterator = _CappedChoices


class _UserChoiceField(_CappedMultipleChoiceField):
    def label_from_instance(self, obj):
        return obj.get_full_name() or obj.username


def _plain_select(multiple=False):
    # The drawer is loaded after the page: its selects stay native (accessible, no TomSelect; "no-ts" keeps NetBox
    # from converting them should it initialise selects again).
    widget = forms.SelectMultiple if multiple else forms.Select
    return widget(attrs={"class": "form-select no-ts"})


class KanbanFilterForm(forms.Form):
    """
    Board filters (``GET``). Every choice is limited to what the viewer may view (the board's statuses and
    milestones, users with ``users.view_user``, groups with ``users.view_group``, tags), so a filter can never
    name or confirm a hidden object; a value outside the choices is reported and ignored.
    """

    STATE_CHOICES = (("all", _("All tasks")), ("open", _("Open")), ("closed", _("Completed")))

    q = forms.CharField(
        label=_("Search"),
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={"type": "search", "placeholder": _("Search tasks…"), "autocomplete": "off"}),
    )
    # "State" alone is translated by NetBox core as a region ("Eyalet"): the context keeps the plugin's meaning
    # (open or completed tasks; "Status" is the column).
    state = forms.ChoiceField(label=pgettext_lazy("open or completed", "State"), choices=STATE_CHOICES, required=False)
    mine = forms.BooleanField(label=_("Assigned to me"), required=False)
    unassigned = forms.BooleanField(label=_("Unassigned"), required=False)
    assignee_id = _UserChoiceField(label=_("Assignees"), queryset=User.objects.none(), required=False)
    team_id = _CappedMultipleChoiceField(label=_("Team"), queryset=Group.objects.none(), required=False)
    priority = forms.MultipleChoiceField(label=_("Priority"), choices=TaskPriorityChoices, required=False)
    status_id = forms.ModelMultipleChoiceField(label=_("Status"), queryset=TaskStatus.objects.none(), required=False)
    milestone_id = forms.ModelMultipleChoiceField(
        label=_("Milestone"), queryset=Milestone.objects.none(), required=False
    )
    tag = _CappedMultipleChoiceField(label=_("Tags"), queryset=Tag.objects.none(), to_field_name="slug", required=False)

    #: Calendar filters with the same meaning (views.KanbanView: navigation to the calendar keeps them).
    CALENDAR_PARAMS = {"assignee_id": "assignee_id", "team_id": "team_id", "status_id": "status_id"}

    def __init__(self, data, *, user, board):
        super().__init__(data)
        self.user = user
        if user.has_perm("users.view_user"):
            self.fields["assignee_id"].queryset = User.objects.restrict(user, "view").order_by("username")
        else:
            del self.fields["assignee_id"]
        if user.has_perm("users.view_group"):
            self.fields["team_id"].queryset = Group.objects.restrict(user, "view").order_by("name")
        else:
            del self.fields["team_id"]
        self.fields["status_id"].queryset = TaskStatus.objects.restrict(user, "view").filter(board=board)
        self.fields["milestone_id"].queryset = Milestone.objects.restrict(user, "view").filter(board=board)
        self.fields["tag"].queryset = Tag.objects.restrict(user, "view").order_by("name")
        for name, field in self.fields.items():
            if isinstance(field.widget, (forms.SelectMultiple, forms.Select)):
                field.widget.attrs.setdefault("class", "form-select")
                if name in self.PLACEHOLDERS:
                    field.widget.attrs["placeholder"] = self.PLACEHOLDERS[name]
            elif isinstance(field.widget, forms.TextInput):
                field.widget.attrs.setdefault("class", "form-control")

    #: Placeholders of the filter panel's selects (TomSelect shows them while nothing is chosen).
    PLACEHOLDERS = {
        "priority": _("Any priority"),
        "status_id": _("Any status"),
        "milestone_id": _("Any milestone"),
        "tag": _("Any tag"),
        "assignee_id": _("Anyone"),
        "team_id": _("Any team"),
    }
    #: The filter panel's fields, in order (the search box and "Assigned to me" are also in the toolbar).
    PANEL_FIELDS = ("state", "priority", "status_id", "milestone_id", "tag", "assignee_id", "team_id")

    def chips(self, query):
        """
        The active filters as ``[(name, label, value, remove_query)]``, one per chosen value, for the chips under the
        toolbar. Values come from the cleaned data, so they are the choices the viewer may view (a hidden or unknown
        value in the URL is ignored and never named). ``remove_query`` is ``query`` without that value (and without
        ``task``); the other filters stay.
        """
        self.is_valid()
        data = getattr(self, "cleaned_data", {})
        chips = []

        def without(name, value=None):
            rest = query.copy()
            rest.pop("task", None)
            if value is None:
                rest.pop(name, None)
            else:
                rest.setlist(name, [v for v in rest.getlist(name) if v != value])
            return rest.urlencode()

        if (data.get("q") or "").strip():
            chips.append(("q", self.fields["q"].label, data["q"].strip(), without("q")))
        if data.get("state") in ("open", "closed"):
            chips.append(
                ("state", self.fields["state"].label, dict(self.STATE_CHOICES)[data["state"]], without("state"))
            )
        for name in self.PANEL_FIELDS[1:]:
            if name not in self.fields or not data.get(name):
                continue
            field = self.fields[name]
            if name == "priority":
                labels = dict(TaskPriorityChoices)
                for value in data[name]:
                    chips.append((name, field.label, labels.get(value, value), without(name, value)))
                continue
            key = field.to_field_name or "pk"
            for obj in data[name]:
                chips.append((name, field.label, field.label_from_instance(obj), without(name, str(getattr(obj, key)))))
        for name in ("mine", "unassigned"):
            if data.get(name):
                chips.append((name, "", self.fields[name].label, without(name)))
        return chips

    def filters(self):
        """BoardFilters from the valid fields (invalid ones are ignored and shown as errors)."""
        from .services.board import BoardFilters

        self.is_valid()
        data = getattr(self, "cleaned_data", {})
        return BoardFilters(
            q=(data.get("q") or "").strip(),
            mine=bool(data.get("mine")),
            unassigned=bool(data.get("unassigned")),
            assignees=list(data.get("assignee_id") or []),
            teams=list(data.get("team_id") or []),
            priorities=list(data.get("priority") or []),
            statuses=list(data.get("status_id") or []),
            tags=list(data.get("tag") or []),
            milestones=list(data.get("milestone_id") or []),
            state=data.get("state") or "all",
        )


class QuickAddForm(forms.Form):
    """Quick-add in a column: a title only; board and status come from the column (services.tasks.quick_add)."""

    status = forms.IntegerField(widget=forms.HiddenInput)
    title = forms.CharField(label=_("Task title"), max_length=255, strip=True)


class AddColumnForm(forms.Form):
    """Add a column (status) from the board's rail; the group defaults to *unstarted*."""

    name = forms.CharField(label=_("Column name"), max_length=64, strip=True)


class TaskMoveForm(forms.Form):
    """The keyboard "Move to…" menu and its no-JavaScript fallback (services.tasks.move)."""

    status = forms.IntegerField(required=False)
    after = forms.IntegerField(required=False)
    before = forms.IntegerField(required=False)
    direction = forms.ChoiceField(choices=(("up", "up"), ("down", "down")), required=False)
    etag = forms.CharField(required=False)


class TaskFieldForm(forms.ModelForm):
    """
    One property of a task, edited inline in the drawer (UI_UX_SPECIFICATION 4.6). The form keeps only the fields
    of ``group`` (see GROUPS); validation is the model's (``Task.clean()`` runs on every save, so the cross-field
    rules of the full form apply: status and milestone of the board, due after start, a time requires a date).
    Choices are limited to what the editor may view. Values of many-to-many fields that the editor cannot see
    (assignees, tags) are kept when the field is saved, so an edit never removes what the editor could not see.
    """

    GROUPS = {
        "title": ("title",),
        "status": ("status",),
        "priority": ("priority",),
        "assignees": ("assignees",),
        "team": ("team",),
        "milestone": ("milestone",),
        "maintenance_window": ("maintenance_window",),
        "tags": ("tags",),
        "start": ("start_date", "start_time"),
        "due": ("due_date", "due_time"),
        "description": ("description",),
    }
    #: Groups that also need permission to view the related model's objects to be edited.
    NEEDS = {"assignees": "users.view_user", "team": "users.view_group"}

    status = forms.ModelChoiceField(label=_("Status"), queryset=TaskStatus.objects.none(), widget=_plain_select())
    milestone = forms.ModelChoiceField(
        label=_("Milestone"), queryset=Milestone.objects.none(), required=False, widget=_plain_select()
    )
    assignees = _UserChoiceField(
        label=_("Assignees"), queryset=User.objects.none(), required=False, widget=_plain_select(multiple=True)
    )
    team = _CappedChoiceField(label=_("Team"), queryset=Group.objects.none(), required=False, widget=_plain_select())
    maintenance_window = forms.ModelChoiceField(
        label=_("Maintenance window"),
        queryset=MaintenanceWindow.objects.none(),
        required=False,
        widget=_plain_select(),
    )
    tags = _CappedMultipleChoiceField(
        label=_("Tags"), queryset=Tag.objects.none(), required=False, widget=_plain_select(multiple=True)
    )
    etag = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Task
        fields = (
            "title",
            "status",
            "priority",
            "assignees",
            "team",
            "milestone",
            "maintenance_window",
            "tags",
            "start_date",
            "start_time",
            "due_date",
            "due_time",
            "description",
        )
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "priority": forms.Select(attrs={"class": "form-select no-ts"}),
            "start_date": forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
            "due_date": forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
            "start_time": forms.TimeInput(attrs={"type": "time", "class": "form-control"}, format="%H:%M"),
            "due_time": forms.TimeInput(attrs={"type": "time", "class": "form-control"}, format="%H:%M"),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 6}),
        }

    def __init__(self, *args, group, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.group = group
        self.user = user
        task = self.instance
        keep = set(self.GROUPS[group]) | {"etag"}
        for name in list(self.fields):
            if name not in keep:
                del self.fields[name]
        self.fields["etag"].initial = kwargs.get("initial", {}).get("etag")
        if "status" in self.fields:
            self.fields["status"].queryset = TaskStatus.objects.restrict(user, "view").filter(board=task.board_id)
        if "milestone" in self.fields:
            self.fields["milestone"].queryset = Milestone.objects.restrict(user, "view").filter(board=task.board_id)
        if "assignees" in self.fields:
            self.fields["assignees"].queryset = User.objects.restrict(user, "view").order_by("username")
        if "team" in self.fields:
            self.fields["team"].queryset = Group.objects.restrict(user, "view").order_by("name")
        if "maintenance_window" in self.fields:
            windows = MaintenanceWindow.objects.restrict(user, "view")
            self.fields["maintenance_window"].queryset = windows.filter(
                Q(pk=task.maintenance_window_id) | Q(pk__in=windows.open().values("pk"))
            ).order_by("-starts_at")
        if "tags" in self.fields:
            self.fields["tags"].queryset = Tag.objects.restrict(user, "view").order_by("name")
            if not self.is_bound:
                self.initial["tags"] = [tag.pk for tag in task.tags.all()]
        if "title" in self.fields:
            self.fields["title"].widget.attrs["maxlength"] = 255
        for name, field in self.fields.items():
            field.widget.attrs.setdefault("id", f"nbp-drawer-{name}")

    @classmethod
    def editable(cls, group, user):
        permission = cls.NEEDS.get(group)
        return permission is None or user.has_perm(permission)

    def clean(self):
        data = super().clean()
        # Clearing a date clears its time, instead of failing with "Set a date before setting a time."
        for date_name, time_name in (("start_date", "start_time"), ("due_date", "due_time")):
            if date_name in self.fields and not data.get(date_name):
                data[time_name] = None
        return data

    def add_error(self, field, error):
        """
        ``Task.clean()`` reports a problem under the field it concerns (e.g. ``due_date`` when the start moved past
        it), but this form keeps only one group's fields: errors for a field the form does not have go to the form
        as a whole instead of raising ``ValueError`` (a 500) and are shown in the drawer's message.
        """
        if field is None and isinstance(error, ValidationError) and hasattr(error, "error_dict"):
            mapped = {}
            for name, errors in error.error_dict.items():
                mapped.setdefault(name if name in self.fields else NON_FIELD_ERRORS, []).extend(errors)
            error = ValidationError(mapped)
        super().add_error(field, error)

    def clean_assignees(self):
        users = self.cleaned_data.get("assignees")
        assignment_service.check_form_assignees(self.instance, users)
        return users

    def _hidden_values(self, name):
        current = getattr(self.instance, name).all()
        return [obj for obj in current if obj not in self.fields[name].queryset]

    def save(self, commit=True):
        hidden = {name: self._hidden_values(name) for name in ("assignees", "tags") if name in self.fields}
        task = super().save(commit=False)
        task.save()
        for name, values in hidden.items():
            chosen = list(self.cleaned_data.get(name) or [])
            getattr(task, name).set(chosen + [obj for obj in values if obj not in chosen])
        return task
