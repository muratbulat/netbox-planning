import datetime

from dcim.models import Site
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from users.models import Group, User

from netbox_planning.choices import TaskStatusGroupChoices
from netbox_planning.constants import DEFAULT_STATUSES
from netbox_planning.models import Board, Milestone, Task, TaskObject, TaskReference, TaskStatus


class BoardSeedingTest(TestCase):
    def test_new_board_gets_default_statuses(self):
        board = Board.objects.create(name="Ops", slug="ops")
        rows = list(board.statuses.values_list("name", "group", "color", "weight"))
        self.assertEqual(rows, [tuple(row) for row in DEFAULT_STATUSES])

    def test_template_statuses_are_copied(self):
        TaskStatus.objects.create(name="Queued", group=TaskStatusGroupChoices.BACKLOG, color="111111", weight=10)
        TaskStatus.objects.create(name="Shipped", group=TaskStatusGroupChoices.COMPLETED, color="222222", weight=20)
        board = Board.objects.create(name="Ops", slug="ops")
        self.assertEqual(list(board.statuses.values_list("name", flat=True)), ["Queued", "Shipped"])
        # Templates remain board-less.
        self.assertEqual(TaskStatus.objects.filter(board__isnull=True).count(), 2)

    def test_saving_existing_board_does_not_reseed(self):
        board = Board.objects.create(name="Ops", slug="ops")
        board.statuses.first().delete()
        board.description = "changed"
        board.save()
        self.assertEqual(board.statuses.count(), len(DEFAULT_STATUSES) - 1)


class TaskStatusConstraintTest(TestCase):
    def test_status_names_unique_per_board_case_insensitive(self):
        board = Board.objects.create(name="Ops", slug="ops")
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaskStatus.objects.create(board=board, name="TO DO")
        other = Board.objects.create(name="Dev", slug="dev")
        self.assertTrue(other.statuses.filter(name="To do").exists())

    def test_template_names_unique(self):
        TaskStatus.objects.create(name="Queued")
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaskStatus.objects.create(name="queued")


class TaskModelTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops", slug="ops")
        cls.other = Board.objects.create(name="Dev", slug="dev")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.get(name="Done")

    def make(self, **kwargs):
        kwargs.setdefault("board", self.board)
        kwargs.setdefault("status", self.todo)
        kwargs.setdefault("title", "Task")
        return Task(**kwargs)

    def test_status_from_other_board_rejected(self):
        task = self.make(status=self.other.statuses.first())
        with self.assertRaisesMessage(ValidationError, "This status is on another board."):
            task.full_clean()

    def test_milestone_from_other_board_rejected(self):
        milestone = Milestone.objects.create(board=self.other, name="M1")
        with self.assertRaisesMessage(ValidationError, "This milestone is on another board."):
            self.make(milestone=milestone).full_clean()

    def test_date_rules(self):
        with self.assertRaisesMessage(ValidationError, "The due date cannot be earlier than the start date."):
            self.make(start_date=datetime.date(2026, 5, 2), due_date=datetime.date(2026, 5, 1)).full_clean()
        with self.assertRaisesMessage(ValidationError, "Set a date before setting a time."):
            self.make(due_time=datetime.time(9)).full_clean()

    def test_source_requires_external_id(self):
        with self.assertRaises(ValidationError):
            self.make(source="netbox_vulnerabilities").full_clean()

    def test_source_external_id_unique_only_when_set(self):
        self.make(title="a").save()
        self.make(title="b").save()
        self.make(source="x", external_id="1").save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(source="x", external_id="1").save()

    def test_new_tasks_append_to_column(self):
        first = self.make(title="a")
        first.save()
        second = self.make(title="b")
        second.save()
        self.assertGreater(second.weight, first.weight)

    def test_closed_at_follows_status_group(self):
        task = self.make()
        task.save()
        self.assertIsNone(task.closed_at)
        task.status = self.done
        task.save()
        self.assertIsNotNone(task.closed_at)
        task.status = self.todo
        task.save()
        self.assertIsNone(task.closed_at)

    def test_status_in_use_is_protected(self):
        # RESTRICT, not PROTECT: deleting the status alone is refused, but deleting its board
        # (which deletes the tasks too) is allowed (M1 browser verification, D4).
        self.make().save()
        from django.db.models import RestrictedError

        with self.assertRaises(RestrictedError):
            self.todo.delete()

    def test_queryset_helpers(self):
        user = User.objects.create_user(username="alice")
        team = Group.objects.create(name="NOC")
        user.groups.add(team)
        mine = self.make(title="mine")
        mine.save()
        mine.assignees.add(user)
        queued = self.make(title="queued", team=team)
        queued.save()
        taken = self.make(title="taken", team=team)
        taken.save()
        taken.assignees.add(User.objects.create_user(username="bob"))
        self.assertEqual(set(Task.objects.for_user(user).values_list("title", flat=True)), {"mine", "queued"})

        today = datetime.date(2026, 6, 1)
        self.make(title="late", due_date=today - datetime.timedelta(days=1)).save()
        self.make(title="today", due_date=today).save()
        self.make(title="timed", due_date=today, due_time=datetime.time(8)).save()
        self.make(title="done", status=self.done, due_date=today - datetime.timedelta(days=3)).save()
        overdue = set(Task.objects.overdue(today, datetime.time(9)).values_list("title", flat=True))
        self.assertEqual(overdue, {"late", "timed"})


class TaskLinkModelTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops", slug="ops")
        cls.task = Task.objects.create(board=cls.board, status=cls.board.statuses.first(), title="T")
        cls.site = Site.objects.create(name="Site 1", slug="site-1")

    def test_link_and_uniqueness(self):
        link = TaskObject(task=self.task, object=self.site)
        link.full_clean()
        link.save()
        with self.assertRaises(ValidationError):
            TaskObject(task=self.task, object=self.site).full_clean()

    def test_denied_types_cannot_be_linked(self):
        user = User.objects.create_user(username="carol")
        link = TaskObject(task=self.task, object_type=ContentType.objects.get_for_model(User), object_id=user.pk)
        with self.assertRaises(ValidationError):
            link.full_clean()

    def test_links_cannot_be_retargeted(self):
        link = TaskObject.objects.create(task=self.task, object=self.site)
        link.object_id = Site.objects.create(name="Site 2", slug="site-2").pk
        with self.assertRaisesMessage(ValidationError, "A link's object is fixed"):
            link.full_clean()

    def test_reference_normalisation(self):
        ref = TaskReference.objects.create(task=self.task, scheme="cve", identifier=" cve-2026-0001 ")
        self.assertEqual(ref.identifier, "CVE-2026-0001")
        ticket = TaskReference.objects.create(task=self.task, scheme="ticket", identifier="inc-42")
        self.assertEqual(ticket.identifier, "inc-42")
