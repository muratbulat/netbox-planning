"""
Planned changes (M6): record an edit of a NetBox object (or a new object) on a task now, apply it later.

The single place for every write and every check on a PlannedChange (DATA_MODEL 4.10, API_SPECIFICATION 4,
ARCHITECTURE 4.2 and 6, SECURITY_AND_PERMISSIONS 1.2 and T1-T6, T15). Views, the REST API and GraphQL call it.

- ``plan``: the planner needs ``add_plannedchange``, ``view`` on the task and ``view`` on the target (an update).
  The payload is validated with the target model's REST serializer (``partial`` for an update) without writing;
  secret and write-only fields are stripped, unchanged keys dropped, an empty diff refused. ``before`` keeps the
  live values of the planned keys, ``display`` the human-readable diff. The target is linked to the task.
- ``approve`` / ``revoke``: the custom ``approve`` action on the change; four-eyes by default.
- ``apply``: ``change_plannedchange`` on the change and ``change`` (update) or ``add`` (create) on the target,
  checked before the write and again after it. The change row is locked; ``confirm`` is required; a stale target
  needs ``overwrite``; a deleted target fails closed. One ObjectChange on the target under the applier, with the
  request id kept on the change; journal entries on the target and the task; ``planned_change_applied`` after
  the commit.
- ``cancel``, ``update`` (note and planned_for) and ``delete``.

Related objects in a payload must be visible to the planner; a hidden one gets the serializer's own "does not
exist" message, so a payload cannot probe for hidden objects. Displays of related objects the viewer may not see
read "Restricted object". Payloads are never logged.
"""

import datetime
import decimal
import re
import uuid

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist, PermissionDenied, ValidationError
from django.db import router, transaction
from django.db.models import Model, Q
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from extras.choices import CustomFieldTypeChoices
from extras.models import CustomField
from netbox.context import current_request
from netbox.plugins import get_plugin_config

from ..choices import MaintenanceKindChoices, PlannedChangeKindChoices, PlannedChangeStateChoices
from ..constants import PLAN_SECRET_FIELD_RE
from ..models import MaintenanceImpact, MaintenanceWindow, PlannedChange, Task, TaskObject
from ..utils.context import change_logging
from ..utils.object_types import is_linkable, is_plan_denied, is_plannable

__all__ = (
    "ApplyStale",
    "apply",
    "approve",
    "cancel",
    "checks",
    "delete",
    "allowed_actions",
    "live_display",
    "live_values",
    "object_summary",
    "plan",
    "revoke",
    "stale_fields",
    "target_map",
    "update",
)

S = PlannedChangeStateChoices
SECRET = re.compile(PLAN_SECRET_FIELD_RE, re.IGNORECASE)
NOT_FOUND = "Related object not found using the provided numeric ID: {id}"  # NetBox's own wording (utilities/api.py)

# Messages (API_SPECIFICATION 4.2-4.4). Extracted with gettext_noop, translated where raised.
UNKNOWN_TYPE = gettext_noop("Unknown object type.")
DENIED_TYPE = gettext_noop("Users, groups and permissions cannot be changed through planned changes.")
EMPTY_PAYLOAD = gettext_noop("Enter at least one field value.")
NEED_OBJECT = gettext_noop("Choose the object this change edits.")
NO_VIEW_TARGET = gettext_noop("You do not have permission to view this object, so no change can be planned for it.")
NOTHING_CHANGED = gettext_noop("No field differs from its current value, so no change was planned.")
ONLY_SECRETS = gettext_noop("None of the submitted fields can be planned.")
NO_PLAN_PERMISSION = gettext_noop("You don't have permission to plan changes on this task.")
REWRITE = gettext_noop("The target and payload of a planned change are fixed; delete it and plan a new change.")
HISTORY = gettext_noop("Applied and cancelled changes are kept as a record and cannot be deleted.")
GONE = gettext_noop("The object this change targets has been deleted.")
STALE = gettext_noop("The object was modified after this change was planned.")
BRANCH = gettext_noop("Switch to main to apply planned changes.")


class ApplyStale(Exception):  # noqa: N818 - a result, not an error
    """Apply refused because the target changed since planning (REST 409). Nothing was written."""

    def __init__(self, change, fields, current):
        super().__init__(STALE)
        self.change, self.fields, self.current = change, fields, current


# ---------------------------------------------------------------------------------------------------- helpers


def _active(user):
    return user is not None and getattr(user, "is_authenticated", False) and getattr(user, "is_active", False)


def _db():
    return router.db_for_write(PlannedChange)


def _setting(name):
    return get_plugin_config("netbox_planning", name)


def _visible(user, obj):
    manager = getattr(type(obj), "objects", None)
    if manager is None or not hasattr(manager, "restrict"):
        return True  # no object permissions on the model (e.g. ContentType): like NetBox's own views
    return manager.restrict(user, "view").filter(pk=obj.pk).exists()


