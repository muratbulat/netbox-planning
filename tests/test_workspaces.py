"""
Workspaces and board confidentiality (docs/workspaces.md, SECURITY_AND_PERMISSIONS 1.4-1.6, T19-T23).

The fixture loads the reference ObjectPermission configuration from docs/examples/workspace-permissions.json, the
file the administrator guide tells administrators to copy, so the documented configuration is the tested one.
Directory (LDAP) groups are simulated with plain NetBox groups of the same names: no directory service is used.

Workspaces: two personal boards, two team boards, a shared board, a custom board (a team plus one outside user) and
a legacy board without an owner. Users: anonymous, no permissions, read-only, two personal users, a member and a
manager of each team, a multi-team member, a sharer, an ownership administrator, a former member, an inactive
member and a superuser. Every name, comment and title carries a marker, so each surface can be searched for what
it discloses.
"""

import datetime
import io
import json
import re
import uuid
from pathlib import Path

from core.choices import ObjectChangeActionChoices
from core.models import ObjectChange, ObjectType
from django.conf import settings
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.urls import reverse
from extras.models import JournalEntry, Notification, Subscription
from netbox.search.backends import search_backend
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import Group, ObjectPermission, Owner, OwnerGroup, Token, User
from utilities.permissions import qs_filter_from_constraints
from utilities.testing import TestCase

from netbox_planning import checks
from netbox_planning.models import Board, Milestone, Task, TaskReference, TaskStatus
from netbox_planning.services import workspaces

REFERENCE = Path(__file__).resolve().parent.parent / "docs" / "examples" / "workspace-permissions.json"
MARK = "q7z"
API = "plugins-api:netbox_planning-api"
UI = "plugins:netbox_planning"

WORKSPACES = ("PA", "PB", "NET", "SYS", "SHR", "CUS", "LEG")

#: Who may view each workspace under the reference configuration (the superuser sees everything).
AUDIENCE = {
    "PA": {"personal_a"},
    "PB": {"personal_b"},
    "NET": {"readonly", "net_member", "net_manager", "multi", "sharer", "owner_admin"},
    "SYS": {"sys_member", "sys_manager", "multi"},
    "SHR": {"readonly", "net_member", "net_manager", "multi", "sharer", "owner_admin", "sys_member", "sys_manager"},
    "CUS": {"readonly", "net_member", "net_manager", "multi", "sharer", "owner_admin", "sys_member"},
    "LEG": set(),
}
WORKERS = {"personal_a", "personal_b", "net_member", "net_manager", "sys_member", "sys_manager", "multi", "sharer",
           "owner_admin"}  # fmt: skip
#: Boards each user may edit (PATCH description) under the reference configuration.
EDITORS = {
    "net_manager": {"NET"},
    "sys_manager": {"SYS"},
    "personal_a": {"PA"},
    "personal_b": {"PB"},
    "sharer": {"SHR"},
    "owner_admin": {"NET", "SHR", "CUS"},
}

#: Every user type of the matrix (simulated directory groups).
USERS = {
    "nobody": [],
    "readonly": ["planning-readonly", "team-network"],
    "personal_a": ["planning-personal"],
    "personal_b": ["planning-personal"],
    "net_member": ["planning-users", "team-network"],
    "net_manager": ["planning-managers", "team-network"],
    "sys_member": ["planning-users", "team-systems"],
    "sys_manager": ["planning-managers", "team-systems"],
    "multi": ["planning-users", "team-network", "team-systems"],
    "sharer": ["planning-users", "planning-sharers", "team-network"],
    "owner_admin": ["planning-users", "planning-owner-admins", "planning-sharers", "team-network"],
    "former": ["planning-users"],  # was in team-network
    "inactive": ["planning-users", "team-network"],
}


def marker(kind, key):
    return f"{kind}-{key}-{MARK}"


def token_client(user):
    token = Token.objects.create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
    return client


def form_problems(response):
    """The workspace select and the error messages of a rendered form (for assertion messages)."""
    text = response.content.decode() if hasattr(response, "content") else str(response)
    select = re.search(r'<select name="workspace".*?</select>', text, re.S)
    errors = re.findall(r"(?:invalid-feedback|alert-danger|toast-body)[^>]*>(.{0,200})", text, re.S)
    return re.sub(r"\s+", " ", f"{select.group(0) if select else None} {errors}")[:1500]


