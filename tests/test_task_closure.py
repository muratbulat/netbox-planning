"""
Task completion tracking: who closed a task, when, and the note given (services.tasks.closure), read from NetBox's
change log; the drawer and task page show it, subject to the viewer's permissions. No new fields: ``closed_at`` and
the ObjectChange that set it are the record.
"""

import re

from core.models import ObjectChange
from django.test import override_settings
from django.urls import reverse
from users.models import User
from utilities.testing import TestCase

from netbox_planning.choices import TaskStatusGroupChoices
from netbox_planning.models import Board, Task, TaskStatus
from netbox_planning.services import tasks as task_service

from .test_m3_kanban import JSON, BoardFixture, PermissionMixin

P = "plugins:netbox_planning"


class ClosureFixture(BoardFixture):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.shipped = TaskStatus.objects.create(
            board=cls.board, name="Shipped", group=TaskStatusGroupChoices.COMPLETED, weight=450
        )
        cls.cancelled = TaskStatus.objects.create(
            board=cls.board, name="Dropped", group=TaskStatusGroupChoices.CANCELLED, weight=500
        )
        cls.closer = User.objects.create_user(username="closer", first_name="Casey", last_name="Closer")
        cls.closer.is_superuser = True
        cls.closer.save()

    def as_closer(self):
        self.client.force_login(self.closer)

    def as_viewer(self):
        self.client.force_login(self.user)

    def drag(self, task, status):
        response = self.client.post(reverse(f"{P}:task_move", args=[task.pk]), {"status": status.pk}, **JSON)
        self.assertEqual(response.status_code, 200, response.content[:300])

    def edit(self, task, status, note=""):
        task.refresh_from_db()
        data = {
            "board": task.board_id,
            "status": status.pk,
            "title": task.title,
            "priority": task.priority,
            "changelog_message": note,
        }
        response = self.client.post(reverse(f"{P}:task_edit", args=[task.pk]), data)
        self.assertEqual(response.status_code, 302, response.content[:500])

    def closure(self, task, user=None):
        return task_service.closure(user or self.user, Task.objects.get(pk=task.pk))


