"""
Board workspaces: who a board's NetBox Owner makes it for, and who may set or change that Owner
(docs/workspaces.md, SECURITY_AND_PERMISSIONS 1.6).

A board's audience is decided by the administrator's ObjectPermissions, usually written against ``Board.owner``
(``owner__users``, ``owner__user_groups__user``). Whoever may set the owner may therefore widen or move the audience,
so assigning an owner is a security-sensitive operation:

* **Team**: an owner with exactly one group and no users. Anyone allowed to add a board may use it, but only while
  they are a member of that group.
* **Personal**: an owner whose only member is the acting user. Using it needs the ``create_personal`` board action;
  when the user has no personal owner yet, :func:`personal_owner` creates one.
* **Shared** (two or more groups, or two or more users) and **custom** (users and groups mixed, or an owner the
  user is not part of) need the ``share`` board action.
* Changing or removing the owner of an existing board needs the ``transfer`` board action.

Every action is checked like NetBox checks ``add`` and ``change``: against the saved row, inside the request's
transaction, so constraints on the custom actions (e.g. ``{"owner__group__name": "Shared workspaces"}``) apply and a
refused change leaves nothing behind. The rule is enforced in one place, a ``post_save`` receiver
(:func:`enforce_owner_policy`), so the edit form, the REST API, bulk edit, CSV import and clone all follow it.
Writes outside a request (management commands, scripts run from a shell, migrations) are not checked: they are
already trusted with the database.

The workspace "kind" is only a description of the owner's membership; it never grants or hides anything and it never
claims a board is private: other ObjectPermissions may still reach it.
"""

from django.contrib.auth import get_user_model
from django.db import router, transaction
from django.db.models import Count, Q
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from netbox.context import current_request
from netbox.plugins import get_plugin_config
from users.models import Group, Owner, OwnerGroup
from utilities.exceptions import AbortRequest

__all__ = (
    "CUSTOM",
    "EMPTY",
    "PERSONAL",
    "SHARED",
    "TEAM",
    "UNSET",
    "AmbiguousPersonalOwner",
    "PersonalOwnerConfigError",
    "FILTERS",
    "allows_ownerless",
    "annotate_boards",
    "assignable_owners",
    "board_filter",
    "classify",
    "classify_many",
    "enforce_owner_policy",
    "may_create_personal",
    "may_share",
    "may_transfer",
    "owners_of_kind",
    "personal_owner",
    "personal_owner_candidates",
    "personal_owner_id",
    "register_actions",
    "remember_owner",
    "unconstrained",
    "workspace_choices",
    "workspace_label",
)

User = get_user_model()

PERSONAL = "personal"
TEAM = "team"
SHARED = "shared"
CUSTOM = "custom"
EMPTY = "empty"
UNSET = "unset"

#: Custom ObjectPermission actions on boards (registered for the permission form in models/boards.py).
ACTION_CREATE_PERSONAL = "create_personal"
ACTION_SHARE = "share"
ACTION_TRANSFER = "transfer"

NOT_FOUND = gettext_noop("Select a valid workspace.")
NEED_PERSONAL = gettext_noop("You are not allowed to create personal boards.")
NEED_SHARE = gettext_noop("You are not allowed to give a board to this workspace.")
NEED_TRANSFER = gettext_noop("You are not allowed to change the workspace of this board.")
AMBIGUOUS = gettext_noop(
    "You have more than one personal owner, so the personal workspace is ambiguous. Ask an administrator to keep one."
)
NO_GROUP = gettext_noop("The owner group for personal workspaces is not configured correctly. Ask an administrator.")


class AmbiguousPersonalOwner(Exception):
    """The user has more than one personal owner: none is chosen."""


class PersonalOwnerConfigError(Exception):
    """``personal_owner_group`` names an owner group that does not exist."""


def register_actions():
    """Offer the custom board actions as checkboxes in NetBox's permission form (NETBOX_EXTENSION_POINTS A6)."""
    from django.utils.translation import gettext_lazy
    from utilities.permissions import ModelAction, register_model_actions

    from ..models import Board

    register_model_actions(
        Board,
        [
            ModelAction(
                ACTION_CREATE_PERSONAL, help_text=gettext_lazy("Create boards in one's own personal workspace")
            ),
            ModelAction(ACTION_SHARE, help_text=gettext_lazy("Give boards to shared, custom or other owners")),
            ModelAction(ACTION_TRANSFER, help_text=gettext_lazy("Change or remove the owner of existing boards")),
        ],
    )


