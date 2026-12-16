"""
M5 notifications (services.notifications, signals.py, jobs.py): triggers and recipient rules, permission checks at
delivery time, opt-outs, e-mail content and language, idempotency (repeated signals, job retries, concurrent
deliveries), the inline fallback when the queue is unavailable, daily reminders per local day, event-rule events
and the outgoing integration signals.
"""

import datetime
import threading
from unittest import mock

from core.models import Job, ObjectType
from django.conf import settings
from django.core import mail
from django.db import connection, transaction
from django.db.models.signals import m2m_changed
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext
from extras.models import JournalEntry, Notification
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import Group, ObjectPermission, Token, User

from netbox_planning import events, signals
from netbox_planning.jobs import EmailNotificationJob, PlanningReminderJob
from netbox_planning.models import Board, NotificationReceipt, Task, TaskStatus
from netbox_planning.services import notifications
from netbox_planning.utils.context import change_logging

from .preferences import set_preference

LOCMEM = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
NO_MAILER = {"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend", "OPTIONS": {"host": None}}}
# 2026-03-10 12:00 UTC: 15:00 in Istanbul (UTC+3), 08:00 in New York (EDT, UTC-4).
NOW = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.UTC)
TODAY = NOW.date()
DAY = datetime.timedelta(days=1)


def grant(users, model, actions=("view",), constraints=None):
    perm = ObjectPermission.objects.create(
        name=f"{model._meta.label_lower} {actions} {constraints}", actions=list(actions), constraints=constraints
    )
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(*users)
    return perm


def plugin_config(**values):
    return {**settings.PLUGINS_CONFIG, "netbox_planning": {**settings.PLUGINS_CONFIG["netbox_planning"], **values}}


class QueueUnavailable(Exception):
    pass


def unavailable(items):
    raise QueueUnavailable("redis down")


def immediate_commit_hooks():
    """As in production, where the e-mail job is enqueued outside any transaction: on_commit runs at once."""
    return mock.patch("core.models.jobs.transaction.on_commit", side_effect=lambda func, *args, **kwargs: func())


