"""
Maintenance window impacts and provider-notice lookup (API_SPECIFICATION.md section 5).

The one place that writes impacts on behalf of a user outside the plain impact endpoint and form. The window
create form, nested ``impacts`` on API create and the ``ingest`` action all call it, so they apply the same
rules:

- Each target must be a linkable object type and visible to the user; a missing and a hidden object give the
  same refusal, so the answer never confirms that a hidden object exists (SECURITY_AND_PERMISSIONS 1.2).
- Adding, changing and removing impacts needs the matching ``netbox_planning`` permission, constraints
  included (checked on the saved rows, as NetBox does for its own writes).
- Replacing the set touches only impacts the user can see; impacts the user cannot view are kept, also when the
  request lists their target (the answer must not reveal them).

Callers run inside a transaction: any refusal raises, and the caller's transaction rolls everything back.
"""

from dataclasses import dataclass

from circuits.models import Provider
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Q
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from netbox.api.viewsets.mixins import discard_events_on_rollback

from ..choices import ImpactLevelChoices
from ..models import MaintenanceImpact, MaintenanceWindow
from ..utils.object_types import linkable_object_types

__all__ = (
    "CANNOT_VIEW",
    "ImpactSpec",
    "add_impacts",
    "clean_reference",
    "deleted_object_label",
    "find_by_reference",
    "impact_spec",
    "ingest_window",
    "orphan_impacts",
    "replace_impacts",
    "require_ingest_permission",
    "resolve_provider",
    "resolve_targets",
)

CANNOT_VIEW = gettext_noop("This token has no view access to an affected object.")
NO_ADD = gettext_noop("You need permission to add impacts.")
NO_CHANGE = gettext_noop("You need permission to change impacts.")
NO_DELETE = gettext_noop("You need permission to delete impacts.")
DUPLICATE = gettext_noop("An object is listed more than once.")
NO_INGEST = gettext_noop("Ingesting notices needs permission to add and change maintenance windows.")
NO_PROVIDER = gettext_noop("A provider notice needs its provider.")
NO_REFERENCE = gettext_noop("A provider notice needs its reference.")
UNKNOWN_PROVIDER = gettext_noop("Unknown provider: {value}.")
REFERENCE_TAKEN = gettext_noop("This provider already has a window with this reference.")
BAD_IMPACT = gettext_noop("An impact is an object, an (object, level) pair or a dict with object, level and note.")


@dataclass
class ImpactSpec:
    """One requested impact: a target given by type and ID, with optional level and note."""

    object_type: object  # ContentType
    object_id: int
    level: str | None = None  # None: default (outage) on create, unchanged on replace
    note: str | None = None  # None: empty on create, unchanged on replace


def resolve_targets(user, specs, *, message=CANNOT_VIEW):
    """Return ``[(target, spec), ...]``; refuse types that cannot be impacted and objects the user cannot view."""
    allowed_types = set(linkable_object_types().values_list("pk", flat=True))
    seen, resolved = set(), []
    for spec in specs:
        key = (spec.object_type.pk, int(spec.object_id))
        if key in seen:
            raise ValidationError(_(DUPLICATE))
        seen.add(key)
        model = spec.object_type.model_class()
        if spec.object_type.pk not in allowed_types or model is None:
            raise ValidationError(_("Objects of this type cannot be impacted."))
        target = model.objects.restrict(user, "view").filter(pk=spec.object_id).first()
        if target is None:
            raise PermissionDenied(_(message))
        resolved.append((target, spec))
    return resolved


def _require(user, action, message):
    if not user.has_perm(f"netbox_planning.{action}_maintenanceimpact"):
        raise PermissionDenied(_(message))


def _check_constraints(user, action, impacts, message):
    pks = [impact.pk for impact in impacts]
    if pks and MaintenanceImpact.objects.restrict(user, action).filter(pk__in=pks).count() != len(set(pks)):
        raise PermissionDenied(_(message))


def _save(impact, user):
    impact._planning_user = user
    impact.full_clean()
    impact.save()
    return impact


def add_impacts(user, window, specs, *, message=CANNOT_VIEW):
    """Create impacts of ``window`` on the given targets. Returns the new impacts."""
    if not specs:
        return []
    _require(user, "add", NO_ADD)
    created = [
        _save(
            MaintenanceImpact(
                window=window, object=target, level=spec.level or ImpactLevelChoices.OUTAGE, note=spec.note or ""
            ),
            user,
        )
        for target, spec in resolve_targets(user, specs, message=message)
    ]
    _check_constraints(user, "add", created, NO_ADD)
    return created


