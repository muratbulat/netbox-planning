import datetime

from tenancy.models import Tenant
from users.models import Group, User
from utilities.testing import ViewTestCases, create_tags

from netbox_planning.models import Board, Milestone, Task, TaskReference, TaskStatus


class PluginURLMixin:
    def _get_base_url(self):
        return f"plugins:netbox_planning:{self.model._meta.model_name}_{{}}"


STANDARDVIEWS = (
    ViewTestCases.GetObjectViewTestCase,
    ViewTestCases.GetObjectChangelogViewTestCase,
    ViewTestCases.CreateObjectViewTestCase,
    ViewTestCases.EditObjectViewTestCase,
    ViewTestCases.DeleteObjectViewTestCase,
    ViewTestCases.ListObjectsViewTestCase,
    ViewTestCases.BulkImportObjectsViewTestCase,
    ViewTestCases.BulkEditObjectsViewTestCase,
    ViewTestCases.BulkDeleteObjectsViewTestCase,
)


class BoardViewTest(PluginURLMixin, *STANDARDVIEWS):
    model = Board

    @classmethod
    def setUpTestData(cls):
        tenants = (Tenant.objects.create(name="T1", slug="t1"), Tenant.objects.create(name="T2", slug="t2"))
        for i in (1, 2, 3):
            Board.objects.create(name=f"Board {i}", slug=f"board-{i}", tenant=tenants[0])
        tags = create_tags("Alpha", "Bravo", "Charlie")
        cls.form_data = {
            "name": "Board X",
            "slug": "board-x",
            "tenant": tenants[1].pk,
            "description": "New board",
            "comments": "",
            "tags": [t.pk for t in tags],
        }
        cls.csv_data = ("name,slug,tenant", "Board 4,board-4,T1", "Board 5,board-5,T2", "Board 6,board-6,")
        boards = list(Board.objects.order_by("pk"))
        cls.csv_update_data = (
            "id,description",
            f"{boards[0].pk},d1",
            f"{boards[1].pk},d2",
            f"{boards[2].pk},d3",
        )
        cls.bulk_edit_data = {"tenant": tenants[1].pk, "description": "Bulk"}


class TaskStatusViewTest(PluginURLMixin, *STANDARDVIEWS):
    model = TaskStatus

    def setUp(self):
        super().setUp()
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): a status is only reachable through a viewable board.
        self.add_permissions("netbox_planning.view_board")

    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops", slug="ops")
        for name in ("Blocked", "Review", "Parked"):
            TaskStatus.objects.create(board=cls.board, name=name, group="started")
        cls.form_data = {
            "board": cls.board.pk,
            "name": "QA",
            "group": "started",
            "color": "aabbcc",
            "weight": 250,
            "description": "",
            "tags": [],
        }
        cls.csv_data = ("board,name,group", "ops,S1,backlog", "ops,S2,started", ",Template,unstarted")
        statuses = list(TaskStatus.objects.filter(name__in=("Blocked", "Review", "Parked")).order_by("pk"))
        cls.csv_update_data = ("id,weight", *(f"{s.pk},{i * 10 + 500}" for i, s in enumerate(statuses)))
        cls.bulk_edit_data = {"group": "cancelled", "color": "123456"}


class MilestoneViewTest(PluginURLMixin, *STANDARDVIEWS):
    model = Milestone

    def setUp(self):
        super().setUp()
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): a milestone is only reachable through a viewable board.
        self.add_permissions("netbox_planning.view_board")

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        for i in (1, 2, 3):
            Milestone.objects.create(board=board, name=f"M{i}")
        cls.form_data = {
            "board": board.pk,
            "name": "Release",
            "due_date": datetime.date(2026, 12, 31),
            "color": "",
            "weight": 100,
            "description": "",
            "tags": [],
        }
        cls.csv_data = ("board,name,due_date", "ops,M4,2026-01-01", "ops,M5,", "ops,M6,2026-03-01")
        ms = list(Milestone.objects.order_by("pk"))
        cls.csv_update_data = ("id,description", *(f"{m.pk},d{m.pk}" for m in ms))
        cls.bulk_edit_data = {"due_date": datetime.date(2027, 1, 1), "weight": 5}


class TaskViewTest(PluginURLMixin, *STANDARDVIEWS):
    model = Task

    def setUp(self):
        super().setUp()
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): a task is only reachable through a viewable board.
        self.add_permissions("netbox_planning.view_board")

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        todo = board.statuses.get(name="To do")
        done = board.statuses.get(name="Done")
        milestone = Milestone.objects.create(board=board, name="M1")
        user = User.objects.create_user(username="assignee")
        team = Group.objects.create(name="NOC")
        for i in (1, 2, 3):
            Task.objects.create(board=board, status=todo, title=f"Task {i}")
        tags = create_tags("Alpha", "Bravo")
        cls.form_data = {
            "board": board.pk,
            "title": "Replace PSU",
            "status": todo.pk,
            "priority": "high",
            "milestone": milestone.pk,
            "assignees": [user.pk],
            "team": team.pk,
            "start_date": datetime.date(2026, 6, 1),
            "due_date": datetime.date(2026, 6, 2),
            "due_time": datetime.time(10, 0),
            "description": "**now**",
            "tags": [t.pk for t in tags],
        }
        cls.csv_data = (
            "board,title,status,priority,assignees,team",
            "ops,Import 1,To do,low,assignee,NOC",
            "ops,Import 2,In progress,,,",
            "ops,Import 3,Done,urgent,,",
        )
        tasks = list(Task.objects.order_by("pk"))
        cls.csv_update_data = ("id,title", *(f"{t.pk},Renamed {t.pk}" for t in tasks))
        cls.bulk_edit_data = {"status": done.pk, "priority": "urgent"}


class TaskReferenceViewTest(
    PluginURLMixin,
    ViewTestCases.GetObjectViewTestCase,
    ViewTestCases.GetObjectChangelogViewTestCase,
    ViewTestCases.CreateObjectViewTestCase,
    ViewTestCases.EditObjectViewTestCase,
    ViewTestCases.DeleteObjectViewTestCase,
    ViewTestCases.ListObjectsViewTestCase,
    ViewTestCases.BulkImportObjectsViewTestCase,
    ViewTestCases.BulkDeleteObjectsViewTestCase,
):
    model = TaskReference

    def setUp(self):
        super().setUp()
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): a reference is seen with its task and changed only with
        # change on the task.
        self.add_permissions("netbox_planning.view_board", "netbox_planning.view_task", "netbox_planning.change_task")

    @classmethod
    def setUpTestData(cls):
        board = Board.objects.create(name="Ops", slug="ops")
        task = Task.objects.create(board=board, status=board.statuses.first(), title="T")
        for i in (1, 2, 3):
            TaskReference.objects.create(task=task, scheme="ticket", identifier=f"INC-{i}")
        cls.form_data = {
            "task": task.pk,
            "scheme": "CVE".lower(),
            "identifier": "CVE-2026-1234",
            "link": "https://example.com/advisory",
            "note": "",
        }
        cls.csv_data = (
            "task,scheme,identifier",
            f"{task.pk},cve,CVE-2026-0001",
            f"{task.pk},ghsa,GHSA-aaaa-bbbb-cccc",
            f"{task.pk},url,https://example.com/x",
        )
        refs = list(TaskReference.objects.order_by("pk"))
        cls.csv_update_data = ("id,note", *(f"{r.pk},n{r.pk}" for r in refs))
