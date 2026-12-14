"""
M2 object integration: linking several objects at once (service, REST ``link``, the multi-select form, the task
form's pre-linked object), the REST ``upsert`` action, task filters by linked object and reference, and the
cleanup of links when the linked object is deleted. All link writes go through services.linking, so the
permission cases are tested on every entry point.
"""

from core.models import ObjectChange, ObjectType
from dcim.models import Device, DeviceRole, DeviceType, Interface, Manufacturer, Site
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.test import override_settings
from django.urls import reverse
from extras.models import JournalEntry
from rest_framework.test import APIClient
from tenancy.models import Tenant
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token, User
from utilities.testing import TestCase

from netbox_planning.models import Board, Task, TaskObject, TaskReference, TaskStatus
from netbox_planning.services import linking

P = "plugins:netbox_planning"
API = "plugins-api:netbox_planning-api"
ACME = {"board__tenant__slug": "acme"}
CANNOT_LINK = "You do not have permission to view this object, so it cannot be linked."


def url(name, *args):
    return reverse(f"{P}:{name}", args=args)


def api_url(name, *args):
    return reverse(f"{API}:{name}", args=args)


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class M2Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        acme = Tenant.objects.create(name="Acme", slug="acme")
        globex = Tenant.objects.create(name="Globex", slug="globex")
        cls.board = Board.objects.create(name="Acme NOC", slug="acme-noc", tenant=acme)
        cls.other_board = Board.objects.create(name="Globex NOC", slug="globex-noc", tenant=globex)
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.get(name="Done")
        cls.task = Task.objects.create(board=cls.board, status=cls.todo, title="Patch core")
        cls.other_task = Task.objects.create(
            board=cls.other_board, status=cls.other_board.statuses.get(name="To do"), title="Globex secret"
        )
        cls.core = Site.objects.create(name="Core", slug="core")
        cls.edge = Site.objects.create(name="Edge", slug="edge")
        cls.secret = Site.objects.create(name="Secret site", slug="secret")
        cls.site_type = ContentType.objects.get_for_model(Site)

    def grant(self, model, actions, constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)} {constraints}",
            actions=list(actions),
            constraints=constraints,
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)
        return perm

    def api(self, write=True):
        token = Token.objects.create(user=self.user, write_enabled=write)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        return client

    def linker(self, task_constraints=ACME):
        """Change tasks of Acme, add/view links and references, view the Core and Edge sites."""
        self.grant(Board, ["view"])
        self.grant(TaskStatus, ["view"])
        self.grant(Task, ["view", "add", "change"], task_constraints)
        self.grant(TaskObject, ["view", "add"])
        self.grant(TaskReference, ["view", "add"])
        self.grant(Site, ["view"], {"slug__in": ["core", "edge"]})

    def revoke(self, model):
        ObjectPermission.objects.filter(object_types=ObjectType.objects.get_for_model(model)).delete()
        self.user.__dict__.pop("_object_perm_cache", None)  # NetBox caches object permissions on the user

    def spec(self, site, note=""):
        return linking.LinkSpec(object_type=self.site_type, object_id=site.pk, note=note)

    def linked(self, task=None):
        return set(TaskObject.objects.filter(task=task or self.task).values_list("object_id", flat=True))


#
# Service
#


