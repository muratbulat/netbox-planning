"""
M4 calendar: service (range, spans, time zones, filters), REST feed (permissions, errors, serialisation),
rescheduling through the normal endpoints (If-Match conflicts, validation, audit), the page and packaging.
"""

import datetime
import hashlib
import json
import re
import zoneinfo
from pathlib import Path

from core.models import ObjectChange, ObjectType
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import Group, ObjectPermission, Token, User
from utilities.testing import TestCase

import netbox_planning
from netbox_planning.models import Board, Milestone, Task, TaskStatus
from netbox_planning.services import calendar

from .preferences import set_preference

REPO = Path(__file__).resolve().parents[1]
FEED = "plugins-api:netbox_planning-api:calendar"
D = datetime.date
T = datetime.time


def task_url(pk):
    return reverse("plugins-api:netbox_planning-api:task-detail", args=[pk])


def milestone_url(pk):
    return reverse("plugins-api:netbox_planning-api:milestone-detail", args=[pk])


class CalendarBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ops = Board.objects.create(name="Ops", slug="ops")
        cls.secret = Board.objects.create(name="Secret", slug="secret")
        cls.todo = cls.ops.statuses.get(name="To do")
        cls.done = cls.ops.statuses.get(name="Done")
        cls.secret_todo = cls.secret.statuses.get(name="To do")
        cls.alice = User.objects.create_user(username="alice")
        cls.noc = Group.objects.create(name="NOC")

        def task(title, board=None, status=None, **kw):
            return Task.objects.create(board=board or cls.ops, status=status or cls.todo, title=title, **kw)

        cls.allday = task("allday", start_date=D(2026, 3, 2), due_date=D(2026, 3, 4))
        cls.due_only = task("due-only", due_date=D(2026, 3, 10))
        cls.start_only = task("start-only", start_date=D(2026, 3, 11))
        cls.timed = task("timed", start_date=D(2026, 3, 5), start_time=T(9), due_date=D(2026, 3, 5), due_time=T(11))
        cls.undated = task("undated")
        cls.assigned = task("assigned", due_date=D(2026, 3, 12), team=cls.noc)
        cls.assigned.assignees.add(cls.alice)
        cls.closed = task("closed", status=cls.done, due_date=D(2026, 3, 13))
        cls.hidden = task("hidden", board=cls.secret, status=cls.secret_todo, due_date=D(2026, 3, 3))
        cls.milestone = Milestone.objects.create(board=cls.ops, name="Cutover", due_date=D(2026, 3, 20))
        cls.secret_milestone = Milestone.objects.create(board=cls.secret, name="Secret MS", due_date=D(2026, 3, 21))

    def grant(self, model, actions, constraints=None, user=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)} {constraints}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(user or self.user)
        return perm

    def api(self):
        token = Token.objects.create(user=self.user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        return client

    def feed(self, client=None, **params):
        params.setdefault("start", "2026-03-01")
        params.setdefault("end", "2026-04-01")
        return (client or self.api()).get(reverse(FEED), params)


class RangeTest(CalendarBase):
    """[start, end) overlap rule; a task spans start..due inclusive, a single date occupies that day."""

    def titles(self, start, end):
        return set(Task.objects.in_range(start, end).values_list("title", flat=True))

    def test_undated_tasks_never_appear(self):
        self.assertNotIn("undated", self.titles(D(2000, 1, 1), D(2100, 1, 1)))

    def test_end_is_exclusive(self):
        self.assertNotIn("due-only", self.titles(D(2026, 3, 1), D(2026, 3, 10)))
        self.assertIn("due-only", self.titles(D(2026, 3, 1), D(2026, 3, 11)))

    def test_start_is_inclusive(self):
        self.assertIn("due-only", self.titles(D(2026, 3, 10), D(2026, 3, 11)))
        self.assertNotIn("due-only", self.titles(D(2026, 3, 11), D(2026, 3, 12)))

    def test_span_overlaps_on_any_day(self):
        for day in (D(2026, 3, 2), D(2026, 3, 3), D(2026, 3, 4)):
            with self.subTest(day=day):
                self.assertIn("allday", self.titles(day, day + datetime.timedelta(days=1)))
        self.assertNotIn("allday", self.titles(D(2026, 3, 5), D(2026, 3, 6)))
        self.assertNotIn("allday", self.titles(D(2026, 2, 1), D(2026, 3, 2)))

    def test_start_only_task(self):
        self.assertIn("start-only", self.titles(D(2026, 3, 11), D(2026, 3, 12)))
        self.assertNotIn("start-only", self.titles(D(2026, 3, 12), D(2026, 3, 30)))


class SpanTest(TestCase):
    """FullCalendar event spans: inclusive due dates become exclusive all-day ends; times are wall-clock."""

    def span(self, **kw):
        return calendar.task_span(Task(**kw))

    def test_all_day_range_gets_exclusive_end(self):
        self.assertEqual(
            self.span(start_date=D(2026, 3, 2), due_date=D(2026, 3, 4)),
            {"start": "2026-03-02", "end": "2026-03-05", "allDay": True},
        )

    def test_single_dates(self):
        self.assertEqual(
            self.span(due_date=D(2026, 12, 31)), {"start": "2026-12-31", "end": "2027-01-01", "allDay": True}
        )
        self.assertEqual(
            self.span(start_date=D(2026, 2, 28)), {"start": "2026-02-28", "end": "2026-03-01", "allDay": True}
        )

    def test_timed_range(self):
        self.assertEqual(
            self.span(start_date=D(2026, 3, 5), start_time=T(9), due_date=D(2026, 3, 6), due_time=T(17, 30)),
            {"start": "2026-03-05T09:00:00", "end": "2026-03-06T17:30:00", "allDay": False},
        )

    def test_one_time_missing_is_all_day(self):
        self.assertTrue(self.span(start_date=D(2026, 3, 5), start_time=T(9), due_date=D(2026, 3, 6))["allDay"])

    def test_single_timed_date_has_no_end(self):
        self.assertEqual(
            self.span(due_date=D(2026, 3, 5), due_time=T(14)),
            {"start": "2026-03-05T14:00:00", "end": None, "allDay": False},
        )

    def test_zero_length_timed_range_has_no_end(self):
        self.assertIsNone(
            self.span(start_date=D(2026, 3, 5), start_time=T(9), due_date=D(2026, 3, 5), due_time=T(9))["end"]
        )

    def test_dst_day_keeps_wall_clock_times(self):
        # 2026-03-29 is the EU spring-forward day; 02:30 does not exist in Europe/Copenhagen but is kept as entered.
        span = self.span(start_date=D(2026, 3, 29), start_time=T(1, 30), due_date=D(2026, 3, 29), due_time=T(3, 30))
        self.assertEqual((span["start"], span["end"]), ("2026-03-29T01:30:00", "2026-03-29T03:30:00"))
        self.assertNotIn("+", span["start"])


class QueryTest(TestCase):
    def errors(self, **params):
        with self.assertRaises(ValidationError) as ctx:
            calendar.parse_query(params)
        return ctx.exception.message_dict

    def test_valid(self):
        q = calendar.parse_query({"start": "2026-03-01", "end": "2026-04-01", "board_id": "2,1", "kind": "task"})
        self.assertEqual((q.start, q.end, q.board_ids, q.kinds), (D(2026, 3, 1), D(2026, 4, 1), (1, 2), {"task"}))
        self.assertEqual(calendar.parse_query({"start": "2026-03-01", "end": "2026-03-02"}).kinds, set(calendar.KINDS))

    def test_errors(self):
        self.assertEqual(self.errors(), {"start": ["This field is required."], "end": ["This field is required."]})
        self.assertEqual(self.errors(start="2026-3-1", end="2026-04-01")["start"], ["Expected YYYY-MM-DD."])
        self.assertEqual(self.errors(start="2026-02-30", end="2026-04-01")["start"], ["Expected YYYY-MM-DD."])
        self.assertEqual(self.errors(start="2026-04-01", end="2026-03-01")["end"], ["End is before start."])
        self.assertEqual(self.errors(start="2026-04-01", end="2026-04-01")["end"], ["End must be after start."])
        self.assertEqual(
            self.errors(start="2026-01-01", end="2028-03-12")["end"], ["The range is limited to 800 days."]
        )
        self.assertEqual(
            self.errors(start="2026-01-01", end="2026-02-01", kind="task,bogus")["kind"], ["Unknown kind: bogus."]
        )
        self.assertEqual(
            self.errors(start="2026-01-01", end="2026-02-01", board_id="x")["board_id"], ["Expected a list of IDs."]
        )
        self.assertEqual(
            self.errors(start="2026-01-01", end="2026-02-01", team_id="0")["team_id"], ["Expected a list of IDs."]
        )

    def test_maximum_range_is_allowed(self):
        self.assertEqual(calendar.parse_query({"start": "2026-01-01", "end": "2028-03-11"}).end, D(2028, 3, 11))


class TimezoneTest(CalendarBase):
    def test_default_is_netbox_time_zone(self):
        with self.settings(TIME_ZONE="Europe/Istanbul"):
            self.assertEqual(str(calendar.get_timezone(self.user)), "Europe/Istanbul")

    def test_user_preference(self):
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "America/New_York")
        self.assertEqual(str(calendar.get_timezone(self.user)), "America/New_York")

    def test_invalid_preference_falls_back(self):
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "Mars/Olympus")
        with self.settings(TIME_ZONE="UTC"):
            self.assertEqual(str(calendar.get_timezone(self.user)), "UTC")

    def test_today_follows_the_calendar_time_zone(self):
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "Pacific/Auckland")
        instant = datetime.datetime(2026, 3, 1, 12, 0, tzinfo=datetime.UTC)
        self.assertEqual(calendar.local_now(self.user, instant), datetime.datetime(2026, 3, 2, 1, 0))

    def test_now_across_dst_change(self):
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "Europe/Copenhagen")
        before = datetime.datetime(2026, 3, 29, 0, 30, tzinfo=datetime.UTC)
        after = datetime.datetime(2026, 3, 29, 1, 30, tzinfo=datetime.UTC)
        self.assertEqual(calendar.local_now(self.user, before).hour, 1)
        self.assertEqual(calendar.local_now(self.user, after).hour, 3)

    def test_preference_choices_are_valid_zones(self):
        from netbox_planning.preferences import preferences

        for value, _label in preferences["timezone"].choices[1:]:
            zoneinfo.ZoneInfo(value)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class FeedPermissionTest(CalendarBase):
    def test_anonymous_is_refused(self):
        response = APIClient().get(reverse(FEED), {"start": "2026-03-01", "end": "2026-04-01"})
        self.assertIn(response.status_code, (401, 403))

    def test_view_task_required(self):
        response = self.feed()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "You need permission to view tasks.")

    def test_constraints_restrict_each_source(self):
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4); the constraints are on the rest
        self.grant(Task, ["view"], {"board__slug": "ops"})
        data = self.feed().json()
        titles = {t["title"] for t in data["tasks"]}
        self.assertIn("allday", titles)
        self.assertNotIn("hidden", titles)
        self.assertNotIn("undated", titles)
        self.assertEqual(data["milestones"], [])  # no milestone permission: no milestones

        self.grant(Milestone, ["view"], {"board__slug": "ops"})
        self.assertEqual([m["name"] for m in self.feed().json()["milestones"]], ["Cutover"])

    def test_board_filter_cannot_widen_permissions(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"], {"board__slug": "ops"})
        self.grant(Milestone, ["view"], {"board__slug": "ops"})
        data = self.feed(board_id=self.secret.pk).json()
        self.assertEqual((data["tasks"], data["milestones"]), ([], []))

    def test_editable_flag_follows_change_constraints(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.grant(Task, ["change"], {"board__slug": "secret"})
        self.grant(Milestone, ["view"])
        tasks = {t["title"]: t["editable"] for t in self.feed().json()["tasks"]}
        self.assertTrue(tasks["hidden"])
        self.assertFalse(tasks["allday"])
        self.assertFalse(any(m["editable"] for m in self.feed().json()["milestones"]))

    def test_fullcalendar_events_are_read_only_without_change(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        events = self.feed(format="fullcalendar").json()
        self.assertTrue(events)
        for event in events:
            self.assertFalse(event["editable"] or event["startEditable"] or event["durationEditable"])


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class FeedTest(CalendarBase):
    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()

    def test_documented_fields(self):
        data = self.feed().json()
        self.assertEqual(
            set(data),
            {
                "start",
                "end",
                "timezone",
                "tasks",
                "milestones",
                "changes",
                "maintenance",
                "unavailable_kinds",
                "unavailable_checks",
            },
        )
        self.assertEqual(data["unavailable_kinds"], [])  # planned changes are available since M6
        self.assertEqual((data["changes"], data["maintenance"]), ([], []))
        task = next(t for t in data["tasks"] if t["title"] == "timed")
        for field in (
            "id",
            "url",
            "board",
            "board_name",
            "title",
            "status_name",
            "status_color",
            "status_group",
            "priority",
            "start_date",
            "start_time",
            "due_date",
            "due_time",
            "milestone",
            "assignees",
            "is_closed",
            "editable",
            "etag",
            "api_url",
        ):
            self.assertIn(field, task)
        self.assertEqual(
            (task["start_date"], task["start_time"], task["due_time"]), ("2026-03-05", "09:00:00", "11:00:00")
        )
        self.assertEqual(task["url"], self.timed.get_absolute_url())
        milestone = data["milestones"][0]
        self.assertEqual({"id", "url", "board", "board_name", "name", "color", "due_date"} - set(milestone), set())

    def test_errors_are_400(self):
        response = self.feed(start="2026-04-01", end="2026-03-01")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"end": ["End is before start."]})
        self.assertEqual(self.api().get(reverse(FEED)).status_code, 400)

    def test_kind_filter(self):
        data = self.feed(kind="milestone").json()
        self.assertEqual(data["tasks"], [])
        self.assertEqual(len(data["milestones"]), 2)
        data = self.feed(kind="maintenance").json()
        self.assertEqual((data["tasks"], data["milestones"], data["maintenance"]), ([], [], []))

    def test_task_only_filters_hide_milestones(self):
        for params in ({"assignee_id": self.alice.pk}, {"team_id": self.noc.pk}, {"status_id": self.todo.pk}):
            with self.subTest(params=params):
                data = self.feed(**params).json()
                self.assertEqual(data["milestones"], [])
                self.assertTrue(data["tasks"])
        self.assertEqual([t["title"] for t in self.feed(assignee_id=self.alice.pk).json()["tasks"]], ["assigned"])
        self.assertEqual([t["title"] for t in self.feed(team_id=self.noc.pk).json()["tasks"]], ["assigned"])
        self.assertEqual([t["title"] for t in self.feed(status_id=self.done.pk).json()["tasks"]], ["closed"])

    def test_board_filter_applies_to_both(self):
        data = self.feed(board_id=self.secret.pk).json()
        self.assertEqual(
            ([t["title"] for t in data["tasks"]], [m["name"] for m in data["milestones"]]), (["hidden"], ["Secret MS"])
        )

    def test_milestone_range_boundaries(self):
        self.assertEqual(
            self.feed(kind="milestone", start="2026-03-20", end="2026-03-21").json()["milestones"][0]["name"], "Cutover"
        )
        self.assertEqual(self.feed(kind="milestone", start="2026-03-19", end="2026-03-20").json()["milestones"], [])

    def test_fullcalendar_format(self):
        events = {e["id"]: e for e in self.feed(format="fullcalendar").json()}
        allday = events[f"task-{self.allday.pk}"]
        self.assertEqual((allday["start"], allday["end"], allday["allDay"]), ("2026-03-02", "2026-03-05", True))
        self.assertTrue(allday["durationEditable"])
        self.assertFalse(events[f"task-{self.due_only.pk}"]["durationEditable"])  # resize needs a start date
        self.assertEqual(events[f"task-{self.timed.pk}"]["start"], "2026-03-05T09:00:00")
        ms = events[f"milestone-{self.milestone.pk}"]
        self.assertEqual(
            (ms["start"], ms["end"], ms["allDay"], ms["durationEditable"]), ("2026-03-20", "2026-03-21", True, False)
        )
        self.assertEqual(ms["url"], self.milestone.get_absolute_url())
        self.assertIn("nbp-closed", events[f"task-{self.closed.pk}"]["classNames"])
        self.assertEqual(allday["extendedProps"]["etag"], f'W/"{self.allday.last_updated.isoformat()}"')

    def test_stored_values_not_translated(self):
        with translation.override("tr"):
            data = (
                self.api()
                .get(reverse(FEED), {"start": "2026-03-01", "end": "2026-04-01"}, HTTP_ACCEPT_LANGUAGE="tr")
                .json()
            )
        self.assertIn("tasks", data)
        self.assertEqual(next(t for t in data["tasks"] if t["title"] == "closed")["status_group"], "completed")

    def test_query_count_is_bounded(self):
        Task.objects.bulk_create(
            [
                Task(board=self.ops, status=self.todo, title=f"bulk {i}", due_date=D(2026, 3, 15), weight=i + 100)
                for i in range(20)
            ]
        )
        client = self.api()
        # 10 + the viewer's visible boards, statuses and users (M5 security review: no hidden names on records).
        with self.assertNumQueries(14):  # M6: +1 for the planned-change source (its target types)
            client.get(reverse(FEED), {"start": "2026-03-01", "end": "2026-04-01"})


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class RescheduleTest(CalendarBase):
    """Drag and resize save through the normal PATCH endpoints with If-Match (NetBox ETag support)."""

    def setUp(self):
        super().setUp()
        self.grant(Board, ["view"])  # parent visibility (SECURITY_AND_PERMISSIONS 1.4)
        self.grant(Task, ["view"])
        self.grant(Milestone, ["view"])
        self.client_api = self.api()

    def etag(self, obj):
        obj.refresh_from_db()
        return f'W/"{obj.last_updated.isoformat()}"'

    def patch(self, path, body, etag):
        return self.client_api.patch(path, body, format="json", HTTP_IF_MATCH=etag)

    def test_feed_etag_matches_api(self):
        self.grant(Task, ["change"])
        feed_etag = next(t["etag"] for t in self.feed(self.client_api).json()["tasks"] if t["id"] == self.allday.pk)
        self.assertEqual(self.client_api.get(task_url(self.allday.pk))["ETag"], feed_etag)

    def test_move_succeeds_and_is_audited(self):
        self.grant(Task, ["change"])
        response = self.patch(
            task_url(self.allday.pk), {"start_date": "2026-03-09", "due_date": "2026-03-11"}, self.etag(self.allday)
        )
        self.assertEqual(response.status_code, 200)
        self.allday.refresh_from_db()
        self.assertEqual((self.allday.start_date, self.allday.due_date), (D(2026, 3, 9), D(2026, 3, 11)))
        change = ObjectChange.objects.filter(changed_object_id=self.allday.pk, action="update").latest("time")
        self.assertEqual(change.user, self.user)
        self.assertEqual(change.postchange_data["due_date"], "2026-03-11")

    def test_concurrent_change_is_rejected(self):
        self.grant(Task, ["change"])
        stale = self.etag(self.allday)
        other = Task.objects.get(pk=self.allday.pk)
        other.priority = "high"
        other.save()
        response = self.patch(task_url(self.allday.pk), {"due_date": "2026-03-06"}, stale)
        self.assertEqual(response.status_code, 412)
        self.assertEqual(response["ETag"], self.etag(self.allday))
        self.assertEqual(self.allday.due_date, D(2026, 3, 4))

    def test_invalid_dates_are_rejected(self):
        self.grant(Task, ["change"])
        response = self.patch(task_url(self.allday.pk), {"due_date": "2026-03-01"}, self.etag(self.allday))
        self.assertEqual(response.status_code, 400)
        self.assertIn("due_date", response.json())
        self.allday.refresh_from_db()
        self.assertEqual(self.allday.due_date, D(2026, 3, 4))

    def test_without_change_permission(self):
        response = self.patch(task_url(self.allday.pk), {"due_date": "2026-03-06"}, self.etag(self.allday))
        self.assertEqual(response.status_code, 403)

    def test_constraint_rechecked_on_save(self):
        self.grant(Task, ["change"], {"board__slug": "ops"})
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        # Not changeable at all: the object is outside the change constraint.
        self.assertEqual(
            self.patch(task_url(self.hidden.pk), {"due_date": "2026-03-06"}, self.etag(self.hidden)).status_code, 404
        )
        # Changeable, but the result would leave the constraint (moving to another board is refused).
        response = self.patch(
            task_url(self.allday.pk), {"board": self.secret.pk, "status": self.secret_todo.pk}, self.etag(self.allday)
        )
        self.assertEqual(response.status_code, 403)

    def test_milestone_move(self):
        self.grant(Milestone, ["change"])
        response = self.patch(milestone_url(self.milestone.pk), {"due_date": "2026-03-27"}, self.etag(self.milestone))
        self.assertEqual(response.status_code, 200)
        self.milestone.refresh_from_db()
        self.assertEqual(self.milestone.due_date, D(2026, 3, 27))


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class CalendarPageTest(CalendarBase):
    page = reverse("plugins:netbox_planning:calendar")

    def tearDown(self):
        translation.activate("en")
        super().tearDown()

    def config(self, response):
        return json.loads(
            response.content.decode()
            .split('id="nbp-calendar-config" type="application/json">')[1]
            .split("</script>")[0]
        )

    def test_requires_view_task(self):
        self.assertEqual(self.client.get(self.page).status_code, 403)

    def test_renders_with_view_task(self):
        self.grant(Task, ["view"])
        response = self.client.get(self.page)
        self.assertHttpStatus(response, 200)
        self.assertContains(response, "vendor/fullcalendar/index.global.min.js")
        self.assertContains(response, "vendor/fullcalendar/locales-all.global.min.js")
        self.assertNotContains(response, "cdn.jsdelivr")
        config = self.config(response)
        self.assertEqual(config["eventsUrl"], reverse(FEED))
        self.assertIsNone(config["addTaskUrl"])
        self.assertNotContains(response, 'id="nbp-calendar-add"')
        # Filters on users and groups need view permission on those models.
        self.assertNotIn("assignee_id", response.context["form"].fields)
        self.assertNotIn("team_id", response.context["form"].fields)

    def test_add_task_with_add_permission(self):
        self.grant(Task, ["view", "add"])
        response = self.client.get(self.page)
        self.assertEqual(self.config(response)["addTaskUrl"], reverse("plugins:netbox_planning:task_add"))
        self.assertContains(response, 'id="nbp-calendar-add"')
        # The native add form accepts the prefilled due date.
        self.grant(Board, ["view"])
        form = self.client.get(reverse("plugins:netbox_planning:task_add"), {"due_date": "2026-03-10"})
        self.assertHttpStatus(form, 200)
        self.assertEqual(str(form.context["form"].initial.get("due_date")), "2026-03-10")

    def test_url_state(self):
        self.grant(Task, ["view"])
        config = self.config(self.client.get(self.page, {"view": "timeGridWeek", "date": "2026-03-02"}))
        self.assertEqual((config["initialView"], config["initialDate"]), ("timeGridWeek", "2026-03-02"))
        config = self.config(self.client.get(self.page, {"view": "evil", "date": "nope"}))
        self.assertEqual((config["initialView"], config["initialDate"]), ("dayGridMonth", None))

    def test_kind_checkboxes(self):
        self.grant(Task, ["view"])
        html = self.client.get(self.page, {"kind": "milestone"}).content.decode()
        task_box = re.search(r'<input[^>]*value="task"[^>]*>', html).group(0)
        milestone_box = re.search(r'<input[^>]*value="milestone"[^>]*>', html).group(0)
        self.assertIn('class="form-check-input"', task_box)
        self.assertNotIn("form-control", task_box)
        self.assertNotIn("checked", task_box)
        self.assertIn("checked", milestone_box)

    def test_menu_entry(self):
        self.grant(Task, ["view"])
        self.assertContains(self.client.get(reverse("home")), self.page)

    def test_localized(self):
        self.grant(Task, ["view"])
        self.client.cookies["django_language"] = "tr"
        with translation.override("tr"):
            response = self.client.get(self.page)
        config = self.config(response)
        self.assertEqual(config["locale"], "tr")
        self.assertEqual(config["strings"]["agenda"], "Ajanda")
        self.assertEqual(config["strings"]["confirmOk"], "Yeniden planla")
        self.assertContains(response, "Takvim")
        self.client.cookies["django_language"] = "en"
        with translation.override("en"):
            config = self.config(self.client.get(self.page))
        self.assertEqual((config["locale"], config["strings"]["agenda"]), ("en", "Agenda"))


class PackagingTest(TestCase):
    def test_vendored_assets_match_lock(self):
        lock = json.loads((REPO / "tools" / "vendor.lock.json").read_text(encoding="utf-8"))
        vendor = Path(netbox_planning.__file__).parent / "static" / "netbox_planning" / "vendor"
        for asset in lock["assets"]:
            with self.subTest(asset=asset["dest"]):
                self.assertEqual(hashlib.sha256((vendor / asset["dest"]).read_bytes()).hexdigest(), asset["sha256"])
                expected = "1.15.7" if asset["package"] == "sortablejs" else "6.1.22"
                self.assertEqual(asset["version"], expected)

    def test_release_gate_lists_calendar_files(self):
        gate = (REPO / "tools" / "verify_release.py").read_text(encoding="utf-8")
        for name in (
            "vendor/fullcalendar/index.global.min.js",
            "vendor/fullcalendar/locales-all.global.min.js",
            "js/calendar.js",
            "templates/netbox_planning/calendar.html",
        ):
            self.assertIn(name, gate)

    def test_script_has_no_hardcoded_messages(self):
        script = (
            Path(netbox_planning.__file__).parent / "static" / "netbox_planning" / "js" / "calendar.js"
        ).read_text(encoding="utf-8")
        self.assertNotIn("http://", script.replace("http://www.w3.org", ""))
        self.assertNotIn("https://", script)
        for word in ("Reschedule", "permission", "Cancel"):
            self.assertNotIn(f'"{word}', script)
