"""
Assignees, team and creator on the native task page and the task list (M5 preflight): the same rule as the board,
the drawer and GraphQL. A user or group the viewer may not view is not named; the viewer always sees themself.
"""

from core.models import ObjectType
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from users.models import Group, ObjectPermission, User
from utilities.testing import TestCase

from netbox_planning.models import Board, Task

P = "plugins:netbox_planning"


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class AssigneeVisibilityTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.public = User.objects.create_user(username="public-person")
        cls.secret = User.objects.create_user(username="secret-person")
        cls.creator = User.objects.create_user(username="secret-creator")
        cls.public_team = Group.objects.create(name="Public team")
        cls.secret_team = Group.objects.create(name="Secret team")

    def setUp(self):
        super().setUp()
        self.grant(Board)
        self.grant(Task)
        self.task = Task.objects.create(
            board=self.board, status=self.todo, title="Task one", team=self.secret_team, created_by=self.creator
        )
        self.task.assignees.add(self.public, self.secret, self.user)

    def grant(self, model, constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {constraints}", actions=["view"], constraints=constraints
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)
        return perm

    def page(self):
        response = self.client.get(reverse(f"{P}:task", args=[self.task.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def listing(self, **params):
        response = self.client.get(reverse(f"{P}:task_list"), params)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_task_page_hides_people_and_team_the_viewer_may_not_view(self):
        content = self.page()
        self.assertIn(self.user.username, content)  # the viewer always sees themself
        for hidden in ("public-person", "secret-person", "secret-creator", "Secret team"):
            self.assertNotIn(hidden, content)

    def test_task_page_shows_permitted_people_and_team(self):
        self.grant(User, {"username__in": ["public-person", "secret-creator"]})
        self.grant(Group, {"name": "Secret team"})
        content = self.page()
        for shown in ("public-person", "secret-creator", "Secret team", self.user.username):
            self.assertIn(shown, content)
        self.assertNotIn("secret-person", content)

    def test_task_list_columns(self):
        self.grant(User, {"username": "public-person"})
        content = self.listing()
        self.assertIn("Task one", content)
        self.assertIn("public-person", content)
        self.assertIn(self.user.username, content)
        self.assertNotIn("secret-person", content)
        self.assertNotIn("Secret team", content)
        self.grant(Group, {"name": "Secret team"})
        self.assertIn("Secret team", self.listing())

    def test_task_list_export_hides_people(self):
        content = self.listing(export="table")
        self.assertIn("Task one", content)
        self.assertNotIn("secret-person", content)
        self.assertNotIn("Secret team", content)

    def test_task_list_query_count_does_not_grow_with_rows(self):
        def count():
            with CaptureQueriesContext(connection) as captured:
                self.listing()
            return len(captured)

        first = count()
        for number in range(20):
            task = Task.objects.create(
                board=self.board, status=self.todo, title=f"More {number}", team=self.public_team
            )
            task.assignees.add(self.public, self.secret)
        self.assertEqual(count(), first)