def _api_request(user):
    from rest_framework.request import Request

    http = current_request.get()
    if http is None or not isinstance(http, HttpRequest):
        http = HttpRequest()
        http.method = "POST"
        http.META = {"SERVER_NAME": "localhost", "SERVER_PORT": "80"}
    http.user = user
    request = Request(http)
    request._user = user  # DRF's lazy authentication must not run for an internal request
    return request


def _serializer_class(model):
    from utilities.api import get_serializer_for_model

    return get_serializer_for_model(model)


def _serializer(model, user, *, instance=None, data=None, partial=False):
    kwargs = {"context": {"request": _api_request(user)}}
    if data is not None:
        kwargs.update(data=data, partial=partial)
    return _serializer_class(model)(instance, **kwargs)


def _writable_fields(serializer):
    return {name: field for name, field in serializer.fields.items() if not field.read_only}


def _secret(name, field):
    return bool(SECRET.search(name)) or bool(getattr(field, "write_only", False))


def _comparable(value):
    """A JSON-safe, order-independent form of a model value, for ``before`` and stale checks."""
    if isinstance(value, Model):
        return value.pk
    if hasattr(value, "all") and callable(value.all):  # related manager
        value = list(value.all())
    if isinstance(value, (list, tuple, set)):
        items = [_comparable(v) for v in value]
        try:
            return sorted(items)
        except TypeError:
            return items
    if isinstance(value, dict):
        return {str(k): _comparable(v) for k, v in value.items()}
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return str(value.normalize()) if value == value.to_integral() else str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if value is not None and not isinstance(value, (str, int, float, bool)):
        return str(value)
    return value


def _source(serializer, name):
    field = serializer.fields.get(name)
    return getattr(field, "source", name) or name


def live_values(obj, names, serializer=None):
    """``{name: comparable live value}`` of serializer fields ``names`` on ``obj``."""
    serializer = serializer or _serializer_class(type(obj))()
    values = {}
    for name in names:
        source = _source(serializer, name)
        if source == "custom_field_data":
            values[name] = _comparable(dict(obj.custom_field_data or {}))
            continue
        if source == "*" or not source:
            continue
        try:
            value = obj
            for part in source.split("."):
                value = getattr(value, part, None)
                if value is None:
                    break
        except (FieldDoesNotExist, ValueError):
            value = None
        values[name] = _comparable(value)
    return values


def _label(model, serializer, name):
    field = serializer.fields.get(name)
    source = _source(serializer, name)
    try:
        return str(model._meta.get_field(source).verbose_name)
    except (FieldDoesNotExist, TypeError):
        pass
    label = getattr(field, "label", None)
    return str(label) if label else name.replace("_", " ")


def _display(user, model, serializer, name, value):
    """A short human-readable text for a value (model instances only if the viewer may see them)."""
    if value is None or value == "" or value == []:
        return "—"
    if isinstance(value, Model):
        return str(value) if _visible(user, value) else _("Restricted object")
    if hasattr(value, "all") and callable(value.all):
        value = list(value.all())
    if isinstance(value, (list, tuple, set)):
        return ", ".join(_display(user, model, serializer, name, v) for v in value) or "—"
    if isinstance(value, bool):
        return _("Yes") if value else _("No")
    if isinstance(value, dict):
        return ", ".join(f"{k}: {_display(user, model, serializer, name, v)}" for k, v in value.items()) or "—"
    try:
        field = model._meta.get_field(_source(serializer, name))
        choices = dict(field.flatchoices) if field.choices else {}
        if value in choices:
            return str(choices[value])
    except (FieldDoesNotExist, TypeError):
        pass
    return str(value)


def _related_instances(value):
    if isinstance(value, Model):
        yield value
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _related_instances(item)


def _refs(value):
    if hasattr(value, "all") and callable(value.all) and not isinstance(value, Model):
        value = list(value.all())
    return [
        [ContentType.objects.get_for_model(obj).pk, obj.pk]
        for obj in _related_instances(value if not isinstance(value, Model) else [value])
    ]


def _names(user, refs):
    by_type = {}
    for type_id, pk in refs:
        by_type.setdefault(type_id, []).append(pk)
    names = {}
    for type_id, pks in by_type.items():
        model = ContentType.objects.get_for_id(type_id).model_class()
        if model is None:
            continue
        manager = model.objects
        queryset = manager.restrict(user, "view") if hasattr(manager, "restrict") else manager.all()
        for obj in queryset.filter(pk__in=pks):
            names[(type_id, obj.pk)] = str(obj)
    return [names.get((type_id, pk), _("Restricted object")) for type_id, pk in refs]


