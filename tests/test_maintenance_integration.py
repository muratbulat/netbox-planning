"""
Remaining M4 maintenance features: nested impacts on API create, the provider-notice ``ingest`` action, the window
API relationships (impacts and tasks), affected objects on the create form, and the upcoming-maintenance panel on
object pages. All writes go through services.maintenance, so the permission cases are tested on every entry point.
"""

import datetime

from circuits.models import Provider
from core.models import ObjectChange
from dcim.models import Site
from django.contrib.contenttypes.models import ContentType
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from netbox_planning.models import Board, MaintenanceImpact, MaintenanceWindow, Task

from .test_maintenance import Base

WINDOWS = "plugins-api:netbox_planning-api:maintenancewindow-list"
INGEST = "plugins-api:netbox_planning-api:maintenancewindow-ingest"
HIDDEN_TARGET = "This token has no view access to an affected object."


def soon(hours, minutes=0):
    """A time relative to now, so 'upcoming' stays upcoming whenever the tests run."""
    return (timezone.now() + datetime.timedelta(hours=hours, minutes=minutes)).replace(second=0, microsecond=0)


def iso(value):
    return value.isoformat()


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class MaintenanceIntegrationBase(Base):
    @classmethod
    def setUpTestData(cls):
        cls.core = Site.objects.create(name="Core", slug="core")
        cls.edge = Site.objects.create(name="Edge", slug="edge")
        cls.secret = Site.objects.create(name="Secret site", slug="secret")
        cls.provider = Provider.objects.create(name="Fibre Co", slug="fibre-co")
        cls.site_type = ContentType.objects.get_by_natural_key("dcim", "site")

    def grant_windows(self, *actions):
        self.grant(MaintenanceWindow, actions or ("view", "add", "change"))

    def grant_impacts(self, *actions):
        self.grant(MaintenanceImpact, actions or ("view", "add", "change", "delete"))

    def see_sites(self, *slugs):
        self.grant(Site, ["view"], {"slug__in": list(slugs)} if slugs else None)

    def impact(self, site, level=None, note=None):
        spec = {"object_type": "dcim.site", "object_id": site.pk}
        if level:
            spec["level"] = level
        if note is not None:
            spec["note"] = note
        return spec


#
# Nested impacts on create and API relationships
#


