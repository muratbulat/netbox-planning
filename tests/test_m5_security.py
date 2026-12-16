"""
M5 security tests (SECURITY_AND_PERMISSIONS T6, T7, T11, ARCHITECTURE AD-9..11).

Cross-cutting checks on My work, the overdue alert, the iCalendar feed, the dashboard widget, the feed-token pages
and REST endpoint, and the notifications. Each test goes through a public entry point (views, REST, the services
the views use, the signals that deliver notifications) and asserts what a restricted user must never get:

- Cross-tenant isolation: a user whose permissions are constrained to one tenant's boards never sees another
  tenant's task, even one assigned to them and linked to an object they may view.
- Token exposure: the feed secret appears only in the create response; never in list pages, the REST list, log
  records, redirects or a second visit of the result page.
- Revocation takes effect immediately; a permission removed takes effect on the next feed request (no cache that
  outlives a permission).
- Notification disclosure: no bell and no e-mail for a recipient who may not view the task; a mention of a user
  who may not view the task, or of an unknown name, is ignored silently.
- Duplicate prevention: a repeated signal or a re-run job delivers once per receipt key.
"""

import datetime
import re
from unittest import mock

from core.models import ObjectType
from dcim.models import Site
from django.contrib.contenttypes.models import ContentType
from django.core import mail
from django.db import transaction
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from extras.choices import JournalEntryKindChoices
from extras.models import JournalEntry, Notification
from tenancy.models import Tenant
from users.models import ObjectPermission, User
from utilities.testing import TestCase as NetBoxTestCase

from netbox_planning.models import (
    Board,
    CalendarFeedToken,
    NotificationReceipt,
    Task,
    TaskObject,
    TaskStatus,
)
from netbox_planning.services import feeds, my_work, notifications
from netbox_planning.utils.context import change_logging

FEED_URL = "plugins:netbox_planning:calendar_ics"
API_TOKENS = "/api/plugins/planning/feed-tokens/"
API_OVERDUE = "/api/plugins/planning/tasks/overdue/"
SECRET_RE = re.compile(r"[?&]token=([A-Za-z0-9_-]{40})")
VISIBLE_TITLE = "Tenant A visible work"
HIDDEN_TITLE = "Tenant B confidential work"
MAIL = {"MAILERS": {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}}


def grant(user, model, actions=("view",), constraints=None):
    perm = ObjectPermission.objects.create(
        name=f"{model._meta.label_lower} {user.username} {'/'.join(actions)} {constraints}"[:100],
        actions=list(actions),
        constraints=constraints,
    )
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(user)
    return perm


def bells(user, task):
    return Notification.objects.filter(
        user=user, object_type=ContentType.objects.get_for_model(Task), object_id=task.pk
    )


def mails_to(user):
    return [message for message in mail.outbox if user.email and user.email in message.to]


def mail_text(messages):
    parts = []
    for message in messages:
        parts.append(message.subject)
        parts.append(message.body)
        parts.extend(content for content, _mimetype in getattr(message, "alternatives", ()))
    return "\n".join(parts)


def run_due_job(now=None):
    """The hourly reminder job body, run synchronously; digests go out from 06:00 local, so default to 12:00 UTC."""
    return notifications.send_reminders(now=now or timezone.now().replace(hour=12, minute=0))