def load_reference_permissions(groups):
    """Create the reference permissions; each constraint must be a valid query on each of its object types."""
    data = json.loads(REFERENCE.read_text())
    probe = User.objects.create_user(username=f"probe-{uuid.uuid4().hex[:8]}")
    created = []
    for spec in data["permissions"]:
        types = []
        for label in spec["object_types"]:
            app_label, model = label.split(".")
            object_type = ObjectType.objects.get(app_label=app_label, model=model)
            if spec["constraints"]:
                # The same validation NetBox's permission form applies (users/forms/model_forms.py).
                query = qs_filter_from_constraints(spec["constraints"], {"$user": probe})
                object_type.model_class().objects.filter(query).exists()
            types.append(object_type)
        permission = ObjectPermission.objects.create(
            name=spec["name"], actions=spec["actions"], constraints=spec["constraints"]
        )
        permission.object_types.set(types)
        permission.groups.set([groups[name] for name in spec["groups"]])
        created.append(permission)
    probe.delete()
    return data, created


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class WorkspaceFixture(TestCase):
    """Shared synthetic organisation; subclasses test one surface family each."""

    @classmethod
    def setUpTestData(cls):
        names = {name for groups in USERS.values() for name in groups}
        names |= {"planning-users", "planning-readonly", "planning-managers", "planning-personal",
                  "planning-sharers", "planning-owner-admins", "team-network", "team-systems"}  # fmt: skip
        cls.groups = {name: Group.objects.create(name=name) for name in sorted(names)}
        cls.reference, cls.permissions = load_reference_permissions(cls.groups)
        cls.owner_groups = {name: OwnerGroup.objects.create(name=name) for name in cls.reference["owner_groups"]}

        cls.users = {}
        for name, group_names in USERS.items():
            user = User.objects.create_user(username=name, is_active=name != "inactive")
            user.groups.set([cls.groups[group] for group in group_names])
            cls.users[name] = user
        cls.users["admin"] = User.objects.create_user(username="admin", is_superuser=True)

        net, sys_ = cls.groups["team-network"], cls.groups["team-systems"]
        team, shared, personal = (cls.owner_groups[n] for n in ("Team workspaces", "Shared workspaces",
                                                                "Personal workspaces"))  # fmt: skip
        owners = {}
        owners["PA"] = Owner.objects.create(name="owner-pa", group=personal)
        owners["PA"].users.set([cls.users["personal_a"]])
        owners["PB"] = Owner.objects.create(name="owner-pb", group=personal)
        owners["PB"].users.set([cls.users["personal_b"]])
        owners["NET"] = Owner.objects.create(name="owner-net", group=team)
        owners["NET"].user_groups.set([net])
        owners["SYS"] = Owner.objects.create(name="owner-sys", group=team)
        owners["SYS"].user_groups.set([sys_])
        owners["SHR"] = Owner.objects.create(name="owner-shr", group=shared)
        owners["SHR"].user_groups.set([net, sys_])
        owners["CUS"] = Owner.objects.create(name="owner-cus")
        owners["CUS"].user_groups.set([net])
        owners["CUS"].users.set([cls.users["sys_member"]])
        cls.owners = owners

        cls.boards, cls.tasks, cls.statuses = {}, {}, {}
        for key in WORKSPACES:
            board = Board.objects.create(name=marker("BOARD", key), slug=f"board-{key.lower()}", owner=owners.get(key))
            status = board.statuses.order_by("weight").first()
            task = Task.objects.create(
                board=board,
                status=status,
                title=marker("TASK", key),
                due_date=datetime.date(2026, 12, 20),
                created_by=cls.users["admin"],
            )
            Milestone.objects.create(board=board, name=marker("MILESTONE", key), due_date=datetime.date(2026, 12, 24))
            TaskReference.objects.create(task=task, scheme="ticket", identifier=marker("REF", key))
            JournalEntry.objects.create(
                assigned_object=task, comments=marker("NOTE", key), created_by=cls.users["admin"]
            )
            change = task.to_objectchange(ObjectChangeActionChoices.ACTION_UPDATE)
            change.user = cls.users["admin"]
            change.request_id = uuid.uuid4()
            change.save()
            cls.boards[key], cls.tasks[key], cls.statuses[key] = board, task, status
        for obj in [*cls.boards.values(), *cls.tasks.values()]:
            search_backend.cache(obj)

    def client_for(self, name):
        if name == "anonymous":
            return self.client_class()
        client = self.client_class()
        client.force_login(self.users[name])
        return client

    def api_for(self, name):
        if name == "anonymous":
            return APIClient()
        return token_client(self.users[name])

    @staticmethod
    def found(text, kind):
        return {key for key in WORKSPACES if marker(kind, key) in text}

    def expected(self, name):
        if name == "admin":
            return set(WORKSPACES)
        if name in ("anonymous", "inactive"):
            return set()
        return {key for key, audience in AUDIENCE.items() if name in audience}