def display_rows(user, change):
    """``change.display`` with related objects named as ``user`` may see them ("Restricted object" otherwise)."""
    rows = []
    for row in change.display or []:
        row = dict(row)
        refs = row.pop("refs", None)
        if refs:
            for side in ("from", "to"):
                if refs.get(side):
                    row[side] = ", ".join(_names(user, refs[side]))
        rows.append(row)
    return rows


def _check_related_visible(user, validated, names_by_source):
    """Every related object named in the payload must be visible to the user (same text as a missing object)."""
    for source, value in validated.items():
        for obj in _related_instances(value):
            if not _visible(user, obj):
                name = names_by_source.get(source, source)
                raise ValidationError({name: [_(NOT_FOUND).format(id=obj.pk)]})


def _relation(field):
    from rest_framework import serializers

    return isinstance(field, (serializers.RelatedField, serializers.ManyRelatedField, serializers.BaseSerializer))


def _has_dict(value):
    return isinstance(value, dict) or (isinstance(value, (list, tuple)) and any(isinstance(v, dict) for v in value))


def _check_ids_only(writable, payload):
    """
    Related objects are given by ID only. NetBox also accepts attribute lookups ({"name": ...}), whose "not found"
    answer differs from a hidden object's: refusing them leaves no way to probe for hidden objects by attribute.
    """
    for name, value in payload.items():
        if name in writable and _relation(writable[name]) and _has_dict(value):
            raise ValidationError({name: [_("Give related objects by their numeric ID.")]})


def _object_custom_fields(model, payload):
    """
    ``(custom field, raw value)`` for each object or multi-object custom field of ``model`` named in the payload.
    These reference objects, but their validated values are bare IDs, so the checks on related instances miss them.
    """
    named = payload.get("custom_fields")
    if not isinstance(named, dict):
        return []
    types = (CustomFieldTypeChoices.TYPE_OBJECT, CustomFieldTypeChoices.TYPE_MULTIOBJECT)
    return [
        (cf, named[cf.name]) for cf in CustomField.objects.get_for_model(model) if cf.type in types and cf.name in named
    ]


def _check_custom_field_visible(user, model, validated, payload):
    """Objects set through object custom fields must be visible, like any other related object."""
    values = validated.get("custom_field_data") or {}
    for cf, _raw in _object_custom_fields(model, payload):
        value = values.get(cf.name)
        related = cf.related_object_type.model_class()
        for pk in value if isinstance(value, list) else [value]:
            if pk in (None, ""):
                continue
            obj = related.objects.filter(pk=pk).first()
            if obj is None or not _visible(user, obj):
                raise ValidationError({"custom_fields": [_(NOT_FOUND).format(id=pk)]})


def _check_gfk_visible(user, model, target, validated):
    """A generic foreign key set by the payload must point at an object the user may view (else NetBox's text)."""
    from django.contrib.contenttypes.fields import GenericForeignKey

    for field in model._meta.private_fields:
        if not isinstance(field, GenericForeignKey):
            continue
        if field.ct_field not in validated and field.fk_field not in validated:
            continue
        content_type = validated.get(field.ct_field, getattr(target, field.ct_field, None) if target else None)
        object_id = validated.get(field.fk_field, getattr(target, field.fk_field, None) if target else None)
        if not content_type or object_id in (None, ""):
            continue
        related = content_type.model_class() if isinstance(content_type, ContentType) else None
        obj = related.objects.filter(pk=object_id).first() if related is not None else None
        if obj is not None and not _visible(user, obj):
            # NetBoxModel.clean()'s wording for a missing object (untranslated there too).
            message = f"Related object not found using the provided value: {object_id}."
            raise ValidationError({field.fk_field: [message]})


def _drf_errors(errors):
    """Flatten DRF errors into Django ValidationError form ({field: [messages]})."""

    def flatten(value):
        if isinstance(value, dict):
            return [f"{k}: {m}" for k, v in value.items() for m in flatten(v)]
        if isinstance(value, (list, tuple)):
            return [m for v in value for m in flatten(v)]
        return [str(value)]

    if isinstance(errors, dict):
        return ValidationError({str(k): flatten(v) for k, v in errors.items()})
    return ValidationError(flatten(errors))


def _journal(obj, user, text, kind="info"):
    from extras.models import JournalEntry
    from netbox.models.features import JournalingMixin

    if not isinstance(obj, JournalingMixin):
        return

    entry = JournalEntry(assigned_object=obj, created_by=user, kind=kind, comments=text)
    entry.full_clean()
    entry.save()


def _changelog(change, message):
    change._changelog_message = message


def _branch_active():
    try:
        from netbox_branching.contextvars import active_branch
    except ImportError:
        return False
    return active_branch.get() is not None


def _target_model(change):
    model = change.object_type.model_class()
    if model is None:
        raise ValidationError({"object_type": _(UNKNOWN_TYPE)})
    return model


# ---------------------------------------------------------------------------------------------------- plan


