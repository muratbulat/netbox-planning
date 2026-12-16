"""
GraphQL (API_SPECIFICATION.md section 8): the ``planning_*`` query fields, object permissions and constraints on
every level (top-level, list relations, single relations, filters), identical answers for hidden and missing
objects, no exposure of user details without users.view_user, and query counts that do not grow with the rows.
"""

import json

from core.models import ObjectType
from dcim.models import Site
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient
from tenancy.models import Tenant
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token, User
from utilities.testing import APIViewTestCases, TestCase

from netbox_planning.models import (
    Board,
    MaintenanceImpact,
    MaintenanceWindow,
    Task,
    TaskObject,
    TaskReference,
    TaskStatus,
)

QUERY_FIELDS = {
    f"planning_{name}{suffix}"
    for name in (
        "board",
        "task_status",
        "milestone",
        "task",
        "task_object",
        "task_reference",
        "maintenance_window",
        "maintenance_impact",
    )
    for suffix in ("", "_list")
}


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class PlanningGraphQLTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        acme = Tenant.objects.create(name="Acme", slug="acme")
        cls.board = Board.objects.create(name="Acme NOC", slug="acme-noc", tenant=acme)
        cls.secret_board = Board.objects.create(name="Secret board", slug="secret")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.owner = User.objects.create_user(username="owner-person", email="owner@example.invalid")
        cls.task = Task.objects.create(board=cls.board, status=cls.todo, title="Visible", created_by=cls.owner)
        cls.task.assignees.add(cls.owner)
        cls.hidden = Task.objects.create(
            board=cls.secret_board, status=cls.secret_board.statuses.first(), title="Hidden task"
        )
        cls.core = Site.objects.create(name="Core", slug="core")
        cls.secret_site = Site.objects.create(name="Secret site", slug="secret-site")
        TaskObject.objects.create(task=cls.task, object=cls.core, note="visible link")
        TaskObject.objects.create(task=cls.task, object=cls.secret_site, note="secret-link-note")
        TaskObject.objects.create(task=cls.hidden, object=cls.core)
        TaskReference.objects.create(task=cls.task, scheme="cve", identifier="CVE-2026-1234")
        TaskReference.objects.create(task=cls.hidden, scheme="cve", identifier="CVE-2026-9999")

    def grant(self, model, actions=("view",), constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {constraints}", actions=list(actions), constraints=constraints
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)

    def viewer(self):
        """View Acme tasks (not the secret board's), their statuses, links, references and the Core site."""
        self.grant(Board, constraints={"slug": "acme-noc"})
        self.grant(TaskStatus)
        self.grant(Task, constraints={"board__slug": "acme-noc"})
        self.grant(TaskObject)
        self.grant(TaskReference)
        self.grant(Site, constraints={"slug": "core"})

    def query(self, text):
        token = Token.objects.create(user=self.user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        response = client.post(reverse("graphql"), {"query": text}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def test_introspection(self):
        data = self.query("{ __schema { queryType { fields { name } } } }")
        names = {field["name"] for field in data["data"]["__schema"]["queryType"]["fields"]}
        self.assertLessEqual(QUERY_FIELDS, names)
        data = self.query('{ __type(name: "PlanningTaskType") { fields { name } } }')
        fields = {field["name"] for field in data["data"]["__type"]["fields"]}
        self.assertLessEqual({"board", "status", "assignees", "object_links", "references", "is_closed"}, fields)

    def test_list_and_nested_restriction(self):
        self.viewer()
        data = self.query(
            """{ planning_task_list { title board { name } status { name } created_by { username }
                 assignees { username } object_links { object_id note } references { identifier } } }"""
        )
        self.assertNotIn("errors", data)
        self.assertEqual(len(data["data"]["planning_task_list"]), 1)
        task = data["data"]["planning_task_list"][0]
        self.assertEqual(
            (task["title"], task["board"]["name"], task["status"]["name"]), ("Visible", "Acme NOC", "To do")
        )
        self.assertEqual(task["object_links"], [{"object_id": self.core.pk, "note": "visible link"}])
        self.assertEqual(task["references"], [{"identifier": "CVE-2026-1234"}])
        # No users.view_user: the creator is null and assignees are empty (no names, no e-mail addresses).
        self.assertIsNone(task["created_by"])
        self.assertEqual(task["assignees"], [])
        self.assertNotIn("secret", json.dumps(data).lower())

    def test_task_of_a_hidden_board_is_not_listed(self):
        """Parent visibility (SECURITY_AND_PERMISSIONS 1.4): without view on the board its tasks are not returned."""
        self.viewer()
        ObjectPermission.objects.filter(object_types=ObjectType.objects.get_for_model(Board)).delete()
        data = self.query("{ planning_task_list { title board { name } } }")
        self.assertNotIn("errors", data)
        self.assertEqual(data["data"]["planning_task_list"], [])
        data = self.query(f"{{ planning_task(id: {self.task.pk}) {{ title }} }}")
        self.assertIsNone(data["data"])
        self.assertNotIn("Visible", json.dumps(data))

    def test_board_tasks_and_link_lists(self):
        self.viewer()
        self.grant(Board, constraints={"slug": "secret"})  # the board is visible, its task is not
        data = self.query("{ planning_board_list { name tasks { title } } }")
        boards = {b["name"]: [t["title"] for t in b["tasks"]] for b in data["data"]["planning_board_list"]}
        self.assertEqual(boards, {"Acme NOC": ["Visible"], "Secret board": []})
        data = self.query("{ planning_task_object_list { object_id task { title } } }")
        rows = data["data"]["planning_task_object_list"]
        # The hidden site's link is not listed, and neither is the link of the hidden task, although its target (Core)
        # is visible: a link is seen with its task (SECURITY_AND_PERMISSIONS 1.4).
        self.assertEqual([(r["object_id"], r["task"]["title"]) for r in rows], [(self.core.pk, "Visible")])

    def test_hidden_and_missing_give_the_same_answer(self):
        self.viewer()
        answers = []
        for pk in (self.hidden.pk, 999999):
            data = self.query(f"{{ planning_task(id: {pk}) {{ title }} }}")
            self.assertIsNone(data["data"])
            answers.append(data["errors"][0]["message"].replace(str(pk), "ID"))
        self.assertEqual(answers[0], answers[1])
        self.assertNotIn("Hidden", answers[0])

    def test_users_visible_with_permission(self):
        self.viewer()
        self.grant(User)
        data = self.query(
            f"{{ planning_task(id: {self.task.pk}) {{ created_by {{ username }} assignees {{ username }} }} }}"
        )
        task = data["data"]["planning_task"]
        self.assertEqual(task["created_by"], {"username": "owner-person"})
        self.assertEqual(task["assignees"], [{"username": "owner-person"}])

    def test_filters_never_match_through_hidden_objects(self):
        self.viewer()

        def titles(filters):
            data = self.query("{ planning_task_list(filters: " + filters + ") { title } }")
            self.assertNotIn("errors", data, data)
            return [row["title"] for row in data["data"]["planning_task_list"]]

        core, secret = self.core.pk, self.secret_site.pk
        self.assertEqual(titles(f'{{linked_object: {{object_type: "dcim.site", object_id: "{core}"}}}}'), ["Visible"])
        self.assertEqual(titles(f'{{linked_object: {{object_type: "dcim.site", object_id: "{secret}"}}}}'), [])
        self.assertEqual(titles('{linked_object: {object_type: "nonsense"}}'), [])
        self.assertEqual(titles('{reference: "cve-2026-1234"}'), ["Visible"])
        self.assertEqual(titles('{reference: "CVE-2026-9999"}'), [])
        self.assertEqual(titles('{reference_scheme: "cve"}'), ["Visible"])
        self.assertEqual(titles("{is_open: true}"), ["Visible"])
        self.assertEqual(titles(f'{{board_id: "{self.secret_board.pk}"}}'), [])

    def test_maintenance_impacts_restricted(self):
        from django.utils import timezone

        now = timezone.now()
        window = MaintenanceWindow.objects.create(name="Upgrade", starts_at=now, ends_at=now)
        MaintenanceImpact.objects.create(window=window, object=self.core)
        MaintenanceImpact.objects.create(window=window, object=self.secret_site)
        self.viewer()
        self.grant(MaintenanceWindow)
        self.grant(MaintenanceImpact)
        data = self.query("{ planning_maintenance_window_list { name impacts { object_id level } } }")
        impacts = data["data"]["planning_maintenance_window_list"][0]["impacts"]
        self.assertEqual([i["object_id"] for i in impacts], [self.core.pk])

    def test_query_count_does_not_grow(self):
        self.viewer()
        self.grant(User)
        text = """{ planning_task_list { title board { name tenant { name } } status { name } milestone { name }
                    created_by { username } assignees { username } object_links { object_id }
                    references { identifier } tags { name } } }"""

        def count():
            with CaptureQueriesContext(connection) as queries:
                data = self.query(text)
            self.assertNotIn("errors", data, data)
            return len(queries), len(data["data"]["planning_task_list"])

        before, rows = count()
        for number in range(15):
            task = Task.objects.create(board=self.board, status=self.todo, title=f"T{number}", created_by=self.owner)
            task.assignees.add(self.owner)
            TaskObject.objects.create(task=task, object=self.core)
            TaskReference.objects.create(task=task, scheme="ticket", identifier=f"INC-{number}")
        after, more_rows = count()
        self.assertEqual((rows, more_rows), (1, 16))
        self.assertEqual(after, before)


class TaskGraphQLTest(APIViewTestCases.GraphQLTestCase):
    """NetBox's generic GraphQL test case: every field of the type resolves; permissions and constraints apply."""

    model = Task
    graphql_base_name = "planning_task"
    # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): tasks are only reachable through a viewable board.
    user_permissions = ("netbox_planning.view_board",)

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="NOC", slug="noc")
        for number in range(3):
            Task.objects.create(board=board, status=board.statuses.first(), title=f"Task {number}")


class MaintenanceWindowGraphQLTest(APIViewTestCases.GraphQLTestCase):
    model = MaintenanceWindow
    graphql_base_name = "planning_maintenance_window"

    @classmethod
    def setUpTestData(cls):
        from django.utils import timezone

        for number in range(3):
            MaintenanceWindow.objects.create(name=f"W{number}", starts_at=timezone.now(), ends_at=timezone.now())