class LinkServiceTest(M2Base):
    def test_links_several_objects(self):
        self.linker()
        result = linking.link_objects(self.user, self.task, [self.spec(self.core, "a"), self.spec(self.edge)])
        self.assertEqual(len(result.created), 2)
        self.assertEqual(result.existing, [])
        self.assertEqual(self.linked(), {self.core.pk, self.edge.pk})
        self.assertEqual(TaskObject.objects.get(object_id=self.core.pk).note, "a")

    def test_existing_links_are_kept_and_reported(self):
        self.linker()
        linking.link_objects(self.user, self.task, [self.spec(self.core, "first")])
        result = linking.link_objects(self.user, self.task, [self.spec(self.core, "second"), self.spec(self.edge)])
        self.assertEqual([link.object_id for link in result.existing], [self.core.pk])
        self.assertEqual([link.object_id for link in result.created], [self.edge.pk])
        self.assertEqual(TaskObject.objects.get(object_id=self.core.pk).note, "first")
        self.assertEqual(TaskObject.objects.filter(task=self.task).count(), 2)

    def test_duplicates_in_one_request_count_once(self):
        self.linker()
        result = linking.link_objects(self.user, self.task, [self.spec(self.core), self.spec(self.core)])
        self.assertEqual(len(result.created), 1)

    def test_hidden_or_missing_target_refuses_everything(self):
        self.linker()
        for target_id in (self.secret.pk, 999999):
            spec = linking.LinkSpec(object_type=self.site_type, object_id=target_id)
            with self.assertRaisesMessage(PermissionDenied, CANNOT_LINK):
                linking.link_objects(self.user, self.task, [self.spec(self.core), spec])
        self.assertEqual(self.linked(), set())

    def test_unlinkable_type_refused(self):
        self.linker()
        user_type = ContentType.objects.get_for_model(User)
        with self.assertRaises(ValidationError):
            linking.link_objects(self.user, self.task, [linking.LinkSpec(object_type=user_type, object_id=1)])

    def test_needs_change_on_task_and_add_on_links(self):
        self.linker()
        with self.assertRaises(PermissionDenied):  # Globex task: outside the change constraint
            linking.link_objects(self.user, self.other_task, [self.spec(self.core)])
        self.revoke(TaskObject)
        self.grant(TaskObject, ["view"])
        with self.assertRaises(PermissionDenied):
            linking.link_objects(self.user, self.task, [self.spec(self.core)])
        self.assertEqual(self.linked(), set())

    def test_add_constraint_on_links_rolls_back(self):
        self.grant(Board, ["view"])
        self.grant(Task, ["view", "change"])
        self.grant(TaskObject, ["view", "add"], {"task__board__tenant__slug": "acme"})
        self.grant(Site, ["view"])
        with self.assertRaises(PermissionDenied):
            linking.link_objects(self.user, self.other_task, [self.spec(self.core)])
        self.assertEqual(self.linked(self.other_task), set())

    def test_too_many_items_refused(self):
        self.linker()
        with self.assertRaises(ValidationError):
            linking.link_objects(self.user, self.task, [self.spec(self.core)] * (linking.MAX_ITEMS + 1))

    def test_references_are_normalised_and_idempotent(self):
        self.linker()
        first = linking.add_references(
            self.user,
            self.task,
            [linking.ReferenceSpec("cve", " cve-2026-1234 "), linking.ReferenceSpec("ticket", "INC-1")],
        )
        self.assertEqual(sorted(r.identifier for r in first.created), ["CVE-2026-1234", "INC-1"])
        again = linking.add_references(self.user, self.task, [linking.ReferenceSpec("cve", "CVE-2026-1234")])
        self.assertEqual(again.created, [])
        self.assertEqual(TaskReference.objects.filter(task=self.task).count(), 2)


#
# REST: link
#


class LinkAPITest(M2Base):
    def post(self, objects, task=None, client=None):
        return (client or self.api()).post(
            api_url("task-link", (task or self.task).pk), {"objects": objects}, format="json"
        )

    def site(self, site, **extra):
        return {"object_type": "dcim.site", "object_id": site.pk, **extra}

    def test_link_several_objects(self):
        self.linker()
        response = self.post([self.site(self.core, note="primary"), self.site(self.edge)])
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual((data["created"], data["skipped"]), (2, 0))
        self.assertEqual([link["object"]["display"] for link in data["links"]], ["Core", "Edge"])
        self.assertEqual(data["links"][0]["note"], "primary")
        self.assertEqual(
            ObjectChange.objects.filter(changed_object_type__model="taskobject", user=self.user).count(), 2
        )

    def test_idempotent(self):
        self.linker()
        self.post([self.site(self.core)])
        data = self.post([self.site(self.edge), self.site(self.core)]).json()
        self.assertEqual((data["created"], data["skipped"]), (1, 1))
        # Request order, new and existing links alike.
        self.assertEqual([link["object_id"] for link in data["links"]], [self.edge.pk, self.core.pk])
        self.assertEqual(self.linked(), {self.core.pk, self.edge.pk})

    def test_hidden_object_refuses_all(self):
        self.linker()
        for target in (self.secret.pk, 999999):
            response = self.post([self.site(self.core), {"object_type": "dcim.site", "object_id": target}])
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["detail"], CANNOT_LINK)
        self.assertEqual(self.linked(), set())

    def test_validation_errors(self):
        self.linker()
        for objects in ([], [{"object_type": "users.user", "object_id": 1}], [{"object_type": "dcim.site"}]):
            response = self.post(objects)
            self.assertEqual(response.status_code, 400, (objects, response.content))
        self.assertEqual(self.linked(), set())

    def test_hidden_task_404_unchangeable_task_403(self):
        self.linker()
        self.assertEqual(self.post([self.site(self.core)], task=self.other_task).status_code, 404)
        self.grant(Task, ["view"])  # now visible, still not changeable
        response = self.post([self.site(self.core)], task=self.other_task)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.linked(self.other_task), set())

    def test_permission_class_and_read_only_token(self):
        self.linker()
        self.assertEqual(self.post([self.site(self.core)], client=self.api(write=False)).status_code, 403)
        self.revoke(TaskObject)
        self.grant(TaskObject, ["view"])
        self.assertEqual(self.post([self.site(self.core)]).status_code, 403)
        self.assertEqual(self.linked(), set())

    def test_anonymous_refused(self):
        self.assertIn(
            APIClient().post(api_url("task-link", self.task.pk), {"objects": []}, format="json").status_code,
            (401, 403),
        )