def resolve_type(value):
    """A ContentType from "app_label.model", a ContentType or a pk; ValidationError if not plannable."""
    content_type = value
    if isinstance(value, str) and "." in value:
        app_label, _sep, model = value.lower().partition(".")
        content_type = ContentType.objects.filter(app_label=app_label, model=model).first()
    elif isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
        content_type = ContentType.objects.filter(pk=int(value)).first()
    if not isinstance(content_type, ContentType) or content_type.model_class() is None:
        raise ValidationError({"object_type": _(UNKNOWN_TYPE)})
    if is_plan_denied(content_type):
        raise ValidationError({"object_type": _(DENIED_TYPE)})
    if not is_plannable(content_type):
        raise ValidationError({"object_type": _(UNKNOWN_TYPE)})
    return content_type


def diff(user, content_type, target, payload):
    """
    Validate ``payload`` against the target's serializer without writing; returns ``(payload, before, display)``
    for the keys that change. Raises ValidationError (serializer errors, empty or secret-only payloads).
    """
    model = content_type.model_class()
    if not isinstance(payload, dict) or not payload:
        raise ValidationError({"payload": _(EMPTY_PAYLOAD)})
    probe = _serializer(model, user)
    writable = _writable_fields(probe)
    kept = {k: v for k, v in payload.items() if k in writable and not _secret(k, writable[k])}
    if isinstance(kept.get("custom_fields"), dict):  # secret-named custom fields are stripped too (T5)
        kept["custom_fields"] = {k: v for k, v in kept["custom_fields"].items() if not SECRET.search(str(k))}
        if not kept["custom_fields"]:
            del kept["custom_fields"]
    if not kept:
        raise ValidationError({"payload": _(ONLY_SECRETS)})

    _check_ids_only(writable, kept)
    if any(_has_dict(raw) for _cf, raw in _object_custom_fields(model, kept)):
        raise ValidationError({"custom_fields": [_("Give related objects by their numeric ID.")]})
    before = live_values(target, kept, probe) if target is not None else {}
    # Validate on a separate copy: NetBox's ValidatedModelSerializer.validate() sets attributes on its instance.
    copy = model.objects.get(pk=target.pk) if target is not None else None
    serializer = _serializer(model, user, instance=copy, data=kept, partial=target is not None)
    if not serializer.is_valid():
        raise _drf_errors(serializer.errors)
    validated = serializer.validated_data
    names_by_source = {_source(probe, name): name for name in kept}
    _check_related_visible(user, validated, names_by_source)
    _check_gfk_visible(user, model, target, validated)
    _check_custom_field_visible(user, model, validated, kept)

    stored, old, display = {}, {}, []
    for name, raw in kept.items():
        source = _source(probe, name)
        new_value = validated.get(source, validated.get(name))
        new_comparable = _comparable(new_value)
        if source == "custom_field_data" and target is not None:
            current = dict(target.custom_field_data or {})
            new_comparable = {**current, **(new_comparable or {})} if isinstance(new_comparable, dict) else current
        if target is not None and before.get(name) == new_comparable:
            continue
        stored[name] = raw
        if target is not None:
            old[name] = before.get(name)
        live = _live_object_value(target, probe, name)
        row = {
            "field": name,
            "label": _label(model, probe, name),
            "from": _display(user, model, probe, name, live) if target is not None else "—",
            "to": _display(user, model, probe, name, new_value),
        }
        # Related objects are named per viewer when shown (display_rows): keep their references.
        refs = {"from": _refs(live) if target is not None else [], "to": _refs(new_value)}
        if refs["from"] or refs["to"]:
            row["refs"] = refs
        display.append(row)
    if not stored:
        raise ValidationError({"payload": _(NOTHING_CHANGED)})
    return stored, old, display


def _live_object_value(target, serializer, name):
    if target is None:
        return None
    source = _source(serializer, name)
    if source == "custom_field_data":
        return dict(target.custom_field_data or {})
    value = target
    for part in (source or name).split("."):
        value = getattr(value, part, None)
        if value is None:
            return None
    return value