class ReferenceConfigurationTest(WorkspaceFixture):
    def test_reference_permissions_load_and_validate(self):
        self.assertEqual(len(self.permissions), len(self.reference["permissions"]))
        for spec in self.reference["permissions"]:
            self.assertTrue(spec["description"], spec["name"])

    def test_custom_board_actions_are_offered_in_the_permission_form(self):
        from users.forms.model_forms import ObjectPermissionForm

        form = ObjectPermissionForm()
        for action in ("create_personal", "share", "transfer"):
            self.assertIn(f"action_{action}", form.fields)

    def test_workspace_kinds(self):
        kinds = {key: self.boards[key].workspace_kind for key in WORKSPACES}
        self.assertEqual(
            kinds,
            {
                "PA": "personal",
                "PB": "personal",
                "NET": "team",
                "SYS": "team",
                "SHR": "shared",
                "CUS": "custom",
                "LEG": "unset",
            },  # fmt: skip
        )
        self.assertNotIn("Private", {str(workspaces.workspace_label(kind)) for kind in kinds.values()})


class ReadMatrixTest(WorkspaceFixture):
    """Every user type against every workspace, on each read surface (UI, REST, GraphQL, calendar, search)."""

    PEOPLE = ("anonymous", *USERS, "admin")

    def test_ui_lists(self):
        for name in self.PEOPLE:
            client = self.client_for(name)
            with self.subTest(user=name):
                boards = client.get(reverse(f"{UI}:board_list")).content.decode()
                tasks = client.get(reverse(f"{UI}:task_list")).content.decode()
                milestones = client.get(reverse(f"{UI}:milestone_list")).content.decode()
                refs = client.get(reverse(f"{UI}:taskreference_list")).content.decode()
                self.assertEqual(self.found(boards, "BOARD"), self.expected(name))
                self.assertEqual(self.found(tasks, "TASK"), self.expected(name))
                self.assertEqual(self.found(milestones, "MILESTONE"), self.expected(name))
                self.assertEqual(self.found(refs, "REF"), self.expected(name))

    def test_ui_detail_pages_and_kanban(self):
        for name in self.PEOPLE:
            client = self.client_for(name)
            for key in WORKSPACES:
                with self.subTest(user=name, workspace=key):
                    visible = key in self.expected(name)
                    task = client.get(self.tasks[key].get_absolute_url())
                    kanban = client.get(reverse(f"{UI}:board_kanban", kwargs={"pk": self.boards[key].pk}))
                    if name == "anonymous":
                        self.assertEqual(task.status_code, 302)
                        continue
                    # Hidden: 404, or 403 for a user without the view permission at all (NetBox's own answer).
                    hidden = (302, 403, 404) if name == "inactive" else (403, 404)  # inactive: sent to the login page
                    self.assertIn(task.status_code, (200,) if visible else hidden)
                    self.assertIn(kanban.status_code, (200,) if visible else hidden)

    def test_rest_and_graphql(self):
        for name in self.PEOPLE:
            client = self.api_for(name)
            with self.subTest(user=name):
                expected = self.expected(name)
                for endpoint, field, kind in (
                    ("board-list", "name", "BOARD"),
                    ("task-list", "title", "TASK"),
                    ("milestone-list", "name", "MILESTONE"),
                    ("taskreference-list", "identifier", "REF"),
                ):
                    response = client.get(reverse(f"{API}:{endpoint}"), {"limit": 0})
                    if name == "anonymous":
                        self.assertEqual(response.status_code, 403)
                        continue
                    if not expected and response.status_code == 403:
                        continue
                    text = " ".join(str(row.get(field)) for row in response.json()["results"])
                    self.assertEqual(self.found(text, kind), expected, endpoint)
                if name == "anonymous":
                    continue
                statuses = client.get(reverse(f"{API}:taskstatus-list"), {"limit": 0})
                if statuses.status_code == 200:
                    boards = {row["board"]["id"] for row in statuses.json()["results"] if row.get("board")}
                    self.assertEqual(boards, {self.boards[key].pk for key in expected})
                graphql = client.post(
                    reverse("graphql"), {"query": "{ planning_task_list { title board { name } } }"}, format="json"
                )
                if graphql.status_code == 200 and graphql.json().get("data"):
                    self.assertEqual(self.found(json.dumps(graphql.json()), "TASK"), expected)

    def test_calendar_and_my_work(self):
        for name in self.PEOPLE:
            if name == "anonymous":
                continue
            with self.subTest(user=name):
                response = self.api_for(name).get(
                    reverse(f"{API}:calendar"), {"start": "2026-12-01", "end": "2027-01-01"}
                )
                if response.status_code == 200:
                    self.assertEqual(self.found(json.dumps(response.json()), "TASK"), self.expected(name))
                    self.assertEqual(self.found(json.dumps(response.json()), "BOARD"), self.expected(name))

    def test_search(self):
        for name in ("net_member", "sys_member", "personal_a", "readonly", "nobody"):
            with self.subTest(user=name):
                text = self.client_for(name).get(reverse("search"), {"q": MARK}).content.decode()
                self.assertEqual(self.found(text, "TASK"), self.expected(name))
                self.assertEqual(self.found(text, "BOARD"), self.expected(name))

    def test_journal_and_change_history(self):
        for name in self.PEOPLE:
            if name == "anonymous":
                continue
            client = self.api_for(name)
            with self.subTest(user=name):
                notes = client.get(reverse("extras-api:journalentry-list"), {"limit": 0})
                changes = client.get(reverse("core-api:objectchange-list"), {"limit": 0})
                expected = self.expected(name)
                if notes.status_code == 200:
                    self.assertEqual(self.found(json.dumps(notes.json()), "NOTE"), expected)
                else:
                    self.assertFalse(expected - {"LEG"} and name != "nobody", notes.status_code)
                if changes.status_code == 200:
                    self.assertEqual(self.found(json.dumps(changes.json()), "TASK"), expected)

    def test_journal_ui_list(self):
        for name in ("net_member", "sys_member", "personal_b"):
            with self.subTest(user=name):
                text = self.client_for(name).get(reverse("extras:journalentry_list")).content.decode()
                self.assertEqual(self.found(text, "NOTE"), self.expected(name))

    def test_former_member_loses_access_on_the_next_request(self):
        user = self.users["net_member"]
        client = self.api_for("net_member")
        self.assertIn("NET", self.found(json.dumps(client.get(reverse(f"{API}:task-list")).json()), "TASK"))
        user.groups.remove(self.groups["team-network"])
        text = json.dumps(client.get(reverse(f"{API}:task-list")).json())
        self.assertEqual(self.found(text, "TASK"), set())