#
# REST: upsert
#


class UpsertAPITest(M2Base):
    def upsert(self, client=None, **body):
        data = {"source": "netbox_vulnerabilities", "external_id": "finding:1", **body}
        return (client or self.api()).post(api_url("task-upsert"), data, format="json")

    def test_create_then_update(self):
        self.linker()
        response = self.upsert(
            board=self.board.pk,
            title="Patch CVE-2026-1234",
            priority="high",
            object_links=[{"object_type": "dcim.site", "object_id": self.core.pk}],
            references=[{"scheme": "cve", "identifier": "cve-2026-1234", "link": "https://example.invalid/cve"}],
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        task = Task.objects.get(pk=data["id"])
        self.assertEqual(task.status, self.todo)  # first unstarted column
        self.assertEqual(task.created_by, self.user)
        self.assertEqual([link["object_id"] for link in data["object_links"]], [self.core.pk])
        self.assertEqual([ref["identifier"] for ref in data["references"]], ["CVE-2026-1234"])

        again = self.upsert(
            title="Patch CVE-2026-1234 (14 devices)",
            object_links=[{"object_type": "dcim.site", "object_id": self.edge.pk}],
            references=[{"scheme": "cve", "identifier": "CVE-2026-1234"}],
        )
        self.assertEqual(again.status_code, 200, again.content)
        data = again.json()
        self.assertEqual(data["id"], task.pk)
        self.assertEqual(data["title"], "Patch CVE-2026-1234 (14 devices)")
        self.assertEqual(data["priority"]["value"], "high")  # not given: kept
        self.assertEqual(sorted(link["object_id"] for link in data["object_links"]), [self.core.pk, self.edge.pk])
        self.assertEqual(len(data["references"]), 1)
        self.assertEqual(Task.objects.filter(source="netbox_vulnerabilities").count(), 1)

    def test_needs_source_and_external_id(self):
        self.linker()
        response = self.api().post(api_url("task-upsert"), {"board": self.board.pk, "title": "x"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()), {"source", "external_id"})

    def test_invalid_link_rolls_back_the_task(self):
        self.linker()
        response = self.upsert(
            board=self.board.pk,
            title="x",
            object_links=[{"object_type": "dcim.site", "object_id": self.secret.pk}],
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Task.objects.filter(source="netbox_vulnerabilities").exists())

    def test_hidden_board_and_add_constraint(self):
        self.linker()
        response = self.upsert(board=self.other_board.pk, title="x")  # board visible, task outside constraint
        self.assertEqual(response.status_code, 403)
        self.revoke(Board)
        self.grant(Board, ["view"], {"slug": "acme-noc"})
        self.assertEqual(self.upsert(board=self.other_board.pk, title="x").status_code, 400)
        self.assertFalse(Task.objects.filter(source="netbox_vulnerabilities").exists())

    def test_existing_task_outside_change_constraint(self):
        self.linker()
        Task.objects.create(
            board=self.other_board,
            status=self.other_board.statuses.first(),
            title="Theirs",
            source="netbox_vulnerabilities",
            external_id="finding:1",
        )
        response = self.upsert(title="Mine now")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Task.objects.get(source="netbox_vulnerabilities").title, "Theirs")

    def test_permissions_and_tokens(self):
        self.linker()
        self.assertEqual(self.upsert(client=self.api(write=False), board=self.board.pk, title="x").status_code, 403)
        self.revoke(Task)
        self.grant(Task, ["view", "add"])  # no change
        self.assertEqual(self.upsert(board=self.board.pk, title="x").status_code, 403)
        self.assertFalse(Task.objects.filter(source="netbox_vulnerabilities").exists())

    def test_takes_the_advisory_lock(self):
        from unittest import mock

        from netbox_planning.api import views

        self.linker()
        with mock.patch.object(views, "lock_source_key", wraps=views.lock_source_key) as lock:
            self.upsert(board=self.board.pk, title="x")
        lock.assert_called_once_with("netbox_vulnerabilities", "finding:1")