def plan(user, task, *, object_type, object_id=None, payload=None, kind=None, planned_for=None, note=""):
    """Record a planned change on ``task``. Returns the PlannedChange. PermissionDenied / ValidationError."""
    if not _active(user) or not user.has_perm("netbox_planning.add_plannedchange"):
        raise PermissionDenied(_(NO_PLAN_PERMISSION))
    if task is None or not Task.objects.restrict(user, "view").filter(pk=task.pk).exists():
        raise PermissionDenied(_(NO_PLAN_PERMISSION))
    content_type = resolve_type(object_type)
    kind = kind or (PlannedChangeKindChoices.UPDATE if object_id else PlannedChangeKindChoices.CREATE)
    if kind not in PlannedChangeKindChoices.values():
        raise ValidationError({"kind": _("Choose “update” or “create”.")})
    model = content_type.model_class()
    target = None
    if kind == PlannedChangeKindChoices.UPDATE:
        if object_id in (None, ""):
            raise ValidationError({"object_id": _(NEED_OBJECT)})
        try:
            object_id = int(object_id)
        except (TypeError, ValueError):
            raise PermissionDenied(_(NO_VIEW_TARGET)) from None
        target = model.objects.restrict(user, "view").filter(pk=object_id).first()
        if target is None:  # missing and hidden objects get the same answer
            raise PermissionDenied(_(NO_VIEW_TARGET))
    else:
        object_id = None
    stored, before, display = diff(user, content_type, target, payload)

    with transaction.atomic(using=_db()):
        change = PlannedChange(
            task=task,
            kind=kind,
            object_type=content_type,
            object_id=object_id,
            payload=stored,
            before=before,
            display=display,
            planned_for=planned_for,
            note=(note or "")[:200],
            created_by=user,
        )
        change.full_clean()
        change.save()
        if not PlannedChange.objects.restrict(user, "add").filter(pk=change.pk).exists():
            raise PermissionDenied(_(NO_PLAN_PERMISSION))
        linked = TaskObject.objects.filter(task=task, object_type=content_type, object_id=object_id)
        if target is not None and is_linkable(content_type) and not linked.exists():
            link = TaskObject(task=task, object_type=content_type, object_id=object_id)
            link._changelog_message = _("Linked by planned change #{pk}.").format(pk=change.pk)
            link.save()
    return change


# ---------------------------------------------------------------------------------------------------- lifecycle


def _locked(user, change, action, message):
    """Lock the change row; PermissionDenied unless ``user`` holds ``action`` on it (constraints included)."""
    if not _active(user):
        raise PermissionDenied(_(message))
    locked = PlannedChange.objects.select_for_update().filter(pk=change.pk).first()
    if locked is None or not PlannedChange.objects.restrict(user, action).filter(pk=change.pk).exists():
        raise PermissionDenied(_(message))
    return locked


def approve(user, change, comment=""):
    with transaction.atomic(using=_db()):
        change = _locked(user, change, "approve", gettext_noop("You don't have permission to approve this change."))
        if change.state != S.PLANNED:
            raise ValidationError(_("Only a planned change can be approved."))
        if change.created_by_id == user.pk and not _setting("allow_self_approval"):
            raise PermissionDenied(_("You can't approve a change you planned yourself."))
        change.state = S.APPROVED
        change.approved_by = user
        change.approved_at = timezone.now()
        _keep_date(change)
        _changelog(change, comment[:200] if comment else "")
        change.save()
        text = _("Planned change #{pk} approved.").format(pk=change.pk)
        _journal(change.task, user, f"{text} {comment}".strip() if comment else text)
    return change


def revoke(user, change):
    with transaction.atomic(using=_db()):
        change = _locked(user, change, "approve", gettext_noop("You don't have permission to revoke this approval."))
        if change.state != S.APPROVED:
            raise ValidationError(_("Only an approved change can have its approval revoked."))
        _set_revoked(change)
        change.save()
        _journal(change.task, user, _("Approval of planned change #{pk} revoked.").format(pk=change.pk))
    return change


def _keep_date(change):
    """
    Copy the task's due date into an undated change when it is approved, applied or cancelled: the date that was
    decided then stays the change's date when the task is rescheduled later (task form, calendar, bulk edit, REST).
    Approval follows the date: a new date for an approved change goes through ``update``, which revokes it.
    """
    if change.planned_for is None and change.task.due_date is not None:
        change.planned_for = change.task.due_date


def _set_revoked(change):
    change.state = S.PLANNED
    change.approved_by = None
    change.approved_at = None


def cancel(user, change, reason=""):
    with transaction.atomic(using=_db()):
        change = _locked(user, change, "change", gettext_noop("You don't have permission to cancel this change."))
        if change.state not in S.OPEN:
            raise ValidationError(_("Only an open change can be cancelled."))
        change.state = S.CANCELLED
        _keep_date(change)
        _changelog(change, (reason or "")[:200])
        change.save()
        text = _("Planned change #{pk} cancelled.").format(pk=change.pk)
        _journal(change.task, user, f"{text} {reason}".strip() if reason else text)
    return change


def update(user, change, **fields):
    """Change ``note`` and/or ``planned_for``; a new date on an approved change revokes the approval (T2)."""
    unknown = set(fields) - {"note", "planned_for"}
    if unknown:
        raise ValidationError(_(REWRITE))
    with transaction.atomic(using=_db()):
        change = _locked(
            user, change, "change", gettext_noop("You don't have permission to change this planned change.")
        )
        if change.state not in (S.PLANNED, S.APPROVED):
            raise ValidationError(_("Only a planned or approved change can be edited."))
        revoked = False
        if "planned_for" in fields and fields["planned_for"] != change.planned_for:
            change.planned_for = fields["planned_for"]
            if change.state == S.APPROVED:
                _set_revoked(change)
                revoked = True
        if "note" in fields:
            change.note = (fields["note"] or "")[:200]
        change.full_clean()
        change.save()
        if revoked:
            _journal(
                change.task,
                user,
                _("Approval of planned change #{pk} revoked: its date changed.").format(pk=change.pk),
            )
    return change


