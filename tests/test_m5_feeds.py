"""
M5 iCalendar feed (API_SPECIFICATION 7; SECURITY T6, T7, T10, T12) and the REST feed-token API.

The feed runs as the token's owner with the owner's current permissions: hidden boards, tasks, milestones, windows
and names never appear; permission changes and revocation take effect on the next request. RFC 5545 conformance:
CRLF, 75-octet folding on UTF-8 boundaries, TEXT escaping, DTSTAMP, UIDs, all-day vs timed UTC.
"""

import datetime
import re
from unittest import mock

from core.models import ObjectType
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from drf_spectacular.drainage import GENERATOR_STATS
from drf_spectacular.settings import spectacular_settings
from drf_spectacular.validation import validate_schema
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import Group, ObjectPermission, Token, User

from netbox_planning.models import (
    Board,
    CalendarFeedToken,
    MaintenanceWindow,
    Milestone,
    Task,
    TaskStatus,
)
from netbox_planning.services import calendar, feeds

FEED = "/plugins/planning/calendar.ics"
API = "/api/plugins/planning/feed-tokens/"
UNAUTHORIZED = b"A valid calendar feed token is required."
DAY = datetime.timedelta(days=1)
CRLF = "\r\n"


def grant(user, model, actions=("view",), constraints=None):
    perm = ObjectPermission.objects.create(
        name=f"{model._meta.label_lower} {user.username} {actions} {constraints}",
        actions=list(actions),
        constraints=constraints,
    )
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(user)
    return perm


def unfold(body):
    return body.replace("\r\n ", "")


def events(body):
    """VEVENTs as dicts {property name with parameters: value} from an unfolded body."""
    result = []
    for block in re.findall(r"BEGIN:VEVENT\r\n(.*?)END:VEVENT\r\n", unfold(body), re.S):
        props = {}
        for line in block.split("\r\n"):
            if line:
                name, _sep, value = line.partition(":")
                props[name] = value
        result.append(props)
    return result