class TaskDetailFieldsTest(M2Base):
    def setUp(self):
        super().setUp()
        self.linker()
        TaskObject.objects.create(task=self.task, object=self.core)
        TaskObject.objects.create(task=self.task, object=self.secret)  # hidden target
        TaskReference.objects.create(task=self.task, scheme="cve", identifier="CVE-2026-0001")

    def test_detail_lists_visible_links_and_references(self):
        data = self.api().get(api_url("task-detail", self.task.pk)).json()
        self.assertEqual([link["object_id"] for link in data["object_links"]], [self.core.pk])
        self.assertEqual([ref["identifier"] for ref in data["references"]], ["CVE-2026-0001"])

    def test_list_and_brief_omit_them(self):
        row = self.api().get(api_url("task-list")).json()["results"][0]
        self.assertNotIn("object_links", row)
        brief = self.api().get(api_url("task-detail", self.task.pk) + "?brief=true").json()
        self.assertNotIn("object_links", brief)
        self.assertNotIn("references", brief)

    def test_references_need_view_permission(self):
        self.revoke(TaskReference)
        data = self.api().get(api_url("task-detail", self.task.pk)).json()
        self.assertEqual(data["references"], [])


#
# Filters
#


class TaskFilterTest(M2Base):
    def setUp(self):
        super().setUp()
        self.grant(Board, ["view"])
        self.grant(Task, ["view"])
        self.grant(TaskObject, ["view"])
        self.grant(TaskReference, ["view"], {"scheme": "cve"})
        self.grant(Site, ["view"], {"slug__in": ["core", "edge"]})
        TaskObject.objects.create(task=self.task, object=self.core)
        TaskObject.objects.create(task=self.other_task, object=self.secret)
        TaskReference.objects.create(task=self.task, scheme="cve", identifier="CVE-2026-1234")
        TaskReference.objects.create(task=self.other_task, scheme="ticket", identifier="INC-7")

    def titles(self, query):
        response = self.api().get(api_url("task-list") + "?" + query)
        self.assertEqual(response.status_code, 200, response.content)
        return sorted(row["title"] for row in response.json()["results"])

    def test_linked_object(self):
        self.assertEqual(self.titles(f"object_type=dcim.site&object_id={self.core.pk}"), ["Patch core"])
        self.assertEqual(self.titles("object_type=dcim.site"), ["Patch core"])
        # The hidden site's link does not count: no confirmation that it is linked.
        self.assertEqual(self.titles(f"object_type=dcim.site&object_id={self.secret.pk}"), [])
        self.assertEqual(self.titles("object_type=nonsense&object_id=1"), [])

    def test_reference(self):
        self.assertEqual(self.titles("reference=cve-2026-1234"), ["Patch core"])
        self.assertEqual(self.titles("reference_scheme=cve"), ["Patch core"])
        self.assertEqual(self.titles("reference=INC-7"), [])  # reference not visible

    def test_source_and_external_id(self):
        Task.objects.filter(pk=self.task.pk).update(source="vuln", external_id="f-1")
        self.assertEqual(self.titles("source=vuln"), ["Patch core"])
        self.assertEqual(self.titles("external_id=f-1"), ["Patch core"])

    def test_ui_list_uses_the_same_rules(self):
        response = self.client.get(url("task_list") + f"?object_type=dcim.site&object_id={self.secret.pk}")
        self.assertEqual(list(response.context["table"].data), [])


#
# UI: multi-select link form and Add task with a pre-linked object
#


