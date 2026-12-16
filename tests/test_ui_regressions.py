"""Regression tests for defects found during M1 browser verification (D1-D4)."""

from core.models import ObjectChange
from dcim.models import Site
from django.test import override_settings
from django.urls import reverse
from utilities.testing import APITestCase, TestCase

from netbox_planning.models import Board, Milestone, Task, TaskObject, TaskReference, TaskStatus

P = "plugins:netbox_planning"


def url(name, *args):
    return reverse(f"{P}:{name}", args=args)


class UIRegressionBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops", slug="ops")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.task = Task.objects.create(
            board=cls.board, status=cls.todo, title="With description", description="Existing **markdown** text"
        )
        cls.site = Site.objects.create(name="Site 1", slug="site-1")
        cls.link = TaskObject.objects.create(task=cls.task, object=cls.site)
        cls.reference = TaskReference.objects.create(task=cls.task, scheme="ticket", identifier="INC-1")

    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()


class TaskDescriptionFormTest(UIRegressionBase):
    """D1: the description field must be rendered on the task add and edit forms."""

    def task_data(self, **extra):
        return {
            "board": self.board.pk,
            "status": self.todo.pk,
            "title": "New task",
            "priority": "none",
            **extra,
        }

    def test_add_form_renders_description(self):
        response = self.client.get(url("task_add"))
        self.assertHttpStatus(response, 200)
        self.assertContains(response, 'name="description"')
        self.assertContains(response, "<textarea", html=False)

    def test_edit_form_renders_existing_description(self):
        response = self.client.get(url("task_edit", self.task.pk))
        self.assertHttpStatus(response, 200)
        self.assertContains(response, 'name="description"')
        self.assertContains(response, "Existing **markdown** text")

    def test_completion_note_is_logged_with_the_actor_and_status(self):
        edit = url("task_edit", self.task.pk)
        self.assertContains(self.client.get(edit), 'name="changelog_message"')
        done = self.board.statuses.get(name="Done")
        note = "Verified the result."
        data = self.task_data(
            title=self.task.title, description=self.task.description, status=done.pk, changelog_message=note
        )
        self.assertHttpStatus(self.client.post(edit, data), 302)
        self.task.refresh_from_db()
        self.assertIsNotNone(self.task.closed_at)
        change = ObjectChange.objects.restrict(self.user, "view").get(
            changed_object_type__model="task", changed_object_id=self.task.pk, action="update", message=note
        )
        self.assertEqual(change.user, self.user)
        self.assertEqual(change.postchange_data["status"], done.pk)

    def test_create_with_description(self):
        response = self.client.post(url("task_add"), self.task_data(description="Replace PSU *today*"))
        self.assertHttpStatus(response, 302)
        self.assertEqual(Task.objects.get(title="New task").description, "Replace PSU *today*")

    def test_create_without_description(self):
        response = self.client.post(url("task_add"), self.task_data())
        self.assertHttpStatus(response, 302)
        self.assertEqual(Task.objects.get(title="New task").description, "")

    def test_edit_preserves_and_clears_description(self):
        data = self.task_data(title=self.task.title, description=self.task.description)
        self.assertHttpStatus(self.client.post(url("task_edit", self.task.pk), data), 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.description, "Existing **markdown** text")
        data["description"] = ""
        self.assertHttpStatus(self.client.post(url("task_edit", self.task.pk), data), 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.description, "")

    def test_invalid_submission_keeps_entered_description(self):
        # Missing title: the form is redisplayed with the entered description intact and nothing is saved.
        data = self.task_data(title="", description="Keep me")
        response = self.client.post(url("task_add"), data)
        self.assertHttpStatus(response, 200)
        self.assertContains(response, "Keep me")
        self.assertFalse(Task.objects.filter(description="Keep me").exists())


