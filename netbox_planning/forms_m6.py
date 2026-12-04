"""
Forms of the planned-change pages (M6, UI_UX_SPECIFICATION 6).

The plan form combines the target model's own NetBox edit form (the "target widgets") with a field picker: only the
fields the planner ticks become the payload. The target form is validated but never saved; the payload is then
validated again by ``services.planned_changes`` against the target's REST serializer, which is the authority.
"""

import datetime
import decimal
import uuid

from django import forms
from django.contrib.contenttypes.models import ContentType
from django.db.models import Model
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from netbox.forms import NetBoxModelFilterSetForm
from utilities.forms.fields import DynamicModelChoiceField
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import DatePicker

from .choices import PlannedChangeKindChoices, PlannedChangeStateChoices
from .models import Board, PlannedChange, Task
from .utils.object_types import plannable_object_types

__all__ = (
    "PlanChangeForm",
    "PlannedChangeEditForm",
    "PlannedChangeFilterForm",
    "form_payload",
    "target_form_class",
)

#: Target-form fields never offered in the picker (never plannable, or not values of the object).
SKIPPED_FIELDS = frozenset(("id", "return_url", "csrfmiddlewaretoken", "_init_time", "changelog_message"))


def target_form_class(model):
    """The model's registered NetBox edit form (``register_model_view(model, "edit").form``), or None."""
    from utilities.views import get_view

    view = get_view(model, "edit") or get_view(model, "add")
    return getattr(view, "form", None) if view is not None else None


def _json(value):
    if isinstance(value, Model):
        return value.pk
    if hasattr(value, "all") and callable(value.all) and not isinstance(value, dict):
        return [item.pk for item in value.all()]
    if isinstance(value, (list, tuple, set)):
        return [_json(item) for item in value]
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    return value


def form_payload(target_form, chosen):
    """REST payload from the cleaned values of the ``chosen`` target-form fields (``cf_x`` → ``custom_fields``)."""
    payload, custom = {}, {}
    for name in chosen:
        if name not in target_form.cleaned_data:
            continue
        value = _json(target_form.cleaned_data[name])
        if name.startswith("cf_"):
            custom[name[3:]] = value
        else:
            payload[name] = value
    if custom:
        payload["custom_fields"] = custom
    return payload


class PlanChangeForm(forms.Form):
    """Task, date, note and the field picker of the plan page; the target widgets are a second form."""

    task = DynamicModelChoiceField(
        label=_("Task"),
        queryset=Task.objects.all(),
        help_text=_("The task this change belongs to. The object is linked to the task."),
    )
    planned_for = forms.DateField(
        label=_("Planned for"),
        required=False,
        widget=DatePicker(),
        help_text=_("Leave empty to use the task's due date."),
    )
    note = forms.CharField(label=_("Note"), max_length=200, required=False)
    plan_fields = forms.MultipleChoiceField(
        label=_("Fields to change"),
        required=True,
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": _("Tick at least one field to change.")},
    )

    def __init__(self, *args, user=None, field_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        # Only tasks the planner may view can be chosen (the service checks again).
        self.fields["task"].queryset = Task.objects.restrict(user, "view") if user else Task.objects.none()
        self.fields["plan_fields"].choices = list(field_choices)


class PlannedChangeEditForm(forms.ModelForm):
    """Only the note and the date can change after planning (API_SPECIFICATION 4.3)."""

    class Meta:
        model = PlannedChange
        fields = ("planned_for", "note")
        widgets = {"planned_for": DatePicker()}
        help_texts = {"planned_for": _("Changing the date of an approved change revokes its approval.")}


class PlannedChangeFilterForm(NetBoxModelFilterSetForm):
    model = PlannedChange
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("state", "open", "kind", "object_type_id", "board_id", "task_id", name=_("Planned change")),
    )
    state = forms.MultipleChoiceField(
        choices=PlannedChangeStateChoices, required=False, label=pgettext_lazy("planned change", "State")
    )
    open = forms.NullBooleanField(
        required=False,
        label=_("Open"),
        widget=forms.Select(choices=(("", "---------"), ("true", _("Yes")), ("false", _("No")))),
    )
    kind = forms.MultipleChoiceField(choices=PlannedChangeKindChoices, required=False, label=_("Kind"))
    # The queryset is set per request: plannable_object_types() reads the database.
    object_type_id = forms.ModelMultipleChoiceField(
        queryset=ContentType.objects.none(), required=False, label=_("Object type")
    )
    board_id = DynamicModelChoiceField(queryset=Board.objects.all(), required=False, label=_("Board"))
    task_id = DynamicModelChoiceField(queryset=Task.objects.all(), required=False, label=_("Task"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object_type_id"].queryset = plannable_object_types()