class LinkFormTest(M2Base):
    def post(self, objects, task=None, **extra):
        data = {"task": (task or self.task).pk, "object_type": self.site_type.pk, "objects": objects, **extra}
        return self.client.post(url("taskobject_add"), data)

    def test_type_switch_enables_objects(self):
        self.linker()
        page = self.client.get(url("taskobject_add") + f"?task={self.task.pk}")
        self.assertTrue(page.context["form"].fields["objects"].disabled)
        page = self.client.get(url("taskobject_add") + f"?task={self.task.pk}&object_type={self.site_type.pk}")
        self.assertFalse(page.context["form"].fields["objects"].disabled)

    def test_links_several_and_returns_to_task(self):
        self.linker()
        response = self.post([self.core.pk, self.edge.pk], note="ring A")
        self.assertEqual(response.status_code, 302, response.context["form"].errors if response.context else "")
        self.assertEqual(response.url, self.task.get_absolute_url())
        self.assertEqual(self.linked(), {self.core.pk, self.edge.pk})
        self.assertEqual(set(TaskObject.objects.values_list("note", flat=True)), {"ring A"})

    def test_existing_link_kept(self):
        self.linker()
        TaskObject.objects.create(task=self.task, object=self.core, note="keep")
        self.assertEqual(self.post([self.core.pk, self.edge.pk]).status_code, 302)
        self.assertEqual(TaskObject.objects.get(object_id=self.core.pk).note, "keep")
        self.assertEqual(self.linked(), {self.core.pk, self.edge.pk})

    def test_hidden_object_refuses_all(self):
        self.linker()
        response = self.post([self.core.pk, self.secret.pk])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.linked(), set())

    def test_needs_change_on_task(self):
        self.linker()
        self.grant(Task, ["view"])
        self.assertEqual(self.post([self.core.pk], task=self.other_task).status_code, 200)
        self.assertEqual(self.linked(self.other_task), set())

    def test_needs_objects(self):
        self.linker()
        self.assertEqual(self.post([]).status_code, 200)

    def test_edit_still_changes_only_the_note(self):
        self.linker()
        self.grant(TaskObject, ["change"])
        link = TaskObject.objects.create(task=self.task, object=self.core)
        response = self.client.post(url("taskobject_edit", link.pk), {"task": self.task.pk, "note": "new"})
        self.assertEqual(response.status_code, 302, response.context["form"].errors if response.context else "")
        link.refresh_from_db()
        self.assertEqual((link.note, link.object_id), ("new", self.core.pk))


class AddTaskFromObjectTest(M2Base):
    def params(self, site):
        return {"link_object_type": self.site_type.pk, "link_object_id": site.pk}

    def body(self, site):
        return {"board": self.board.pk, "status": self.todo.pk, "title": "From the site", "priority": "none"} | (
            self.params(site)
        )

    def test_form_shows_the_object(self):
        self.linker()
        page = self.client.get(url("task_add"), self.params(self.core))
        self.assertContains(page, "Core")
        self.assertIn("link_object", page.context["form"].fields)

    def test_creates_task_and_link(self):
        self.linker()
        response = self.client.post(url("task_add"), self.body(self.core))
        self.assertEqual(response.status_code, 302, response.context["form"].errors if response.context else "")
        task = Task.objects.get(title="From the site")
        self.assertEqual(self.linked(task), {self.core.pk})

    def test_hidden_or_missing_object_refused(self):
        self.linker()
        for site_id in (self.secret.pk, 999999):
            body = self.body(self.core) | {"link_object_id": site_id}
            self.assertEqual(self.client.post(url("task_add"), body).status_code, 200)
        self.assertFalse(Task.objects.filter(title="From the site").exists())

    def test_needs_link_permission(self):
        self.linker()
        self.revoke(TaskObject)
        self.assertEqual(self.client.post(url("task_add"), self.body(self.core)).status_code, 200)
        self.assertFalse(Task.objects.filter(title="From the site").exists())

    def test_plain_add_unchanged(self):
        self.linker()
        body = {"board": self.board.pk, "status": self.todo.pk, "title": "Plain", "priority": "none"}
        self.assertEqual(self.client.post(url("task_add"), body).status_code, 302)
        self.assertFalse(TaskObject.objects.filter(task__title="Plain").exists())


#
# Linked-object deletion
#