def summaries(body):
    return {event["SUMMARY"] for event in events(body)}


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class FeedBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="alice")
        cls.bob = User.objects.create_user(username="bob")
        cls.noc = Board.objects.create(name="NOC board", slug="noc")
        cls.ops = Board.objects.create(name="Ops board", slug="ops")
        cls.secret_board = Board.objects.create(name="Secret board", slug="secret")
        cls.today = calendar.local_now(cls.alice).date()
        cls.tz = calendar.get_timezone(cls.alice)

        def task(title, board, **fields):
            return Task.objects.create(board=board, status=board.statuses.get(name="To do"), title=title, **fields)

        cls.allday = task("All day", cls.noc, due_date=cls.today + DAY, description="Line one\nLine two")
        cls.timed = task(
            "Timed",
            cls.noc,
            start_date=cls.today,
            start_time=datetime.time(9, 30),
            due_date=cls.today,
            due_time=datetime.time(11, 0),
        )
        cls.ops_task = task("Ops task", cls.ops, due_date=cls.today)
        cls.hidden_task = task("Hidden task", cls.secret_board, due_date=cls.today)
        cls.too_late = task("Too late", cls.noc, due_date=cls.today + 61 * DAY)
        cls.too_early = task("Too early", cls.noc, due_date=cls.today - 8 * DAY)
        cls.first_day = task("First day", cls.noc, due_date=cls.today - 7 * DAY)
        cls.last_day = task("Last day", cls.noc, due_date=cls.today + 60 * DAY)
        cls.milestone = Milestone.objects.create(board=cls.noc, name="Go live", due_date=cls.today + 2 * DAY)
        cls.hidden_milestone = Milestone.objects.create(
            board=cls.secret_board, name="Secret milestone", due_date=cls.today + 2 * DAY
        )
        start = timezone.now().replace(microsecond=0) + DAY
        cls.window = MaintenanceWindow.objects.create(
            name="Visible window", status="confirmed", starts_at=start, ends_at=start + datetime.timedelta(hours=2)
        )
        cls.tentative = MaintenanceWindow.objects.create(
            name="Visible tentative", status="tentative", starts_at=start, ends_at=start + datetime.timedelta(hours=1)
        )
        cls.cancelled = MaintenanceWindow.objects.create(
            name="Visible cancelled", status="cancelled", starts_at=start, ends_at=start + datetime.timedelta(hours=1)
        )
        cls.hidden_window = MaintenanceWindow.objects.create(
            name="Hidden window", status="confirmed", starts_at=start, ends_at=start + datetime.timedelta(hours=1)
        )
        cls.task_perm = grant(cls.alice, Task, constraints={"board__slug__in": ["noc", "ops"]})
        cls.board_perm = grant(cls.alice, Board, constraints={"slug__in": ["noc", "ops"]})
        grant(cls.alice, Milestone, constraints={"board__slug__in": ["noc", "ops"]})
        grant(cls.alice, MaintenanceWindow, constraints={"name__startswith": "Visible"})

    def setUp(self):
        super().setUp()
        # Most tests check what one request shows; FeedCacheTest covers the server-side cache.
        patcher = mock.patch.object(feeds, "CACHE_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings_patch(self, **values):
        """Patch plugin settings read by services.feeds (``base_url``, ``calendar_max_days``)."""
        from netbox.plugins import get_plugin_config

        def fake(plugin, name, default=None):
            return values[name] if name in values else get_plugin_config(plugin, name, default)

        patcher = mock.patch.object(feeds, "get_plugin_config", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def token(self, user=None, **kwargs):
        return feeds.create_token(user or self.alice, name=kwargs.pop("name", "Phone"), **kwargs)

    def feed(self, secret, **extra):
        return self.client.get(FEED, {"token": secret}, **extra)

    def body(self, secret):
        response = self.feed(secret)
        self.assertEqual(response.status_code, 200, response.content)
        return response.content.decode("utf-8")


class FeedAuthenticationTest(FeedBase):
    def assertUnauthorized(self, response):
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.content, UNAUTHORIZED)
        self.assertTrue(response["Content-Type"].startswith("text/plain"))
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    def test_unusable_tokens_get_the_same_401(self):
        token, secret = self.token()
        self.assertUnauthorized(self.client.get(FEED))
        self.assertUnauthorized(self.feed(""))
        self.assertUnauthorized(self.feed("short"))
        self.assertUnauthorized(self.feed("x" * 40))
        self.assertUnauthorized(self.feed(secret + "x"))
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=False)
        self.assertUnauthorized(self.feed(secret))
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=True, expires=timezone.now() - DAY)
        self.assertUnauthorized(self.feed(secret))
        CalendarFeedToken.objects.filter(pk=token.pk).update(expires=None)
        User.objects.filter(pk=self.alice.pk).update(is_active=False)
        self.assertUnauthorized(self.feed(secret))
        User.objects.filter(pk=self.alice.pk).update(is_active=True)
        self.assertEqual(self.feed(secret).status_code, 200)

    def test_revoked_token_is_rejected_at_once(self):
        token, secret = self.token()
        self.assertEqual(self.feed(secret).status_code, 200)
        self.assertTrue(feeds.revoke_token(self.alice, token.pk))
        self.assertUnauthorized(self.feed(secret))

    def test_only_get_and_head(self):
        _token, secret = self.token()
        self.assertEqual(self.client.head(f"{FEED}?token={secret}").status_code, 200)
        for method in ("post", "put", "patch", "delete", "options"):
            self.assertEqual(getattr(self.client, method)(f"{FEED}?token={secret}").status_code, 405, method)

    def test_session_of_another_user_does_not_matter(self):
        _token, secret = self.token()
        self.client.force_login(self.bob)
        self.assertIn("All day", summaries(self.body(secret)))

    def test_feed_secret_does_not_authenticate_the_rest_api(self):
        _token, secret = self.token()
        api = APIClient()
        for header in (f"Token {secret}", f"Bearer {secret}", f"Bearer {TOKEN_PREFIX}{secret[:12]}.{secret}"):
            api.credentials(HTTP_AUTHORIZATION=header)
            for path in (API, "/api/plugins/planning/tasks/"):
                self.assertIn(api.get(path).status_code, (401, 403), (header, path))
        api.credentials()
        self.assertIn(api.get("/api/plugins/planning/tasks/", {"token": secret}).status_code, (401, 403))
        self.assertIn(
            self.client.get(reverse("plugins:netbox_planning:task_list"), {"token": secret}).status_code, (302, 403)
        )


