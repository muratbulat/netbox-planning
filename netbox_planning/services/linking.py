"""
Linking objects and adding references to a task (API_SPECIFICATION.md sections 3.3 and 9).

The one place that writes task links and references on behalf of a user outside the plain CRUD endpoints and
forms. The multi-select link form, the REST ``link`` and ``upsert`` actions and the Python integration API all
call it, so they apply the same rules:

- Linking needs ``change`` on the task and ``add`` on links; adding references needs ``change`` on the task and
  ``add`` on references. Constraints are checked on the saved rows, as NetBox does for its own writes.
- Each target must be a linkable object type and visible to the user. A missing and a hidden object give the
  same refusal, so the answer never confirms that a hidden object exists (SECURITY_AND_PERMISSIONS 1.2).
- All or nothing: one refused target refuses the whole request. Callers run inside a transaction (the functions
  open their own as well), so nothing is written when anything is refused.
- Idempotent: an object that is already linked, or a reference the task already has, is reported as existing
  and left unchanged (its note too). Existing links and references are never removed here.
- Concurrent calls for the same task are serialised by a row lock on the task, so two requests linking the same
  object create one link.
"""

from dataclasses import dataclass, field

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import router, transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from ..choices import TaskReferenceSchemeChoices
from ..models import Task, TaskObject, TaskReference
from ..utils.object_types import linkable_object_types

__all__ = (
    "CANNOT_LINK",
    "MAX_ITEMS",
    "LinkResult",
    "LinkSpec",
    "ReferenceResult",
    "ReferenceSpec",
    "add_references",
    "link_objects",
    "normalise_identifier",
)

CANNOT_LINK = gettext_noop("You do not have permission to view this object, so it cannot be linked.")
NO_LINK_PERMISSION = gettext_noop("You need permission to add linked objects.")
NO_REFERENCE_PERMISSION = gettext_noop("You need permission to add references.")
NO_TASK_CHANGE = gettext_noop("You need permission to change this task.")
NOT_LINKABLE = gettext_noop("Objects of this type cannot be linked to tasks.")
TOO_MANY = gettext_noop("At most {count} items can be given at once.")

#: Largest number of objects or references one call accepts.
MAX_ITEMS = 1000


@dataclass
class LinkSpec:
    """One object to link: its type (ContentType) and ID, with an optional note for a new link."""

    object_type: object
    object_id: int
    note: str = ""


@dataclass
class LinkResult:
    """``created``: new links; ``existing``: links that were already there. Both in request order."""

    created: list = field(default_factory=list)
    existing: list = field(default_factory=list)

    @property
    def links(self):
        return [*self.created, *self.existing]


@dataclass
class ReferenceSpec:
    scheme: str
    identifier: str
    link: str = ""
    note: str = ""


@dataclass
class ReferenceResult:
    created: list = field(default_factory=list)
    existing: list = field(default_factory=list)

    @property
    def references(self):
        return [*self.created, *self.existing]


def normalise_identifier(scheme, identifier):
    """The stored form of an identifier (TaskReference.save): stripped; upper case for CVE and GHSA."""
    identifier = (identifier or "").strip()
    return identifier.upper() if scheme in TaskReferenceSchemeChoices.UPPERCASE else identifier


def _active(user):
    return user is not None and getattr(user, "is_authenticated", False) and getattr(user, "is_active", False)


def _locked_task(user, task, action_message):
    """Lock the task row and check that the user may change it (constraints included)."""
    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied(_(action_message))
    locked = Task.objects.select_for_update().filter(pk=task.pk).first()
    if locked is None or not Task.objects.restrict(user, "change").filter(pk=task.pk).exists():
        raise PermissionDenied(_(NO_TASK_CHANGE))
    return locked


def _check_count(items):
    if len(items) > MAX_ITEMS:
        raise ValidationError(_(TOO_MANY).format(count=MAX_ITEMS))


def _check_constraints(user, model, created, message):
    pks = [obj.pk for obj in created]
    if pks and model.objects.restrict(user, "add").filter(pk__in=pks).count() != len(pks):
        raise PermissionDenied(_(message))


def link_objects(user, task, specs, *, changelog_message=""):
    """
    Link ``task`` to the objects in ``specs`` (LinkSpec). Returns a LinkResult. Raises PermissionDenied or
    ValidationError, and then writes nothing. ``changelog_message`` is recorded on each new link's change.
    """
    specs = list(specs)
    _check_count(specs)
    if not _active(user) or not user.has_perm("netbox_planning.add_taskobject"):
        raise PermissionDenied(_(NO_LINK_PERMISSION))
    with transaction.atomic(using=router.db_for_write(TaskObject)):
        task = _locked_task(user, task, NO_LINK_PERMISSION)

        # Resolve the targets per type, one query each; duplicates in the request count once.
        allowed = set(linkable_object_types().values_list("pk", flat=True))
        wanted, by_type = {}, {}
        for spec in specs:
            content_type = spec.object_type
            if content_type is None or content_type.pk not in allowed or content_type.model_class() is None:
                raise ValidationError(_(NOT_LINKABLE))
            try:
                key = (content_type.pk, int(spec.object_id))
            except (TypeError, ValueError):
                raise ValidationError(_(CANNOT_LINK)) from None
            if key not in wanted:
                wanted[key] = spec
                by_type.setdefault(content_type, set()).add(key[1])
        for content_type, ids in by_type.items():
            model = content_type.model_class()
            visible = set(model.objects.restrict(user, "view").filter(pk__in=ids).values_list("pk", flat=True))
            if visible != ids:
                # Missing and hidden objects get the same answer.
                raise PermissionDenied(_(CANNOT_LINK))

        current = {
            (link.object_type_id, link.object_id): link
            for link in TaskObject.objects.filter(
                task=task, object_type__in=list(by_type), object_id__in=[key[1] for key in wanted]
            )
        }
        result = LinkResult()
        for key, spec in wanted.items():
            if key in current:
                result.existing.append(current[key])
                continue
            link = TaskObject(task=task, object_type=spec.object_type, object_id=key[1], note=(spec.note or "")[:200])
            link._changelog_message = changelog_message
            link.save()
            result.created.append(link)
        _check_constraints(user, TaskObject, result.created, NO_LINK_PERMISSION)
    return result


def add_references(user, task, specs):
    """
    Add the references in ``specs`` (ReferenceSpec) to ``task``. Returns a ReferenceResult. A reference the task
    already has (same scheme and normalised identifier) is reported as existing and left unchanged.
    """
    specs = list(specs)
    _check_count(specs)
    if not _active(user) or not user.has_perm("netbox_planning.add_taskreference"):
        raise PermissionDenied(_(NO_REFERENCE_PERMISSION))
    with transaction.atomic(using=router.db_for_write(TaskReference)):
        task = _locked_task(user, task, NO_REFERENCE_PERMISSION)
        current = {(ref.scheme, ref.identifier): ref for ref in TaskReference.objects.filter(task=task)}
        result, seen = ReferenceResult(), set()
        for spec in specs:
            key = (spec.scheme, normalise_identifier(spec.scheme, spec.identifier))
            if key in seen:
                continue
            seen.add(key)
            if key in current:
                result.existing.append(current[key])
                continue
            reference = TaskReference(
                task=task, scheme=key[0], identifier=key[1], link=spec.link or "", note=spec.note or ""
            )
            reference.full_clean()
            reference.save()
            result.created.append(reference)
        _check_constraints(user, TaskReference, result.created, NO_REFERENCE_PERMISSION)
    return result