class ClosedAtTest(ClosureFixture, TestCase):
    """closed_at: when the task entered its current closed group (completed or cancelled)."""

    def test_switching_between_completed_and_cancelled_restamps(self):
        (task,) = self.make(["Switch"], self.done)
        completed_at = task.closed_at
        task.status = self.cancelled
        task.save()
        self.assertGreater(task.closed_at, completed_at)

    def test_moving_between_completed_columns_keeps_the_time(self):
        (task,) = self.make(["Keep"], self.done)
        completed_at = task.closed_at
        task.status = self.shipped
        task.save()
        self.assertEqual(Task.objects.get(pk=task.pk).closed_at, completed_at)

    def test_reopen_clears_and_completing_again_restamps(self):
        (task,) = self.make(["Again"], self.done)
        first = task.closed_at
        task.status = self.todo
        task.save()
        self.assertIsNone(task.closed_at)
        task.status = self.done
        task.save()
        self.assertGreater(task.closed_at, first)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ClosureServiceTest(PermissionMixin, ClosureFixture, TestCase):
    def viewer(self, *, changes=True, users=True):
        self.board_user()
        if changes:
            self.grant(ObjectChange, ["view"])
        if users:
            self.grant(User, ["view"])

    def test_open_task_has_no_closure(self):
        (task,) = self.make(["Open"])
        self.viewer()
        self.assertIsNone(self.closure(task))

    def test_completion_with_a_note(self):
        (task,) = self.make(["Noted"])
        self.as_closer()
        self.edit(task, self.done, "Replaced the PSU.")
        self.viewer()
        closure = self.closure(task)
        self.assertEqual(closure.outcome, TaskStatusGroupChoices.COMPLETED)
        self.assertEqual(str(closure.label), "Completed")
        self.assertEqual(closure.at, Task.objects.get(pk=task.pk).closed_at)
        self.assertEqual(closure.by, "Casey Closer")
        self.assertEqual(closure.message, "Replaced the PSU.")
        self.assertIsNotNone(closure.change)

    def test_drag_and_drop_completion_is_attributed_without_a_note(self):
        (task,) = self.make(["Dragged"])
        self.as_closer()
        self.drag(task, self.done)
        self.viewer()
        closure = self.closure(task)
        self.assertEqual(closure.by, "Casey Closer")
        self.assertEqual(closure.message, "")

    def test_edits_after_completion_do_not_change_the_closer(self):
        (task,) = self.make(["Edited later"])
        self.as_closer()
        self.edit(task, self.done, "Done by Casey.")
        other = User.objects.create_user(username="editor")
        other.is_superuser = True
        other.save()
        self.client.force_login(other)
        self.edit(task, self.done, "Only a typo fix.")
        self.drag(task, self.shipped)  # another completed column: still the same completion
        self.viewer()
        closure = self.closure(task)
        self.assertEqual(closure.by, "Casey Closer")
        self.assertEqual(closure.message, "Done by Casey.")

    def test_reopened_and_completed_again_reports_the_latest_completion(self):
        (task,) = self.make(["Twice"])
        self.as_closer()
        self.edit(task, self.done, "First attempt.")
        self.drag(task, self.doing)
        self.as_viewer()
        self.user.is_superuser = True
        self.user.save()
        self.edit(task, self.done, "Second attempt.")
        closure = self.closure(task)
        self.assertEqual(closure.by, self.user.username)
        self.assertEqual(closure.message, "Second attempt.")

    def test_reopened_task_has_no_closure(self):
        (task,) = self.make(["Reopened"])
        self.as_closer()
        self.edit(task, self.done, "Closed.")
        self.drag(task, self.todo)
        self.viewer()
        self.assertIsNone(self.closure(task))

    def test_cancellation_after_completion_is_its_own_closure(self):
        (task,) = self.make(["Cancelled later"])
        self.as_closer()
        self.edit(task, self.done, "Completed first.")
        self.edit(task, self.cancelled, "Not needed after all.")
        self.viewer()
        closure = self.closure(task)
        self.assertEqual(closure.outcome, TaskStatusGroupChoices.CANCELLED)
        self.assertEqual(str(closure.label), "Cancelled")
        self.assertEqual(closure.message, "Not needed after all.")

    def test_without_change_log_access_only_the_outcome_and_time_are_shown(self):
        (task,) = self.make(["Private"])
        self.as_closer()
        self.edit(task, self.done, "Secret detail.")
        self.viewer(changes=False)
        closure = self.closure(task)
        self.assertEqual(closure.outcome, TaskStatusGroupChoices.COMPLETED)
        self.assertIsNotNone(closure.at)
        self.assertIsNone(closure.by)
        self.assertEqual(closure.message, "")
        self.assertIsNone(closure.change)

    def test_change_log_constraints_are_respected(self):
        (task,) = self.make(["Constrained"])
        self.as_closer()
        self.edit(task, self.done, "Hidden by constraint.")
        self.board_user()
        self.grant(User, ["view"])
        self.grant(ObjectChange, ["view"], {"user_name": "somebody-else"})
        closure = self.closure(task)
        self.assertIsNone(closure.by)
        self.assertEqual(closure.message, "")

    def test_closer_name_needs_user_visibility(self):
        (task,) = self.make(["Who"])
        self.as_closer()
        self.edit(task, self.done, "Visible note.")
        self.viewer(users=False)
        closure = self.closure(task)
        self.assertIsNone(closure.by)
        self.assertEqual(closure.message, "Visible note.")

    def test_viewer_always_sees_themself(self):
        (task,) = self.make(["Mine"])
        self.board_user("change")
        self.grant(ObjectChange, ["view"])
        self.drag(task, self.done)
        self.assertEqual(self.closure(task).by, self.user.username)

    def test_hidden_status_is_reported_as_closed(self):
        (task,) = self.make(["Hidden status"], self.done)
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        closure = self.closure(task)
        self.assertIsNone(closure.outcome)
        self.assertEqual(str(closure.label), "Closed")

    def test_unlogged_closure_is_not_attributed_to_a_later_editor(self):
        (task,) = self.make(["Closed by a script"], self.done)  # no request: no ObjectChange
        self.as_closer()
        self.edit(task, self.done, "Later edit.")
        self.viewer()
        closure = self.closure(task)
        self.assertIsNotNone(closure.at)
        self.assertIsNone(closure.by)
        self.assertEqual(closure.message, "")
        self.assertIsNone(closure.change)

    def test_task_created_closed_is_attributed_to_its_creator(self):
        self.as_closer()
        data = {"board": self.board.pk, "status": self.done.pk, "title": "Born done", "priority": "none"}
        data["changelog_message"] = "Imported as done."
        self.assertEqual(self.client.post(reverse(f"{P}:task_add"), data).status_code, 302)
        self.viewer()
        closure = self.closure(Task.objects.get(title="Born done"))
        self.assertEqual(closure.by, "Casey Closer")
        self.assertEqual(closure.message, "Imported as done.")


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ClosureUITest(PermissionMixin, ClosureFixture, TestCase):
    def drawer(self, task):
        response = self.client.get(reverse(f"{P}:task_drawer", args=[task.pk]))
        self.assertEqual(response.status_code, 200)
        return response

    def closed_by_closer(self, note):
        (task,) = self.make(["Closed task"])
        self.as_closer()
        self.edit(task, self.done, note)
        self.as_viewer()
        return task

    def test_drawer_shows_who_when_and_the_note(self):
        task = self.closed_by_closer("Checked <b>twice</b>.")
        self.board_user()
        self.grant(ObjectChange, ["view"])
        self.grant(User, ["view"])
        response = self.drawer(task)
        self.assertContains(response, 'data-testid="task-closure"')
        self.assertContains(response, 'data-outcome="completed"')
        self.assertContains(response, "Casey Closer")
        self.assertContains(response, "Checked &lt;b&gt;twice&lt;/b&gt;.")  # escaped
        change = ObjectChange.objects.filter(changed_object_id=task.pk, message__startswith="Checked").get()
        self.assertContains(response, change.get_absolute_url())
        self.assertNotContains(response, "Complete with a note")  # already closed

    def test_drawer_without_change_log_access_shows_only_the_outcome(self):
        task = self.closed_by_closer("Not for everyone.")
        self.board_user()
        response = self.drawer(task)
        self.assertContains(response, 'data-testid="task-closure"')
        self.assertNotContains(response, "Casey Closer")
        self.assertNotContains(response, "Not for everyone.")

    def test_open_task_offers_completion_with_a_note_preselected(self):
        (task,) = self.make(["Open"])
        self.board_user("change")
        response = self.drawer(task)
        self.assertNotContains(response, 'data-testid="task-closure"')
        edit = reverse(f"{P}:task_edit", args=[task.pk])
        self.assertContains(response, f"{edit}?status={self.done.pk}&amp;return_url=")
        self.assertContains(response, "Complete with a note")

    def test_completion_link_needs_edit_access_and_a_visible_completed_column(self):
        (task,) = self.make(["Open"])
        self.board_user()
        self.assertNotContains(self.drawer(task), "Complete with a note")
        self.grant(Task, ["change"])
        TaskStatus.objects.filter(board=self.board, group=TaskStatusGroupChoices.COMPLETED).delete()
        self.assertNotContains(self.drawer(task), "Complete with a note")

    def test_edit_form_preselects_the_status(self):
        (task,) = self.make(["Preselect"])
        self.user.is_superuser = True
        self.user.save()
        response = self.client.get(reverse(f"{P}:task_edit", args=[task.pk]) + f"?status={self.done.pk}")
        select = re.search(r'<select name="status".*?</select>', response.content.decode(), re.S).group()
        self.assertRegex(select, rf'<option value="{self.done.pk}"\s+selected\s*>')
        self.assertContains(response, 'name="changelog_message"')

    def test_task_page_panel(self):
        task = self.closed_by_closer("Panel note.")
        self.board_user()
        self.grant(ObjectChange, ["view"])
        self.grant(User, ["view"])
        response = self.client.get(task.get_absolute_url())
        self.assertContains(response, "TaskClosurePanel")
        self.assertContains(response, "Panel note.")
        self.assertContains(response, "Casey Closer")

    def test_task_page_has_no_panel_while_open(self):
        (task,) = self.make(["Open page"])
        self.board_user()
        self.assertNotContains(self.client.get(task.get_absolute_url()), "TaskClosurePanel")