class NotificationFixtures:
    """Users: actor, alice, bob (may view tasks, boards, statuses), carol (no permissions), dave (inactive)."""

    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Secret-Board-NOC", slug="noc")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.filter(group="completed").first()
        cls.actor = User.objects.create_user(username="actor", email="actor@example.com")
        cls.alice = User.objects.create_user(username="alice", email="alice@example.com")
        cls.bob = User.objects.create_user(username="bob", email="bob@example.com")
        cls.carol = User.objects.create_user(username="carol", email="carol@example.com")
        cls.dave = User.objects.create_user(username="dave", email="dave@example.com", is_active=False)
        cls.team = Group.objects.create(name="NOC team")
        for user in (cls.alice, cls.bob, cls.carol, cls.dave):
            user.groups.add(cls.team)
        viewers = (cls.actor, cls.alice, cls.bob, cls.dave)
        grant(viewers, Task, ("view", "add", "change"))
        grant(viewers, Board)
        grant(viewers, TaskStatus)

    #: Tests send e-mail inline (the queue is "unavailable") unless they set this to False.
    patch_enqueue = True

    def setUp(self):
        super().setUp()
        if self.patch_enqueue:
            patcher = mock.patch.object(notifications, "_enqueue", side_effect=unavailable)
            self.enqueue = patcher.start()
            self.addCleanup(patcher.stop)

    def task(self, title="Patch the core", **fields):
        fields.setdefault("board", self.board)
        fields.setdefault("status", self.todo)
        assignees = fields.pop("assignees", ())
        task = Task.objects.create(title=title, **fields)
        if assignees:
            task.assignees.add(*assignees)
        return task

    def committed(self, actor=None):
        """Run the block as ``actor`` (a request context) and deliver what it scheduled, as after a commit."""
        test = self

        class Block:
            def __enter__(self):
                self.capture = test.captureOnCommitCallbacks(execute=True)
                self.capture.__enter__()
                self.context = change_logging(actor) if actor is not None else None
                if self.context is not None:
                    self.context.__enter__()

            def __exit__(self, *exc):
                if self.context is not None:
                    self.context.__exit__(*exc)
                return self.capture.__exit__(*exc)

        return Block()

    def bells(self, user, event_type=None):
        rows = Notification.objects.filter(user=user)
        if event_type:
            rows = rows.filter(event_type=event_type)
        return list(rows.values_list("object_id", flat=True))

    def mails_to(self, user):
        return [message for message in mail.outbox if user.email in message.to]

    def journal(self, task, text):
        """A comment by the actor on the task, delivered as after a commit."""
        with self.committed(self.actor):
            return JournalEntry.objects.create(assigned_object=task, created_by=self.actor, kind="info", comments=text)


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[])
class TriggerTest(NotificationFixtures, TestCase):
    def test_assignee_added_notifies_new_assignees_except_actor_and_unpermitted(self):
        task = self.task()
        mail.outbox.clear()
        with self.committed(self.actor):
            task.assignees.add(self.alice, self.actor)
        # Outside a request (ORM, scripts) the assignment guard does not apply: carol (no permissions) and dave
        # (inactive) are assigned but the notification path still drops them.
        with self.committed():
            task.assignees.add(self.carol, self.dave)
        self.assertEqual(self.bells(self.alice, events.TASK_ASSIGNED), [task.pk])
        self.assertEqual(len(self.mails_to(self.alice)), 1)
        for nobody in (self.actor, self.carol, self.dave):
            self.assertEqual(self.bells(nobody), [])
            self.assertEqual(self.mails_to(nobody), [])
        self.assertIn("Patch the core", self.mails_to(self.alice)[0].subject)

    def test_assigning_a_user_who_cannot_view_the_task_in_a_request_is_refused(self):
        from utilities.exceptions import AbortRequest

        task = self.task()
        mail.outbox.clear()
        # Django's m2m add runs in a savepoint-less atomic block, so a refusal needs its own savepoint in a test.
        with self.assertRaises(AbortRequest), transaction.atomic(), change_logging(self.actor):
            task.assignees.add(self.alice, self.carol)
        self.assertEqual(list(task.assignees.all()), [])
        self.assertEqual(self.bells(self.alice), [])
        self.assertEqual(mail.outbox, [])

    def test_reverse_side_of_the_relation_notifies(self):
        task = self.task()
        with self.committed(self.actor):
            self.alice.planning_tasks.add(task)
        self.assertEqual(self.bells(self.alice, events.TASK_ASSIGNED), [task.pk])

    def test_rolled_back_change_notifies_nobody(self):
        task = self.task()
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            task.assignees.add(self.alice)
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(self.bells(self.alice), [])

    def test_assignee_removed_before_commit_is_not_notified(self):
        task = self.task()
        with self.committed(self.actor):
            task.assignees.add(self.alice)
            task.assignees.remove(self.alice)
        self.assertEqual(self.bells(self.alice), [])

    def test_team_on_create_notifies_members_not_assigned(self):
        with self.committed(self.actor):
            task = self.task(team=self.team, assignees=[self.bob])
        self.assertEqual(self.bells(self.alice, events.TASK_QUEUED), [task.pk])
        self.assertEqual(self.bells(self.bob, events.TASK_QUEUED), [])
        self.assertEqual(self.bells(self.bob, events.TASK_ASSIGNED), [task.pk])
        self.assertEqual(self.bells(self.carol), [])  # may not view the task
        self.assertEqual(self.bells(self.dave), [])  # inactive
        self.assertEqual(len(self.mails_to(self.alice)), 1)

    def test_team_changed_notifies_and_unchanged_team_does_not(self):
        task = self.task()
        other = Group.objects.create(name="Other team")
        self.bob.groups.add(other)
        with self.committed(self.actor):
            task.team = other
            task.save()
        self.assertEqual(self.bells(self.bob, events.TASK_QUEUED), [task.pk])
        self.assertEqual(self.bells(self.alice), [])
        Notification.objects.all().delete()
        with self.committed(self.actor):
            task.title = "Renamed"
            task.save()
        self.assertEqual(self.bells(self.bob), [])

    def comment(self, task, text, author=None):
        with self.committed(author or self.actor):
            return JournalEntry.objects.create(
                assigned_object=task, created_by=author or self.actor, kind="info", comments=text
            )

    def test_comment_notifies_assignees_creator_and_earlier_commenters_minus_mentioned(self):
        task = self.task(created_by=self.alice, assignees=[self.bob, self.actor])
        earlier = User.objects.create_user(username="earlier", email="earlier@example.com")
        grant([earlier], Board)
        grant([earlier], Task)
        JournalEntry.objects.create(assigned_object=task, created_by=earlier, kind="info", comments="first")
        Notification.objects.all().delete()
        self.comment(task, "Looks good, @bob.")
        self.assertEqual(self.bells(self.alice, events.TASK_COMMENTED), [task.pk])  # creator
        self.assertEqual(self.bells(earlier, events.TASK_COMMENTED), [task.pk])  # earlier commenter
        self.assertEqual(self.bells(self.bob, events.TASK_MENTIONED), [task.pk])  # mentioned, not "commented"
        self.assertEqual(len(self.mails_to(self.bob)), 1)
        self.assertIn("mentioned", self.mails_to(self.bob)[0].subject)
        self.assertEqual(self.bells(self.actor), [])  # the author

    def test_mentions_ignore_unknown_hidden_inactive_and_self(self):
        task = self.task()
        self.comment(task, "@nobody @carol @dave @actor @alice. mail me at x@bob.example")
        self.assertEqual(self.bells(self.alice, events.TASK_MENTIONED), [task.pk])
        for nobody in (self.carol, self.dave, self.actor, self.bob):
            self.assertEqual(self.bells(nobody), [])
        self.assertEqual(notifications.mentioned_usernames("hi @a.b, @c. and e@f @g-h"), {"a.b", "c", "g-h"})

    def test_at_most_20_mentions_per_entry(self):
        task = self.task()
        people = [
            User.objects.create_user(username=f"m{number:02d}", email=f"m{number}@example.com") for number in range(25)
        ]
        grant(people, Board)
        grant(people, Task)
        self.comment(task, " ".join(f"@{person.username}" for person in people))
        notified = [person for person in people if self.bells(person, events.TASK_MENTIONED)]
        self.assertEqual(notified, people[:20])

    def test_recipients_per_event_are_capped(self):
        task = self.task()
        with (
            override_settings(PLUGINS_CONFIG=plugin_config(notification_max_recipients=1)),
            self.assertLogs("netbox_planning.notifications", "WARNING"),
            self.committed(self.actor),
        ):
            task.assignees.add(self.alice, self.bob)
        self.assertEqual(Notification.objects.filter(event_type=events.TASK_ASSIGNED).count(), 1)

    def test_mentions_are_exact_usernames(self):
        task = self.task()
        self.comment(task, "@ALICE @Bob")
        self.assertEqual(Notification.objects.count(), 0)

    def test_entries_without_author_or_on_other_objects_notify_nobody(self):
        task = self.task(assignees=[self.alice])
        Notification.objects.all().delete()
        with self.committed():
            JournalEntry.objects.create(assigned_object=task, kind="info", comments="system @alice")
            JournalEntry.objects.create(
                assigned_object=self.board, created_by=self.actor, kind="info", comments="@alice"
            )
        self.assertEqual(self.bells(self.alice), [])

    def test_recipient_who_lost_view_permission_before_delivery_gets_nothing(self):
        task = self.task()
        with self.captureOnCommitCallbacks() as callbacks:
            task.assignees.add(self.alice)
        ObjectPermission.objects.filter(users=self.alice, object_types__model="task").delete()
        self.alice = User.objects.get(pk=self.alice.pk)
        for callback in callbacks:
            callback()
        self.assertEqual(self.bells(self.alice), [])
        self.assertEqual(mail.outbox, [])


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[])
class EmailTest(NotificationFixtures, TestCase):
    def assign(self, *users, task=None):
        task = task or self.task(due_date=datetime.date(2026, 12, 24))
        mail.outbox.clear()
        with self.committed(self.actor):
            task.assignees.add(*users)
        return task

    def test_content_and_link_from_base_url_setting(self):
        with override_settings(PLUGINS_CONFIG=plugin_config(base_url="https://nb.example/")):
            task = self.assign(self.alice)
        (message,) = self.mails_to(self.alice)
        self.assertTrue(message.subject.startswith(settings.EMAIL_SUBJECT_PREFIX))
        self.assertIn("Patch the core", message.body)
        self.assertIn("Secret-Board-NOC", message.body)
        self.assertIn("To do", message.body)
        self.assertIn("2026-12-24", message.body)
        self.assertIn(f"https://nb.example{task.get_absolute_url()}", message.body)

    def test_link_is_a_path_without_request_or_setting(self):
        task = self.assign(self.alice)
        body = self.mails_to(self.alice)[0].body
        self.assertIn(task.get_absolute_url(), body)
        self.assertNotIn("http", body)

    def test_request_host_is_never_used_for_links(self):
        task = self.task()
        grant([self.actor], User)
        token = Token.objects.create(user=self.actor)
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        with self.captureOnCommitCallbacks(execute=True):
            response = api.patch(
                reverse("plugins-api:netbox_planning-api:task-detail", args=[task.pk]),
                {"assignees": [self.alice.pk]},
                format="json",
            )
        self.assertEqual(response.status_code, 200, response.content[:300])
        body = self.mails_to(self.alice)[0].body
        self.assertIn(task.get_absolute_url(), body)
        self.assertNotIn("testserver", body)
        self.assertNotIn("http", body)

    def test_subject_has_no_line_breaks_and_body_no_comment_text(self):
        task = self.task("Title\r\nBcc: victim@example.com", assignees=[self.alice])
        mail.outbox.clear()
        with self.committed(self.actor):
            JournalEntry.objects.create(
                assigned_object=task, created_by=self.actor, kind="info", comments="SECRET-COMMENT-TEXT @bob"
            )
        messages = self.mails_to(self.alice) + self.mails_to(self.bob)
        self.assertEqual(len(messages), 2)
        for message in messages:
            self.assertNotIn("\n", message.subject)
            self.assertNotIn("\r", message.subject)
            self.assertNotIn("SECRET-COMMENT-TEXT", message.body)
            self.assertNotIn("SECRET-COMMENT-TEXT", message.subject)

    def test_one_failing_recipient_does_not_stop_the_others(self):
        calls = []

        def flaky(subject, body, sender, recipients, **kwargs):
            calls.append(recipients)
            if len(calls) == 1:
                raise OSError("smtp refused")
            mail.outbox.append(mock.Mock(to=recipients, subject=subject, body=body))

        with (
            mock.patch.object(notifications, "send_mail", side_effect=flaky),
            self.assertLogs("netbox_planning.notifications", "ERROR"),
        ):
            self.assign(self.alice, self.bob)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(mail.outbox), 1)

    def test_job_arguments_carry_ids_only(self):
        captured = []
        self.enqueue.side_effect = lambda items: captured.append(items)
        self.assign(self.alice)
        (items,) = captured
        for item in items:
            self.assertLessEqual(set(item), {"user", "key", "event", "task", "actor", "now"})
            self.assertTrue(all(not isinstance(value, str) or "@" not in value for value in item.values()))
            self.assertNotIn("Patch", str(item))

    def test_inactive_superuser_gets_nothing(self):
        boss = User.objects.create_user(username="boss", email="boss@example.com", is_superuser=True, is_active=False)
        task = self.task(due_date=datetime.date(2026, 12, 24))
        mail.outbox.clear()
        with self.committed():  # outside a request: an inactive user cannot be assigned through one
            task.assignees.add(boss)
        self.assertEqual(self.bells(boss), [])
        self.assertEqual(self.mails_to(boss), [])
        self.assertFalse(notifications.may_view(boss, Task, Task.objects.first().pk))

    def test_recipient_deactivated_before_the_mail_is_sent(self):
        captured = []
        self.enqueue.side_effect = lambda items: captured.append(items)
        self.assign(self.alice)
        User.objects.filter(pk=self.alice.pk).update(is_active=False)
        self.assertEqual(notifications.send_emails(captured[0]), 0)
        self.assertEqual(mail.outbox, [])

    def test_status_hidden_from_a_recipient_who_may_not_view_it(self):
        ObjectPermission.objects.filter(object_types__model="taskstatus").delete()
        self.alice = User.objects.get(pk=self.alice.pk)
        self.assign(self.alice)
        body = self.mails_to(self.alice)[0].body
        self.assertIn("Patch the core", body)
        self.assertIn("Secret-Board-NOC", body)  # the board is viewable: the task is seen through it
        self.assertNotIn("To do", body)

    def test_recipient_who_may_not_view_the_board_is_not_notified(self):
        """Parent visibility (SECURITY_AND_PERMISSIONS 1.4): the task is not visible to them, so no mail and no bell."""
        task = self.task(assignees=[self.alice])  # assigned while they could view it
        self.journal(task, "first")
        self.assertEqual(self.bells(self.alice, events.TASK_COMMENTED), [task.pk])  # the control: they are notified
        ObjectPermission.objects.filter(object_types__model__in=("board", "taskstatus")).delete()
        self.alice = User.objects.get(pk=self.alice.pk)
        Notification.objects.all().delete()
        mail.outbox.clear()
        self.journal(task, "second, Secret-Board-NOC")
        self.assertEqual(self.bells(self.alice), [])
        self.assertEqual(self.mails_to(self.alice), [])

    def test_language_of_the_recipient(self):
        language = translation.get_language()
        set_preference(self.alice, "locale.language", "tr")
        with translation.override("tr"):
            board_tr = gettext("Board")
        self.assertNotEqual(board_tr, "Board")
        self.assign(self.alice, self.bob)
        self.assertIn(f"{board_tr}: Secret-Board-NOC", self.mails_to(self.alice)[0].body)
        self.assertIn("Board: Secret-Board-NOC", self.mails_to(self.bob)[0].body)
        self.assertEqual(translation.get_language(), language)

    def test_opt_out_keeps_the_bell(self):
        set_preference(self.alice, "plugins.netbox_planning.email_assigned", "off")
        task = self.assign(self.alice, self.bob)
        self.assertEqual(self.bells(self.alice, events.TASK_ASSIGNED), [task.pk])
        self.assertEqual(self.mails_to(self.alice), [])
        self.assertEqual(len(self.mails_to(self.bob)), 1)

    def test_other_opt_outs(self):
        for name in ("email_queued", "email_commented", "email_mentioned", "email_reminder"):
            set_preference(self.alice, f"plugins.netbox_planning.{name}", "off")
        self.alice = User.objects.get(pk=self.alice.pk)
        for event_type in (events.TASK_QUEUED, events.TASK_COMMENTED, events.TASK_MENTIONED, events.TASK_DUE):
            self.assertFalse(notifications.wants_email(self.alice, event_type))
        self.assertTrue(notifications.wants_email(self.alice, events.TASK_ASSIGNED))

    def test_no_mail_without_setting_mailer_or_address(self):
        self.bob.email = ""
        self.bob.save()
        with override_settings(PLUGINS_CONFIG=plugin_config(email_notifications=False)):
            task = self.assign(self.alice)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self.bells(self.alice), [task.pk])
        with override_settings(MAILERS=NO_MAILER):
            self.assign(self.alice)
        self.assertEqual(mail.outbox, [])
        self.assign(self.bob)
        self.assertEqual(mail.outbox, [])


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[])
class IdempotencyTest(NotificationFixtures, TestCase):
    def test_same_signal_twice_delivers_once(self):
        task = self.task()
        with self.committed(self.actor):
            for _ in range(2):
                m2m_changed.send(
                    sender=Task.assignees.through,
                    instance=task,
                    action="post_add",
                    reverse=False,
                    model=User,
                    pk_set={self.alice.pk},
                )
            task.assignees.add(self.alice)
        self.assertEqual(Notification.objects.filter(user=self.alice).count(), 1)
        self.assertEqual(len(self.mails_to(self.alice)), 1)
        self.assertEqual(NotificationReceipt.objects.filter(user=self.alice, key__startswith="assigned:").count(), 1)

    def test_same_signal_twice_outside_a_request(self):
        task = self.task()
        with self.committed():
            task.assignees.add(self.alice)
            for _ in range(2):
                m2m_changed.send(
                    sender=Task.assignees.through,
                    instance=task,
                    action="post_add",
                    reverse=False,
                    model=User,
                    pk_set={self.alice.pk},
                )
        self.assertEqual(len(self.mails_to(self.alice)), 1)

    def test_journal_signal_twice_delivers_once(self):
        task = self.task(assignees=[self.alice])
        Notification.objects.all().delete()
        with self.committed(self.actor):
            entry = JournalEntry.objects.create(assigned_object=task, created_by=self.actor, kind="info", comments="x")
            signals.journal_entry_created(JournalEntry, entry, created=True)
        self.assertEqual(len([m for m in self.mails_to(self.alice) if "comment" in m.subject.lower()]), 1)

    def test_separate_changes_notify_again(self):
        task = self.task()
        with self.committed(self.actor):
            task.assignees.add(self.alice)
        with self.committed(self.actor):
            task.assignees.remove(self.alice)
        with self.committed(self.actor):
            task.assignees.add(self.alice)
        self.assertEqual(len(self.mails_to(self.alice)), 2)

    def test_email_job_and_its_retry_send_once(self):
        captured = []
        self.enqueue.side_effect = lambda items: captured.append(items)
        task = self.task()
        with self.committed(self.actor):
            task.assignees.add(self.alice, self.bob)
        self.assertEqual(mail.outbox, [])
        (items,) = captured
        job = mock.Mock(user=None)
        for _ in range(2):
            EmailNotificationJob(job).run(items=items)
        self.assertEqual(len(self.mails_to(self.alice)), 1)
        self.assertEqual(len(self.mails_to(self.bob)), 1)

    def test_failed_send_leaves_no_receipt_and_a_rerun_sends(self):
        items = [{"user": self.alice.pk, "key": "assigned:1:x", "event": events.TASK_ASSIGNED, "task": None}]
        task = self.task()
        items[0]["task"] = task.pk
        with (
            mock.patch.object(notifications, "send_mail", side_effect=OSError("smtp down")),
            self.assertLogs("netbox_planning.notifications", "ERROR"),
        ):
            self.assertEqual(notifications.send_emails(items), 0)
        self.assertFalse(NotificationReceipt.objects.filter(key="mail:assigned:1:x").exists())
        self.assertEqual(notifications.send_emails(items), 1)
        self.assertEqual(notifications.send_emails(items), 0)


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[])
class QueueTest(NotificationFixtures, TestCase):
    patch_enqueue = False

    def items(self):
        task = self.task()
        return [{"user": self.alice.pk, "key": f"assigned:{task.pk}:q", "event": events.TASK_ASSIGNED, "task": task.pk}]

    def test_unreachable_redis_sends_inline(self):
        items = self.items()
        connection_mock = mock.Mock()
        connection_mock.ping.side_effect = ConnectionError("no redis")
        with mock.patch("django_rq.get_connection", return_value=connection_mock):
            notifications.queue_emails(items)
        self.assertEqual(len(self.mails_to(self.alice)), 1)
        self.assertFalse(Job.objects.filter(name=EmailNotificationJob.name).exists())

    def test_failed_enqueue_removes_the_job_and_sends_inline(self):
        items = self.items()
        queue = mock.Mock()
        queue.enqueue.side_effect = ConnectionError("no redis")
        with (
            mock.patch("django_rq.get_connection"),
            mock.patch("core.models.jobs.django_rq.get_queue", return_value=queue),
            immediate_commit_hooks(),
        ):
            notifications.queue_emails(items)
        self.assertEqual(len(self.mails_to(self.alice)), 1)
        self.assertFalse(Job.objects.filter(name=EmailNotificationJob.name).exists())

    def test_enqueued_on_the_low_queue(self):
        items = self.items()
        queue = mock.Mock()
        with (
            mock.patch("django_rq.get_connection"),
            mock.patch("core.models.jobs.django_rq.get_queue", return_value=queue) as get_queue,
            immediate_commit_hooks(),
        ):
            job = notifications.queue_emails(items)
        # Queue selection: exactly the "low" queue. NetBox after 4.7.6 also passes that queue's Redis client
        # (Job.enqueue: get_queue(name, connection=get_rq_connection(name))); no other argument is accepted.
        get_queue.assert_called_once()
        self.assertEqual(get_queue.call_args.args, ("low",))
        self.assertLessEqual(set(get_queue.call_args.kwargs), {"connection"})
        self.assertEqual(job.queue_name, "low")
        self.assertEqual(job.notifications, "never")
        # The notification job itself: EmailNotificationJob.handle, bound to this Job row, with the items.
        queue.enqueue.assert_called_once()
        self.assertEqual(queue.enqueue.call_args.args, (EmailNotificationJob.handle,))
        enqueued = queue.enqueue.call_args.kwargs
        self.assertEqual(enqueued["job"], job)
        self.assertEqual(enqueued["job_id"], str(job.job_id))
        self.assertEqual(enqueued["items"], items)
        self.assertEqual(job.name, EmailNotificationJob.name)
        self.assertEqual(mail.outbox, [])  # queued, not sent inline


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[])
class ReminderTest(NotificationFixtures, TestCase):
    def setUp(self):
        super().setUp()
        set_preference(self.alice, "plugins.netbox_planning.timezone", "Europe/Istanbul")
        set_preference(self.bob, "plugins.netbox_planning.timezone", "America/New_York")
        self.overdue = self.task("Overdue for alice", due_date=TODAY - DAY, assignees=[self.alice])
        self.soon = self.task("Soon for bob", due_date=TODAY + 2 * DAY, assignees=[self.bob])
        self.hidden = self.task("Hidden from carol", due_date=TODAY - DAY, assignees=[self.carol])
        self.far = self.task("Far away", due_date=TODAY + 60 * DAY, assignees=[self.actor])
        Notification.objects.all().delete()
        NotificationReceipt.objects.all().delete()
        mail.outbox.clear()

    def run_at(self, moment):
        return notifications.send_reminders(moment)

    def test_once_per_local_day_in_different_time_zones(self):
        self.assertEqual(self.run_at(NOW)["digests"], 2)
        self.assertEqual(len(self.mails_to(self.alice)), 1)
        self.assertEqual(len(self.mails_to(self.bob)), 1)
        self.assertEqual(self.mails_to(self.carol), [])
        self.assertEqual(self.mails_to(self.actor), [])
        # Same local day for both, an hour later.
        self.assertEqual(self.run_at(NOW + datetime.timedelta(hours=1))["digests"], 0)
        # 00:00 UTC: 03:00 on the 11th in Istanbul (before the reminder hour), 20:00 on the 10th in New York.
        self.assertEqual(self.run_at(NOW + datetime.timedelta(hours=12))["digests"], 0)
        # 07:00 UTC on the 11th: 10:00 in Istanbul (a new day), 03:00 in New York (before the reminder hour).
        self.assertEqual(self.run_at(NOW + datetime.timedelta(hours=19))["digests"], 1)
        self.assertEqual(len(self.mails_to(self.alice)), 2)
        self.assertEqual(len(self.mails_to(self.bob)), 1)
        # 11:00 UTC on the 11th: 07:00 in New York.
        self.assertEqual(self.run_at(NOW + datetime.timedelta(hours=23))["digests"], 1)
        self.assertEqual(len(self.mails_to(self.bob)), 2)

    def test_digest_content(self):
        self.run_at(NOW)
        message = self.mails_to(self.alice)[0]
        self.assertIn("1 overdue, 0 due today, 0 due soon", message.subject)
        self.assertIn("Overdue for alice", message.body)
        self.assertIn(self.overdue.get_absolute_url(), message.body)
        self.assertNotIn("Soon for bob", message.body)
        self.assertIn("Soon for bob", self.mails_to(self.bob)[0].body)

    def test_overdue_bell_once_per_due_moment(self):
        self.run_at(NOW)
        self.assertEqual(self.bells(self.alice, events.TASK_DUE), [self.overdue.pk])
        self.assertEqual(self.bells(self.bob), [])  # due soon only: no bell
        self.assertEqual(self.bells(self.carol), [])  # may not view the task
        Notification.objects.all().delete()
        self.run_at(NOW + datetime.timedelta(hours=1))
        self.assertEqual(self.bells(self.alice), [])
        Task.objects.filter(pk=self.overdue.pk).update(due_date=TODAY - 2 * DAY)
        self.run_at(NOW + datetime.timedelta(hours=2))
        self.assertEqual(self.bells(self.alice, events.TASK_DUE), [self.overdue.pk])

    def test_opt_out_and_job_retry(self):
        set_preference(self.alice, "plugins.netbox_planning.email_reminder", "off")
        self.run_at(NOW)
        self.assertEqual(self.mails_to(self.alice), [])
        self.assertEqual(self.bells(self.alice, events.TASK_DUE), [self.overdue.pk])
        self.assertEqual(len(self.mails_to(self.bob)), 1)

    def test_pruning_keeps_due_receipts_of_tasks_still_overdue(self):
        self.run_at(NOW)
        closed = self.task("Closed meanwhile", due_date=TODAY - DAY, assignees=[self.alice])
        NotificationReceipt.objects.create(user=self.alice, key=f"due:{closed.pk}:{closed.due_key}")
        Task.objects.filter(pk=closed.pk).update(status=self.done)
        NotificationReceipt.objects.create(user=self.alice, key="due:999999:2026-01-01")
        NotificationReceipt.objects.create(user=self.alice, key=f"due:{self.overdue.pk}:2020-01-01")
        NotificationReceipt.objects.update(created=NOW - datetime.timedelta(days=200))
        notifications.prune_receipts(NOW)
        self.assertEqual(
            list(NotificationReceipt.objects.values_list("key", flat=True)),
            [f"due:{self.overdue.pk}:{self.overdue.due_key}"],
        )
        Notification.objects.all().delete()
        self.run_at(NOW + datetime.timedelta(days=200))
        self.assertEqual(self.bells(self.alice, events.TASK_DUE), [])  # no repeated overdue bell

    def test_inactive_superuser_gets_no_reminder(self):
        boss = User.objects.create_user(username="boss", email="boss@example.com", is_superuser=True, is_active=False)
        self.task("Boss task", due_date=TODAY - DAY, assignees=[boss])
        self.run_at(NOW)
        self.assertEqual(self.bells(boss), [])
        self.assertEqual(self.mails_to(boss), [])

    def test_system_job_runs_and_prunes(self):
        old = NotificationReceipt.objects.create(user=self.alice, key="old")
        NotificationReceipt.objects.filter(pk=old.pk).update(created=NOW - datetime.timedelta(days=91))
        job = mock.Mock(user=None)
        with mock.patch("django.utils.timezone.now", return_value=NOW):
            PlanningReminderJob(job).run()
        self.assertFalse(NotificationReceipt.objects.filter(pk=old.pk).exists())
        self.assertEqual(len(self.mails_to(self.alice)), 1)


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[])
class EventPipelineTest(NotificationFixtures, TestCase):
    def test_event_pushed_in_a_request_context(self):
        task = self.task(assignees=[self.alice])
        with mock.patch("netbox.context_managers.flush_events") as flush, change_logging(self.actor):
            notifications.deliver(events.TASK_ASSIGNED, task.pk, occurrence="e1", user_ids=[self.alice.pk])
        (queued,) = flush.call_args.args
        pushed = [event for event in queued if event["event_type"] == events.TASK_ASSIGNED]
        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0]["object_id"], task.pk)
        self.assertEqual(pushed[0]["data"]["id"], task.pk)

    def test_no_event_outside_a_request_context(self):
        task = self.task()
        self.assertFalse(notifications.push_event(events.TASK_ASSIGNED, task))