def labels():
    """Display label of each workspace kind. None of them claims the board is private."""
    from django.utils.translation import gettext_lazy, pgettext_lazy

    return {
        PERSONAL: pgettext_lazy("workspace", "Personal"),
        TEAM: pgettext_lazy("workspace", "Team"),
        SHARED: pgettext_lazy("workspace", "Shared"),
        CUSTOM: pgettext_lazy("workspace", "Custom"),
        EMPTY: gettext_lazy("No members"),
        UNSET: gettext_lazy("Owner not set"),
    }


def workspace_label(kind):
    return labels().get(kind, labels()[CUSTOM])


#
# Classification
#


def _kind(user_ids, group_ids, owner_id):
    if owner_id is None:
        return UNSET
    users, groups = len(user_ids), len(group_ids)
    if users == 0 and groups == 0:
        return EMPTY
    if users == 1 and groups == 0:
        return PERSONAL
    if users == 0 and groups == 1:
        return TEAM
    if users == 0 or groups == 0:
        return SHARED
    return CUSTOM


def classify_many(owner_ids):
    """
    ``{owner_id: (kind, user_ids, group_ids)}`` for the given owners, in two queries. Membership is read without
    permission checks: callers show only the kind, never the members.
    """
    owner_ids = {pk for pk in owner_ids if pk is not None}
    members = {pk: (set(), set()) for pk in owner_ids}
    if not owner_ids:
        return {}
    for owner_id, user_id in Owner.users.through.objects.filter(owner_id__in=owner_ids).values_list(
        "owner_id", "user_id"
    ):
        members[owner_id][0].add(user_id)
    for owner_id, group_id in Owner.user_groups.through.objects.filter(owner_id__in=owner_ids).values_list(
        "owner_id", "group_id"
    ):
        members[owner_id][1].add(group_id)
    return {pk: (_kind(users, groups, pk), users, groups) for pk, (users, groups) in members.items()}


#: Values of the ``workspace`` filter (boards, tasks, My work). "shared" covers every owner that is neither personal
#: nor a single team (shared, custom, no members); "unset" is a board without an owner.
FILTERS = (PERSONAL, TEAM, SHARED, UNSET)


def owners_of_kind(kind):
    """A subquery of the owner ids of the ``kind`` filter value (see FILTERS)."""
    from django.db.models import IntegerField, OuterRef, Subquery
    from django.db.models.functions import Coalesce

    def counted(through, column):
        return Coalesce(
            Subquery(
                through.objects.filter(owner_id=OuterRef("pk"))
                .order_by()
                .values("owner_id")
                .annotate(_n=Count(column))
                .values("_n")[:1],
                output_field=IntegerField(),
            ),
            0,
        )

    owners = Owner.objects.annotate(
        _users=counted(Owner.users.through, "user_id"), _groups=counted(Owner.user_groups.through, "group_id")
    )
    if kind == PERSONAL:
        owners = owners.filter(_users=1, _groups=0)
    elif kind == TEAM:
        owners = owners.filter(_users=0, _groups=1)
    else:
        owners = owners.exclude(_users=1, _groups=0).exclude(_users=0, _groups=1)
    return owners.values("pk")


def board_filter(kind, prefix=""):
    """A Q selecting boards (``prefix=""``) or tasks (``prefix="board__"``) whose board is of workspace ``kind``."""
    if kind == UNSET:
        return Q(**{f"{prefix}owner__isnull": True})
    if kind not in FILTERS:
        return Q()
    return Q(**{f"{prefix}owner__in": owners_of_kind(kind)})


def annotate_boards(boards):
    """Set the workspace kind on every board of ``boards`` (two queries in all); returns the list."""
    boards = list(boards)
    kinds = classify_many({board.owner_id for board in boards})
    for board in boards:
        board._workspace_kind = kinds[board.owner_id][0] if board.owner_id else UNSET
        board._workspace_owner = board.owner_id
    return boards