def delete(user, change):
    with transaction.atomic(using=_db()):
        change = _locked(
            user, change, "delete", gettext_noop("You don't have permission to delete this planned change.")
        )
        if change.state not in S.DELETABLE:
            raise ValidationError(_(HISTORY))
        change.delete()


def _ready_to_apply(change):
    """Approved (also after a failed attempt), or planned or failed while approval is not required."""
    if change.state == S.APPROVED or (change.state == S.FAILED and change.approved_by_id is not None):
        return True
    return change.state in (S.PLANNED, S.FAILED) and not _setting("require_approval")


def _fail(user, change, message):
    change.state = S.FAILED
    change.failure = message[:2000]
    change.save()
    _journal(change.task, user, _("Planned change #{pk} failed: {message}").format(pk=change.pk, message=message))
    return change


def apply(user, change, *, confirm=False, overwrite=False):
    """
    Apply ``change``. Returns the change (``applied``, or ``failed`` with ``failure`` set when the target is gone
    or rejects the payload). Raises PermissionDenied, ValidationError, or ApplyStale (nothing written).
    """
    if not confirm:
        raise ValidationError({"confirm": _("Confirm that the change should be applied now.")})
    if _branch_active():
        raise ValidationError(_(BRANCH))
    from ..signals import planned_change_applied

    with transaction.atomic(using=_db()):
        change = _locked(user, change, "change", gettext_noop("You don't have permission to apply this change."))
        if _ready_to_apply(change):
            pass
        elif change.state in (S.PLANNED, S.FAILED):
            raise ValidationError(_("This change needs approval before it can be applied."))
        else:
            raise ValidationError(_("Only an approved change can be applied."))

        model = _target_model(change)
        update_kind = change.kind == PlannedChangeKindChoices.UPDATE
        action = "change" if update_kind else "add"
        if not user.has_perm(f"{model._meta.app_label}.{action}_{model._meta.model_name}"):
            if update_kind:
                raise PermissionDenied(_("You don't have permission to change this object."))
            raise PermissionDenied(_("You don't have permission to add objects of this type."))
        target = None
        if update_kind:
            target = model.objects.select_for_update().filter(pk=change.object_id).first()
            if target is None:
                return _fail(user, change, _(GONE))
            if not model.objects.restrict(user, "change").filter(pk=target.pk).exists():
                raise PermissionDenied(_("You don't have permission to change this object."))
            stale = stale_fields(change, target)
            if stale and not overwrite:
                raise ApplyStale(change, stale, live_values(target, stale))
            if stale:
                current = live_values(target, stale)
                change.before = {**change.before, **{f"overwritten:{k}": v for k, v in current.items()}}

        serializer = _serializer(model, user, instance=target, data=dict(change.payload), partial=update_kind)
        if not serializer.is_valid():
            messages = _drf_errors(serializer.errors).messages
            return _fail(user, change, "; ".join(messages))
        probe = _serializer_class(model)()
        try:
            _check_related_visible(user, serializer.validated_data, {_source(probe, n): n for n in change.payload})
            _check_gfk_visible(user, model, target, serializer.validated_data)
            _check_custom_field_visible(user, model, serializer.validated_data, change.payload)
        except ValidationError as exc:
            return _fail(user, change, "; ".join(exc.messages))

        try:
            with transaction.atomic(using=router.db_for_write(model)), change_logging(user):
                obj = serializer.save()
                if not model.objects.restrict(user, action).filter(pk=obj.pk).exists():
                    raise PermissionDenied(_("The result would be outside the objects you may change."))
                request = current_request.get()
                rows = "; ".join(f"{r['label']}: {r['from']} → {r['to']}" for r in display_rows(user, change))
                _journal(obj, user, _("Applied planned change #{pk}: {rows}").format(pk=change.pk, rows=rows))
        except ValidationError as exc:
            return _fail(user, change, "; ".join(exc.messages))

        change.state = S.APPLIED
        change.applied_by = user
        change.applied_at = timezone.now()
        _keep_date(change)
        change.failure = ""
        change.request_id = getattr(request, "id", None)
        if not update_kind:
            change.created_object_id = obj.pk
        change.save()
        _journal(
            change.task,
            user,
            # The task journal is read by everyone who may view the task, so it does not name the target (M7).
            _("Planned change #{pk} applied.").format(pk=change.pk),
        )
        applied = change

        def send():
            for receiver, result in planned_change_applied.send_robust(sender=PlannedChange, change=applied, user=user):
                if isinstance(result, Exception):
                    import logging

                    logging.getLogger("netbox_planning.signals").error(
                        "planned_change_applied receiver %r failed", receiver, exc_info=result
                    )

        transaction.on_commit(send, using=_db())
    return change


