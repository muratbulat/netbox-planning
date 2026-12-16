"""M5 shared groundwork: feed-token lifecycle, My work buckets, overdue warnings and dismissal."""

import datetime

from core.models import ObjectType
from dcim.models import Site
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone
from netbox.registry import registry
from users.models import Group, ObjectPermission, User

from netbox_planning.models import Board, CalendarFeedToken, Task, TaskObject, TaskOverdueDismissal
from netbox_planning.services import feeds, my_work

# 2026-03-10 12:00 UTC; NetBox's TIME_ZONE in the test configuration is UTC unless the user picks another.
NOW = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)
TODAY = NOW.date()


def grant(user, model, actions=("view",), constraints=None):
    perm = ObjectPermission.objects.create(
        name=f"{model._meta.label_lower} {user.username} {constraints}", actions=list(actions), constraints=constraints
    )
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(user)
    return perm


class EventTypesTest(TestCase):
    def test_planning_event_types_are_registered(self):
        names = {name for name in registry["event_types"] if name.startswith("netbox_planning.")}
        self.assertEqual(
            names,
            {
                "netbox_planning.task_assigned",
                "netbox_planning.task_queued",
                "netbox_planning.task_commented",
                "netbox_planning.task_mentioned",
                "netbox_planning.task_due",
            },
        )


class FeedTokenLifecycleTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="alice")
        cls.bob = User.objects.create_user(username="bob")
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.hidden = Board.objects.create(name="Hidden", slug="hidden")
        grant(cls.alice, Board, constraints={"slug": "noc"})

    def test_secret_shown_once_and_only_hash_stored(self):
        token, secret = feeds.create_token(self.alice, name="Phone")
        self.assertEqual(len(secret), 40)
        token.refresh_from_db()
        self.assertEqual(token.key_hash, feeds.hash_secret(secret))
        self.assertEqual(token.key_prefix, secret[:8])
        self.assertNotIn(secret, {token.name, token.key_hash, token.key_prefix, str(token.include)})
        self.assertEqual(feeds.authenticate(secret), token)

    def test_authenticate_rejects_unknown_disabled_expired_and_inactive(self):
        token, secret = feeds.create_token(self.alice, name="Phone")
        self.assertIsNone(feeds.authenticate("x" * 40))
        self.assertIsNone(feeds.authenticate(secret[:-1]))
        self.assertIsNone(feeds.authenticate(None))
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=False)
        self.assertIsNone(feeds.authenticate(secret))
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=True, expires=timezone.now())
        self.assertIsNone(feeds.authenticate(secret))
        CalendarFeedToken.objects.filter(pk=token.pk).update(expires=None)
        User.objects.filter(pk=self.alice.pk).update(is_active=False)
        self.assertIsNone(feeds.authenticate(secret))

    def test_revoke_only_own_tokens(self):
        token, secret = feeds.create_token(self.alice, name="Phone")
        self.assertFalse(feeds.revoke_token(self.bob, token.pk))
        self.assertEqual(feeds.authenticate(secret), token)
        self.assertTrue(feeds.revoke_token(self.alice, token.pk))
        self.assertIsNone(feeds.authenticate(secret))
        self.assertFalse(feeds.user_tokens(self.alice).exists())

    def test_validation(self):
        with self.assertRaises(ValidationError) as caught:
            feeds.create_token(self.alice, name=" ", include=["secrets"], days=3, boards=[self.hidden])
        self.assertEqual(set(caught.exception.message_dict), {"name", "include", "days", "boards"})
        token, _secret = feeds.create_token(self.alice, name="NOC only", boards=[self.board], include=["tasks"])
        self.assertEqual(list(token.boards.all()), [self.board])
        self.assertEqual(token.include, ["tasks"])


class MyWorkTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="alice")
        cls.bob = User.objects.create_user(username="bob")
        cls.team = Group.objects.create(name="NOC team")
        cls.alice.groups.add(cls.team)
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.hidden_board = Board.objects.create(name="Hidden", slug="hidden")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.get(name="Done")

        def task(title, due=None, due_time=None, board=None, status=None, assignees=(), team=None, priority="none"):
            board = board or cls.board
            item = Task.objects.create(
                board=board,
                status=status or board.statuses.get(name="To do"),
                title=title,
                due_date=due,
                due_time=due_time,
                team=team,
                priority=priority,
            )
            item.assignees.set(assignees)
            return item

        day = datetime.timedelta(days=1)
        cls.overdue = task("Overdue", TODAY - day, assignees=[cls.alice])
        cls.overdue_time = task("Due 09:00 today", TODAY, datetime.time(9, 0), assignees=[cls.alice])
        cls.today = task("Due today", TODAY, assignees=[cls.alice], priority="urgent")
        cls.today_later = task("Due 18:00 today", TODAY, datetime.time(18, 0), assignees=[cls.alice])
        cls.soon = task("Soon", TODAY + 3 * day, team=cls.team)  # queued on Alice's team, nobody assigned
        cls.later = task("Later", TODAY + 30 * day, assignees=[cls.alice])
        cls.undated = task("Undated", assignees=[cls.alice])
        cls.closed = task("Closed", TODAY - day, status=cls.done, assignees=[cls.alice])
        cls.bobs = task("Bob's", TODAY - day, assignees=[cls.bob])
        cls.team_taken = task("Team, taken by Bob", TODAY - day, assignees=[cls.bob], team=cls.team)
        cls.hidden = task("Hidden", TODAY - day, board=cls.hidden_board, assignees=[cls.alice])
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4): tasks are seen only through a viewable board.
        grant(cls.alice, Board, constraints={"slug": "noc"})
        grant(cls.alice, Task, constraints={"board__slug": "noc"})

    def test_buckets(self):
        work = my_work.collect(self.alice, now=NOW)
        titles = {bucket.key: [task.title for task in bucket.tasks] for bucket in work.buckets}
        self.assertEqual(titles["overdue"], ["Overdue", "Due 09:00 today"])
        self.assertEqual(titles["today"], ["Due today", "Due 18:00 today"])
        self.assertEqual(titles["upcoming"], ["Soon"])
        self.assertEqual(titles["later"], ["Later"])
        self.assertEqual(titles["undated"], ["Undated"])
        self.assertEqual(work.total, 7)
        for bucket in work.buckets:
            for task in bucket.tasks:
                self.assertTrue(hasattr(task, "card"))
                self.assertTrue(task.board_visible)  # a task is only seen through a viewable board (1.4)

    def test_scopes(self):
        assigned = my_work.collect(self.alice, "assigned", now=NOW)
        self.assertNotIn("Soon", [t.title for b in assigned.buckets for t in b.tasks])
        team = my_work.collect(self.alice, "team", now=NOW)
        self.assertEqual(sorted(t.title for b in team.buckets for t in b.tasks), ["Soon", "Team, taken by Bob"])

    def test_limit_keeps_total(self):
        work = my_work.collect(self.alice, now=NOW, limit=1)
        overdue = work.buckets[0]
        self.assertEqual((len(overdue.tasks), overdue.total, overdue.more), (1, 2, 1))

    def test_overdue_and_dismissal(self):
        site = Site.objects.create(name="Site 1", slug="site-1")
        TaskObject.objects.create(task=self.overdue, object=site)
        TaskObject.objects.create(task=self.hidden, object=site)
        grant(self.alice, TaskObject)
        grant(self.alice, Site)
        self.assertEqual(my_work.overdue_for(self.alice, site, now=NOW), [self.overdue])
        self.assertEqual(my_work.overdue_for(self.alice, now=NOW), [self.overdue, self.overdue_time])
        my_work.dismiss_overdue(self.alice, self.overdue)
        self.assertEqual(my_work.overdue_for(self.alice, site, now=NOW), [])
        # Rescheduling re-arms the warning.
        Task.objects.filter(pk=self.overdue.pk).update(due_date=TODAY - datetime.timedelta(days=2))
        self.assertEqual(my_work.overdue_for(self.alice, site, now=NOW), [Task.objects.get(pk=self.overdue.pk)])

    def test_dismissal_rules(self):
        with self.assertRaises(PermissionDenied):
            my_work.dismiss_overdue(self.alice, self.team_taken)
        with self.assertRaises(ValidationError):
            my_work.dismiss_overdue(self.alice, self.undated)
        self.assertFalse(TaskOverdueDismissal.objects.exists())

    def test_anonymous_sees_nothing(self):
        from django.contrib.auth.models import AnonymousUser

        self.assertEqual(my_work.collect(AnonymousUser(), now=NOW).total, 0)
        self.assertEqual(my_work.overdue_for(AnonymousUser(), now=NOW), [])
