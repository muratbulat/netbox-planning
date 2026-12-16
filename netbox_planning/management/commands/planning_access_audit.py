"""
Read-only review of the permissions and data that decide who sees planning boards (docs/workspaces.md, transition
checklist). Reports counts and object IDs only, never names of people, boards or tasks, and changes nothing: no
board, owner, permission, assignment, subscription or bookmark is created, edited or deleted.
"""

import json

from core.models import ObjectType
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Count, Exists, OuterRef, Q
from extras.models import Bookmark, Subscription
from users.models import ObjectPermission, Owner

from netbox_planning.models import Board, Task
from netbox_planning.services import workspaces
from netbox_planning.services.privacy import may_view

User = get_user_model()

APP = "netbox_planning"
LIMIT = 50


def _ids(values):
    values = sorted(values)
    return values[:LIMIT] + (["..."] if len(values) > LIMIT else [])


class Command(BaseCommand):
    help = (
        "Report (read-only) how planning boards are scoped: workspaces of boards, ownerless boards, unconstrained "
        "view grants, journal and change-record grants, owner administration grants, assignments and subscriptions "
        "their users may not view. Counts and IDs only."
    )

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", dest="as_json", help="Print the report as JSON.")
        parser.add_argument(
            "--fail-on-warning", action="store_true", help="Exit with status 1 when any warning is reported."
        )
        parser.add_argument(
            "--skip-users",
            action="store_true",
            help="Skip the per-user checks (assignments, subscriptions, bookmarks): one query per user involved.",
        )

    def handle(self, *args, as_json=False, fail_on_warning=False, skip_users=False, **options):
        report = {"warnings": []}
        warn = report["warnings"].append

        exempt = [str(name).lower() for name in getattr(settings, "EXEMPT_VIEW_PERMISSIONS", []) or []]
        report["exempt_view_permissions"] = [name for name in exempt if name == "*" or name.startswith(f"{APP}.")]
        if report["exempt_view_permissions"]:
            warn("EXEMPT_VIEW_PERMISSIONS exposes planning objects to every user.")

        boards = list(Board.objects.values_list("pk", "owner_id"))
        kinds = workspaces.classify_many({owner for _pk, owner in boards})
        by_kind = {}
        for pk, owner in boards:
            kind = kinds[owner][0] if owner else workspaces.UNSET
            by_kind.setdefault(kind, []).append(pk)
        report["boards"] = {kind: len(pks) for kind, pks in sorted(by_kind.items())}
        report["ownerless_board_ids"] = _ids(by_kind.get(workspaces.UNSET, []))
        if by_kind.get(workspaces.UNSET):
            warn("Some boards have no owner: only native permissions without owner constraints reach them.")

        personal = (
            Owner.objects.annotate(_users=Count("users", distinct=True), _groups=Count("user_groups", distinct=True))
            .filter(_users=1, _groups=0)
            .values_list("users", flat=True)
        )
        counts = {}
        for user_id in personal:
            counts[user_id] = counts.get(user_id, 0) + 1
        ambiguous = [user_id for user_id, count in counts.items() if count > 1]
        report["users_with_several_personal_owners"] = _ids(ambiguous)
        if ambiguous:
            warn("Some users have more than one personal owner: personal self-service refuses them.")

        planning_types = set(ObjectType.objects.filter(app_label=APP).values_list("pk", flat=True))
        sensitive = set(
            ObjectType.objects.filter(
                Q(app_label="extras", model="journalentry") | Q(app_label="core", model="objectchange")
            ).values_list("pk", flat=True)
        )
        owner_type = ObjectType.objects.filter(app_label="users", model="owner").values_list("pk", flat=True)
        unconstrained, history, owner_admin, transfer = [], [], [], []
        for permission in ObjectPermission.objects.filter(enabled=True).prefetch_related("object_types"):
            types = {object_type.pk for object_type in permission.object_types.all()}
            open_ = not permission.constraints
            if "view" in permission.actions and open_ and types & planning_types:
                unconstrained.append(permission.pk)
            if "view" in permission.actions and open_ and types & sensitive:
                history.append(permission.pk)
            if {"add", "change"} & set(permission.actions) and types & set(owner_type):
                owner_admin.append(permission.pk)
            if {"transfer", "share"} & set(permission.actions) and open_ and types & planning_types:
                transfer.append(permission.pk)
        report["unconstrained_planning_view_permission_ids"] = _ids(unconstrained)
        report["unconstrained_journal_or_changelog_view_permission_ids"] = _ids(history)
        report["owner_add_or_change_permission_ids"] = _ids(owner_admin)
        report["unconstrained_share_or_transfer_permission_ids"] = _ids(transfer)
        if unconstrained:
            warn("Unconstrained view permissions on planning models reach every board.")
        if history:
            warn("Unconstrained view permissions on journal entries or change records expose planning history.")
        if owner_admin:
            warn("Permissions to add or change owners let their holders widen board audiences.")

        team_mismatch = (
            Task.objects.filter(team__isnull=False, board__owner__isnull=False)
            .exclude(
                Exists(
                    Owner.user_groups.through.objects.filter(
                        owner_id=OuterRef("board__owner_id"), group_id=OuterRef("team_id")
                    )
                )
            )
            .values_list("pk", flat=True)
        )
        report["tasks_with_team_outside_board_owner"] = _ids(team_mismatch)

        if not skip_users:
            invalid = []
            assignments = Task.assignees.through.objects.values_list("task_id", "user_id")
            by_user = {}
            for task_id, user_id in assignments:
                by_user.setdefault(user_id, set()).add(task_id)
            for user in User.objects.filter(pk__in=by_user):
                visible = (
                    set(
                        Task.objects.restrict(user, "view").filter(pk__in=by_user[user.pk]).values_list("pk", flat=True)
                    )
                    if user.is_active
                    else set()
                )
                invalid.extend((task_id, user.pk) for task_id in by_user[user.pk] - visible)
            report["assignments_not_visible_to_assignee"] = len(invalid)
            report["tasks_with_assignees_who_may_not_view_them"] = _ids({task for task, _user in invalid})
            if invalid:
                warn("Some assignees may not view their task (they get no notification about it).")

            stale = {"subscriptions": 0, "bookmarks": 0}
            for label, model in (("subscriptions", Subscription), ("bookmarks", Bookmark)):
                rows = model.objects.filter(object_type__app_label=APP).select_related("object_type", "user")
                for row in rows:
                    target = row.object_type.model_class()
                    if target is None or not may_view(row.user, target, row.object_id):
                        stale[label] += 1
            report["subscriptions_on_hidden_planning_objects"] = stale["subscriptions"]
            report["bookmarks_on_hidden_planning_objects"] = stale["bookmarks"]
            if stale["subscriptions"] or stale["bookmarks"]:
                warn("Some subscriptions or bookmarks point at planning objects their user may not view.")

        if as_json:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True, default=str))
        else:
            for key, value in report.items():
                if key != "warnings":
                    self.stdout.write(f"{key}: {value}")
            for message in report["warnings"]:
                self.stdout.write(self.style.WARNING(f"WARNING: {message}"))
            if not report["warnings"]:
                self.stdout.write(self.style.SUCCESS("No warnings."))
        if fail_on_warning and report["warnings"]:
            raise SystemExit(1)