class InlineMail:
    """E-mail is sent inline into mail.outbox (the queue is "unavailable"), as when Redis is down."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(notifications, "_enqueue", side_effect=RuntimeError("queue unavailable"))
        patcher.start()
        self.addCleanup(patcher.stop)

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


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class TenantBase(InlineMail, TestCase):
    """Two tenants, a board each; Alice is constrained to tenant A but assigned to work on both boards."""

    @classmethod
    def setUpTestData(cls):
        cls.tenant_a = Tenant.objects.create(name="Tenant A", slug="tenant-a")
        cls.tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b")
        cls.board_a = Board.objects.create(name="Board A", slug="board-a", tenant=cls.tenant_a)
        cls.board_b = Board.objects.create(name="Board B", slug="board-b", tenant=cls.tenant_b)
        cls.alice = User.objects.create_user(username="alice", email="alice@example.invalid")
        cls.bob = User.objects.create_user(username="bob", email="bob@example.invalid")  # sees everything
        cls.site = Site.objects.create(name="Shared site", slug="shared-site")
        yesterday = timezone.localdate() - datetime.timedelta(days=1)

        def task(board, title, assignees=(), due=yesterday):
            item = Task.objects.create(board=board, status=board.statuses.get(name="To do"), title=title, due_date=due)
            item.assignees.set(assignees)
            TaskObject.objects.create(task=item, object=cls.site)
            return item

        cls.visible = task(cls.board_a, VISIBLE_TITLE, [cls.alice])
        cls.hidden = task(cls.board_b, HIDDEN_TITLE, [cls.alice])

        tenant_a = {"board__tenant__slug": "tenant-a"}
        grant(cls.alice, Task, ("view", "change"), tenant_a)
        grant(cls.alice, TaskStatus, ("view",), tenant_a)
        grant(cls.alice, Board, ("view",), {"tenant__slug": "tenant-a"})
        grant(cls.alice, TaskObject, ("view",), {"task__board__tenant__slug": "tenant-a"})
        grant(cls.alice, Site)
        for model in (Task, TaskStatus, Board, TaskObject, Site):
            grant(cls.bob, model, ("view", "add", "change"))
        grant(cls.bob, JournalEntry, ("view", "add"))

    def login(self, user):
        self.client.force_login(user)

    def feed(self, secret):
        return self.client.get(reverse(FEED_URL), {"token": secret})


# ====================================================================== cross-tenant isolation
class CrossTenantIsolationTest(TenantBase):
    def test_my_work_service_and_page(self):
        titles = [task.title for bucket in my_work.collect(self.alice).buckets for task in bucket.tasks]
        self.assertIn(VISIBLE_TITLE, titles)
        self.assertNotIn(HIDDEN_TITLE, titles)
        self.assertEqual(my_work.collect(self.alice).counts["overdue"], 1)
        self.login(self.alice)
        for scope in my_work.SCOPES:
            response = self.client.get(reverse("plugins:netbox_planning:my_work"), {"scope": scope})
            self.assertEqual(response.status_code, 200, scope)
            self.assertNotContains(response, HIDDEN_TITLE)
            self.assertNotContains(response, "Board B")
        response = self.client.get(reverse("plugins:netbox_planning:my_work"))
        self.assertContains(response, VISIBLE_TITLE)

    def test_overdue_alert_service_page_and_rest(self):
        self.assertEqual(my_work.overdue_for(self.alice, self.site), [self.visible])
        self.assertEqual(my_work.overdue_for(self.alice), [self.visible])
        self.login(self.alice)
        response = self.client.get(self.site.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-testid="overdue-alert"')
        self.assertContains(response, VISIBLE_TITLE)
        self.assertNotContains(response, HIDDEN_TITLE)
        site_type = f"{Site._meta.app_label}.{Site._meta.model_name}"
        response = self.client.get(API_OVERDUE, {"object_type": site_type, "object_id": self.site.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.json()], [self.visible.pk])
        self.assertNotIn(HIDDEN_TITLE, response.content.decode())

    def test_dismissing_a_hidden_task_is_a_404(self):
        self.login(self.alice)
        url = reverse("plugins:netbox_planning:task_dismiss_overdue", args=[self.hidden.pk])
        self.assertEqual(self.client.post(url).status_code, 404)
        response = self.client.post(f"/api/plugins/planning/tasks/{self.hidden.pk}/dismiss-overdue/")
        self.assertEqual(response.status_code, 404)

    def test_feed_contains_only_the_tenants_tasks(self):
        _token, secret = feeds.create_token(self.alice, name="Phone", include=["tasks"])
        response = self.feed(secret)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/calendar"))
        body = response.content.decode()
        self.assertIn(VISIBLE_TITLE, body)
        self.assertNotIn(HIDDEN_TITLE, body)
        self.assertNotIn(f"task-{self.hidden.pk}@", body)

    def test_feed_board_scope_cannot_widen_visibility(self):
        # A token stored with a hidden board (e.g. created before a permission change) still shows only what the
        # owner may view now.
        token, secret = feeds.create_token(self.alice, name="A only", boards=[self.board_a], include=["tasks"])
        token.boards.add(self.board_b)
        body = self.feed(secret).content.decode()
        self.assertIn(VISIBLE_TITLE, body)
        self.assertNotIn(HIDDEN_TITLE, body)

    def test_dashboard_widget(self):
        from netbox_planning.widgets import MyTasksWidget

        request = RequestFactory().get("/")
        request.user = self.alice
        html = str(MyTasksWidget().render(request))
        self.assertIn(VISIBLE_TITLE, html)
        self.assertNotIn(HIDDEN_TITLE, html)
        self.assertNotIn("Board B", html)

    @override_settings(**MAIL)
    def test_no_notification_about_another_tenants_task(self):
        with self.committed(self.bob):
            self.hidden.assignees.remove(self.alice)
        with self.committed():  # outside a request, so the assignment guard does not apply (trusted write)
            self.hidden.assignees.add(self.alice)
        with self.committed():
            JournalEntry.objects.create(
                assigned_object=self.hidden,
                created_by=self.bob,
                kind=JournalEntryKindChoices.KIND_INFO,
                comments="Status update for @alice",
            )
        with self.committed():
            run_due_job()
        self.assertFalse(bells(self.alice, self.hidden).exists())
        self.assertNotIn(HIDDEN_TITLE, mail_text(mails_to(self.alice)))
        self.assertFalse(
            NotificationReceipt.objects.filter(user=self.alice, key__contains=f":{self.hidden.pk}:").exists()
        )
        # The visible task does reach her (the job is not simply silent).
        self.assertTrue(bells(self.alice, self.visible).exists())


# ====================================================================== token exposure
@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class TokenExposureTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="alice")
        cls.board = Board.objects.create(name="NOC", slug="noc")
        grant(cls.alice, Board)
        grant(cls.alice, Task)
        grant(cls.alice, TaskStatus)

    def setUp(self):
        self.client.force_login(self.alice)

    def create_through_page(self):
        url = reverse("plugins:netbox_planning:feedtoken_add")
        posted = self.client.post(
            url, {"name": "Phone", "scope": "all", "include": ["tasks", "milestones"], "days": 60}
        )
        # M7: post/redirect/get. The redirect carries no secret; the result page shows it once.
        self.assertEqual(posted.status_code, 302)
        self.assertFalse(SECRET_RE.findall(posted["Location"]))
        response = self.client.get(posted["Location"])
        self.assertEqual(response.status_code, 200)
        found = SECRET_RE.findall(response.content.decode())
        self.assertTrue(found, "the result page shows the feed URL")
        secret = found[0]
        self.assertEqual(feeds.authenticate(secret), CalendarFeedToken.objects.get(user=self.alice))
        return response, secret

    def test_secret_only_in_the_page_create_response(self):
        response, secret = self.create_through_page()
        self.assertEqual(response.get("Referrer-Policy"), "no-referrer")
        self.assertContains(response, 'data-testid="feed-token-once-warning"')
        token = CalendarFeedToken.objects.get(user=self.alice)
        listing = self.client.get(reverse("plugins:netbox_planning:feedtoken_list"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, token.key_prefix)
        self.assertNotContains(listing, secret)
        self.assertNotContains(listing, token.key_hash)
        again = self.client.get(reverse("plugins:netbox_planning:feedtoken_add"))
        self.assertNotContains(again, secret)
        self.assertNotIn(secret, str(self.client.session.items()))
        reload = self.client.get(reverse("plugins:netbox_planning:feedtoken_created", args=[token.pk]))
        self.assertNotContains(reload, secret)
        self.assertContains(reload, 'data-testid="feed-token-shown"')
        self.assertEqual(CalendarFeedToken.objects.filter(user=self.alice).count(), 1)  # a reload creates nothing

    def test_secret_only_in_the_rest_create_response(self):
        response = self.client.post(
            API_TOKENS, {"name": "Phone", "include": ["tasks"]}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        secret = SECRET_RE.findall(data["feed_url"])[0]
        self.assertIn(secret, data.values())
        token = CalendarFeedToken.objects.get(user=self.alice)
        for url in (API_TOKENS, f"{API_TOKENS}{token.pk}/", f"{API_TOKENS}?brief=1"):
            listing = self.client.get(url)
            self.assertEqual(listing.status_code, 200, url)
            self.assertNotIn(secret, listing.content.decode(), url)
            self.assertNotIn(token.key_hash, listing.content.decode(), url)
        patched = self.client.patch(f"{API_TOKENS}{token.pk}/", {"name": "Renamed"}, content_type="application/json")
        self.assertEqual(patched.status_code, 200)
        self.assertNotIn(secret, patched.content.decode())

    def test_secret_never_logged(self):
        with self.assertLogs(level="DEBUG") as logs:
            _response, secret = self.create_through_page()
            token = CalendarFeedToken.objects.get(user=self.alice)
            self.client.get(reverse(FEED_URL), {"token": secret})
            self.client.get(reverse(FEED_URL), {"token": secret[:-1] + ("A" if secret[-1] != "A" else "B")})
            self.client.post(reverse("plugins:netbox_planning:feedtoken_revoke", args=[token.pk]))
            self.client.get(reverse(FEED_URL), {"token": secret})
        text = "\n".join(logs.output)
        self.assertNotIn(secret, text)
        self.assertNotIn(token.key_hash, text)
        self.assertIn(token.key_prefix, text)  # the security log names the token by its prefix

    def test_feed_never_redirects_to_login(self):
        # With LOGIN_REQUIRED a redirect to /login/?next=... would put the secret into a URL, a log and a Referer.
        _token, secret = feeds.create_token(self.alice, name="Phone")
        self.client.logout()
        for value in (secret, "x" * 40, ""):
            response = self.client.get(reverse(FEED_URL), {"token": value})
            self.assertNotIn(response.status_code, (301, 302, 303, 307, 308), value)
            self.assertNotIn(secret, response.get("Location", ""))
        self.assertEqual(self.client.get(reverse(FEED_URL), {"token": secret}).status_code, 200)
        response = self.client.get(reverse(FEED_URL), {"token": secret})
        self.assertEqual(response.get("Referrer-Policy"), "no-referrer")
        self.assertIn("private", response.get("Cache-Control", ""))

    def test_unusable_tokens_answer_alike(self):
        token, secret = feeds.create_token(self.alice, name="Phone")
        bodies = set()
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=False)
        for value in ("x" * 40, secret, "short", secret + "x"):
            response = self.client.get(reverse(FEED_URL), {"token": value})
            self.assertEqual(response.status_code, 401, value)
            self.assertTrue(response["Content-Type"].startswith("text/plain"))
            bodies.add(response.content)
        response = self.client.get(reverse(FEED_URL))
        self.assertEqual(response.status_code, 401)
        bodies.add(response.content)
        self.assertEqual(len(bodies), 1, "no oracle: every unusable token gets the same answer")

    def test_other_users_tokens_are_invisible(self):
        bob = User.objects.create_user(username="bob", is_superuser=True)
        token, _secret = feeds.create_token(self.alice, name="Alice's phone")
        self.client.force_login(bob)
        listing = self.client.get(reverse("plugins:netbox_planning:feedtoken_list"))
        self.assertNotContains(listing, "Alice&#x27;s phone")
        self.assertNotContains(listing, token.key_prefix)
        self.assertEqual(self.client.get(API_TOKENS).json()["count"], 0)
        self.assertEqual(self.client.get(f"{API_TOKENS}{token.pk}/").status_code, 404)
        self.assertEqual(self.client.delete(f"{API_TOKENS}{token.pk}/").status_code, 404)
        revoke = reverse("plugins:netbox_planning:feedtoken_revoke", args=[token.pk])
        self.assertEqual(self.client.post(revoke).status_code, 404)
        self.assertTrue(CalendarFeedToken.objects.filter(pk=token.pk).exists())


# ====================================================================== revocation and permission changes
@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class RevocationTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="alice")
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.task = Task.objects.create(
            board=cls.board, status=cls.board.statuses.get(name="To do"), title="Feed me", due_date=timezone.localdate()
        )
        cls.task.assignees.add(cls.alice)
        grant(cls.alice, Board)
        grant(cls.alice, TaskStatus)

    def feed(self, secret):
        return self.client.get(reverse(FEED_URL), {"token": secret})

    def test_revocation_through_the_page_is_immediate(self):
        grant(self.alice, Task)
        token, secret = feeds.create_token(self.alice, name="Phone")
        self.assertEqual(self.feed(secret).status_code, 200)
        self.client.force_login(self.alice)
        response = self.client.post(reverse("plugins:netbox_planning:feedtoken_revoke", args=[token.pk]))
        self.assertIn(response.status_code, (200, 302, 303))
        self.client.logout()
        self.assertEqual(self.feed(secret).status_code, 401)

    def test_revocation_through_rest_is_immediate(self):
        grant(self.alice, Task)
        token, secret = feeds.create_token(self.alice, name="Phone")
        self.assertEqual(self.feed(secret).status_code, 200)
        self.client.force_login(self.alice)
        self.assertEqual(self.client.delete(f"{API_TOKENS}{token.pk}/").status_code, 204)
        self.client.logout()
        self.assertEqual(self.feed(secret).status_code, 401)

    def test_disable_and_inactive_owner_are_immediate(self):
        grant(self.alice, Task)
        token, secret = feeds.create_token(self.alice, name="Phone")
        self.assertEqual(self.feed(secret).status_code, 200)
        self.client.force_login(self.alice)
        patched = self.client.patch(f"{API_TOKENS}{token.pk}/", {"enabled": False}, content_type="application/json")
        self.assertEqual(patched.status_code, 200)
        self.client.logout()
        self.assertEqual(self.feed(secret).status_code, 401)
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=True)
        self.assertEqual(self.feed(secret).status_code, 200)
        User.objects.filter(pk=self.alice.pk).update(is_active=False)
        self.assertEqual(self.feed(secret).status_code, 401)

    def test_permission_removal_applies_on_the_next_request(self):
        perm = grant(self.alice, Task)
        _token, secret = feeds.create_token(self.alice, name="Phone", include=["tasks"])
        first = self.feed(secret)
        self.assertEqual(first.status_code, 200)
        self.assertIn("Feed me", first.content.decode())
        perm.delete()
        second = self.feed(secret)
        self.assertEqual(second.status_code, 200)
        self.assertNotIn("Feed me", second.content.decode())
        self.assertNotIn(f"task-{self.task.pk}@", second.content.decode())

    def test_constraint_change_applies_on_the_next_request(self):
        perm = grant(self.alice, Task)
        _token, secret = feeds.create_token(self.alice, name="Phone", include=["tasks"])
        self.assertIn("Feed me", self.feed(secret).content.decode())
        perm.constraints = {"board__slug": "elsewhere"}
        perm.save()
        self.assertNotIn("Feed me", self.feed(secret).content.decode())


# ====================================================================== notification disclosure
@override_settings(**MAIL)
class NotificationDisclosureTest(InlineMail, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user(username="actor", email="actor@example.invalid")
        cls.viewer = User.objects.create_user(username="viewer", email="viewer@example.invalid")
        cls.outsider = User.objects.create_user(username="outsider", email="outsider@example.invalid")
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.task = Task.objects.create(
            board=cls.board, status=cls.board.statuses.get(name="To do"), title="Rotate the core router keys"
        )
        for user in (cls.actor, cls.viewer):
            grant(user, Task)
            grant(user, Board)
            grant(user, TaskStatus)

    def comment(self, text, author=None):
        with self.committed():
            return JournalEntry.objects.create(
                assigned_object=self.task,
                created_by=author or self.actor,
                kind=JournalEntryKindChoices.KIND_INFO,
                comments=text,
            )

    def test_assignment_of_a_user_who_cannot_view_the_task(self):
        # Outside a request (ORM, scripts) the assignment is trusted, so this covers the notification path itself.
        with self.committed():
            self.task.assignees.add(self.outsider, self.viewer)
        self.assertFalse(bells(self.outsider, self.task).exists())
        self.assertEqual(mails_to(self.outsider), [])
        self.assertTrue(bells(self.viewer, self.task).exists())  # positive control

    def test_assignment_of_such_a_user_in_a_request_is_refused(self):
        from utilities.exceptions import AbortRequest

        # Django's m2m add runs in a savepoint-less atomic block, so a refusal needs its own savepoint in a test.
        with self.assertRaises(AbortRequest), transaction.atomic(), change_logging(self.actor):
            self.task.assignees.add(self.outsider, self.viewer)
        self.assertEqual(list(self.task.assignees.all()), [])
        self.assertFalse(bells(self.outsider, self.task).exists())
        self.assertFalse(bells(self.viewer, self.task).exists())

    def test_comment_reaches_only_viewers(self):
        self.task.assignees.add(self.outsider, self.viewer)
        Notification.objects.all().delete()
        mail.outbox.clear()
        self.comment("Keys staged")
        self.assertFalse(bells(self.outsider, self.task).exists())
        self.assertNotIn("Rotate the core router keys", mail_text(mails_to(self.outsider)))
        self.assertTrue(bells(self.viewer, self.task).exists())

    def test_mention_of_a_hidden_or_unknown_user_is_ignored(self):
        self.comment("@outsider please check, also @nobody-by-this-name and @viewer")
        self.assertFalse(bells(self.outsider, self.task).exists())
        self.assertEqual(mails_to(self.outsider), [])
        self.assertFalse(NotificationReceipt.objects.filter(user=self.outsider).exists())
        self.assertTrue(bells(self.viewer, self.task).exists())

    def test_mention_of_an_inactive_user_is_ignored(self):
        User.objects.filter(pk=self.viewer.pk).update(is_active=False)
        self.comment("@viewer ping")
        self.assertFalse(bells(self.viewer, self.task).exists())

    def test_permission_lost_before_delivery(self):
        # Recipients are checked at send time: losing view permission before commit means no notification.
        with self.committed(self.actor):
            self.task.assignees.add(self.viewer)
            ObjectPermission.objects.filter(users=self.viewer).delete()
        self.assertFalse(bells(self.viewer, self.task).exists())

    def test_the_actor_is_never_notified(self):
        with self.committed(self.actor):
            self.task.assignees.add(self.actor, self.viewer)
        self.comment("note to self", author=self.actor)
        self.assertFalse(bells(self.actor, self.task).exists())
        self.assertTrue(bells(self.viewer, self.task).exists())  # positive control

    def test_due_reminder_skips_users_who_cannot_view(self):
        Task.objects.filter(pk=self.task.pk).update(due_date=timezone.localdate() - datetime.timedelta(days=1))
        self.task.assignees.add(self.outsider, self.viewer)
        Notification.objects.all().delete()
        mail.outbox.clear()
        with self.committed():
            run_due_job()
        self.assertFalse(bells(self.outsider, self.task).exists())
        self.assertNotIn("Rotate the core router keys", mail_text(mails_to(self.outsider)))
        self.assertTrue(bells(self.viewer, self.task).exists())


# ====================================================================== duplicate prevention
@override_settings(**MAIL)
class DuplicatePreventionTest(InlineMail, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user(username="actor", email="actor@example.invalid")
        cls.viewer = User.objects.create_user(username="viewer", email="viewer@example.invalid")
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.task = Task.objects.create(
            board=cls.board,
            status=cls.board.statuses.get(name="To do"),
            title="Patch the firewall",
            due_date=timezone.localdate() - datetime.timedelta(days=1),
        )
        for user in (cls.actor, cls.viewer):
            grant(user, Task)
            grant(user, Board)
            grant(user, TaskStatus)

    def mark_read(self):
        Notification.objects.filter(user=self.viewer).update(read=timezone.now())

    def unread(self):
        return bells(self.viewer, self.task).filter(read__isnull=True).count()

    def test_repeated_comment_signal_delivers_once(self):
        with self.committed():
            entry = JournalEntry.objects.create(
                assigned_object=self.task, created_by=self.actor, kind="info", comments="@viewer have a look"
            )
        receipts = NotificationReceipt.objects.filter(user=self.viewer).count()
        mails = len(mails_to(self.viewer))
        self.assertGreaterEqual(receipts, 1)
        self.mark_read()
        with self.committed():
            entry.comments = "@viewer have a look (edited)"
            entry.save()  # a post_save again for the same journal entry
        self.assertEqual(NotificationReceipt.objects.filter(user=self.viewer).count(), receipts)
        self.assertEqual(len(mails_to(self.viewer)), mails)
        self.assertEqual(self.unread(), 0, "the bell was not re-armed")

    def test_due_job_rerun_delivers_once(self):
        self.task.assignees.add(self.viewer)
        Notification.objects.all().delete()
        NotificationReceipt.objects.all().delete()
        mail.outbox.clear()
        now = timezone.now().replace(hour=12, minute=0)
        with self.committed():
            run_due_job(now=now)
        receipts = set(NotificationReceipt.objects.filter(user=self.viewer).values_list("key", flat=True))
        self.assertTrue(receipts)
        self.assertEqual(len(receipts), NotificationReceipt.objects.filter(user=self.viewer).count())
        mails = len(mails_to(self.viewer))
        self.mark_read()
        for later in (now, now + datetime.timedelta(hours=1)):
            with self.committed():
                run_due_job(now=later)
        self.assertEqual(
            set(NotificationReceipt.objects.filter(user=self.viewer).values_list("key", flat=True)), receipts
        )
        self.assertEqual(len(mails_to(self.viewer)), mails)
        self.assertEqual(self.unread(), 0)

    def test_existing_receipt_blocks_delivery(self):
        # A receipt recorded by an earlier (crashed or concurrent) run is enough to suppress the delivery.
        self.task.assignees.add(self.viewer)
        now = timezone.now().replace(hour=12, minute=0)
        with self.committed():
            run_due_job(now=now)
        keys = list(NotificationReceipt.objects.filter(user=self.viewer).values_list("key", flat=True))
        Notification.objects.all().delete()
        mail.outbox.clear()
        with self.committed():
            run_due_job(now=now)
        self.assertFalse(bells(self.viewer, self.task).exists())
        self.assertEqual(mails_to(self.viewer), [])
        self.assertEqual(
            sorted(keys), sorted(NotificationReceipt.objects.filter(user=self.viewer).values_list("key", flat=True))
        )

    def test_receipt_keys_are_unique_per_user(self):
        from django.db import IntegrityError, transaction

        NotificationReceipt.objects.create(user=self.viewer, key="due:1:2026-01-01")
        with self.assertRaises(IntegrityError), transaction.atomic():
            NotificationReceipt.objects.create(user=self.viewer, key="due:1:2026-01-01")
        NotificationReceipt.objects.create(user=self.actor, key="due:1:2026-01-01")


class FeedTokenResultPageTest(NetBoxTestCase):
    """M7: the one-time result page belongs to the token's owner; the URL follows base_url."""

    user_permissions = ()

    def test_other_users_result_page_is_404_and_base_url_wins(self):
        other = User.objects.create_user(username="m7-other")
        token, _secret = feeds.create_token(other, name="Theirs")
        url = reverse("plugins:netbox_planning:feedtoken_created", args=[token.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        with override_settings(PLUGINS_CONFIG={"netbox_planning": {"base_url": "https://planning.example/"}}):
            posted = self.client.post(
                reverse("plugins:netbox_planning:feedtoken_add"),
                {"name": "Mine", "scope": "all", "include": ["tasks"], "days": 30},
            )
            page = self.client.get(posted["Location"]).content.decode()
        self.assertIn('value="https://planning.example/plugins/planning/calendar.ics?token=', page)