# ---------------------------------------------------------------------------------------------------- checks


def live_display(user, change):
    """``{field: text}`` of the target's current values of the planned fields (detail page "Live now")."""
    if change.kind != PlannedChangeKindChoices.UPDATE or not change.object_id:
        return {}
    model = change.object_type.model_class()
    target = model.objects.filter(pk=change.object_id).first() if model is not None else None
    if target is None:
        return {}
    probe = _serializer_class(model)()
    return {
        name: _display(user, model, probe, name, _live_object_value(target, probe, name)) for name in change.payload
    }


def allowed_actions(user, change):
    """Which lifecycle buttons ``user`` gets on ``change`` (the services check again on POST)."""
    if not _active(user):
        return set()
    allowed = set()
    rows = PlannedChange.objects.filter(pk=change.pk)

    def holds(action):
        return PlannedChange.objects.restrict(user, action).filter(pk__in=rows.values("pk")).exists()

    state = change.state
    self_approval = change.created_by_id != user.pk or _setting("allow_self_approval")
    if state == S.PLANNED and self_approval and holds("approve"):
        allowed.add("approve")
    if state == S.APPROVED and holds("approve"):
        allowed.add("revoke")
    if holds("change"):
        if state in S.OPEN:
            allowed.add("cancel")
        if state in (S.PLANNED, S.APPROVED):
            allowed.add("edit")
        model = change.object_type.model_class()
        if _ready_to_apply(change) and model is not None:
            action = "change" if change.kind == PlannedChangeKindChoices.UPDATE else "add"
            if user.has_perm(f"{model._meta.app_label}.{action}_{model._meta.model_name}"):
                allowed.add("apply")
    if state in S.DELETABLE and holds("delete"):
        allowed.add("delete")
    return allowed


def stale_fields(change, target=None):
    """Payload keys whose live value differs from ``before`` (open updates only)."""
    if change.kind != PlannedChangeKindChoices.UPDATE or change.state not in S.OPEN:
        return []
    if target is None:
        target = change.object
    if target is None:
        return []
    live = live_values(target, list(change.payload))
    return sorted(k for k in change.payload if k in change.before and live.get(k) != change.before.get(k))


def _window_span(window):
    """First and last local day of a window; its end is exclusive (a window ending at midnight ends the day before)."""
    start = window.starts_at
    end = window.effective_end
    if end > start:
        end -= datetime.timedelta(microseconds=1)
    return timezone.localdate(start), timezone.localdate(end)