def replace_impacts(user, window, specs):
    """
    Make the user-visible impacts of ``window`` equal ``specs``: add missing targets, update level and note,
    remove visible impacts that are not listed. Impacts the user cannot see are left alone, also when their target
    is listed: adding a second impact would fail on the unique constraint and so reveal the hidden one.
    """
    wanted = {(spec.object_type.pk, target.pk): (target, spec) for target, spec in resolve_targets(user, specs)}
    visible = {
        (impact.object_type_id, impact.object_id): impact
        for impact in MaintenanceImpact.objects.restrict(user, "view").filter(window=window)
    }
    hidden = set(
        MaintenanceImpact.objects.filter(window=window)
        .exclude(pk__in=[impact.pk for impact in visible.values()])
        .values_list("object_type_id", "object_id")
    )
    removed = [impact for key, impact in visible.items() if key not in wanted]
    if removed:
        _require(user, "delete", NO_DELETE)
        _check_constraints(user, "delete", removed, NO_DELETE)
        for impact in removed:
            impact.snapshot()
            impact.delete()

    changed = []
    for key, (_target, spec) in wanted.items():
        impact = visible.get(key)
        if impact is None:
            continue
        level = spec.level or impact.level
        note = spec.note if spec.note is not None else impact.note
        if (level, note) != (impact.level, impact.note):
            impact.snapshot()
            impact.level, impact.note = level, note
            changed.append(impact)
    if changed:
        _require(user, "change", NO_CHANGE)
        _check_constraints(user, "change", changed, NO_CHANGE)
        for impact in changed:
            _save(impact, user)
        _check_constraints(user, "change", changed, NO_CHANGE)

    new = [spec for key, (_target, spec) in wanted.items() if key not in visible and key not in hidden]
    return add_impacts(user, window, new)


def find_by_reference(provider, external_ref):
    """The window a provider notice refers to, if any (unique per provider and reference)."""
    if provider is None or not external_ref:
        return None
    return MaintenanceWindow.objects.filter(provider=provider, external_ref=external_ref).first()


#
# Provider notices: the one write path of REST ``ingest`` and ``integration.schedule_maintenance``
#


class LostRace(Exception):
    """A concurrent ingest created the window for the same provider and reference first."""


def require_ingest_permission(user):
    if not (
        user.has_perm("netbox_planning.add_maintenancewindow")
        and user.has_perm("netbox_planning.change_maintenancewindow")
    ):
        raise PermissionDenied(_(NO_INGEST))


def clean_reference(value):
    value = str(value or "").strip()
    if not value:
        raise ValidationError({"external_ref": _(NO_REFERENCE)})
    if len(value) > MaintenanceWindow._meta.get_field("external_ref").max_length:
        raise ValidationError({"external_ref": _("Ensure this value has at most 120 characters.")})
    return value


def resolve_provider(user, value):
    """A Provider the user may view, from an instance, ID, slug or ``{"id"|"slug": ...}``; hidden equals unknown."""
    if isinstance(value, dict):
        value = value.get("id", value.get("slug"))
    if isinstance(value, Provider):
        value = value.pk
    if value in (None, ""):
        raise ValidationError({"provider": _(NO_PROVIDER)})
    providers = Provider.objects.restrict(user, "view")
    text = str(value).strip()
    provider = providers.filter(pk=int(text)).first() if text.isdigit() else providers.filter(slug=text).first()
    if provider is None:
        raise ValidationError({"provider": _(UNKNOWN_PROVIDER).format(value=text)})
    return provider


def impact_spec(item):
    """An ImpactSpec from a model instance, an ``(object, level)`` pair or a dict (``object`` or type and ID)."""
    level = note = None
    target = None
    object_type = object_id = None
    if isinstance(item, ImpactSpec):
        return item
    if isinstance(item, dict):
        unknown = set(item) - {"object", "object_type", "object_id", "level", "note"}
        if unknown:
            raise ValidationError(_(BAD_IMPACT))
        target = item.get("object")
        object_type, object_id = item.get("object_type"), item.get("object_id")
        level, note = item.get("level"), item.get("note")
    elif isinstance(item, (tuple, list)) and len(item) == 2:
        target, level = item
    else:
        target = item
    if target is not None:
        if getattr(target, "pk", None) is None or not hasattr(target, "_meta"):
            raise ValidationError(_(BAD_IMPACT))
        object_type, object_id = ContentType.objects.get_for_model(target), target.pk
    if isinstance(object_type, str):
        try:
            app_label, model = object_type.lower().split(".")
            object_type = ContentType.objects.get_by_natural_key(app_label, model)
        except (ValueError, ContentType.DoesNotExist):
            raise ValidationError(_("Objects of this type cannot be impacted.")) from None
    if not isinstance(object_type, ContentType):
        raise ValidationError(_(BAD_IMPACT))
    try:
        object_id = int(object_id)
    except (TypeError, ValueError):
        raise ValidationError(_(BAD_IMPACT)) from None
    if level is not None and level not in ImpactLevelChoices.values():
        raise ValidationError(
            {"level": _("Select a valid choice. %(value)s is not one of the available choices.") % {"value": level}}
        )
    if note is not None and len(str(note)) > 200:
        raise ValidationError({"note": _("Ensure this value has at most 200 characters.")})
    return ImpactSpec(
        object_type=object_type, object_id=object_id, level=level, note=None if note is None else str(note)
    )


