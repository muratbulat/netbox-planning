"""
M4 maintenance windows, outages and impacts: model rules, permissions (hidden windows and targets), standard
UI and REST API, schedule conflict detection (services.conflicts) and the calendar integration.
"""

import datetime
import zoneinfo

from core.models import ObjectType
from dcim.models import Site
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token
from utilities.testing import APIViewTestCases, TestCase, ViewTestCases, create_tags

from netbox_planning.models import Board, MaintenanceImpact, MaintenanceWindow, Task
from netbox_planning.services import calendar, conflicts

from .preferences import set_preference

UTC = datetime.UTC
CPH = zoneinfo.ZoneInfo("Europe/Copenhagen")
FEED = "plugins-api:netbox_planning-api:calendar"


def at(day, hour, minute=0, tz=UTC):
    return datetime.datetime(2026, 3, day, hour, minute, tzinfo=tz)


def window(name, start, end=None, kind="maintenance", status="confirmed", **kw):
    return MaintenanceWindow.objects.create(name=name, kind=kind, status=status, starts_at=start, ends_at=end, **kw)


class Base(TestCase):
    def grant(self, model, actions, constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)} {constraints}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)
        return perm

    def api(self):
        token = Token.objects.create(user=self.user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        return client


#
# Model
#


class MaintenanceModelTest(TestCase):
    def test_validation_messages(self):
        cases = (
            ({"kind": "maintenance", "ends_at": None}, "ends_at", "Maintenance windows require an end time."),
            (
                {"kind": "maintenance", "ends_at": at(2, 12), "etr": at(2, 13)},
                "etr",
                "Estimated restoration applies only to outages; set an end time for maintenance.",
            ),
            ({"kind": "outage", "ends_at": at(1, 12)}, "ends_at", "Ends before it starts."),
        )
        for fields, field, message in cases:
            with self.subTest(field=field):
                w = MaintenanceWindow(name="w", starts_at=at(2, 10), **fields)
                with self.assertRaises(ValidationError) as ctx:
                    w.full_clean()
                self.assertEqual(ctx.exception.message_dict[field], [message])

    def test_outage_without_end_is_valid(self):
        MaintenanceWindow(name="o", kind="outage", starts_at=at(2, 10)).full_clean()

    def test_effective_end_and_open(self):
        w = MaintenanceWindow(name="o", kind="outage", status="investigating", starts_at=at(2, 10))
        self.assertEqual(w.effective_end, at(2, 11))
        w.etr = at(2, 15)
        self.assertEqual(w.effective_end, at(2, 15))
        w.ends_at = at(2, 14)
        self.assertEqual(w.effective_end, at(2, 14))
        self.assertTrue(w.is_open)
        for status in ("completed", "cancelled", "rescheduled", "resolved"):
            w.status = status
            self.assertFalse(w.is_open, status)

    def test_overlapping_boundaries(self):
        a = window("a", at(2, 10), at(2, 12))
        zero = window("zero", at(3, 10), at(3, 10))
        names = lambda s, e: set(MaintenanceWindow.objects.overlapping(s, e).values_list("name", flat=True))  # noqa: E731
        self.assertEqual(names(at(2, 12), at(2, 13)), set())  # end is exclusive
        self.assertEqual(names(at(2, 9), at(2, 10)), set())  # range end is exclusive
        self.assertEqual(names(at(2, 11), at(2, 11, 30)), {"a"})
        self.assertEqual(names(at(3, 10), at(3, 11)), {"zero"})
        self.assertTrue(a.pk and zero.pk)

    def test_impact_cannot_be_retargeted(self):
        w = window("a", at(2, 10), at(2, 12))
        s1, s2 = Site.objects.create(name="S1", slug="s1"), Site.objects.create(name="S2", slug="s2")
        impact = MaintenanceImpact.objects.create(window=w, object=s1)
        impact.object = s2
        fixed = "The object of an impact is fixed; delete the impact and add a new one."
        with self.assertRaisesMessage(ValidationError, fixed):
            impact.full_clean()

    def test_provider_reference_unique(self):
        from circuits.models import Provider

        provider = Provider.objects.create(name="P", slug="p")
        window("a", at(2, 10), at(2, 12), provider=provider, external_ref="X1")
        dup = MaintenanceWindow(name="b", starts_at=at(2, 10), ends_at=at(2, 12), provider=provider, external_ref="X1")
        with self.assertRaises(ValidationError):
            dup.full_clean()
        # Empty references are not unique.
        window("c", at(2, 10), at(2, 12), provider=provider)
        window("d", at(2, 10), at(2, 12), provider=provider)


#
# Standard UI and REST API
#


class PluginURLMixin:
    def _get_base_url(self):
        return f"plugins:netbox_planning:{self.model._meta.model_name}_{{}}"


class MaintenanceWindowViewTest(
    PluginURLMixin,
    ViewTestCases.GetObjectViewTestCase,
    ViewTestCases.GetObjectChangelogViewTestCase,
    ViewTestCases.CreateObjectViewTestCase,
    ViewTestCases.EditObjectViewTestCase,
    ViewTestCases.DeleteObjectViewTestCase,
    ViewTestCases.ListObjectsViewTestCase,
    ViewTestCases.BulkImportObjectsViewTestCase,
    ViewTestCases.BulkEditObjectsViewTestCase,
    ViewTestCases.BulkDeleteObjectsViewTestCase,
):
    model = MaintenanceWindow
    # Form strings vs. stored datetimes; times are checked in test_form_times_are_stored.
    validation_excluded_fields = ["starts_at", "ends_at"]

    @classmethod
    def setUpTestData(cls):
        for i in (1, 2, 3):
            window(f"W{i}", at(i, 10), at(i, 12))
        tags = create_tags("Alpha", "Bravo", "Charlie")
        cls.form_data = {
            "name": "New window",
            "kind": "maintenance",
            "status": "tentative",
            "starts_at": "2026-03-10 22:00:00",
            "ends_at": "2026-03-11 02:00:00",
            "change_freeze": True,
            "description": "",
            "comments": "",
            "tags": [t.pk for t in tags],
        }
        cls.csv_data = (
            "name,kind,status,starts_at,ends_at",
            "W4,maintenance,confirmed,2026-03-04 10:00,2026-03-04 12:00",
            "W5,outage,investigating,2026-03-05 10:00,",
            "W6,,,2026-03-06 10:00,2026-03-06 11:00",
        )
        pks = list(MaintenanceWindow.objects.order_by("pk").values_list("pk", flat=True))
        cls.csv_update_data = ("id,status", f"{pks[0]},completed", f"{pks[1]},cancelled", f"{pks[2]},confirmed")
        cls.bulk_edit_data = {"status": "completed", "description": "Bulk"}

    @override_settings(EXEMPT_VIEW_PERMISSIONS=["*"], TIME_ZONE="UTC")
    def test_form_times_are_stored(self):
        self.user.is_superuser = True
        self.user.save()
        response = self.client.post(self._get_url("add"), {**self.form_data, "name": "Timed", "tags": []})
        self.assertHttpStatus(response, 302)
        w = MaintenanceWindow.objects.get(name="Timed")
        self.assertEqual((w.starts_at, w.ends_at), (at(10, 22), at(11, 2)))


class MaintenanceWindowAPITest(
    APIViewTestCases.GetObjectViewTestCase,
    APIViewTestCases.ListObjectsViewTestCase,
    APIViewTestCases.CreateObjectViewTestCase,
    APIViewTestCases.UpdateObjectViewTestCase,
    APIViewTestCases.DeleteObjectViewTestCase,
):
    view_namespace = "plugins-api:netbox_planning"
    model = MaintenanceWindow
    brief_fields = ["display", "id", "kind", "name", "starts_at", "status", "url"]
    bulk_update_data = {"description": "updated"}
    bulk_update_invalid_data = {"status": "nonsense"}
    # ISO strings vs. stored datetimes; times are checked in test_api_times_round_trip.
    validation_excluded_fields = ["starts_at", "ends_at"]

    @classmethod
    def setUpTestData(cls):
        for i in (1, 2, 3):
            window(f"W{i}", at(i, 10), at(i, 12))
        cls.create_data = [
            {"name": "A", "starts_at": "2026-03-10T10:00:00Z", "ends_at": "2026-03-10T12:00:00Z"},
            {"name": "B", "kind": "outage", "status": "investigating", "starts_at": "2026-03-11T10:00:00Z"},
            {
                "name": "C",
                "starts_at": "2026-03-12T10:00:00Z",
                "ends_at": "2026-03-12T11:00:00Z",
                "change_freeze": True,
            },
        ]

    def test_api_times_round_trip(self):
        self.add_permissions("netbox_planning.add_maintenancewindow")
        response = self.client.post(
            self._get_list_url(),
            {"name": "Z", "kind": "outage", "starts_at": "2026-03-10T10:00:00+02:00", "etr": "2026-03-10T12:30:00Z"},
            format="json",
            **self.header,
        )
        self.assertHttpStatus(response, 201)
        w = MaintenanceWindow.objects.get(name="Z")
        self.assertEqual((w.starts_at, w.etr, w.ends_at), (at(10, 8), at(10, 12, 30), None))


class MaintenanceImpactAPITest(
    APIViewTestCases.GetObjectViewTestCase,
    APIViewTestCases.ListObjectsViewTestCase,
    APIViewTestCases.CreateObjectViewTestCase,
    APIViewTestCases.DeleteObjectViewTestCase,
):
    view_namespace = "plugins-api:netbox_planning"
    model = MaintenanceImpact
    brief_fields = ["display", "id", "level", "object_id", "object_type", "url"]
    user_permissions = ("netbox_planning.view_maintenancewindow", "dcim.view_site")

    @classmethod
    def setUpTestData(cls):
        w = window("W", at(2, 10), at(2, 12))
        sites = [Site.objects.create(name=f"S{i}", slug=f"s{i}") for i in range(6)]
        for site in sites[:3]:
            MaintenanceImpact.objects.create(window=w, object=site)
        cls.create_data = [
            {"window": w.pk, "object_type": "dcim.site", "object_id": sites[3].pk},
            {"window": w.pk, "object_type": "dcim.site", "object_id": sites[4].pk, "level": "degraded"},
            {"window": w.pk, "object_type": "dcim.site", "object_id": sites[5].pk, "note": "n"},
        ]


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ImpactPermissionTest(Base):
    @classmethod
    def setUpTestData(cls):
        cls.window = window("W", at(2, 10), at(2, 12))
        cls.visible = Site.objects.create(name="Visible", slug="visible")
        cls.hidden = Site.objects.create(name="Hidden", slug="hidden")
        MaintenanceImpact.objects.create(window=cls.window, object=cls.visible)
        MaintenanceImpact.objects.create(window=cls.window, object=cls.hidden, note="secret-note")

    def setUp(self):
        super().setUp()
        self.grant(MaintenanceWindow, ["view"])
        self.grant(MaintenanceImpact, ["view", "add"])
        self.grant(Site, ["view"], {"slug": "visible"})

    def test_impacts_on_hidden_objects_are_invisible(self):
        response = self.api().get(reverse("plugins-api:netbox_planning-api:maintenanceimpact-list"))
        self.assertEqual(response.json()["count"], 1)
        page = self.client.get(reverse("plugins:netbox_planning:maintenanceimpact_list"))
        self.assertNotContains(page, "secret-note")

    def test_window_impact_count_ignores_hidden(self):
        data = self.api().get(
            reverse("plugins-api:netbox_planning-api:maintenancewindow-detail", args=[self.window.pk])
        )
        self.assertEqual(data.json()["impact_count"], 1)

    def test_cannot_record_impact_on_hidden_object(self):
        other = window("W2", at(3, 10), at(3, 12))
        response = self.api().post(
            reverse("plugins-api:netbox_planning-api:maintenanceimpact-list"),
            {"window": other.pk, "object_type": "dcim.site", "object_id": self.hidden.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        no_view = "You do not have permission to view this object, so no impact can be recorded on it."
        self.assertEqual(response.json()["object_id"], [no_view])

    def test_impacted_object_filter_does_not_reveal_hidden_impacts(self):
        url = reverse("plugins-api:netbox_planning-api:maintenancewindow-list")
        client = self.api()
        self.assertEqual(client.get(url, {"object_type": "dcim.site", "object_id": self.visible.pk}).json()["count"], 1)
        self.assertEqual(client.get(url, {"object_type": "dcim.site", "object_id": self.hidden.pk}).json()["count"], 0)


class TaskMaintenanceWindowTest(Base):
    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()

    def test_task_links_to_window(self):
        board = Board.objects.create(name="Ops", slug="ops")
        w = window("W", at(2, 10), at(2, 12))
        task = Task.objects.create(board=board, status=board.statuses.first(), title="T", maintenance_window=w)
        data = self.api().get(reverse("plugins-api:netbox_planning-api:task-detail", args=[task.pk])).json()
        self.assertEqual(data["maintenance_window"]["id"], w.pk)
        listed = (
            self.api().get(reverse("plugins-api:netbox_planning-api:task-list"), {"maintenance_window_id": w.pk}).json()
        )
        self.assertEqual(listed["count"], 1)
        page = self.client.get(w.get_absolute_url())
        self.assertContains(page, "T")
        w.delete()
        task.refresh_from_db()
        self.assertIsNone(task.maintenance_window)


#
# Conflict detection
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class ConflictTest(Base):
    @classmethod
    def setUpTestData(cls):
        cls.core = Site.objects.create(name="Core", slug="core")
        cls.edge = Site.objects.create(name="Edge", slug="edge")
        cls.secret = Site.objects.create(name="Secret site", slug="secret")

    def setUp(self):
        super().setUp()
        self.user.is_superuser = True
        self.user.save()

    def impact(self, w, *objects):
        for obj in objects:
            MaintenanceImpact.objects.create(window=w, object=obj)
        return w

    def codes(self, w):
        return [(c.code, c.other.name) for c in conflicts.window_conflicts(self.user, [w])[w.pk]]

    def test_overlapping_maintenance_on_shared_object(self):
        a = self.impact(window("A", at(2, 10), at(2, 12)), self.core)
        b = self.impact(window("B", at(2, 11), at(2, 13)), self.core, self.edge)
        self.assertEqual(self.codes(a), [("maintenance_overlap", "B")])
        self.assertEqual(self.codes(b), [("maintenance_overlap", "A")])
        conflict = conflicts.window_conflicts(self.user, [a])[a.pk][0]
        self.assertEqual(conflict.objects, [self.core])
        self.assertEqual(conflict.message, "Overlaps maintenance “B” on Core.")

    def test_no_conflict_without_shared_object(self):
        a = self.impact(window("A", at(2, 10), at(2, 12)), self.core)
        self.impact(window("B", at(2, 11), at(2, 13)), self.edge)
        self.assertEqual(self.codes(a), [])

    def test_no_conflict_when_adjacent_or_apart(self):
        a = self.impact(window("A", at(2, 10), at(2, 12)), self.core)
        self.impact(window("B", at(2, 12), at(2, 13)), self.core)  # starts when A ends
        self.impact(window("C", at(3, 10), at(3, 12)), self.core)
        self.assertEqual(self.codes(a), [])

    def test_outage_on_shared_object(self):
        outage = self.impact(window("Fibre cut", at(2, 11), kind="outage", status="investigating"), self.core)
        maint = self.impact(window("Upgrade", at(2, 10), at(2, 12)), self.core)
        other_outage = self.impact(window("Power", at(2, 11, 30), kind="outage", status="reported"), self.core)
        self.assertEqual(sorted(self.codes(outage)), [("outage_overlap", "Power"), ("outage_overlap", "Upgrade")])
        self.assertIn(("outage_overlap", "Fibre cut"), self.codes(maint))
        self.assertIn(("outage_overlap", "Fibre cut"), self.codes(other_outage))
        message = conflicts.window_conflicts(self.user, [maint])[maint.pk][0].message
        self.assertEqual(message, "Outage overlap with “Fibre cut” on Core.")

    def test_outage_uses_etr_then_default_length(self):
        outage = self.impact(window("O", at(2, 10), kind="outage", status="investigating"), self.core)
        late = self.impact(window("Late", at(2, 11, 30), at(2, 12)), self.core)
        self.assertEqual(self.codes(outage), [])  # default length 1 h ends at 11:00
        outage.etr = at(2, 12)
        outage.save()
        self.assertEqual(self.codes(outage), [("outage_overlap", "Late")])
        self.assertTrue(late.pk)

    def test_closed_windows_never_conflict(self):
        a = self.impact(window("A", at(2, 10), at(2, 12)), self.core)
        closed = self.impact(window("B", at(2, 11), at(2, 13), status="completed"), self.core)
        self.assertEqual(self.codes(a), [])
        self.assertEqual(self.codes(closed), [])

    def test_many_objects_are_summarised(self):
        sites = [Site.objects.create(name=f"N{i}", slug=f"n{i}") for i in range(5)]
        a = self.impact(window("A", at(2, 10), at(2, 12)), *sites)
        self.impact(window("B", at(2, 11), at(2, 13)), *sites)
        self.assertEqual(
            conflicts.window_conflicts(self.user, [a])[a.pk][0].message,
            "Overlaps maintenance “B” on N0, N1, N2 and 2 more.",
        )

    def test_hidden_window_or_object_is_not_disclosed(self):
        self.user.is_superuser = False
        self.user.save()
        a = self.impact(window("A", at(2, 10), at(2, 12)), self.core, self.secret)
        self.impact(window("Hidden B", at(2, 11), at(2, 13), description="hidden"), self.core)
        self.impact(window("C", at(2, 11), at(2, 13)), self.secret)
        self.grant(MaintenanceWindow, ["view"], {"description": ""})
        self.grant(MaintenanceImpact, ["view"])
        self.grant(Site, ["view"], {"slug": "core"})
        # B is invisible; C shares only an object the user cannot view.
        self.assertEqual(self.codes(a), [])

    def test_messages_follow_language(self):
        a = self.impact(window("A", at(2, 10), at(2, 12)), self.core)
        self.impact(window("B", at(2, 11), at(2, 13)), self.core)
        c = conflicts.window_conflicts(self.user, [a])[a.pk][0]
        with translation.override("tr"):
            self.assertEqual(c.message, "“B” bakımıyla Core üzerinde çakışıyor.")

    def test_window_page_lists_warnings(self):
        a = self.impact(window("A", at(2, 10), at(2, 12)), self.core)
        self.impact(window("B", at(2, 11), at(2, 13)), self.core)
        quiet = window("Quiet", at(5, 10), at(5, 12))
        response = self.client.get(a.get_absolute_url())
        self.assertContains(response, 'data-testid="schedule-warnings"')
        self.assertContains(response, 'data-code="maintenance_overlap"')
        self.assertNotContains(self.client.get(quiet.get_absolute_url()), 'data-testid="schedule-warnings"')

    def test_every_planned_change_check_is_available_since_m6(self):
        self.assertEqual(conflicts.UNAVAILABLE_CHECKS, ())


#
# Calendar integration
#


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class CalendarMaintenanceTest(Base):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="Ops", slug="ops")
        cls.core = Site.objects.create(name="Core", slug="core")
        cls.upgrade = window("Upgrade", at(10, 9), at(10, 11), change_freeze=True)
        cls.cut = window("Fibre cut", at(10, 10), kind="outage", status="investigating")
        cls.done = window("Old", at(12, 9), at(12, 10), status="completed")
        cls.other_tenant = window("Other", at(13, 9), at(13, 10), description="hidden")
        for w in (cls.upgrade, cls.cut):
            MaintenanceImpact.objects.create(window=w, object=cls.core)
        Task.objects.create(
            board=cls.board, status=cls.board.statuses.first(), title="T", due_date=datetime.date(2026, 3, 10)
        )

    def setUp(self):
        super().setUp()
        self.grant(Task, ["view"])
        self.grant(MaintenanceWindow, ["view"], {"description": ""})
        self.grant(MaintenanceImpact, ["view"])
        self.grant(Site, ["view"])

    def feed(self, **params):
        params.setdefault("start", "2026-03-01")
        params.setdefault("end", "2026-04-01")
        return self.api().get(reverse(FEED), params).json()

    def test_windows_in_feed_with_warnings(self):
        data = self.feed()
        names = [m["name"] for m in data["maintenance"]]
        self.assertEqual(names, ["Upgrade", "Fibre cut", "Old"])  # "Other" is outside the constraint
        self.assertEqual(data["unavailable_kinds"], [])  # planned changes are available since M6
        upgrade = data["maintenance"][0]
        for key in (
            "id",
            "url",
            "kind",
            "status",
            "status_color",
            "name",
            "provider_name",
            "starts_at",
            "ends_at",
            "etr",
            "is_open",
            "impact_count",
            "change_freeze",
            "warnings",
        ):
            self.assertIn(key, upgrade)
        self.assertEqual(upgrade["impact_count"], 1)
        self.assertTrue(upgrade["change_freeze"])
        self.assertEqual([w["code"] for w in upgrade["warnings"]], ["outage_overlap"])
        self.assertEqual(upgrade["warnings"][0]["other"]["name"], "Fibre cut")
        self.assertEqual(data["maintenance"][2]["warnings"], [])  # closed

    def test_no_permission_no_windows(self):
        ObjectPermission.objects.filter(object_types=ObjectType.objects.get_for_model(MaintenanceWindow)).delete()
        self.assertEqual(self.feed()["maintenance"], [])

    def test_feed_times_follow_calendar_time_zone(self):
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "Europe/Copenhagen")
        upgrade = self.feed()["maintenance"][0]
        self.assertEqual(upgrade["starts_at"], "2026-03-10T10:00:00+01:00")
        events = {e["id"]: e for e in self.feed(format="fullcalendar")}
        ev = events[f"maintenance-{self.upgrade.pk}"]
        self.assertEqual((ev["start"], ev["end"], ev["allDay"]), ("2026-03-10T10:00:00", "2026-03-10T12:00:00", False))
        self.assertFalse(ev["editable"] or ev["startEditable"] or ev["durationEditable"])
        self.assertIn("nbp-freeze", ev["classNames"])
        self.assertIn("nbp-has-warning", ev["classNames"])
        self.assertIn("nbp-outage", events[f"maintenance-{self.cut.pk}"]["classNames"])
        cut_props = events[f"maintenance-{self.cut.pk}"]["extendedProps"]
        self.assertEqual((cut_props["kind"], cut_props["window_kind"]), ("maintenance", "outage"))
        self.assertIn("nbp-closed", events[f"maintenance-{self.done.pk}"]["classNames"])
        # Outage without end: effective end is start + 1 hour.
        self.assertEqual(events[f"maintenance-{self.cut.pk}"]["end"], "2026-03-10T12:00:00")

    def test_dst_change_converted_to_wall_clock(self):
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "Europe/Copenhagen")
        # 00:30-01:30 UTC on 2026-03-29 spans the spring-forward change in Copenhagen: 01:30 CET - 03:30 CEST.
        dst = window("DST", at(29, 0, 30), at(29, 1, 30))
        ev = {e["id"]: e for e in self.feed(format="fullcalendar")}[f"maintenance-{dst.pk}"]
        self.assertEqual((ev["start"], ev["end"]), ("2026-03-29T01:30:00", "2026-03-29T03:30:00"))
        record = next(m for m in self.feed()["maintenance"] if m["id"] == dst.pk)
        self.assertEqual(
            (record["starts_at"], record["ends_at"]), ("2026-03-29T01:30:00+01:00", "2026-03-29T03:30:00+02:00")
        )

    def test_range_boundaries_use_calendar_time_zone(self):
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "Europe/Copenhagen")
        # 23:30 UTC on the 20th is 00:30 on the 21st in Copenhagen.
        late = window("Late", at(20, 23, 30), at(21, 0, 15))
        ids = lambda **p: [m["id"] for m in self.feed(**p)["maintenance"]]  # noqa: E731
        self.assertIn(late.pk, ids(start="2026-03-21", end="2026-03-22"))
        self.assertNotIn(late.pk, ids(start="2026-03-20", end="2026-03-21"))
        set_preference(self.user, calendar.TIMEZONE_PREFERENCE, "UTC")
        self.assertIn(late.pk, ids(start="2026-03-20", end="2026-03-21"))

    def test_filters_on_missing_fields_hide_windows(self):
        self.assertTrue(self.feed()["maintenance"])
        for params in (
            {"board_id": self.board.pk},
            {"status_id": self.board.statuses.first().pk},
            {"assignee_id": self.user.pk},
            {"team_id": 1},
        ):
            with self.subTest(params=params):
                self.assertEqual(self.feed(**params)["maintenance"], [])
        self.assertEqual(self.feed(kind="task")["maintenance"], [])
        only = self.feed(kind="maintenance")
        self.assertEqual((only["tasks"], len(only["maintenance"])), ([], 3))

    def test_turkish_labels(self):
        with translation.override("tr"):
            data = (
                self.api()
                .get(reverse(FEED), {"start": "2026-03-01", "end": "2026-04-01"}, HTTP_ACCEPT_LANGUAGE="tr")
                .json()
            )
        self.assertEqual(data["maintenance"][1]["kind"], "outage")
        upgrade = data["maintenance"][0]
        self.assertEqual(upgrade["kind_label"], "Bakım")
        self.assertEqual(upgrade["warnings"][0]["message"], "Core üzerinde “Fibre cut” ile kesinti çakışması.")

    def test_calendar_page_offers_maintenance_kind(self):
        response = self.client.get(reverse("plugins:netbox_planning:calendar"))
        self.assertContains(response, 'value="maintenance"')
        self.assertContains(response, 'id="nbp-calendar-warnings"')