@override_settings(EXEMPT_VIEW_PERMISSIONS=[])
class IntegrationSignalTest(NotificationFixtures, TestCase):
    def listen(self, signal):
        receiver = mock.Mock()
        signal.connect(receiver, weak=False, dispatch_uid=f"test-{id(receiver)}")
        self.addCleanup(signal.disconnect, dispatch_uid=f"test-{id(receiver)}")
        return receiver

    def test_created_status_changed_and_closed_after_commit(self):
        created = self.listen(signals.task_created)
        changed = self.listen(signals.task_status_changed)
        closed = self.listen(signals.task_closed)
        with self.captureOnCommitCallbacks(execute=False) as pending:
            task = self.task(created_by=self.alice)
        created.assert_not_called()
        for callback in pending:
            callback()
        self.assertEqual(created.call_args.kwargs["task"], task)
        self.assertEqual(created.call_args.kwargs["user"], self.alice)
        with self.committed(self.actor):
            task.status = self.done
            task.save()
        kwargs = changed.call_args.kwargs
        self.assertEqual(
            (kwargs["old_status"], kwargs["new_status"], kwargs["user"]), (self.todo, self.done, self.actor)
        )
        self.assertEqual((closed.call_args.kwargs["task"], closed.call_args.kwargs["user"]), (task, self.actor))
        changed.reset_mock()
        closed.reset_mock()
        with self.committed(self.actor):
            task.title = "Renamed"
            task.save()
        changed.assert_not_called()
        closed.assert_not_called()

    def test_failing_receiver_is_isolated(self):
        def failing(**kwargs):
            raise RuntimeError("boom")

        signals.task_created.connect(failing, weak=False, dispatch_uid="test-failing")
        self.addCleanup(signals.task_created.disconnect, dispatch_uid="test-failing")
        other = self.listen(signals.task_created)
        with self.assertLogs("netbox_planning.signals", "ERROR"), self.committed(self.actor):
            self.task()
        other.assert_called_once()