def ingest_window(user, provider, external_ref, *, save, specs=None, update=True, errors=(ValidationError,)):
    """
    Create or update the window of (``provider``, ``external_ref``) for ``user`` and replace its visible impacts
    with ``specs`` when that is not None. Returns ``(window, created)``.

    ``save(existing)`` validates and saves the window fields (``existing`` is None on create; its snapshot is
    taken) and returns the window; it raises one of ``errors`` for invalid input. The caller runs the permission
    check (``require_ingest_permission``) and resolves provider and reference. One transaction; a concurrent first
    notice for the same reference is retried once as an update; queued events are discarded on rollback.
    Raises ValidationError keyed ``external_ref`` when the reference is taken by a window the user may not change
    (hidden and unchangeable windows give the answer the unique constraint gives), keyed ``impacts`` for impact
    errors, and PermissionDenied when the saved row falls outside the user's permission constraints.
    """
    for attempt in (1, 2):
        try:
            return _ingest_once(user, provider, external_ref, save, specs, update, errors)
        except LostRace:
            if attempt == 2:
                raise ValidationError({"external_ref": _(REFERENCE_TAKEN)}) from None


def _ingest_once(user, provider, external_ref, save, specs, update, errors):
    using = router.db_for_write(MaintenanceWindow)
    with transaction.atomic(using=using), discard_events_on_rollback(MaintenanceWindow, using=using):
        existing = (
            MaintenanceWindow.objects.select_for_update()
            .filter(pk=getattr(find_by_reference(provider, external_ref), "pk", None))
            .first()
        )
        if existing is not None:
            if not MaintenanceWindow.objects.restrict(user, "change").filter(pk=existing.pk).exists():
                raise ValidationError({"external_ref": _(REFERENCE_TAKEN)})
            if not update:
                return existing, False
            existing.snapshot()
        try:
            with transaction.atomic(using=using):
                window = save(existing)
        except errors:
            # The validation error of a window created since the lookup above.
            if existing is None and find_by_reference(provider, external_ref) is not None:
                raise LostRace() from None
            raise
        except IntegrityError:
            # The window was created between validation and this INSERT.
            if existing is None and find_by_reference(provider, external_ref) is None:
                raise
            raise LostRace() from None
        action = "change" if existing else "add"
        if not MaintenanceWindow.objects.restrict(user, action).filter(pk=window.pk).exists():
            raise PermissionDenied()
        if specs is not None:
            try:
                replace_impacts(user, window, specs)
            except ValidationError as e:
                raise ValidationError({"impacts": e.messages}) from e
    return window, existing is None


#
# Impacts whose target no longer exists (DATA_MODEL 4.9)
#


def orphan_impacts(window=None):
    """
    Impacts whose target row no longer exists, unrestricted (a maintenance job or command, not a user view).
    One query per target type present, never one per row. Types whose model is not installed are skipped: their
    rows are not known to be orphaned. ``window``: a MaintenanceWindow or ID to limit the result.
    """
    impacts = MaintenanceImpact.objects.all()
    if window is not None:
        impacts = impacts.filter(window=window)
    type_ids = impacts.values_list("object_type_id", flat=True).distinct().order_by()
    query = Q(pk__in=[])
    for content_type in ContentType.objects.filter(pk__in=list(type_ids)):
        model = content_type.model_class()
        if model is None:
            continue
        query |= Q(object_type=content_type) & ~Q(object_id__in=model._base_manager.values("pk"))
    return impacts.filter(query)


def deleted_object_label(impact):
    """Placeholder for an impact whose target is gone: the object type and ID, never a name."""
    return _("Deleted object ({type} #{id})").format(type=impact.object_type, id=impact.object_id)