class NamingConsistencyTest(UIRegressionBase):
    """D2: page titles use the navigation labels "Linked Objects" and "References"."""

    def test_verbose_names(self):
        self.assertEqual(str(TaskObject._meta.verbose_name), "linked object")
        self.assertEqual(str(TaskObject._meta.verbose_name_plural), "linked objects")
        self.assertEqual(str(TaskReference._meta.verbose_name), "reference")
        self.assertEqual(str(TaskReference._meta.verbose_name_plural), "references")

    def test_linked_object_pages(self):
        pages = {
            url("taskobject_list"): "Linked Objects",
            url("taskobject_add"): "Add a new linked object",
            url("taskobject", self.link.pk): "Linked Object",
            url("taskobject_edit", self.link.pk): "Editing linked object",
            url("taskobject_delete", self.link.pk): "linked object",
        }
        for path, expected in pages.items():
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertHttpStatus(response, 200)
                self.assertContains(response, expected)
                self.assertNotContains(response, "task object", html=False)
                self.assertNotContains(response, "Task Object", html=False)

    def test_reference_pages(self):
        pages = {
            url("taskreference_list"): "References",
            url("taskreference_add"): "Add a new reference",
            url("taskreference", self.reference.pk): "Reference",
            url("taskreference_edit", self.reference.pk): "Editing reference",
            url("taskreference_delete", self.reference.pk): "reference",
        }
        for path, expected in pages.items():
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertHttpStatus(response, 200)
                self.assertContains(response, expected)
                self.assertNotContains(response, "task reference", html=False)
                self.assertNotContains(response, "Task Reference", html=False)

    def test_task_detail_panels_use_navigation_labels(self):
        response = self.client.get(url("task", self.task.pk))
        self.assertHttpStatus(response, 200)
        names = [related.name for related in response.context["related_models"]]
        self.assertIn("Linked Objects", names)
        self.assertIn("References", names)


@override_settings(DOCS_ROOT="/opt/netbox/docs")
class HelpButtonTest(UIRegressionBase):
    """D3: no Help button pointing at nonexistent NetBox model documentation."""

    def test_models_have_no_docs_url(self):
        for model in (Board, TaskStatus, Milestone, Task, TaskObject, TaskReference):
            with self.subTest(model=model.__name__):
                self.assertIsNone(getattr(model(), "docs_url", None))

    def test_edit_pages_have_no_help_button(self):
        milestone = Milestone.objects.create(board=self.board, name="M1")
        paths = [
            url("board_add"),
            url("board_edit", self.board.pk),
            url("taskstatus_add"),
            url("taskstatus_edit", self.todo.pk),
            url("milestone_add"),
            url("milestone_edit", milestone.pk),
            url("task_add"),
            url("task_edit", self.task.pk),
            url("taskobject_add"),
            url("taskreference_add"),
        ]
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertHttpStatus(response, 200)
                self.assertNotContains(response, "View model documentation")
                self.assertNotContains(response, "/static/docs/models/netbox_planning/")


class BoardDeletionTest(UIRegressionBase):
    """D4: a board with tasks can be deleted; a status that tasks use cannot be deleted on its own."""

    def test_delete_board_with_tasks_via_ui(self):
        response = self.client.post(url("board_delete", self.board.pk), {"confirm": True})
        self.assertHttpStatus(response, 302)
        self.assertFalse(Board.objects.filter(pk=self.board.pk).exists())
        self.assertFalse(Task.objects.filter(pk=self.task.pk).exists())
        self.assertFalse(TaskStatus.objects.filter(board_id=self.board.pk).exists())
        self.assertFalse(TaskObject.objects.filter(pk=self.link.pk).exists())
        self.assertTrue(Site.objects.filter(pk=self.site.pk).exists())

    def test_bulk_delete_boards_with_tasks(self):
        data = {"pk": [self.board.pk], "confirm": True, "_confirm": True}
        self.assertHttpStatus(self.client.post(url("board_bulk_delete"), data), 302)
        self.assertFalse(Board.objects.exists())

    def test_status_in_use_cannot_be_deleted_via_ui(self):
        response = self.client.post(url("taskstatus_delete", self.todo.pk), {"confirm": True})
        self.assertTrue(TaskStatus.objects.filter(pk=self.todo.pk).exists())
        self.assertIn(response.status_code, (200, 302))


class BoardDeletionAPITest(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops", slug="ops")
        cls.todo = cls.board.statuses.get(name="To do")
        Task.objects.create(board=cls.board, status=cls.todo, title="T")

    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()

    def test_delete_board_with_tasks(self):
        path = reverse("plugins-api:netbox_planning-api:board-detail", args=[self.board.pk])
        self.assertEqual(self.client.delete(path, **self.header).status_code, 204)
        self.assertFalse(Task.objects.exists())

    def test_status_in_use_returns_conflict(self):
        path = reverse("plugins-api:netbox_planning-api:taskstatus-detail", args=[self.todo.pk])
        self.assertEqual(self.client.delete(path, **self.header).status_code, 409)