def checks(user, changes):
    """
    ``{pk: {"stale": bool, "stale_fields": [...], "conflicts": [...]}}`` for ``changes`` (ARCHITECTURE 6). Other
    changes, windows and impacts take part only if ``user`` may view them, so a warning never reveals them.
    """
    changes = list(changes)
    result = {c.pk: {"stale": False, "stale_fields": [], "conflicts": []} for c in changes}
    open_changes = [c for c in changes if c.state in S.OPEN]
    if not open_changes:
        return result
    today = timezone.localdate()
    targets = {(c.object_type_id, c.object_id) for c in open_changes if c.object_id}

    others = []
    if targets:
        query = Q(pk__in=[])
        for type_id, object_id in targets:
            query |= Q(object_type_id=type_id, object_id=object_id)
        others = list(
            PlannedChange.objects.restrict(user, "view")
            .filter(query, state__in=(S.PLANNED, S.APPROVED))
            .only("pk", "task_id", "object_type_id", "object_id", "payload")
        )

    dates = [c.effective_date for c in open_changes if c.effective_date]
    windows, impacts = [], {}
    if dates and targets:
        lo = min(dates)
        hi = max(dates) + datetime.timedelta(days=1)
        start = timezone.make_aware(datetime.datetime.combine(lo, datetime.time.min))
        end = timezone.make_aware(datetime.datetime.combine(hi, datetime.time.min))
        windows = list(MaintenanceWindow.objects.restrict(user, "view").open().overlapping(start, end))
        if windows:
            query = Q(pk__in=[])
            for type_id, object_id in targets:
                query |= Q(object_type_id=type_id, object_id=object_id)
            for impact in MaintenanceImpact.objects.restrict(user, "view").filter(
                query, window_id__in=[w.pk for w in windows]
            ):
                impacts.setdefault((impact.object_type_id, impact.object_id), set()).add(impact.window_id)
    by_pk = {w.pk: w for w in windows}

    # Live targets of the open updates, one query per type (Phase 5: no query per change). Unrestricted on
    # purpose: staleness compares stored values; what the user sees is decided by the serializer.
    live = {}
    wanted = {}
    for c in open_changes:
        if c.kind == PlannedChangeKindChoices.UPDATE and c.object_id:
            wanted.setdefault(c.object_type_id, set()).add(c.object_id)
    for type_id, pks in wanted.items():
        model = ContentType.objects.get_for_id(type_id).model_class()
        if model is not None:
            live.update(((type_id, obj.pk), obj) for obj in model._base_manager.filter(pk__in=pks))

    for change in open_changes:
        entry = result[change.pk]
        if change.kind == PlannedChangeKindChoices.UPDATE:
            target = live.get((change.object_type_id, change.object_id))
            entry["stale_fields"] = stale_fields(change, target) if target is not None else []
            entry["stale"] = bool(entry["stale_fields"])
            if target is None:
                entry["conflicts"].append({"type": "gone", "message": _(GONE)})
        keys = set(change.payload)
        for other in others:
            if other.pk == change.pk or (other.object_type_id, other.object_id) != (
                change.object_type_id,
                change.object_id,
            ):
                continue
            shared = sorted(keys & set(other.payload))
            if shared:
                entry["conflicts"].append(
                    {
                        "type": "overlap",
                        "change": other.pk,
                        "task": other.task_id,
                        "fields": shared,
                        "message": _("Planned change #{pk} also changes {fields}.").format(
                            pk=other.pk, fields=", ".join(shared)
                        ),
                    }
                )
        date = change.effective_date
        if date is None:
            continue
        if date < today:
            entry["conflicts"].append({"type": "past", "message": _("The planned date is in the past.")})
        task_window = change.task.maintenance_window if change.task.maintenance_window_id else None
        if task_window is not None and _visible(user, task_window):
            lo, hi = _window_span(task_window)
            if not lo <= date <= hi:
                entry["conflicts"].append(
                    {
                        "type": "outside_window",
                        "window": task_window.pk,
                        "message": _("The planned date is outside the task's maintenance window."),
                    }
                )
        for window_id in sorted(impacts.get((change.object_type_id, change.object_id), ())):
            window = by_pk[window_id]
            lo, hi = _window_span(window)
            if not lo <= date <= hi or (task_window is not None and window.pk == task_window.pk):
                continue
            if window.change_freeze:
                entry["conflicts"].append(
                    {
                        "type": "freeze",
                        "window": window.pk,
                        "message": _("The planned date is inside the change freeze “{name}”.").format(name=window.name),
                    }
                )
            else:
                kind = _("outage") if window.kind == MaintenanceKindChoices.OUTAGE else _("maintenance")
                entry["conflicts"].append(
                    {
                        "type": "window",
                        "window": window.pk,
                        "message": _("The object is affected by {kind} “{name}” on the planned date.").format(
                            kind=kind, name=window.name
                        ),
                    }
                )
    return result


def object_summary(user, obj):
    """Open planned changes on ``obj`` visible to ``user``: ``{count, next_date, next_task}`` (badge, tab)."""
    content_type = ContentType.objects.get_for_model(obj)
    changes = list(
        PlannedChange.objects.restrict(user, "view")
        .filter(object_type=content_type, object_id=obj.pk, state__in=S.OPEN)
        .select_related("task")
    )
    if not changes:
        return {"count": 0, "next_date": None, "next_task": None}
    dated = sorted((c for c in changes if c.effective_date), key=lambda c: (c.effective_date, c.pk))
    first = dated[0] if dated else None
    return {
        "count": len(changes),
        "next_date": first.effective_date if first else None,
        "next_task": first.task if first else None,
    }


def target_map(user, content_type=None):
    """REST ``map``: open changes per target, visible changes only."""
    queryset = (
        PlannedChange.objects.restrict(user, "view")
        .filter(state__in=S.OPEN, object_id__isnull=False)
        .select_related("task", "object_type")
    )
    if content_type is not None:
        queryset = queryset.filter(object_type=content_type)
    targets = {}
    for change in queryset:
        key = f"{change.object_type.app_label}.{change.object_type.model}:{change.object_id}"
        entry = targets.setdefault(key, {"count": 0, "tasks": set(), "items": []})
        entry["count"] += 1
        entry["tasks"].add(change.task_id)
        entry["items"].append(change)
    out = {}
    for key, entry in targets.items():
        items = sorted(entry["items"], key=lambda c: (c.effective_date or datetime.date.max, c.pk))
        first = items[0]
        out[key] = {
            "count": entry["count"],
            "tasks": len(entry["tasks"]),
            "task_id": first.task_id,
            "task_title": first.task.title,
            "next_due": first.effective_date.isoformat() if first.effective_date else None,
            "samples": [
                {"id": c.pk, "fields": [r.get("label") for r in c.display or []], "state": c.state} for c in items[:3]
            ],
        }
    return {"targets": out}