class WriteMatrixTest(WorkspaceFixture):
    PEOPLE = (*USERS, "admin")

    def rolled_back(self):
        return _Rollback()

    def test_create_task_on_each_workspace(self):
        for name in self.PEOPLE:
            client = self.api_for(name)
            for key in WORKSPACES:
                with self.subTest(user=name, workspace=key), self.rolled_back():
                    response = client.post(
                        reverse(f"{API}:task-list"),
                        {"board": self.boards[key].pk, "status": self.statuses[key].pk, "title": "new"},
                        format="json",
                    )
                    allowed = name == "admin" or (name in WORKERS and key in self.expected(name))
                    self.assertEqual(response.status_code == 201, allowed, response.content[:200])

    def test_edit_board(self):
        for name in self.PEOPLE:
            client = self.api_for(name)
            for key in WORKSPACES:
                with self.subTest(user=name, workspace=key), self.rolled_back():
                    url = reverse(f"{API}:board-detail", kwargs={"pk": self.boards[key].pk})
                    response = client.patch(url, {"description": "edited"}, format="json")
                    allowed = name == "admin" or key in EDITORS.get(name, set())
                    self.assertEqual(response.status_code == 200, allowed, response.content[:200])

    def test_transfer_needs_the_transfer_action(self):
        target = self.owners["SHR"].pk
        for name in self.PEOPLE:
            client = self.api_for(name)
            with self.subTest(user=name), self.rolled_back():
                url = reverse(f"{API}:board-detail", kwargs={"pk": self.boards["NET"].pk})
                response = client.patch(url, {"owner": target}, format="json")
                self.assertEqual(response.status_code == 200, name in ("admin", "owner_admin"), response.content[:300])
                if response.status_code != 200:
                    self.assertEqual(Board.objects.get(pk=self.boards["NET"].pk).owner_id, self.owners["NET"].pk)

    def test_transfer_to_a_team_the_user_is_not_in_needs_share(self):
        client = self.api_for("owner_admin")
        url = reverse(f"{API}:board-detail", kwargs={"pk": self.boards["NET"].pk})
        response = client.patch(url, {"owner": self.owners["SYS"].pk}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Board.objects.get(pk=self.boards["NET"].pk).owner_id, self.owners["NET"].pk)

    def test_removing_the_owner_needs_transfer(self):
        url = reverse(f"{API}:board-detail", kwargs={"pk": self.boards["NET"].pk})
        response = self.api_for("net_manager").patch(url, {"owner": None}, format="json")
        self.assertIn(response.status_code, (400, 403))
        self.assertEqual(Board.objects.get(pk=self.boards["NET"].pk).owner_id, self.owners["NET"].pk)