class FeedFormatTest(FeedBase):
    def test_headers(self):
        _token, secret = self.token()
        response = self.feed(secret)
        self.assertEqual(response["Content-Type"], "text/calendar; charset=utf-8")
        self.assertEqual(response["Cache-Control"], "private, max-age=300")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertNotIn(secret, response.content.decode())

    def test_calendar_properties_and_lines(self):
        _token, secret = self.token(name="Phone, work; home")
        raw = self.feed(secret).content
        self.assertTrue(raw.endswith(b"\r\n"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertNotIn(b"\r", raw.replace(b"\r\n", b""))
        for line in raw.split(b"\r\n"):
            self.assertLessEqual(len(line), 75)
            line.decode("utf-8")  # every physical line is valid UTF-8 on its own
        body = unfold(raw.decode())
        self.assertTrue(body.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//netbox-planning//EN\r\n"))
        self.assertIn("X-WR-CALNAME:Planning: Phone\\, work\\; home\r\n", body)
        self.assertIn(f"X-WR-TIMEZONE:{self.tz}\r\n", body)
        self.assertTrue(body.endswith("END:VCALENDAR\r\n"))
        for event in events(raw.decode()):
            self.assertRegex(event["DTSTAMP"], r"^\d{8}T\d{6}Z$")
            self.assertRegex(event["UID"], r"^(task|milestone|maintenance)-\d+@testserver$")
            self.assertTrue(event["URL"].startswith("http://testserver/plugins/planning/"))
            self.assertIn("CATEGORIES", event)

    def test_all_day_timed_and_description(self):
        _token, secret = self.token()
        by_title = {event["SUMMARY"]: event for event in events(self.body(secret))}
        allday = by_title["All day"]
        self.assertEqual(allday["DTSTART;VALUE=DATE"], (self.today + DAY).strftime("%Y%m%d"))
        self.assertEqual(allday["DTEND;VALUE=DATE"], (self.today + 2 * DAY).strftime("%Y%m%d"))
        self.assertEqual(allday["UID"], f"task-{self.allday.pk}@testserver")
        self.assertEqual(allday["URL"], f"http://testserver{self.allday.get_absolute_url()}")
        self.assertIn("Board: NOC board\\n", allday["DESCRIPTION"])
        self.assertIn("Line one\\nLine two", allday["DESCRIPTION"])
        self.assertEqual(allday["CATEGORIES"], "Task,NOC board")
        timed = by_title["Timed"]
        start = datetime.datetime.combine(self.today, datetime.time(9, 30), tzinfo=self.tz).astimezone(datetime.UTC)
        end = datetime.datetime.combine(self.today, datetime.time(11, 0), tzinfo=self.tz).astimezone(datetime.UTC)
        self.assertEqual(timed["DTSTART"], start.strftime("%Y%m%dT%H%M%SZ"))
        self.assertEqual(timed["DTEND"], end.strftime("%Y%m%dT%H%M%SZ"))
        milestone = by_title["Go live"]
        self.assertEqual(milestone["UID"], f"milestone-{self.milestone.pk}@testserver")
        self.assertEqual(milestone["DTSTART;VALUE=DATE"], (self.today + 2 * DAY).strftime("%Y%m%d"))

    def test_maintenance_times_and_status(self):
        _token, secret = self.token()
        by_title = {event["SUMMARY"]: event for event in events(self.body(secret))}
        window = by_title["Visible window"]
        self.assertEqual(window["UID"], f"maintenance-{self.window.pk}@testserver")
        self.assertEqual(window["DTSTART"], self.window.starts_at.astimezone(datetime.UTC).strftime("%Y%m%dT%H%M%SZ"))
        self.assertEqual(window["DTEND"], self.window.ends_at.astimezone(datetime.UTC).strftime("%Y%m%dT%H%M%SZ"))
        self.assertEqual(window["STATUS"], "CONFIRMED")
        self.assertEqual(by_title["Visible tentative"]["STATUS"], "TENTATIVE")
        self.assertEqual(by_title["Visible cancelled"]["STATUS"], "CANCELLED")

    def test_text_escaping_and_injection(self):
        Task.objects.filter(pk=self.allday.pk).update(
            title="a;b,c\\d\r\nEND:VCALENDAR\nBEGIN:VEVENT", description="x\x01y\x1bz"
        )
        _token, secret = self.token()
        body = self.body(secret)
        self.assertIn("SUMMARY:a\\;b\\,c\\\\d\\nEND:VCALENDAR\\nBEGIN:VEVENT\r\n", unfold(body))
        self.assertEqual(body.count("BEGIN:VCALENDAR"), 1)
        # The escaped text is not a line of its own.
        self.assertEqual(unfold(body).count("\r\nEND:VCALENDAR\r\n"), 1)
        self.assertNotIn("\x01", body)
        self.assertNotIn("\x1b", body)
        self.assertIn("xyz", unfold(body))

    def test_folding_multibyte_text(self):
        title = "Wartung € Ünïcødé 日本語 " * 8
        Task.objects.filter(pk=self.allday.pk).update(title=title)
        _token, secret = self.token()
        raw = self.feed(secret).content
        lines = raw.split(b"\r\n")
        summary_start = next(i for i, line in enumerate(lines) if line.startswith(b"SUMMARY:Wartung"))
        self.assertTrue(lines[summary_start + 1].startswith(b" "))
        for line in lines:
            self.assertLessEqual(len(line), 75)
            line.decode("utf-8")
        self.assertIn(f"SUMMARY:{title}\r\n", unfold(raw.decode()))

    def test_fold_and_escape_units(self):
        self.assertEqual(feeds.fold("A" * 75), "A" * 75)
        folded = feeds.fold("B" * 200)
        parts = folded.split("\r\n")
        self.assertEqual([len(p) for p in parts], [75, 75, 52])
        self.assertTrue(all(p.startswith(" ") for p in parts[1:]))
        multi = feeds.fold("€" * 60)  # 3 octets each
        for part in multi.split("\r\n"):
            self.assertLessEqual(len(part.encode()), 75)
        self.assertEqual(multi.replace("\r\n ", ""), "€" * 60)
        self.assertEqual(feeds.escape_text("a\\b;c,d\ne\r\nf"), "a\\\\b\\;c\\,d\\ne\\nf")


class FeedDisclosureTest(FeedBase):
    def test_hidden_records_never_appear(self):
        _token, secret = self.token()
        body = self.body(secret)
        titles = summaries(body)
        self.assertTrue({"All day", "Timed", "Ops task", "Go live", "Visible window"} <= titles)
        for hidden in ("Hidden task", "Secret milestone", "Hidden window", "Secret board"):
            self.assertNotIn(hidden, unfold(body))

    def test_names_of_hidden_boards_and_statuses_are_omitted(self):
        _token, secret = self.token()
        self.assertNotIn("Status:", unfold(self.body(secret)))  # no TaskStatus permission
        grant(self.alice, TaskStatus)
        self.board_perm.delete()
        body = unfold(self.body(secret))
        self.assertIn("Status: To do", body)
        self.assertNotIn("NOC board", body)
        self.assertIn("All day", body)

    def test_permission_changes_take_effect_immediately(self):
        _token, secret = self.token()
        self.assertIn("Ops task", summaries(self.body(secret)))
        self.task_perm.constraints = {"board__slug": "noc"}
        self.task_perm.save()
        self.assertNotIn("Ops task", summaries(self.body(secret)))
        self.task_perm.delete()
        titles = summaries(self.body(secret))
        self.assertFalse({"All day", "Ops task"} & titles)
        self.assertIn("Go live", titles)

    def test_board_scoping(self):
        token, secret = self.token(boards=[self.noc])
        self.assertFalse(token.all_boards)
        titles = summaries(self.body(secret))
        self.assertIn("All day", titles)
        self.assertNotIn("Ops task", titles)
        self.assertIn("Visible window", titles)  # windows belong to no board
        all_token, all_secret = self.token(name="All")
        self.assertTrue(all_token.all_boards)
        self.assertTrue({"All day", "Ops task"} <= summaries(self.body(all_secret)))

    def test_scoped_token_whose_board_is_hidden_is_empty(self):
        _token, secret = self.token(boards=[self.noc])
        self.board_perm.constraints = {"slug": "ops"}
        self.board_perm.save()
        body = self.body(secret)
        self.assertEqual(events(body), [])
        self.assertTrue(body.startswith("BEGIN:VCALENDAR" + CRLF))
        self.assertTrue(body.endswith("END:VCALENDAR" + CRLF))

    def test_scoped_token_whose_board_is_deleted_is_empty(self):
        board = Board.objects.create(name="Temporary", slug="ops-temp")
        self.board_perm.constraints = {"slug__in": ["noc", "ops", "ops-temp"]}
        self.board_perm.save()
        token, secret = self.token(boards=[board])
        board.delete()
        self.assertEqual(list(token.boards.all()), [])
        self.assertEqual(events(self.body(secret)), [])

    def test_hidden_team_milestone_and_people_never_appear(self):
        team = Group.objects.create(name="Secret team")
        hidden_milestone = Milestone.objects.create(board=self.secret_board, name="Hidden phase")
        Task.objects.filter(pk=self.allday.pk).update(team=team, milestone=hidden_milestone)
        self.allday.assignees.set([self.bob, self.alice])
        _token, secret = self.token()
        body = unfold(self.body(secret))
        for hidden in ("Secret team", "Hidden phase", "bob", "alice", "Team:", "Milestone:"):
            self.assertNotIn(hidden, body, hidden)
        grant(self.alice, Group)
        grant(self.alice, Milestone)
        grant(self.alice, User)
        body = unfold(self.body(secret))
        self.assertIn("Team: Secret team", body)
        self.assertIn("Milestone: Hidden phase", body)
        self.assertNotIn("bob", body)  # people are never named in a feed

    def test_include_kinds(self):
        _token, secret = self.token(include=["maintenance"])
        self.assertEqual({e["UID"].split("-")[0] for e in events(self.body(secret))}, {"maintenance"})
        _token, secret = self.token(name="Tasks", include=["tasks"])
        self.assertEqual({e["UID"].split("-")[0] for e in events(self.body(secret))}, {"task"})
        _token, secret = self.token(name="Milestones", include=["milestones"])
        self.assertEqual(summaries(self.body(secret)), {"Go live"})

    def test_window_bounds(self):
        _token, secret = self.token(days=60)
        titles = summaries(self.body(secret))
        self.assertTrue({"First day", "Last day"} <= titles)
        self.assertFalse({"Too early", "Too late"} & titles)
        _token, secret = self.token(name="Short", days=7)
        self.assertNotIn("Last day", summaries(self.body(secret)))

    def test_days_clamped_to_calendar_max_days(self):
        self.settings_patch(calendar_max_days=7)
        _token, secret = self.token(days=60)
        titles = summaries(self.body(secret))
        self.assertIn("First day", titles)
        self.assertNotIn("Last day", titles)

    def test_event_cap(self):
        with mock.patch.object(feeds, "MAX_EVENTS", 3):
            _token, secret = self.token()
            self.assertEqual(len(events(self.body(secret))), 3)


class FeedUsageTest(FeedBase):
    def test_last_used_throttled(self):
        token, secret = self.token()
        self.assertIsNone(token.last_used)
        self.feed(secret)
        first = CalendarFeedToken.objects.get(pk=token.pk).last_used
        self.assertIsNotNone(first)
        self.feed(secret)
        self.assertEqual(CalendarFeedToken.objects.get(pk=token.pk).last_used, first)
        CalendarFeedToken.objects.filter(pk=token.pk).update(last_used=timezone.now() - datetime.timedelta(seconds=61))
        self.feed(secret)
        self.assertGreater(CalendarFeedToken.objects.get(pk=token.pk).last_used, first)

    def test_touch_is_one_conditional_update(self):
        token, _secret = self.token()
        now = timezone.now()
        with CaptureQueriesContext(connection) as queries:
            self.assertTrue(feeds.touch(token, now))
        self.assertEqual(len(queries), 1)
        self.assertTrue(queries[0]["sql"].startswith("UPDATE"))
        self.assertFalse(feeds.touch(token, now + datetime.timedelta(seconds=30)))
        self.assertFalse(feeds.touch(token, now + datetime.timedelta(seconds=60)))
        self.assertTrue(feeds.touch(token, now + datetime.timedelta(seconds=61)))

    def test_bounded_queries(self):
        _token, secret = self.token()
        self.feed(secret)  # warm caches (content types)
        with CaptureQueriesContext(connection) as small:
            self.feed(secret)
        start = timezone.now() + 3 * DAY
        for n in range(25):
            board = self.noc if n % 2 else self.ops
            Task.objects.create(
                board=board, status=board.statuses.get(name="To do"), title=f"Bulk {n}", due_date=self.today + DAY
            ).assignees.add(self.bob)
            Milestone.objects.create(board=board, name=f"Bulk milestone {n}", due_date=self.today + DAY)
            MaintenanceWindow.objects.create(
                name=f"Visible bulk {n}", status="confirmed", starts_at=start, ends_at=start + DAY
            )
        with CaptureQueriesContext(connection) as large:
            body = self.body(secret)
        self.assertIn("Bulk 24", body)
        self.assertLessEqual(len(large), len(small) + 1, [q["sql"] for q in large])
        self.assertLess(len(large), 30)


class FeedTokenAPITest(FeedBase):
    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(self.alice)

    def test_create_returns_secret_once(self):
        response = self.api.post(
            API, {"name": "Phone", "boards": [self.noc.pk], "include": ["tasks"], "days": 30}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        secret = data["secret"]
        self.assertEqual(len(secret), 40)
        self.assertEqual(data["feed_url"], f"http://testserver{FEED}?token={secret}")
        self.assertEqual(data["key_prefix"], secret[:8])
        self.assertEqual((data["boards"], data["include"], data["days"]), ([self.noc.pk], ["tasks"], 30))
        self.assertFalse(data["all_boards"])
        self.assertNotIn("key_hash", data)
        self.assertEqual(response["Cache-Control"], "no-store")
        token = CalendarFeedToken.objects.get(pk=data["id"])
        self.assertEqual(token.user, self.alice)
        self.assertEqual(feeds.authenticate(secret), token)
        for response in (self.api.get(API), self.api.get(f"{API}{token.pk}/")):
            text = response.content.decode()
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(secret, text)
            self.assertNotIn(token.key_hash, text)
            self.assertNotIn("feed_url", text)
        self.assertEqual(self.client.get(FEED, {"token": secret}).status_code, 200)

    def test_validation(self):
        for payload in (
            {"name": ""},
            {"name": "x", "days": 3},
            {"name": "x", "include": ["secrets"]},
            {"name": "x", "include": []},
            {"name": "x", "boards": [self.secret_board.pk]},
            {"name": "x", "expires": (timezone.now() - DAY).isoformat()},
        ):
            self.assertEqual(self.api.post(API, payload, format="json").status_code, 400, payload)
        self.assertFalse(CalendarFeedToken.objects.exists())

    def test_hidden_board_is_reported_like_an_unknown_one(self):
        hidden = self.api.post(API, {"name": "x", "boards": [self.secret_board.pk]}, format="json").json()
        unknown = self.api.post(API, {"name": "x", "boards": [999999]}, format="json").json()
        self.assertEqual(
            hidden["boards"][0].replace(str(self.secret_board.pk), "N"), unknown["boards"][0].replace("999999", "N")
        )

    def test_limit_per_user(self):
        for n in range(feeds.MAX_TOKENS_PER_USER):
            self.token(name=f"T{n}")
        response = self.api.post(API, {"name": "One more"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_own_tokens_only_superusers_included(self):
        mine, _ = self.token(name="Mine")
        bobs, bob_secret = self.token(self.bob, name="Bob's")
        self.assertEqual([row["id"] for row in self.api.get(API).json()["results"]], [mine.pk])
        for method in ("get", "patch", "delete"):
            self.assertEqual(getattr(self.api, method)(f"{API}{bobs.pk}/", {}, format="json").status_code, 404)
        admin = User.objects.create_user(username="admin", is_superuser=True)
        api = APIClient()
        api.force_authenticate(admin)
        self.assertEqual(api.get(API).json()["results"], [])
        self.assertEqual(api.get(f"{API}{bobs.pk}/").status_code, 404)
        self.assertEqual(api.delete(f"{API}{bobs.pk}/").status_code, 404)
        self.assertEqual(api.get(f"{API}abc/").status_code, 404)
        self.assertEqual(feeds.authenticate(bob_secret), bobs)

    def test_patch_and_delete(self):
        token, secret = self.token()
        url = f"{API}{token.pk}/"
        response = self.api.patch(
            url, {"name": "Tablet", "days": 90, "include": ["milestones"], "boards": [self.ops.pk]}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        token.refresh_from_db()
        self.assertEqual((token.name, token.days, token.include), ("Tablet", 90, ["milestones"]))
        self.assertEqual(list(token.boards.all()), [self.ops])
        self.assertNotIn("secret", response.json())
        self.assertEqual(self.api.patch(url, {"days": 400}, format="json").status_code, 400)
        self.assertEqual(self.api.patch(url, {"boards": [self.secret_board.pk]}, format="json").status_code, 400)
        self.assertEqual(self.api.patch(url, {"enabled": False}, format="json").status_code, 200)
        self.assertEqual(self.client.get(FEED, {"token": secret}).status_code, 401)
        self.assertEqual(self.api.patch(url, {"enabled": True, "boards": []}, format="json").status_code, 200)
        self.assertEqual(list(CalendarFeedToken.objects.get(pk=token.pk).boards.all()), [])
        self.assertTrue(CalendarFeedToken.objects.get(pk=token.pk).all_boards)
        self.assertEqual(self.client.get(FEED, {"token": secret}).status_code, 200)
        self.assertEqual(self.api.put(url, {"name": "x"}, format="json").status_code, 405)
        self.assertEqual(self.api.delete(url).status_code, 204)
        self.assertEqual(self.client.get(FEED, {"token": secret}).status_code, 401)
        self.assertEqual(self.api.delete(url).status_code, 404)

    def test_hidden_board_not_shown_on_a_token(self):
        token, _secret = self.token(boards=[self.noc, self.ops])
        self.board_perm.constraints = {"slug": "ops"}
        self.board_perm.save()
        self.api.force_authenticate(User.objects.get(pk=self.alice.pk))  # a new request loads permissions afresh
        data = self.api.get(f"{API}{token.pk}/").json()
        self.assertEqual((data["boards"], data["all_boards"]), ([self.ops.pk], False))

    def test_netbox_token_authentication_and_write_enabled(self):
        api = APIClient()
        anonymous = api.get(API)
        self.assertIn(anonymous.status_code, (401, 403))
        read_only = Token.objects.create(user=self.alice, write_enabled=False)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{read_only.key}.{read_only.token}")
        self.assertEqual(api.get(API).status_code, 200)
        self.assertEqual(api.post(API, {"name": "x"}, format="json").status_code, 403)
        writable = Token.objects.create(user=self.alice, write_enabled=True)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{writable.key}.{writable.token}")
        self.assertEqual(api.post(API, {"name": "x"}, format="json").status_code, 201)


class FeedHygieneTest(FeedBase):
    def test_robots_and_referrer_headers(self):
        _token, secret = self.token()
        for response in (self.feed(secret), self.feed("x" * 40)):
            self.assertEqual(response["Referrer-Policy"], "no-referrer")
            self.assertIn("noindex", response["X-Robots-Tag"])
            self.assertNotIn(secret, response.content.decode())

    def test_errors_are_generic_and_never_log_the_secret(self):
        token, secret = self.token()
        with (
            mock.patch.object(feeds, "render_ics", side_effect=RuntimeError("boom")),
            self.assertLogs("netbox_planning.security", "DEBUG") as logs,
        ):
            response = self.feed(secret)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.content, b"The calendar feed is unavailable.")
        output = "\n".join(logs.output)
        self.assertIn(f"token={token.pk} prefix={token.key_prefix}", output)
        self.assertNotIn(secret, output)

    def test_security_log_lines_never_contain_the_secret(self):
        with self.assertLogs("netbox_planning.security", "DEBUG") as logs:
            token, secret = self.token()
            feeds.update_token(self.alice, token, name="Tablet")
            feeds.update_token(self.alice, token, enabled=False)
            feeds.update_token(self.alice, token, enabled=True)
            self.feed("y" * 40)
            feeds.revoke_token(self.alice, token.pk)
        output = "\n".join(logs.output)
        for text in ("created", "changed", "disabled", "enabled", "revoked", "unusable token"):
            self.assertIn(text, output)
        self.assertNotIn(secret, output)
        self.assertNotIn("y" * 40, output)

    def test_base_url_builds_urls_and_uids(self):
        self.settings_patch(base_url="https://netbox.example.com/")
        _token, secret = self.token()
        event = next(e for e in events(self.body(secret)) if e["SUMMARY"] == "All day")
        self.assertEqual(event["UID"], f"task-{self.allday.pk}@netbox.example.com")
        self.assertEqual(event["URL"], f"https://netbox.example.com{self.allday.get_absolute_url()}")
        api = APIClient()
        api.force_authenticate(self.alice)
        data = api.post(API, {"name": "Phone"}, format="json").json()
        self.assertEqual(data["feed_url"], f"https://netbox.example.com{FEED}?token={data['secret']}")

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_disallowed_host_is_rejected_without_rendering(self):
        _token, secret = self.token()
        response = self.client.get(FEED, {"token": secret}, HTTP_HOST="evil.example")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(b"evil.example", response.content)


class FeedCacheTest(FeedBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(feeds, "CACHE_SECONDS", 300)
        patcher.start()
        self.addCleanup(patcher.stop)
        cache.clear()
        self.addCleanup(cache.clear)

    def test_rendered_feed_is_cached_per_token_and_settings(self):
        token, secret = self.token()
        first = self.body(secret)
        Task.objects.filter(pk=self.allday.pk).update(title="Renamed")
        self.assertEqual(self.body(secret), first)  # served from the cache for up to five minutes
        feeds.update_token(self.alice, token, name="Tablet")
        second = self.body(secret)
        self.assertIn("Renamed", summaries(second))
        self.assertIn("Planning: Tablet", second)

    def test_revoked_or_disabled_token_is_never_served_from_the_cache(self):
        token, secret = self.token()
        self.body(secret)
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=False)
        self.assertEqual(self.feed(secret).status_code, 401)
        CalendarFeedToken.objects.filter(pk=token.pk).update(enabled=True)
        self.assertEqual(self.feed(secret).status_code, 200)
        feeds.revoke_token(self.alice, token.pk)
        self.assertEqual(self.feed(secret).status_code, 401)

    def test_cache_key_has_no_secret_and_differs_per_token(self):
        one, secret_one = self.token(name="One")
        two, _secret_two = self.token(name="Two")
        with mock.patch.object(feeds.cache, "set") as cache_set:
            self.body(secret_one)
        key = cache_set.call_args[0][0]
        self.assertTrue(key.startswith(f"netbox_planning:ics:{one.pk}:"))
        self.assertNotIn(secret_one, key)
        self.assertNotIn(one.key_hash, key)
        self.assertNotEqual(two.pk, one.pk)

    def test_cache_outage_does_not_break_the_feed(self):
        _token, secret = self.token()
        broken = mock.Mock(get=mock.Mock(side_effect=ConnectionError), set=mock.Mock(side_effect=ConnectionError))
        with mock.patch.object(feeds, "cache", broken):
            self.assertIn("All day", summaries(self.body(secret)))


class TokenValidationTest(FeedBase):
    def assertInvalid(self, field, **kwargs):
        kwargs.setdefault("name", "x")
        with self.assertRaises(ValidationError) as caught:
            feeds.create_token(self.alice, **kwargs)
        self.assertIn(field, caught.exception.message_dict)

    def test_bad_input_is_a_validation_error(self):
        for days in ("abc", 7.5, True, None, [7], "1e3"):
            self.assertInvalid("days", days=days)
        for include in ([["tasks"]], [{"a": 1}], "tasks", 5, [None]):
            self.assertInvalid("include", include=include)
        self.assertInvalid("expires", expires=datetime.datetime(2099, 1, 1))  # naive
        self.assertInvalid("expires", expires="2099-01-01")
        self.assertInvalid("boards", boards=["abc"])
        self.assertInvalid("boards", boards=[[1]])
        self.assertInvalid("name", name=None)
        self.assertInvalid("name", name=["x"])
        self.assertFalse(CalendarFeedToken.objects.exists())

    def test_update_token_validates_and_sets_scope(self):
        token, _secret = self.token()
        with self.assertRaises(ValidationError):
            feeds.update_token(self.alice, token, boards=[self.secret_board])
        with self.assertRaises(ValidationError):
            feeds.update_token(self.bob, token, name="Mine now")
        feeds.update_token(self.alice, token, boards=[self.noc])
        token.refresh_from_db()
        self.assertFalse(token.all_boards)
        feeds.update_token(self.alice, token, boards=[])
        token.refresh_from_db()
        self.assertTrue(token.all_boards)
        self.assertEqual(list(token.boards.all()), [])

    def test_create_locks_the_owner_row(self):
        with CaptureQueriesContext(connection) as queries:
            self.token()
        self.assertTrue(any("FOR UPDATE" in q["sql"] and "users_user" in q["sql"] for q in queries))


class FeedTokenSchemaTest(TestCase):
    def test_schema_valid_without_warnings(self):
        GENERATOR_STATS.reset()
        schema = spectacular_settings.DEFAULT_GENERATOR_CLASS().get_schema(request=None, public=True)
        messages = [str(m) for m in (*GENERATOR_STATS._warn_cache, *GENERATOR_STATS._error_cache)]
        GENERATOR_STATS.reset()
        validate_schema(schema)
        self.assertEqual([m for m in messages if "eed" in m], [])
        paths = schema["paths"]
        self.assertIn(API, paths)
        self.assertEqual(set(paths[API]), {"get", "post"})
        self.assertEqual(set(paths[f"{API}{{id}}/"]), {"get", "patch", "delete"})
        created = schema["components"]["schemas"]["FeedTokenCreated"]["properties"]
        self.assertTrue({"secret", "feed_url"} <= set(created))
        self.assertNotIn("secret", schema["components"]["schemas"]["FeedToken"]["properties"])
