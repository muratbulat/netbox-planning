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

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from ..choices import ImpactLevelChoices
from ..models import MaintenanceImpact, MaintenanceWindow
from ..utils.object_types import linkable_object_types

__all__ = ("CANNOT_VIEW", "ImpactSpec", "add_impacts", "find_by_reference", "replace_impacts", "resolve_targets")

CANNOT_VIEW = gettext_noop("Impact on an object this token cannot view.")
NO_ADD = gettext_noop("You need permission to add impacts.")
NO_CHANGE = gettext_noop("You need permission to change impacts.")
NO_DELETE = gettext_noop("You need permission to delete impacts.")
DUPLICATE = gettext_noop("An object is listed more than once.")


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