class NestedImpactTest(MaintenanceIntegrationBase):
    def body(self, **extra):
        return {"name": "Upgrade", "starts_at": iso(soon(24)), "ends_at": iso(soon(26)), **extra}

    def test_create_with_impacts(self):
        self.grant_windows()
        self.grant_impacts()
        self.see_sites()
        response = self.api().post(
            reverse(WINDOWS),
            self.body(impacts=[self.impact(self.core), self.impact(self.edge, "degraded", "ring B")]),
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(
            sorted((i["object"]["display"], i["level"]["value"], i["note"]) for i in data["impacts"]),
            [("Core", "outage", ""), ("Edge", "degraded", "ring B")],
        )
        window = MaintenanceWindow.objects.get(pk=data["id"])
        self.assertEqual(window.impacts.count(), 2)
        self.assertEqual(window.created_by, self.user)
        self.assertTrue(
            ObjectChange.objects.filter(changed_object_type__model="maintenanceimpact", user=self.user).exists()
        )

    def test_hidden_target_refuses_whole_create(self):
        self.grant_windows()
        self.grant_impacts()
        self.see_sites("core")
        for target_id in (self.secret.pk, 999999):  # hidden and missing: same answer
            response = self.api().post(
                reverse(WINDOWS),
                self.body(impacts=[self.impact(self.core), {"object_type": "dcim.site", "object_id": target_id}]),
                format="json",
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["detail"], HIDDEN_TARGET)
        self.assertFalse(MaintenanceWindow.objects.exists())
        self.assertFalse(MaintenanceImpact.objects.exists())

    def test_impacts_need_add_impact_permission(self):
        self.grant_windows()
        self.grant(MaintenanceImpact, ["view"])
        self.see_sites()
        response = self.api().post(reverse(WINDOWS), self.body(impacts=[self.impact(self.core)]), format="json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "You need permission to add impacts.")
        self.assertFalse(MaintenanceWindow.objects.exists())

    def test_impact_constraints_are_enforced(self):
        self.grant_windows()
        self.grant(MaintenanceImpact, ["view", "add"], {"level": "degraded"})
        self.see_sites()
        response = self.api().post(reverse(WINDOWS), self.body(impacts=[self.impact(self.core)]), format="json")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(MaintenanceWindow.objects.exists())
        response = self.api().post(
            reverse(WINDOWS), self.body(impacts=[self.impact(self.core, "degraded")]), format="json"
        )
        self.assertEqual(response.status_code, 201)

    def test_duplicates_and_bad_types_rejected(self):
        self.grant_windows()
        self.grant_impacts()
        self.see_sites()
        response = self.api().post(
            reverse(WINDOWS), self.body(impacts=[self.impact(self.core), self.impact(self.core)]), format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["impacts"], ["An object is listed more than once."])
        response = self.api().post(
            reverse(WINDOWS), self.body(impacts=[{"object_type": "users.token", "object_id": 1}]), format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MaintenanceWindow.objects.exists())

    def test_impacts_not_accepted_on_update(self):
        self.grant_windows()
        self.grant_impacts()
        self.see_sites()
        window = MaintenanceWindow.objects.create(name="W", starts_at=soon(24), ends_at=soon(25))
        response = self.api().patch(
            reverse("plugins-api:netbox_planning-api:maintenancewindow-detail", args=[window.pk]),
            {"impacts": [self.impact(self.core)]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("impacts", response.json())

    def test_representation_lists_visible_impacts_and_tasks(self):
        self.grant_windows("view")
        self.grant(MaintenanceImpact, ["view"])
        self.see_sites("core")
        board = Board.objects.create(name="Ops", slug="ops")
        other = Board.objects.create(name="Other", slug="other")
        # Parent visibility (SECURITY_AND_PERMISSIONS 1.4); the Task constraint is what hides the other board's task.
        self.grant(Board, ["view"])
        self.grant(Task, ["view"], {"board__slug": "ops"})
        window = MaintenanceWindow.objects.create(name="W", starts_at=soon(24), ends_at=soon(25))
        for site in (self.core, self.secret):
            MaintenanceImpact.objects.create(window=window, object=site)
        Task.objects.create(board=board, status=board.statuses.first(), title="Visible", maintenance_window=window)
        Task.objects.create(board=other, status=other.statuses.first(), title="Hidden", maintenance_window=window)

        detail = (
            self.api().get(reverse("plugins-api:netbox_planning-api:maintenancewindow-detail", args=[window.pk])).json()
        )
        self.assertEqual([i["object"]["display"] for i in detail["impacts"]], ["Core"])
        self.assertEqual([t["display"] for t in detail["tasks"]], ["Visible"])
        self.assertEqual(detail["impact_count"], 1)
        listed = self.api().get(reverse(WINDOWS)).json()["results"][0]
        self.assertEqual([t["display"] for t in listed["tasks"]], ["Visible"])
        self.assertNotIn("impacts", listed)
        brief = self.api().get(reverse(WINDOWS), {"brief": 1}).json()["results"][0]
        self.assertNotIn("tasks", brief)


#
# Provider notice ingestion
#


class IngestBase(MaintenanceIntegrationBase):
    def setUp(self):
        super().setUp()
        self.grant_windows()
        self.grant_impacts()
        self.grant(Provider, ["view"])
        self.see_sites("core", "edge")

    def notice(self, **extra):
        return {
            "provider": "fibre-co",
            "external_ref": "FC-1001",
            "name": "Fibre Co splice",
            "status": "tentative",
            "starts_at": iso(soon(48)),
            "ends_at": iso(soon(52)),
            "raw_notification": "Dear customer, ...",
            **extra,
        }

    def ingest(self, body):
        return self.api().post(reverse(INGEST), body, format="json")


class IngestTest(IngestBase):
    def test_create_then_update_by_reference(self):
        response = self.ingest(self.notice(impacts=[self.impact(self.core)]))
        self.assertEqual(response.status_code, 201, response.content)
        pk = response.json()["id"]
        self.assertEqual(response.json()["provider"]["slug"], "fibre-co")
        self.assertEqual([i["object"]["display"] for i in response.json()["impacts"]], ["Core"])

        response = self.ingest(
            self.notice(provider=self.provider.pk, status="confirmed", impacts=[self.impact(self.edge, "degraded")])
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["id"], pk)
        self.assertEqual(response.json()["status"]["value"], "confirmed")
        window = MaintenanceWindow.objects.get()
        self.assertEqual(window.raw_notification, "Dear customer, ...")
        self.assertEqual([(i.object.name, i.level) for i in window.impacts.all()], [("Edge", "degraded")])  # replaced
        self.assertEqual(window.created_by, self.user)

    def test_without_impacts_keeps_impacts(self):
        self.ingest(self.notice(impacts=[self.impact(self.core)]))
        response = self.ingest(self.notice(status="confirmed"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MaintenanceImpact.objects.count(), 1)

    def test_level_and_note_updated_in_place(self):
        self.ingest(self.notice(impacts=[self.impact(self.core)]))
        impact_pk = MaintenanceImpact.objects.get().pk
        self.ingest(self.notice(impacts=[self.impact(self.core, "reduced_redundancy", "one path")]))
        impact = MaintenanceImpact.objects.get()
        self.assertEqual((impact.pk, impact.level, impact.note), (impact_pk, "reduced_redundancy", "one path"))

    def test_replace_keeps_impacts_the_user_cannot_see(self):
        window = MaintenanceWindow.objects.create(
            name="W", starts_at=soon(48), ends_at=soon(50), provider=self.provider, external_ref="FC-1001"
        )
        MaintenanceImpact.objects.create(window=window, object=self.secret)
        MaintenanceImpact.objects.create(window=window, object=self.core)
        response = self.ingest(self.notice(impacts=[self.impact(self.edge)]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            sorted(i.object.name for i in window.impacts.all()), ["Edge", "Secret site"]
        )  # Core removed, Secret kept
        self.assertEqual([i["object"]["display"] for i in response.json()["impacts"]], ["Edge"])

    def test_unknown_values_are_refused(self):
        cases = (
            ({"provider": "nobody"}, "provider", ["Unknown provider: nobody."]),
            ({"provider": None}, "provider", ["A provider notice needs its provider."]),
            ({"external_ref": " "}, "external_ref", ["A provider notice needs its reference."]),
            ({"status": "exploded"}, "status", None),
            ({"kind": "party"}, "kind", None),
        )
        for extra, field, message in cases:
            with self.subTest(field=field):
                response = self.ingest(self.notice(**extra))
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(field, response.json())
                if message:
                    self.assertEqual(response.json()[field], message)
        self.assertFalse(MaintenanceWindow.objects.exists())

    def test_hidden_target_rolls_back(self):
        response = self.ingest(self.notice(impacts=[self.impact(self.core), self.impact(self.secret)]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], HIDDEN_TARGET)
        self.assertFalse(MaintenanceWindow.objects.exists())
        self.assertFalse(MaintenanceImpact.objects.exists())

    def test_needs_add_and_change(self):
        from users.models import ObjectPermission

        ObjectPermission.objects.filter(name__startswith="netbox_planning.maintenancewindow").update(
            actions=["view", "add"]
        )
        response = self.ingest(self.notice())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(MaintenanceWindow.objects.exists())

    def test_existing_window_outside_change_constraint(self):
        MaintenanceWindow.objects.create(
            name="Locked",
            starts_at=soon(48),
            ends_at=soon(50),
            provider=self.provider,
            external_ref="FC-1001",
            description="locked",
        )
        from users.models import ObjectPermission

        perm = ObjectPermission.objects.get(name__startswith="netbox_planning.maintenancewindow")
        perm.constraints = {"description": ""}
        perm.save()
        response = self.ingest(self.notice(name="Changed"))
        # M7: the same answer as the unique constraint on create (no "exists but locked" oracle).
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"external_ref": ["This provider already has a window with this reference."]})
        self.assertEqual(MaintenanceWindow.objects.get().name, "Locked")

    def test_validation_messages_from_model(self):
        response = self.ingest(self.notice(ends_at=None))
        self.assertEqual(response.status_code, 400)
        self.assertIn("Maintenance windows require an end time.", str(response.json()))


#
# Affected objects on the create form
#


class AffectedObjectsFormTest(MaintenanceIntegrationBase):
    def form_data(self, **extra):
        return {
            "name": "Form window",
            "kind": "maintenance",
            "status": "confirmed",
            "starts_at": soon(24).strftime("%Y-%m-%d %H:%M:%S"),
            "ends_at": soon(26).strftime("%Y-%m-%d %H:%M:%S"),
            **extra,
        }

    def add_url(self):
        return reverse("plugins:netbox_planning:maintenancewindow_add")

    def test_create_with_affected_objects(self):
        self.grant_windows()
        self.grant_impacts()
        self.see_sites()
        response = self.client.post(
            self.add_url(),
            self.form_data(
                impact_object_type=self.site_type.pk,
                impact_objects=[self.core.pk, self.edge.pk],
                impact_level="degraded",
            ),
        )
        self.assertEqual(response.status_code, 302, response.content[:2000])
        window = MaintenanceWindow.objects.get(name="Form window")
        self.assertEqual(
            sorted((i.object.name, i.level) for i in window.impacts.all()), [("Core", "degraded"), ("Edge", "degraded")]
        )

    def test_type_choice_enables_object_selector(self):
        self.grant_windows()
        self.see_sites()
        page = self.client.get(self.add_url()).content.decode()
        self.assertIn('id="maintenance-affected"', page)
        self.assertRegex(page, r'<select[^>]*name="impact_objects"[^>]*disabled')
        page = self.client.get(self.add_url(), {"impact_object_type": self.site_type.pk}).content.decode()
        self.assertNotRegex(page, r'<select[^>]*name="impact_objects"[^>]*disabled')
        self.assertIn("/api/dcim/sites/", page)

    def test_edit_form_has_no_affected_objects(self):
        self.grant_windows()
        window = MaintenanceWindow.objects.create(name="W", starts_at=soon(24), ends_at=soon(25))
        page = self.client.get(reverse("plugins:netbox_planning:maintenancewindow_edit", args=[window.pk]))
        self.assertNotContains(page, "maintenance-affected")

    def test_hidden_object_refused_and_rolled_back(self):
        self.grant_windows()
        self.grant_impacts()
        self.see_sites("core")
        response = self.client.post(
            self.add_url(),
            self.form_data(impact_object_type=self.site_type.pk, impact_objects=[self.core.pk, self.secret.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MaintenanceWindow.objects.exists())

    def test_without_impact_permission_rolled_back(self):
        self.grant_windows()
        self.grant(MaintenanceImpact, ["view"])
        self.see_sites()
        response = self.client.post(
            self.add_url(), self.form_data(impact_object_type=self.site_type.pk, impact_objects=[self.core.pk])
        )
        self.assertContains(response, "You need permission to add impacts.")
        self.assertFalse(MaintenanceWindow.objects.exists())

    def test_create_without_affected_objects(self):
        self.grant_windows()
        response = self.client.post(self.add_url(), self.form_data())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(MaintenanceWindow.objects.get().impacts.count(), 0)


#
# Upcoming maintenance panel on object pages
#


class UpcomingPanelBase(MaintenanceIntegrationBase):
    def setUp(self):
        super().setUp()
        self.see_sites()
        self.grant(MaintenanceImpact, ["view"])

    def mw(self, name, start, end, **kw):
        window = MaintenanceWindow.objects.create(name=name, starts_at=start, ends_at=end, **kw)
        MaintenanceImpact.objects.create(window=window, object=self.core)
        return window

    def page(self, **headers):
        return self.client.get(self.core.get_absolute_url(), **headers).content.decode()


class UpcomingPanelTest(UpcomingPanelBase):
    def test_lists_open_upcoming_and_active_windows(self):
        self.grant(MaintenanceWindow, ["view"])
        self.mw("Next week", soon(24 * 7), soon(24 * 7 + 2))
        self.mw("Running", soon(-1), soon(1))
        self.mw("Over", soon(-5), soon(-4))
        self.mw("Cancelled", soon(3), soon(4), status="cancelled")
        other = MaintenanceWindow.objects.create(name="Elsewhere", starts_at=soon(2), ends_at=soon(3))
        MaintenanceImpact.objects.create(window=other, object=self.edge)
        page = self.page()
        self.assertIn('data-testid="upcoming-maintenance"', page)
        for name in ("Next week", "Running"):
            self.assertIn(name, page)
        for name in ("Over", "Cancelled", "Elsewhere"):
            self.assertNotIn(name, page)
        self.assertLess(page.index("Running"), page.index("Next week"))
        self.assertEqual(page.count('data-testid="active-now"'), 1)
        self.assertIn(f"object_type=dcim.site&amp;object_id={self.core.pk}&amp;open=true", page)

    def test_warning_from_conflict_service(self):
        self.grant(MaintenanceWindow, ["view"])
        self.mw("A", soon(10), soon(12))
        self.mw("B", soon(11), soon(13), kind="outage", status="reported")
        page = self.page()
        self.assertEqual(page.count('data-testid="upcoming-warning"'), 2)
        self.assertIn("Outage overlap with", page)

    def test_hidden_windows_and_no_permission(self):
        self.grant(MaintenanceWindow, ["view"], {"description": ""})
        self.mw("Visible", soon(10), soon(12))
        self.mw("Secret window", soon(10), soon(12), description="secret")
        page = self.page()
        self.assertIn("Visible", page)
        self.assertNotIn("Secret window", page)

    def test_no_panel_without_permission_or_windows(self):
        self.mw("Visible", soon(10), soon(12))
        self.assertNotIn("upcoming-maintenance", self.page())  # no view_maintenancewindow
        self.grant(MaintenanceWindow, ["view"])
        page = self.client.get(self.edge.get_absolute_url()).content.decode()
        self.assertNotIn("upcoming-maintenance", page)  # nothing scheduled

    def test_more_than_limit_and_turkish(self):
        self.grant(MaintenanceWindow, ["view"])
        for i in range(7):
            self.mw(f"W{i}", soon(10 + i), soon(11 + i))
        page = self.page(HTTP_ACCEPT_LANGUAGE="tr")
        self.assertIn("Yaklaşan bakım", page)
        self.assertEqual(page.count("data-window="), 5)
        self.assertIn("2 tane daha", page)


#
# Technical review regressions (M4 finalization)
#


class IngestRaceTest(IngestBase):
    """
    Two first notices for one reference can race: both look up the reference, find nothing and create. The unique
    constraint keeps one window; the loser must update it (200) instead of failing with a 400 duplicate or a 500.
    A test case has one connection, so the race is reproduced by hiding the winner from the first lookup.
    """

    def winner(self):
        return MaintenanceWindow.objects.create(
            name="Winner",
            starts_at=soon(48),
            ends_at=soon(52),
            provider=self.provider,
            external_ref="FC-1001",
            status="tentative",
        )

    def test_lost_race_detected_by_validation_becomes_update(self):
        from unittest import mock

        from netbox_planning.services import maintenance as service

        winner = self.winner()
        real = service.find_by_reference
        calls = []

        def stale_first(provider, external_ref):
            calls.append(external_ref)
            return None if len(calls) == 1 else real(provider, external_ref)

        with mock.patch.object(service, "find_by_reference", side_effect=stale_first):
            response = self.ingest(self.notice(status="confirmed", impacts=[self.impact(self.core)]))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["id"], winner.pk)
        self.assertEqual(MaintenanceWindow.objects.count(), 1)
        winner.refresh_from_db()
        self.assertEqual(winner.status, "confirmed")
        self.assertEqual(list(winner.impacts.values_list("object_id", flat=True)), [self.core.pk])

    def test_lost_race_at_insert_becomes_update(self):
        from unittest import mock

        from netbox_planning.services import maintenance as service

        winner = self.winner()
        real_find = service.find_by_reference
        real_validate = MaintenanceWindow.validate_constraints
        state = {"find": 0, "validate": 0}

        def stale_first(provider, external_ref):
            state["find"] += 1
            return None if state["find"] == 1 else real_find(provider, external_ref)

        def blind_first(instance, *args, **kwargs):
            # The winner commits between the loser's validation and its INSERT.
            state["validate"] += 1
            if state["validate"] == 1:
                return None
            return real_validate(instance, *args, **kwargs)

        with (
            mock.patch.object(service, "find_by_reference", side_effect=stale_first),
            mock.patch.object(MaintenanceWindow, "validate_constraints", blind_first),
        ):
            response = self.ingest(self.notice(status="confirmed"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["id"], winner.pk)
        self.assertEqual(MaintenanceWindow.objects.count(), 1)
        # The failed attempt left no change record behind.
        self.assertFalse(
            ObjectChange.objects.filter(changed_object_type__model="maintenancewindow", action="create").exists()
        )


class ReplaceImpactsHiddenRowTest(IngestBase):
    """A target the caller can view may carry an impact row the caller cannot view (impact constraints)."""

    def setUp(self):
        super().setUp()
        from users.models import ObjectPermission

        # Impacts are visible only at the outage level.
        ObjectPermission.objects.filter(name__startswith="netbox_planning.maintenanceimpact").update(
            constraints={"level": "outage"}
        )
        self.window = MaintenanceWindow.objects.create(
            name="Splice", starts_at=soon(48), ends_at=soon(52), provider=self.provider, external_ref="FC-1001"
        )
        self.hidden = MaintenanceImpact.objects.create(window=self.window, object=self.core, level="degraded")

    def test_hidden_row_is_kept_and_not_revealed(self):
        response = self.ingest(self.notice(impacts=[self.impact(self.core, level="outage"), self.impact(self.edge)]))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn("already exists", response.content.decode())
        # The hidden impact is untouched; the visible request added only the new target.
        self.hidden.refresh_from_db()
        self.assertEqual(self.hidden.level, "degraded")
        self.assertEqual(
            sorted(self.window.impacts.values_list("object_id", flat=True)), sorted([self.core.pk, self.edge.pk])
        )
        self.assertEqual([i["object_id"] for i in response.json()["impacts"]], [self.edge.pk])


class UpcomingPanelScalingTest(UpcomingPanelBase):
    """The panel's queries do not grow with the number of windows, and an object's history is not loaded."""

    def render_panel(self):
        from unittest import mock

        from django.db import connection
        from django.test import RequestFactory
        from django.test.utils import CaptureQueriesContext
        from users.models import User

        from netbox_planning.template_content import UpcomingMaintenancePanel

        request = RequestFactory().get("/")
        request.user = User.objects.get(pk=self.user.pk)  # fresh permission cache for every measurement
        loaded = []
        real = MaintenanceImpact.from_db.__func__

        def counting(cls, *args, **kwargs):
            loaded.append(1)
            return real(cls, *args, **kwargs)

        with (
            mock.patch.object(MaintenanceImpact, "from_db", classmethod(counting)),
            CaptureQueriesContext(connection) as queries,
        ):
            html = UpcomingMaintenancePanel({"object": self.core, "request": request}).right_page()
        return len(queries), len(loaded), html

    def test_queries_constant_and_history_not_loaded(self):
        self.grant(MaintenanceWindow, ["view"])
        self.mw("First", soon(10), soon(12))
        small, _, html = self.render_panel()
        self.assertEqual(html.count("data-window="), 1)

        for i in range(8):  # more than the panel shows, overlapping (warnings computed)
            self.mw(f"Next {i}", soon(11 + i), soon(13 + i), kind="outage" if i % 2 else "maintenance")
        for i in range(40):  # ended: history
            self.mw(f"Old {i}", soon(-500 - i), soon(-499 - i))
        large, loaded, html = self.render_panel()
        self.assertEqual(html.count("data-window="), 5)
        self.assertEqual(large, small)
        self.assertLess(loaded, 40)  # only the shown windows' impacts and their overlaps


class CalendarFeedScalingTest(MaintenanceIntegrationBase):
    """The calendar feed's queries do not grow with windows, impacts and their warnings."""

    FEED = "plugins-api:netbox_planning-api:calendar"
    PARAMS = {"start": "2026-03-01", "end": "2026-04-01"}

    def setUp(self):
        super().setUp()
        self.grant(MaintenanceWindow, ["view"])
        self.grant(MaintenanceImpact, ["view"])
        self.grant(Task, ["view"])
        self.see_sites()
        self.board = Board.objects.create(name="Ops", slug="ops")
        self.add(0, [self.core])

    def add(self, i, targets, **kw):
        start = datetime.datetime(2026, 3, 10, 8, tzinfo=datetime.UTC) + datetime.timedelta(hours=i)
        window = MaintenanceWindow.objects.create(
            name=f"W{i}", starts_at=start, ends_at=start + datetime.timedelta(hours=3), change_freeze=bool(i % 3), **kw
        )
        for target in targets:
            MaintenanceImpact.objects.create(window=window, object=target)
        Task.objects.create(
            board=self.board,
            status=self.board.statuses.first(),
            title=f"T{i}",
            due_date=datetime.date(2026, 3, 10),
            maintenance_window=window,
        )

    def measure(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        client = self.api()
        with CaptureQueriesContext(connection) as queries:
            data = client.get(reverse(self.FEED), self.PARAMS).json()
        return len(queries), data

    def test_queries_constant(self):
        small, data = self.measure()
        self.assertEqual(len(data["maintenance"]), 1)
        for i in range(1, 25):  # overlapping windows, outages and freezes: many warnings
            self.add(i, [self.core, self.edge], **({"kind": "outage", "status": "reported"} if i % 2 else {}))
        large, data = self.measure()
        self.assertEqual(len(data["maintenance"]), 25)
        self.assertTrue(sum(len(m["warnings"]) for m in data["maintenance"]) > 25)
        self.assertEqual(large, small)