def classify(owner):
    """The workspace kind of one owner (an Owner, an owner id or None)."""
    owner_id = getattr(owner, "pk", owner)
    if owner_id is None:
        return UNSET
    return classify_many([owner_id])[owner_id][0]


#
# Permissions
#


def _active(user):
    return user is not None and getattr(user, "is_authenticated", False) and getattr(user, "is_active", False)


def _has_action(user, action):
    return _active(user) and user.has_perm(f"netbox_planning.{action}_board")


def may_create_personal(user):
    return _has_action(user, ACTION_CREATE_PERSONAL) and _has_action(user, "add")


def may_share(user):
    return _has_action(user, ACTION_SHARE)


def may_transfer(user):
    return _has_action(user, ACTION_TRANSFER)


def unconstrained(user, perm):
    """True if ``user`` holds ``perm`` without constraints (a superuser, or a grant with no constraint)."""
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    if not user.has_perm(perm):
        return False
    from netbox.authentication import ObjectPermissionBackend

    constraints = ObjectPermissionBackend().get_all_permissions(user).get(perm, [])
    return any(not constraint for constraint in constraints)


def allows_ownerless(user):
    """
    True if one of the user's ``add_board`` grants could allow a board without an owner: one without constraints, or
    with a constraint set that does not mention the owner. Only decides whether "Owner not set" is offered; NetBox's
    own check of the saved board still decides.
    """
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    permission = "netbox_planning.add_board"
    if not user.has_perm(permission):
        return False
    from netbox.authentication import ObjectPermissionBackend

    for constraint in ObjectPermissionBackend().get_all_permissions(user).get(permission, []):
        if not constraint or not any(key.split("__")[0] == "owner" for key in constraint):
            return True
    return False


def _passes(user, board_pk, action):
    from ..models import Board

    return Board.objects.restrict(user, action).filter(pk=board_pk).exists()


#
# Personal owners
#


def _personal_group():
    name = get_plugin_config("netbox_planning", "personal_owner_group")
    if not name:
        return None
    group = OwnerGroup.objects.filter(name=name).first()
    if group is None:
        raise PersonalOwnerConfigError(name)
    return group


def personal_owner_candidates(user):
    """Owners whose only member is ``user`` (one user, no groups), oldest first."""
    return (
        Owner.objects.filter(users=user)
        .annotate(_users=Count("users", distinct=True), _groups=Count("user_groups", distinct=True))
        .filter(_users=1, _groups=0)
        .order_by("pk")
    )


def _free_name(base):
    taken = set(Owner.objects.filter(name__startswith=base[:90]).values_list("name", flat=True))
    if base not in taken:
        return base
    for number in range(2, 1000):
        name = f"{base} {number}"
        if name not in taken:
            return name
    raise AbortRequest(_("No free name is left for a personal owner."))


def personal_owner(user, *, create=True):
    """
    The personal owner of ``user``: the one owner whose only member is the user. With ``create``, one is made when
    there is none (named after the username, in the ``personal_owner_group`` owner group when configured). Two
    personal owners make the choice ambiguous: :class:`AmbiguousPersonalOwner` is raised and nothing is created.

    The user row is locked first, so two concurrent requests for the same user wait for each other and the second
    reuses the owner the first created. Must run inside a transaction (the request's, or the caller's).
    """
    if not _active(user):
        raise AbortRequest(_(NEED_PERSONAL))
    with transaction.atomic(using=router.db_for_write(Owner)):
        User.objects.select_for_update().filter(pk=user.pk).first()
        candidates = list(personal_owner_candidates(user)[:2])
        if len(candidates) > 1:
            raise AmbiguousPersonalOwner()
        if candidates:
            return candidates[0]
        if not create:
            return None
        group = _personal_group()
        owner = Owner(
            name=_free_name(f"{user.username} (personal)"[:96]),
            group=group,
            description="Personal workspace",
        )
        owner.full_clean()
        owner.save()
        owner.users.set([user])
        return owner


#
# Choices for the board form
#


def _member_group_ids(user):
    return set(Group.objects.filter(user=user).values_list("pk", flat=True))