@override_settings(MAILERS=LOCMEM, EXEMPT_VIEW_PERMISSIONS=[])
class ConcurrentDeliveryTest(TransactionTestCase):
    """Two workers deliver the same key at the same time (each with its own connection): one bell, one e-mail."""

    serialized_rollback = True

    def test_concurrent_deliveries_of_one_key(self):
        board = Board.objects.create(name="NOC", slug="noc")
        task = Task.objects.create(board=board, status=board.statuses.get(name="To do"), title="Race")
        alice = User.objects.create_user(username="alice", email="alice@example.com")
        grant([alice], Board)
        grant([alice], Task)
        task.assignees.add(alice)
        mail.outbox.clear()
        Notification.objects.all().delete()
        barrier = threading.Barrier(2)
        results = []

        def run():
            try:
                barrier.wait(timeout=10)
                results.append(
                    notifications.deliver(events.TASK_ASSIGNED, task.pk, occurrence="race", user_ids=[alice.pk])
                )
            finally:
                connection.close()

        with mock.patch.object(notifications, "_enqueue", side_effect=unavailable):
            threads = [threading.Thread(target=run) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
        self.assertEqual(sorted(len(result) for result in results), [0, 1])
        self.assertEqual(Notification.objects.filter(user=alice).count(), 1)
        self.assertEqual(len([m for m in mail.outbox if alice.email in m.to]), 1)


class M7ReliabilityTest(TestCase):
    """M7 backlog: receipt and bell commit together; no SMTP inside a transaction; closed-on-create is reported."""

    def test_failed_bell_leaves_no_receipt_and_failed_mail_is_retried(self):
        from netbox_planning.models import NotificationReceipt

        user = User.objects.create_user(username="m7-mail", email="m7@example.invalid")
        item = {"user": user.pk, "key": "m7-test", "event": "netbox_planning.task_due"}
        with (
            mock.patch.object(notifications, "wants_email", return_value=True),
            mock.patch.object(notifications, "render_email", return_value=("s", "b", "<p>b</p>")),
            mock.patch.object(notifications, "send_mail", side_effect=OSError("smtp down")),
        ):
            self.assertEqual(notifications.send_emails([item]), 0)
        self.assertFalse(NotificationReceipt.objects.filter(user=user, key="mail:m7-test").exists())
        with (
            mock.patch.object(notifications, "wants_email", return_value=True),
            mock.patch.object(notifications, "render_email", return_value=("s", "b", "<p>b</p>")),
            mock.patch.object(notifications, "send_mail") as sent,
        ):
            self.assertEqual(notifications.send_emails([item, item]), 1)
        self.assertEqual(sent.call_count, 1)

    def test_task_created_closed_sends_task_closed(self):
        from netbox_planning.models import Board, Task
        from netbox_planning.signals import task_closed

        board = Board.objects.create(name="M7 closed", slug="m7-closed")
        done = board.statuses.filter(group="completed").first()
        seen = []
        task_closed.connect(lambda sender, task, user, **kw: seen.append(task.pk), weak=False, dispatch_uid="m7")
        try:
            with self.captureOnCommitCallbacks(execute=True):
                task = Task.objects.create(board=board, title="Born closed", status=done)
        finally:
            task_closed.disconnect(dispatch_uid="m7")
        self.assertEqual(seen, [task.pk])
