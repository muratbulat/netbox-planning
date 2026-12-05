"""
Python integration API for other plugins (API_SPECIFICATION.md section 9, ARCHITECTURE.md section 9).

Stable within ``API_VERSION`` 1.x: functions and keyword arguments are only added, never changed incompatibly.
Import it lazily, after checking ``django.apps.apps.is_installed("netbox_planning")``; netbox-planning never
imports its consumers.

Every function is keyword-only and takes an explicit ``user``: an active ``users.User``. There is no system mode:
``None``, an anonymous user or an inactive user is refused with PermissionDenied, never treated as a superuser.
The user's NetBox object permissions apply exactly as in the UI and REST API, constraints included. Background
code acts as a dedicated service account that holds the permissions it needs.

Errors are Django's ``ValidationError`` (bad input) and ``PermissionDenied`` (not allowed). A function that
raises has written nothing: each call is one transaction.

Changes are change-logged. Inside a request (a view, API call or NetBox script) they are attributed to the
request's user; elsewhere (jobs, commands) to ``user`` through a stand-in request (utils.context).
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import router, transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from .models import Board, MaintenanceWindow, Milestone, Task, TaskObject, TaskReference, TaskStatus
from .services import linking, maintenance
from .services.tasks import default_status, lock_source_key
from .utils.context import change_logging
from .utils.object_types import linkable_object_types

__all__ = ("API_VERSION", "add_reference", "ensure_task", "find_tasks", "link_objects", "schedule_maintenance")

API_VERSION = "1.1"

NO_USER = gettext_noop("An active user is required.")
NOT_FOUND = gettext_noop("Related object not found using the provided attributes: {id}")
NO_ADD = gettext_noop("You need permission to add tasks.")
NO_CHANGE = gettext_noop("You need permission to change this task.")
HIDDEN_TASK = gettext_noop("A task with this source and external ID exists, and you can't view it.")
NO_STATUS = gettext_noop("The board has no statuses.")
UNKNOWN_DEFAULTS = gettext_noop("Unknown task fields: {names}.")
REQUIRED = gettext_noop("This field is required.")

#: Task fields ``ensure_task`` accepts in ``defaults``.
TASK_FIELDS = (
    "description",
    "priority",
    "status",
    "milestone",
    "assignees",
    "team",
    "maintenance_window",
    "start_date",
    "start_time",
    "due_date",
    "due_time",
)


#: Maintenance window fields ``schedule_maintenance`` accepts.
WINDOW_FIELDS = (
    "name",
    "kind",
    "status",
    "starts_at",
    "ends_at",
    "etr",
    "tenant",
    "raw_notification",
    "change_freeze",
    "description",
    "comments",
)


def _require_user(user):
    if user is None or not isinstance(user, get_user_model()) or not user.is_authenticated or not user.is_active:
        raise PermissionDenied(_(NO_USER))
    return user


def _resolve(model, value, user, field):
    """An object of ``model`` the user may view, given as an instance or ID; else a not-found ValidationError."""
    if value is None:
        return None
    pk = value.pk if isinstance(value, model) else value
    try:
        pk = int(pk)
    except (TypeError, ValueError):
        raise ValidationError({field: _(NOT_FOUND).format(id=value)}) from None
    obj = model.objects.restrict(user, "view").filter(pk=pk).first()
    if obj is None:
        # Missing and hidden objects get the same answer.
        raise ValidationError({field: _(NOT_FOUND).format(id=pk)})
    return obj


def _resolve_board(user, board):
    if isinstance(board, str) and not board.strip().isdigit():
        obj = Board.objects.restrict(user, "view").filter(slug=board.strip()).first()
        if obj is None:
            raise ValidationError({"board": _(NOT_FOUND).format(id=board)})
        return obj
    if board is None:
        raise ValidationError({"board": _(REQUIRED)})
    return _resolve(Board, board, user, "board")


def _resolve_task(user, task):
    if task is None:
        raise ValidationError({"task": _(REQUIRED)})
    return _resolve(Task, task, user, "task")


def _key(value, field, max_length):
    value = str(value or "").strip()
    if not value:
        raise ValidationError({field: _(REQUIRED)})
    if len(value) > max_length:
        raise ValidationError({field: _("Ensure this value has at most {count} characters.").format(count=max_length)})
    return value


def _apply_fields(user, task, values):
    """Set ``values`` (TASK_FIELDS) on ``task``; related objects must be visible to the user. Returns assignees."""
    unknown = sorted(set(values) - set(TASK_FIELDS))
    if unknown:
        raise ValidationError(_(UNKNOWN_DEFAULTS).format(names=", ".join(unknown)))
    related = {
        "status": TaskStatus,
        "milestone": Milestone,
        "maintenance_window": MaintenanceWindow,
    }
    assignees = None
    for name, value in values.items():
        if name in related:
            setattr(task, name, _resolve(related[name], value, user, name))
        elif name == "team":
            from users.models import Group

            task.team = _resolve(Group, value, user, name)
        elif name == "assignees":
            user_model = get_user_model()
            assignees = [_resolve(user_model, item, user, name) for item in (value or [])]
        elif name == "description":
            task.description = value or ""
        else:
            setattr(task, name, value)
    return assignees


def _save(task, assignees):
    task.full_clean()
    task.save()
    if assignees is not None:
        task.assignees.set(assignees)


def ensure_task(*, source, external_id, board, title, user, defaults=None, update=False):
    """
    Return ``(task, created)`` for the task identified by (``source``, ``external_id``), creating it if missing.

    On create: the task is added to ``board`` (a Board, its ID or slug, visible to the user) with ``title`` and
    ``defaults`` (keys from TASK_FIELDS; ``status`` defaults to the board's first open column), and needs
    ``add_task``. An existing task is returned unchanged unless ``update=True``: then ``title`` and the keys of
    ``defaults`` are written (fields not given are kept; the board never changes) and ``change_task`` is needed.
    An existing task the user cannot view is refused with PermissionDenied (the pair is unique, so its existence
    cannot be hidden). Concurrent calls for one pair are serialised: exactly one creates the task.
    """
    user = _require_user(user)
    source = _key(source, "source", 50)
    external_id = _key(external_id, "external_id", 200)
    values = dict(defaults or {})
    with change_logging(user), transaction.atomic(using=router.db_for_write(Task)):
        lock_source_key(source, external_id)
        task = Task.objects.select_for_update().filter(source=source, external_id=external_id).first()
        if task is not None:
            if not Task.objects.restrict(user, "view").filter(pk=task.pk).exists():
                raise PermissionDenied(_(HIDDEN_TASK))
            if update:
                if not Task.objects.restrict(user, "change").filter(pk=task.pk).exists():
                    raise PermissionDenied(_(NO_CHANGE))
                task.snapshot()
                task.title = title
                _save(task, _apply_fields(user, task, values))
                if not Task.objects.restrict(user, "change").filter(pk=task.pk).exists():
                    raise PermissionDenied(_(NO_CHANGE))
            return task, False

        if not user.has_perm("netbox_planning.add_task"):
            raise PermissionDenied(_(NO_ADD))
        board = _resolve_board(user, board)
        task = Task(board=board, title=title, source=source, external_id=external_id, created_by=user)
        assignees = _apply_fields(user, task, values)
        if task.status_id is None:
            task.status = default_status(board)
            if task.status is None:
                raise ValidationError({"status": _(NO_STATUS)})
        _save(task, assignees)
        if not Task.objects.restrict(user, "add").filter(pk=task.pk).exists():
            raise PermissionDenied(_(NO_ADD))
        return task, True


def _link_spec(item, note):
    """A LinkSpec from a model instance or an (object type, object ID) pair."""
    from django.contrib.contenttypes.models import ContentType

    if isinstance(item, (tuple, list)) and len(item) == 2:
        object_type, object_id = item
        if isinstance(object_type, str):
            try:
                app_label, model = object_type.lower().split(".")
                object_type = ContentType.objects.get_by_natural_key(app_label, model)
            except (ValueError, ContentType.DoesNotExist):
                raise ValidationError(_(linking.NOT_LINKABLE)) from None
        elif not isinstance(object_type, ContentType):
            raise ValidationError(_(linking.NOT_LINKABLE))
        return linking.LinkSpec(object_type=object_type, object_id=object_id, note=note)
    if getattr(item, "pk", None) is None or not hasattr(item, "_meta"):
        raise ValidationError(_(linking.CANNOT_LINK))
    return linking.LinkSpec(object_type=ContentType.objects.get_for_model(item), object_id=item.pk, note=note)


def link_objects(*, task, objects, user, note=""):
    """
    Link ``task`` (a Task or its ID) to ``objects``: model instances, or ``(object_type, object_id)`` pairs where
    the type is a ContentType or an ``"app_label.model"`` string. Returns ``LinkResult`` (``created``,
    ``existing``). All or nothing: any object of a type that cannot be linked, missing, or not visible to the user
    refuses the whole call. Existing links are kept unchanged. Needs ``change_task`` and ``add_taskobject``.
    """
    user = _require_user(user)
    with change_logging(user):
        task = _resolve_task(user, task)
        specs = [_link_spec(item, note) for item in objects]
        return linking.link_objects(user, task, specs)


def add_reference(*, task, scheme, identifier, user, url="", note=""):
    """
    Return ``(reference, created)``: the task's reference with ``scheme`` and ``identifier`` (normalised: CVE and
    GHSA identifiers upper case), added if missing. ``url`` is stored as the reference's link. An existing
    reference is returned unchanged. Needs ``change_task`` and ``add_taskreference``.
    """
    user = _require_user(user)
    with change_logging(user):
        task = _resolve_task(user, task)
        result = linking.add_references(
            user, task, [linking.ReferenceSpec(scheme=scheme, identifier=identifier, link=url or "", note=note or "")]
        )
    if result.created:
        return result.created[0], True
    return result.existing[0], False


def find_tasks(
    *,
    user,
    source=None,
    external_id=None,
    reference=None,
    scheme=None,
    linked_to=None,
    board=None,
    open=None,  # noqa: A002 - documented keyword (API_SPECIFICATION section 9)
):
    """
    Tasks the user may view, filtered by any of: ``source``/``external_id``; ``reference`` (identifier, any
    scheme, case-insensitive) and ``scheme``; ``linked_to`` (a model instance); ``board`` (Board, ID or slug);
    ``open`` (True: open only; False: closed only). Only references and links the user may view count, so a
    filter never matches through a hidden object. Returns a lazy QuerySet.
    """
    from django.contrib.contenttypes.models import ContentType

    user = _require_user(user)
    tasks = Task.objects.restrict(user, "view")
    if source is not None:
        tasks = tasks.filter(source=source)
    if external_id is not None:
        tasks = tasks.filter(external_id=external_id)
    if reference is not None or scheme is not None:
        references = TaskReference.objects.restrict(user, "view")
        if reference is not None:
            references = references.filter(identifier__iexact=str(reference).strip())
        if scheme is not None:
            references = references.filter(scheme=scheme)
        tasks = tasks.filter(pk__in=references.values("task_id"))
    if linked_to is not None:
        content_type = ContentType.objects.get_for_model(linked_to)
        if not linkable_object_types().filter(pk=content_type.pk).exists():
            return tasks.none()
        links = TaskObject.objects.restrict(user, "view").filter(object_type=content_type, object_id=linked_to.pk)
        tasks = tasks.filter(pk__in=links.values("task_id"))
    if board is not None:
        tasks = tasks.filter(board=_resolve_board(user, board))
    if open is True:
        tasks = tasks.open()
    elif open is False:
        tasks = tasks.closed()
    return tasks


def schedule_maintenance(*, provider, external_ref, user, impacts=None, update=True, **fields):
    """
    Return ``(window, created)`` for the provider notice (``provider``, ``external_ref``): the Python counterpart
    of REST ``maintenance-windows/ingest/`` with the same rules.

    ``provider`` is a Provider, its ID or slug (visible to the user); ``fields`` are from WINDOW_FIELDS
    (``tenant`` is a Tenant or ID visible to the user). A new window needs ``name`` and ``starts_at``; an existing
    one is updated with the fields given (the others are kept) unless ``update=False``, which returns it as it is.
    ``impacts``, when not None, replaces the impacts the user can see: each item is a model instance, an
    ``(object, level)`` pair or a dict with ``object`` (or ``object_type`` and ``object_id``), ``level`` and
    ``note``; impacts the user cannot see are kept. Needs ``add`` and ``change`` on maintenance windows (and the
    impact permissions the replacement needs). A window with this reference that the user may not change is
    refused with ``This provider already has a window with this reference.`` Concurrent calls for one pair are
    safe: one creates, the other updates.
    """
    from tenancy.models import Tenant

    user = _require_user(user)
    unknown = sorted(set(fields) - set(WINDOW_FIELDS))
    if unknown:
        raise ValidationError(_("Unknown maintenance window fields: {names}.").format(names=", ".join(unknown)))
    with change_logging(user):
        maintenance.require_ingest_permission(user)
        provider = maintenance.resolve_provider(user, provider)
        external_ref = maintenance.clean_reference(external_ref)
        values = dict(fields)
        if values.get("tenant") is not None:
            values["tenant"] = _resolve(Tenant, values["tenant"], user, "tenant")
        specs = None if impacts is None else [maintenance.impact_spec(item) for item in impacts]

        def save(existing):
            window = existing or MaintenanceWindow(provider=provider, external_ref=external_ref, created_by=user)
            for name, value in values.items():
                setattr(window, name, value)
            window.full_clean()
            window.save()
            return window

        return maintenance.ingest_window(user, provider, external_ref, save=save, specs=specs, update=update)
