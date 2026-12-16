from core.models import ObjectType
from tenancy.models import Tenant
from users.models import Group, ObjectPermission, User
from utilities.testing import APIViewTestCases

from netbox_planning.models import Board, Milestone, Task, TaskReference, TaskStatus


class PluginAPIMixin:
    view_namespace = "plugins-api:netbox_planning"


STANDARDAPI = (
    APIViewTestCases.GetObjectViewTestCase,
    APIViewTestCases.ListObjectsViewTestCase,
    APIViewTestCases.CreateObjectViewTestCase,
    APIViewTestCases.UpdateObjectViewTestCase,
    APIViewTestCases.DeleteObjectViewTestCase,
)


class BoardAPITest(PluginAPIMixin, *STANDARDAPI):
    model = Board
    user_permissions = ("tenancy.view_tenant",)
    brief_fields = ["description", "display", "id", "name", "slug", "url"]
    bulk_update_data = {"description": "New description"}
    bulk_update_invalid_data = {"tenant": 999999}

    @classmethod
    def setUpTestData(cls):
        tenant = Tenant.objects.create(name="T1", slug="t1")
        for i in (1, 2, 3):
            Board.objects.create(name=f"Board {i}", slug=f"board-{i}")
        cls.create_data = [
            {"name": "Board 4", "slug": "board-4", "tenant": tenant.pk},
            {"name": "Board 5", "slug": "board-5"},
            {"name": "Board 6", "slug": "board-6"},
        ]

    def test_create_seeds_statuses(self):
        self.add_permissions("netbox_planning.add_board")
        response = self.client.post(self._get_list_url(), {"name": "B", "slug": "b"}, format="json", **self.header)
        self.assertHttpStatus(response, 201)
        self.assertEqual(Board.objects.get(slug="b").statuses.count(), 4)


class TaskStatusAPITest(PluginAPIMixin, *STANDARDAPI):
    model = TaskStatus
    user_permissions = ("netbox_planning.view_board",)
    brief_fields = ["color", "display", "group", "id", "name", "url"]
    bulk_update_data = {"weight": 999}
    bulk_update_invalid_data = {"group": "nonsense"}

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        cls.create_data = [
            {"board": board.pk, "name": "QA", "group": "started"},
            {"board": board.pk, "name": "Blocked", "group": "started", "color": "ff0000"},
            {"name": "Template", "group": "backlog"},
        ]


class MilestoneAPITest(PluginAPIMixin, *STANDARDAPI):
    model = Milestone
    user_permissions = ("netbox_planning.view_board",)
    brief_fields = ["display", "due_date", "id", "name", "url"]
    bulk_update_data = {"description": "x"}
    bulk_update_invalid_data = {"due_date": "not-a-date"}

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        for i in (1, 2, 3):
            Milestone.objects.create(board=board, name=f"M{i}")
        cls.create_data = [
            {"board": board.pk, "name": "M4"},
            {"board": board.pk, "name": "M5", "due_date": "2026-12-01"},
            {"board": board.pk, "name": "M6"},
        ]


class TaskAPITest(PluginAPIMixin, *STANDARDAPI):
    model = Task
    # Referencing objects requires view permission on them (ReferenceAccessMixin).
    user_permissions = (
        "netbox_planning.view_board",
        "netbox_planning.view_taskstatus",
        "netbox_planning.view_milestone",
        "users.view_user",
        "users.view_group",
    )
    brief_fields = ["display", "due_date", "id", "priority", "status", "title", "url"]
    bulk_update_data = {"priority": "urgent"}
    bulk_update_invalid_data = {"priority": "nonsense"}

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        todo = board.statuses.get(name="To do")
        user = User.objects.create_user(username="assignee")
        team = Group.objects.create(name="NOC")
        # An assignee must be able to view the task themselves (board and task view): assignment is not visibility.
        for model in (Board, Task):
            perm = ObjectPermission.objects.create(name=f"assignee {model.__name__}", actions=["view"])
            perm.object_types.add(ObjectType.objects.get_for_model(model))
            perm.users.add(user)
        for i in (1, 2, 3):
            Task.objects.create(board=board, status=todo, title=f"Task {i}")
        cls.create_data = [
            {"board": board.pk, "status": todo.pk, "title": "A", "priority": "high"},
            {"board": board.pk, "status": todo.pk, "title": "B", "assignees": [user.pk], "team": team.pk},
            {"board": board.pk, "status": todo.pk, "title": "C", "source": "x", "external_id": "1"},
        ]

    def test_assignee_who_cannot_view_the_task_is_refused(self):
        self.add_permissions("netbox_planning.add_task", "netbox_planning.change_task", "users.view_user")
        stranger = User.objects.create_user(username="stranger")  # no permissions at all
        board = Board.objects.get(slug="ops")
        data = {"board": board.pk, "status": board.statuses.first().pk, "title": "Z", "assignees": [stranger.pk]}
        response = self.client.post(self._get_list_url(), data, format="json", **self.header)
        self.assertHttpStatus(response, 400)
        self.assertFalse(Task.objects.filter(title="Z").exists())
        task = Task.objects.filter(board=board).first()
        response = self.client.patch(
            self._get_detail_url(task), {"assignees": [stranger.pk]}, format="json", **self.header
        )
        self.assertHttpStatus(response, 400)
        self.assertEqual(list(task.assignees.all()), [])

    def test_create_records_creator(self):
        self.add_permissions("netbox_planning.add_task")
        board = Board.objects.get(slug="ops")
        data = {"board": board.pk, "status": board.statuses.first().pk, "title": "Mine"}
        response = self.client.post(self._get_list_url(), data, format="json", **self.header)
        self.assertHttpStatus(response, 201)
        self.assertEqual(Task.objects.get(title="Mine").created_by, self.user)


class TaskReferenceAPITest(PluginAPIMixin, *STANDARDAPI):
    model = TaskReference
    # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): a reference is seen with its task (view on the task and its
    # board) and written only by those who may change the task.
    user_permissions = ("netbox_planning.view_board", "netbox_planning.view_task", "netbox_planning.change_task")
    brief_fields = ["display", "id", "identifier", "scheme", "url"]
    bulk_update_data = {"note": "updated"}
    bulk_update_invalid_data = {"scheme": "nonsense"}

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        task = Task.objects.create(board=board, status=board.statuses.first(), title="T")
        for i in (1, 2, 3):
            TaskReference.objects.create(task=task, scheme="ticket", identifier=f"INC-{i}")
        cls.create_data = [
            {"task": task.pk, "scheme": "cve", "identifier": "CVE-2026-0001"},
            {"task": task.pk, "scheme": "ghsa", "identifier": "GHSA-AAAA-BBBB-CCCC", "link": "https://example.com"},
            {"task": task.pk, "scheme": "ticket", "identifier": "INC-9", "note": "n"},
        ]