class LinkedObjectDeletionTest(M2Base):
    def setUp(self):
        super().setUp()
        self.link_core = TaskObject.objects.create(task=self.task, object=self.core)
        self.link_edge = TaskObject.objects.create(task=self.task, object=self.edge)
        self.reference = TaskReference.objects.create(task=self.task, scheme="ticket", identifier="INC-1")
        self.ids = {"core": self.core.pk, "edge": self.edge.pk}

    def assert_cleaned(self, removed=(), kept=()):
        self.assertTrue(Task.objects.filter(pk=self.task.pk).exists())
        self.assertTrue(TaskReference.objects.filter(pk=self.reference.pk).exists())
        for site in removed:  # Django clears pk on delete: use the ids saved in setUp
            self.assertFalse(TaskObject.objects.filter(object_type=self.site_type, object_id=self.ids[site]).exists())
        for site in kept:
            self.assertTrue(TaskObject.objects.filter(object_type=self.site_type, object_id=self.ids[site]).exists())

    def test_ui_delete(self):
        self.add_permissions("dcim.view_site", "dcim.delete_site")
        response = self.client.post(reverse("dcim:site_delete", args=[self.core.pk]), {"confirm": True})
        self.assertEqual(response.status_code, 302)
        self.assert_cleaned(removed=["core"], kept=["edge"])
        journal = JournalEntry.objects.get(assigned_object_id=self.task.pk)
        self.assertEqual(journal.comments, "A linked object was deleted, so its link was removed.")
        self.assertNotIn("Core", journal.comments)
        change = ObjectChange.objects.get(changed_object_type__model="taskobject", changed_object_id=self.link_core.pk)
        self.assertEqual((change.action, change.user), ("delete", self.user))

    def test_api_delete_and_bulk_delete(self):
        self.add_permissions("dcim.view_site", "dcim.delete_site")
        client = self.api()
        self.assertEqual(client.delete(reverse("dcim-api:site-detail", args=[self.core.pk])).status_code, 204)
        self.assert_cleaned(removed=["core"], kept=["edge"])
        response = client.delete(reverse("dcim-api:site-list"), [{"id": self.edge.pk}], format="json")
        self.assertEqual(response.status_code, 204)
        self.assert_cleaned(removed=["core", "edge"])
        self.assertEqual(JournalEntry.objects.filter(assigned_object_id=self.task.pk).count(), 2)

    def test_ui_bulk_delete(self):
        self.add_permissions("dcim.view_site", "dcim.delete_site")
        response = self.client.post(
            reverse("dcim:site_bulk_delete"), {"pk": [self.core.pk, self.edge.pk], "confirm": True, "_confirm": True}
        )
        self.assertEqual(response.status_code, 302)
        self.assert_cleaned(removed=["core", "edge"])

    def test_cascade(self):
        manufacturer = Manufacturer.objects.create(name="M", slug="m")
        device_type = DeviceType.objects.create(manufacturer=manufacturer, model="T", slug="t")
        role = DeviceRole.objects.create(name="R", slug="r")
        device = Device.objects.create(name="sw1", site=self.secret, device_type=device_type, role=role)
        interface = Interface.objects.create(device=device, name="eth0", type="1000base-t")
        TaskObject.objects.create(task=self.task, object=interface)
        interface_id = interface.pk
        device.delete()  # cascades to the interface
        self.assertFalse(TaskObject.objects.filter(object_id=interface_id, object_type__model="interface").exists())
        self.assert_cleaned(kept=["core", "edge"])

    def test_rollback_keeps_links(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.core.delete()
            raise RuntimeError
        self.assert_cleaned(kept=["core", "edge"])
        self.assertFalse(JournalEntry.objects.filter(assigned_object_id=self.task.pk).exists())

    def test_unrelated_deletes_untouched(self):
        Tenant.objects.create(name="Spare", slug="spare").delete()
        self.assert_cleaned(kept=["core", "edge"])


class FirstLinkOfATypeTest(M2Base):
    """Regression: the first link to a type used to fail the post-save permission check of NetBox's edit views."""

    def test_first_link_via_ui_and_rest(self):
        self.linker()
        response = self.client.post(
            url("taskobject_add"), {"task": self.task.pk, "object_type": self.site_type.pk, "objects": [self.core.pk]}
        )
        self.assertEqual(response.status_code, 302)
        TaskObject.objects.all().delete()
        response = self.api().post(
            api_url("taskobject-list"),
            {"task": self.task.pk, "object_type": "dcim.site", "object_id": self.edge.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)

    def test_add_still_needs_visible_target_and_constraints(self):
        self.linker()
        response = self.api().post(
            api_url("taskobject-list"),
            {"task": self.task.pk, "object_type": "dcim.site", "object_id": self.secret.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.revoke(Task)
        self.revoke(TaskObject)
        self.grant(Task, ["view", "change"])
        self.grant(TaskObject, ["view", "add"], {"task__board__slug": "acme-noc"})
        response = self.api().post(
            api_url("taskobject-list"),
            {"task": self.other_task.pk, "object_type": "dcim.site", "object_id": self.core.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TaskObject.objects.exists())