def assignable_owners(user):
    """
    Ids of the owners ``user`` may give a new board: team owners of their groups, their personal owner (with
    ``create_personal``), and with ``share`` every owner they may view. Unrelated to who may view the owner object.
    """
    if not _active(user):
        return set()
    groups = _member_group_ids(user)
    candidates = set(
        Owner.objects.filter(Q(user_groups__in=groups) | Q(users=user)).values_list("pk", flat=True).distinct()
    )
    if may_share(user):
        candidates |= set(Owner.objects.restrict(user, "view").values_list("pk", flat=True))
    result = set()
    for pk, (kind, users, owner_groups) in classify_many(candidates).items():
        if kind == TEAM and owner_groups <= groups:
            result.add(pk)
        elif kind == PERSONAL and users == {user.pk}:
            if may_create_personal(user):
                result.add(pk)
        elif may_share(user):
            result.add(pk)
    return result


def personal_owner_id(user):
    """The id of the user's personal owner, or None (none yet, or ambiguous)."""
    try:
        owner = personal_owner(user, create=False)
    except AmbiguousPersonalOwner:
        return None
    return owner.pk if owner is not None else None


def workspace_choices(user, current=None, *, editing=False):
    """
    ``[(value, label, kind)]`` for the board form: ``personal`` (the user's personal workspace, created on save if
    needed), ``owner:<id>`` for each assignable owner, ``current`` for an existing board's owner when the user may
    not pick it again (label None), and ``""`` (no owner) when the user may add boards without an owner, or when an
    existing board has none or the user may transfer it.
    """
    choices = []
    personal_id = None
    if may_create_personal(user):
        # One stable value whether or not the personal owner exists yet (it is created on the first save).
        personal_id = personal_owner_id(user)
        choices.append(("personal", _("My personal workspace"), PERSONAL))
    ids = assignable_owners(user)
    kinds = classify_many(ids)
    owners = Owner.objects.filter(pk__in=ids).exclude(pk=personal_id).order_by("name")
    for owner in owners:
        kind = kinds[owner.pk][0]
        choices.append((f"owner:{owner.pk}", str(owner), kind))
    current_id = getattr(current, "pk", current)
    if current_id is not None and current_id not in ids:
        choices.append(("current", None, classify(current_id)))
    if allows_ownerless(user) or (editing and (current_id is None or may_transfer(user))):
        choices.append(("", _("Owner not set"), UNSET))
    return choices


#
# Enforcement
#


def remember_owner(sender, instance, **kwargs):
    """pre_save: note the stored owner of an existing board (for :func:`enforce_owner_policy`)."""
    if instance.pk is None or current_request.get() is None:
        instance._nbp_stored_owner = None
        instance._nbp_owner_known = instance.pk is None
        return
    instance._nbp_stored_owner = (
        type(instance).objects.filter(pk=instance.pk).values_list("owner_id", flat=True).first()
    )
    instance._nbp_owner_known = True


def check_owner(user, board, *, created, stored_owner_id):
    """
    Raise AbortRequest unless ``user`` may give the saved ``board`` its owner (see the module docstring). Superusers
    pass. Must run after the board is saved and before the transaction commits.
    """
    if user is None or not _active(user) or user.is_superuser:
        return
    owner_id = board.owner_id
    if not created and owner_id == stored_owner_id:
        return
    if not created and not _passes(user, board.pk, ACTION_TRANSFER):
        raise AbortRequest(_(NEED_TRANSFER))
    if owner_id is None:
        return  # an ownerless board: the native add/change permissions (already checked) decide
    kind, users, groups = classify_many([owner_id])[owner_id]
    if kind == TEAM and groups <= _member_group_ids(user):
        return
    if kind == PERSONAL and users == {user.pk}:
        if not _passes(user, board.pk, ACTION_CREATE_PERSONAL):
            raise AbortRequest(_(NEED_PERSONAL))
        return
    if not _passes(user, board.pk, ACTION_SHARE):
        raise AbortRequest(_(NEED_SHARE))


def enforce_owner_policy(sender, instance, created, raw=False, **kwargs):
    """post_save on Board: apply :func:`check_owner` for the request's user."""
    if raw:
        return
    request = current_request.get()
    if request is None:
        return
    if not created and not getattr(instance, "_nbp_owner_known", False):
        return
    check_owner(
        getattr(request, "user", None),
        instance,
        created=created,
        stored_owner_id=getattr(instance, "_nbp_stored_owner", None),
    )