class _Rollback:
    """Run a block in a savepoint that is always rolled back (each matrix cell starts from the fixture)."""

    def __enter__(self):
        self.atomic = transaction.atomic()
        self.atomic.__enter__()

    def __exit__(self, *exc):
        transaction.set_rollback(True)
        self.atomic.__exit__(*exc)
        return False


class BoardCreationTest(WorkspaceFixture):
    def form_data(self, workspace, name="New board"):
        return {"name": name, "slug": f"new-{uuid.uuid4().hex[:8]}", "workspace": workspace}

    def test_personal_self_service_creates_one_owner_and_reuses_it(self):
        fresh = User.objects.create_user(username="fresh")
        fresh.groups.set([self.groups["planning-personal"]])
        client = self.client_class()
        client.force_login(fresh)
        plugin = {**settings.PLUGINS_CONFIG["netbox_planning"], "personal_owner_group": "Personal workspaces"}
        config = {**settings.PLUGINS_CONFIG, "netbox_planning": plugin}
        with override_settings(PLUGINS_CONFIG=config):
            form = client.get(reverse(f"{UI}:board_add")).content.decode()
            self.assertIn('value="personal"', form)
            self.assertNotIn(f'value="owner:{self.owners["NET"].pk}"', form)
            for number in (1, 2):
                response = client.post(reverse(f"{UI}:board_add"), self.form_data("personal", f"Mine {number}"))
                self.assertEqual(response.status_code, 302, form_problems(response))
        owners = list(workspaces.personal_owner_candidates(fresh))
        self.assertEqual(len(owners), 1)
        owner = owners[0]
        self.assertEqual(set(owner.users.all()), {fresh})
        self.assertFalse(owner.user_groups.exists())
        self.assertEqual(owner.group.name, "Personal workspaces")
        self.assertEqual(Board.objects.filter(owner=owner).count(), 2)

    def test_personal_without_permission_is_refused_and_creates_nothing(self):
        owners = Owner.objects.count()
        client = self.client_for("net_member")
        response = client.post(reverse(f"{UI}:board_add"), self.form_data("personal"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Owner.objects.count(), owners)
        self.assertFalse(Board.objects.filter(name="New board").exists())

    def test_ambiguous_personal_owner_is_refused(self):
        extra = Owner.objects.create(name="owner-pa-2")
        extra.users.set([self.users["personal_a"]])
        response = self.client_for("personal_a").post(reverse(f"{UI}:board_add"), self.form_data("personal"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Board.objects.filter(name="New board").exists())

    def test_manager_creates_a_team_board_with_the_only_choice_preselected(self):
        client = self.client_for("net_manager")
        form = client.get(reverse(f"{UI}:board_add")).content.decode()
        self.assertRegex(form, rf'value="owner:{self.owners["NET"].pk}"\s+selected', form_problems(form))
        self.assertNotIn(f'value="owner:{self.owners["SYS"].pk}"', form)
        response = client.post(reverse(f"{UI}:board_add"), self.form_data(f"owner:{self.owners['NET'].pk}"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Board.objects.get(name="New board").owner, self.owners["NET"])

    def test_manager_cannot_use_another_team(self):
        client = self.client_for("net_manager")
        response = client.post(reverse(f"{UI}:board_add"), self.form_data(f"owner:{self.owners['SYS'].pk}"))
        self.assertEqual(response.status_code, 200)
        api = self.api_for("net_manager").post(
            reverse(f"{API}:board-list"), {"name": "x", "slug": "x", "owner": self.owners["SYS"].pk}, format="json"
        )
        self.assertEqual(api.status_code, 400)
        self.assertFalse(Board.objects.filter(slug="x").exists())

    def test_manager_needs_no_owner_or_permission_administration(self):
        manager = self.users["net_manager"]
        self.assertFalse(manager.has_perm("users.view_owner"))
        self.assertFalse(manager.has_perm("users.add_objectpermission"))
        api = self.api_for("net_manager").post(
            reverse(f"{API}:board-list"), {"name": "y", "slug": "y", "owner": self.owners["NET"].pk}, format="json"
        )
        self.assertEqual(api.status_code, 201, api.content)

    def test_shared_needs_the_share_action(self):
        data = {"name": "s", "slug": "s", "owner": self.owners["SHR"].pk}
        self.assertNotEqual(
            self.api_for("net_manager").post(reverse(f"{API}:board-list"), data, format="json").status_code, 201
        )
        self.assertEqual(
            self.api_for("sharer").post(reverse(f"{API}:board-list"), data, format="json").status_code, 201
        )

    def test_member_cannot_create_boards(self):
        response = self.api_for("net_member").post(
            reverse(f"{API}:board-list"), {"name": "m", "slug": "m", "owner": self.owners["NET"].pk}, format="json"
        )
        self.assertEqual(response.status_code, 403)

    def test_bulk_edit_and_import_cannot_transfer_without_permission(self):
        manager = self.users["net_manager"]
        view_owner = ObjectPermission.objects.create(name="view owners", actions=["view"])
        view_owner.object_types.set([ObjectType.objects.get_for_model(Owner)])
        view_owner.users.set([manager])
        client = self.client_for("net_manager")
        board = self.boards["NET"]
        client.post(
            reverse(f"{UI}:board_bulk_edit"), {"pk": [board.pk], "owner": self.owners["SHR"].pk, "_apply": True}
        )
        self.assertEqual(Board.objects.get(pk=board.pk).owner, self.owners["NET"])
        csv = f"id,owner\n{board.pk},{self.owners['SHR'].name}\n"
        client.post(reverse(f"{UI}:board_bulk_import"), {"data": csv, "format": "csv", "csv_delimiter": ","})
        self.assertEqual(Board.objects.get(pk=board.pk).owner, self.owners["NET"])

    def test_edit_form_disables_the_workspace_without_transfer(self):
        board = self.boards["NET"]
        form = self.client_for("net_manager").get(reverse(f"{UI}:board_edit", kwargs={"pk": board.pk}))
        self.assertContains(form, 'name="workspace"')
        self.assertContains(form, "disabled")
        response = self.client_for("net_manager").post(
            reverse(f"{UI}:board_edit", kwargs={"pk": board.pk}),
            {"name": board.name, "slug": board.slug, "workspace": f"owner:{self.owners['SHR'].pk}"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Board.objects.get(pk=board.pk).owner, self.owners["NET"])


class AssignmentTest(WorkspaceFixture):
    def url(self, key):
        return reverse(f"{API}:task-detail", kwargs={"pk": self.tasks[key].pk})

    def test_assigning_a_user_who_cannot_view_the_task_is_refused(self):
        client = self.api_for("net_member")
        refused = client.patch(self.url("NET"), {"assignees": [self.users["sys_member"].pk]}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertFalse(self.tasks["NET"].assignees.exists())
        accepted = client.patch(self.url("NET"), {"assignees": [self.users["net_manager"].pk]}, format="json")
        self.assertEqual(accepted.status_code, 200, accepted.content)

    def test_new_task_with_an_invisible_assignee_is_refused(self):
        response = self.api_for("net_member").post(
            reverse(f"{API}:task-list"),
            {
                "board": self.boards["NET"].pk,
                "status": self.statuses["NET"].pk,
                "title": "t",
                "assignees": [self.users["sys_member"].pk],
            },  # fmt: skip
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Task.objects.filter(title="t").exists())

    def test_ui_edit_reports_the_invisible_assignee_as_a_field_error(self):
        task = self.tasks["NET"]
        response = self.client_for("net_member").post(
            reverse(f"{UI}:task_edit", kwargs={"pk": task.pk}),
            {
                "board": task.board_id,
                "status": task.status_id,
                "title": task.title,
                "priority": task.priority,
                "assignees": [self.users["sys_member"].pk],
            },  # fmt: skip
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "may not view this task")
        self.assertFalse(task.assignees.exists())

    def test_team_outside_the_workspace_is_refused(self):
        client = self.api_for("net_member")
        refused = client.patch(self.url("NET"), {"team": self.groups["team-systems"].pk}, format="json")
        self.assertEqual(refused.status_code, 400)
        accepted = client.patch(self.url("NET"), {"team": self.groups["team-network"].pk}, format="json")
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(client.patch(self.url("LEG"), {"team": self.groups["team-systems"].pk}).status_code, 404)

    def test_existing_invalid_assignments_are_kept_and_shown(self):
        task = self.tasks["NET"]
        Task.objects.filter(pk=task.pk).update(team=self.groups["team-systems"])
        task.assignees.add(self.users["sys_member"])
        client = self.api_for("net_member")
        response = client.patch(self.url("NET"), {"description": "unrelated"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(set(task.assignees.all()), {self.users["sys_member"]})
        page = self.client_for("net_member").get(task.get_absolute_url())
        self.assertContains(page, 'data-testid="assignment-alert"')
        self.assertContains(page, 'data-testid="assignment-alert-team"')
        self.assertContains(page, "sys_member")
        self.assertNotContains(self.client_for("readonly").get(task.get_absolute_url()), "assignment-alert")


class PrivacyTest(WorkspaceFixture):
    def test_subscribing_to_a_hidden_task_is_refused(self):
        url = reverse("extras-api:subscription-list")
        for name, expected in (("sys_member", 400), ("net_member", 201)):
            data = {
                "object_type": "netbox_planning.task",
                "object_id": self.tasks["NET"].pk,
                "user": self.users[name].pk,
            }
            response = self.api_for(name).post(url, data, format="json")
            self.assertEqual(response.status_code, expected, response.content[:300])
        self.assertFalse(Subscription.objects.filter(user=self.users["sys_member"]).exists())

    def test_bookmarking_a_hidden_task_is_refused(self):
        data = {
            "object_type": "netbox_planning.task",
            "object_id": self.tasks["NET"].pk,
            "user": self.users["sys_member"].pk,
        }
        self.assertEqual(
            self.api_for("sys_member").post(reverse("extras-api:bookmark-list"), data, format="json").status_code, 400
        )

    def test_notifications_reach_only_subscribers_who_may_still_view(self):
        task = self.tasks["NET"]
        object_type = ObjectType.objects.get_for_model(Task)
        for name in ("net_member", "net_manager"):
            Subscription.objects.create(user=self.users[name], object_type=object_type, object_id=task.pk)
        self.users["net_member"].groups.remove(self.groups["team-network"])
        task.description = "changed"
        task.save()
        self.assertFalse(Notification.objects.filter(user=self.users["net_member"], object_id=task.pk).exists())
        self.assertTrue(Notification.objects.filter(user=self.users["net_manager"], object_id=task.pk).exists())
        task.delete()
        self.assertFalse(Notification.objects.filter(user=self.users["net_member"]).exists())

    def test_deleting_a_task_keeps_its_change_records(self):
        task = self.tasks["NET"]
        task_id = task.pk  # delete() sets pk to None
        object_type = ObjectType.objects.get_for_model(Task)
        changes = ObjectChange.objects.filter(changed_object_type=object_type, changed_object_id=task_id)
        before = changes.count()
        self.assertGreater(before, 0)
        task.delete()
        self.assertEqual(changes.count(), before)
        notes = JournalEntry.objects.filter(assigned_object_type=object_type, assigned_object_id=task_id)
        self.assertFalse(notes.exists())

    def test_system_check_warns_about_exempt_views(self):
        with override_settings(EXEMPT_VIEW_PERMISSIONS=["*"]):
            self.assertEqual([w.id for w in checks.check_exempt_view_permissions()], ["netbox_planning.W001"])
        with override_settings(EXEMPT_VIEW_PERMISSIONS=["extras.journalentry", "dcim.site"]):
            self.assertEqual([w.id for w in checks.check_exempt_view_permissions()], ["netbox_planning.W002"])
        with override_settings(EXEMPT_VIEW_PERMISSIONS=["dcim.site"]):
            self.assertEqual(checks.check_exempt_view_permissions(), [])

    def test_access_audit_is_read_only(self):
        self.tasks["NET"].assignees.add(self.users["sys_member"])
        before = (
            Board.objects.count(),
            Owner.objects.count(),
            ObjectPermission.objects.count(),
            Subscription.objects.count(),
        )
        out = io.StringIO()
        call_command("planning_access_audit", "--json", stdout=out)
        report = json.loads(out.getvalue())
        self.assertEqual(report["ownerless_board_ids"], [self.boards["LEG"].pk])
        self.assertEqual(report["boards"], {"custom": 1, "personal": 2, "shared": 1, "team": 2, "unset": 1})
        self.assertEqual(report["assignments_not_visible_to_assignee"], 1)
        self.assertEqual(report["tasks_with_assignees_who_may_not_view_them"], [self.tasks["NET"].pk])
        self.assertTrue(report["warnings"])
        self.assertNotIn(MARK, out.getvalue())
        after = (
            Board.objects.count(),
            Owner.objects.count(),
            ObjectPermission.objects.count(),
            Subscription.objects.count(),
        )
        self.assertEqual(before, after)


class CalendarFilterTest(WorkspaceFixture):
    def test_hidden_assignee_filter_matches_nothing(self):
        viewer = User.objects.create_user(username="viewer")
        viewer.groups.set([self.groups["team-network"]])
        for model, actions, constraints in (
            (Board, ["view"], {"owner__user_groups__user": "$user"}),
            (Task, ["view"], None),
        ):
            permission = ObjectPermission.objects.create(
                name=f"cal {model.__name__}", actions=actions, constraints=constraints
            )
            permission.object_types.set([ObjectType.objects.get_for_model(model)])
            permission.users.set([viewer])
        self.tasks["NET"].assignees.add(self.users["sys_member"])
        client = token_client(viewer)
        params = {"start": "2026-12-01", "end": "2027-01-01"}
        everything = client.get(reverse(f"{API}:calendar"), params).json()
        self.assertIn(marker("TASK", "NET"), json.dumps(everything))
        hidden = client.get(reverse(f"{API}:calendar"), {**params, "assignee_id": self.users["sys_member"].pk}).json()
        self.assertNotIn(marker("TASK", "NET"), json.dumps(hidden))


class LabelsTest(WorkspaceFixture):
    def test_board_list_detail_kanban_and_index_show_the_workspace(self):
        client = self.client_for("net_member")
        listing = client.get(reverse(f"{UI}:board_list")).content.decode()
        self.assertIn('data-kind="team"', listing)
        self.assertIn('data-kind="shared"', listing)
        self.assertIn('data-kind="custom"', listing)
        detail = client.get(self.boards["NET"].get_absolute_url())
        self.assertContains(detail, 'data-testid="workspace-badge"')
        self.assertNotContains(detail, 'data-testid="workspace-owner"')  # no view_owner: the owner is not named
        kanban = client.get(reverse(f"{UI}:board_kanban", kwargs={"pk": self.boards["NET"].pk}))
        self.assertContains(kanban, 'data-testid="kanban-workspace"')
        index = client.get(reverse(f"{UI}:kanban"), {"choose": 1})
        self.assertContains(index, 'data-kind="shared"')
        admin = self.client_for("admin").get(self.boards["LEG"].get_absolute_url())
        self.assertContains(admin, 'data-kind="unset"')
        for page in (listing, detail.content.decode(), admin.content.decode()):
            self.assertNotIn(">Private<", page)

    def test_board_workspace_filter(self):
        client = self.api_for("multi")

        def names(kind):
            rows = client.get(reverse(f"{API}:board-list"), {"workspace": kind}).json()["results"]
            return {row["name"] for row in rows}

        self.assertEqual(names("team"), {marker("BOARD", "NET"), marker("BOARD", "SYS")})
        self.assertEqual(names("shared"), {marker("BOARD", "SHR"), marker("BOARD", "CUS")})
        tasks = client.get(reverse(f"{API}:task-list"), {"workspace": "shared"}).json()["results"]
        self.assertEqual({row["title"] for row in tasks}, {marker("TASK", "SHR"), marker("TASK", "CUS")})

    def test_my_work_workspace_filter(self):
        user = self.users["multi"]
        for key in ("NET", "SHR"):
            self.tasks[key].assignees.add(user)
        client = self.client_for("multi")
        team = client.get(reverse(f"{UI}:my_work"), {"scope": "assigned", "workspace": "team"}).content.decode()
        self.assertEqual(self.found(team, "TASK"), {"NET"})
        shared = client.get(reverse(f"{UI}:my_work"), {"scope": "assigned", "workspace": "shared"}).content.decode()
        self.assertEqual(self.found(shared, "TASK"), {"SHR"})
        everything = client.get(reverse(f"{UI}:my_work"), {"scope": "assigned"}).content.decode()
        self.assertEqual(self.found(everything, "TASK"), {"NET", "SHR"})
        self.assertIn('data-testid="my-work-workspace"', everything)


class ParentVisibilityTest(WorkspaceFixture):
    def test_child_permission_alone_never_reaches_a_hidden_board(self):
        user = User.objects.create_user(username="childonly")
        for model in (Task, TaskStatus, Milestone, TaskReference):
            permission = ObjectPermission.objects.create(name=f"child {model.__name__}", actions=["view", "change"])
            permission.object_types.set([ObjectType.objects.get_for_model(model)])
            permission.users.set([user])
        for model in (Task, TaskStatus, Milestone, TaskReference):
            self.assertFalse(model.objects.restrict(user, "view").exists(), model)
        self.assertEqual(TaskStatus.objects.restrict(user, "view").filter(board__isnull=True).count(),
                         TaskStatus.objects.filter(board__isnull=True).count())  # fmt: skip

    def test_view_only_user_cannot_add_references(self):
        response = self.api_for("readonly").post(
            reverse(f"{API}:taskreference-list"),
            {"task": self.tasks["NET"].pk, "scheme": "ticket", "identifier": "X-1"},
            format="json",
        )
        self.assertIn(response.status_code, (400, 403))
        self.assertFalse(TaskReference.objects.filter(identifier="X-1").exists())

    def test_task_list_query_count_does_not_grow_with_boards(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        client = self.api_for("multi")

        def count():
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(client.get(reverse(f"{API}:task-list")).status_code, 200)
            return len(captured)

        before = count()
        for number in range(10):
            board = Board.objects.create(name=f"extra-{number}", slug=f"extra-{number}", owner=self.owners["NET"])
            Task.objects.create(board=board, status=board.statuses.first(), title=f"extra-{number}")
        self.assertLessEqual(count(), before + 1)
