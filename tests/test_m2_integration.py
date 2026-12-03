"""
The versioned Python integration API (netbox_planning.integration, API_SPECIFICATION.md section 9): explicit actor,
idempotency by (source, external_id), partial updates, permissions and constraints, change logging, and
concurrency (real threads and connections, so a TransactionTestCase).
"""

import threading

from core.models import ObjectChange, ObjectType
from dcim.models import Site
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings
from tenancy.models import Tenant
from users.models import ObjectPermission, User
from utilities.testing import TestCase

from netbox_planning import integration
from netbox_planning.models import Board, Task, TaskObject, TaskReference, TaskStatus

SOURCE = "netbox_vulnerabilities"


def grant(user, model, actions, constraints=None):
    perm = ObjectPermission.objects.create(
        name=f"{user.username} {model._meta.label_lower} {'/'.join(actions)} {constraints}",
        actions=list(actions),
        constraints=constraints,
    )
    perm.object_types.add(ObjectType.objects.get_for_model(model))
    perm.users.add(user)


def integrator(user, task_constraints=None):
    grant(user, Board, ["view"])
    grant(user, TaskStatus, ["view"])
    grant(user, Task, ["view", "add", "change"], task_constraints)
    grant(user, TaskObject, ["view", "add"])
    grant(user, TaskReference, ["view", "add"])
    grant(user, Site, ["view"], {"slug__in": ["core", "edge"]})


@override_settings(EXEMPT_VIEW_PERMISSIONS=[])
class IntegrationAPITest(TestCase):
    @classmethod
    def setUpTestData(cls):
        acme = Tenant.objects.create(name="Acme", slug="acme")
        cls.board = Board.objects.create(name="Acme NOC", slug="acme-noc", tenant=acme)
        cls.other_board = Board.objects.create(name="Globex NOC", slug="globex-noc")
        cls.core = Site.objects.create(name="Core", slug="core")
        cls.edge = Site.objects.create(name="Edge", slug="edge")
        cls.secret = Site.objects.create(name="Secret site", slug="secret")

    def setUp(self):
        super().setUp()
        integrator(self.user, {"board__slug": "acme-noc"})

    def ensure(self, external_id="finding:1", **kwargs):
        kwargs = {"board": "acme-noc", "title": "Patch CVE-2026-1234", "user": self.user} | kwargs
        return integration.ensure_task(source=SOURCE, external_id=external_id, **kwargs)

    def test_version(self):
        self.assertEqual(integration.API_VERSION, "1.0")

    def test_actor_is_required(self):
        inactive = User.objects.create_user(username="gone", is_active=False)
        for user in (None, AnonymousUser(), inactive):
            with self.assertRaises(PermissionDenied):
                self.ensure(user=user)
            with self.assertRaises(PermissionDenied):
                integration.find_tasks(user=user)
        self.assertFalse(Task.objects.exists())

    def test_create_is_idempotent_and_change_logged(self):
        grant(self.user, User, ["view"])  # assignees must be users the caller may view
        task, created = self.ensure(defaults={"priority": "high", "assignees": [self.user.pk]})
        self.assertTrue(created)
        self.assertEqual((task.board, task.status.name, task.priority), (self.board, "To do", "high"))
        self.assertEqual(task.created_by, self.user)
        self.assertEqual(list(task.assignees.all()), [self.user])
        change = ObjectChange.objects.get(changed_object_type__model="task", changed_object_id=task.pk)
        self.assertEqual((change.action, change.user), ("create", self.user))
        self.assertIsNotNone(change.request_id)

        again, created = self.ensure(title="Ignored without update")
        self.assertEqual((again.pk, created, again.title), (task.pk, False, "Patch CVE-2026-1234"))
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(ObjectChange.objects.filter(changed_object_type__model="task").count(), 1)

    def test_partial_update(self):
        task, _ = self.ensure(defaults={"priority": "high", "description": "first"})
        updated, created = self.ensure(
            title="Patch CVE-2026-1234 (14 devices)", update=True, defaults={"description": "second"}, board=None
        )
        self.assertFalse(created)
        updated.refresh_from_db()
        self.assertEqual(
            (updated.title, updated.description, updated.priority, updated.board),
            ("Patch CVE-2026-1234 (14 devices)", "second", "high", self.board),
        )
        change = ObjectChange.objects.filter(changed_object_id=task.pk, action="update").get()
        self.assertEqual(change.user, self.user)
        self.assertEqual(change.prechange_data["title"], "Patch CVE-2026-1234")

    def test_validation(self):
        for kwargs, field in (
            ({"external_id": ""}, "external_id"),
            ({"external_id": "x" * 201}, "external_id"),
            ({"board": "globex-noc-missing"}, "board"),
            ({"defaults": {"status": 999999}}, "status"),
        ):
            with self.assertRaises(ValidationError) as caught:
                self.ensure(**kwargs)
            self.assertIn(field, caught.exception.message_dict, kwargs)
        with self.assertRaises(ValidationError):
            self.ensure(defaults={"board": self.other_board.pk})  # unknown key
        self.assertFalse(Task.objects.exists())

    def test_permissions(self):
        with self.assertRaises(PermissionDenied):  # board visible, task outside the add constraint
            self.ensure(board="globex-noc")
        hidden = Task.objects.create(
            board=self.other_board,
            status=self.other_board.statuses.first(),
            title="Theirs",
            source=SOURCE,
            external_id="finding:9",
        )
        with self.assertRaises(PermissionDenied):
            self.ensure(external_id="finding:9")
        reader = User.objects.create_user(username="reader")
        grant(reader, Board, ["view"])
        grant(reader, Task, ["view"])
        with self.assertRaises(PermissionDenied):
            integration.ensure_task(source=SOURCE, external_id="new", board="acme-noc", title="x", user=reader)
        with self.assertRaises(PermissionDenied):
            integration.ensure_task(
                source=SOURCE, external_id="finding:9", board="acme-noc", title="x", user=reader, update=True
            )
        hidden.refresh_from_db()
        self.assertEqual(hidden.title, "Theirs")
        self.assertFalse(Task.objects.filter(external_id="new").exists())

    def test_link_objects(self):
        task, _ = self.ensure()
        result = integration.link_objects(
            task=task.pk, objects=[self.core, ("dcim.site", self.edge.pk)], user=self.user
        )
        self.assertEqual(len(result.created), 2)
        result = integration.link_objects(task=task, objects=[self.core], user=self.user)
        self.assertEqual((len(result.created), len(result.existing)), (0, 1))
        with self.assertRaises(PermissionDenied):
            integration.link_objects(task=task, objects=[self.secret], user=self.user)
        with self.assertRaises(ValidationError):
            integration.link_objects(task=task, objects=[("users.user", self.user.pk)], user=self.user)
        with self.assertRaises(PermissionDenied):
            integration.link_objects(task=task, objects=[self.core], user=None)
        self.assertEqual(TaskObject.objects.filter(task=task).count(), 2)
        self.assertEqual(
            ObjectChange.objects.filter(changed_object_type__model="taskobject", user=self.user).count(), 2
        )

    def test_add_reference(self):
        task, _ = self.ensure()
        reference, created = integration.add_reference(
            task=task, scheme="cve", identifier="cve-2026-1234", url="https://example.invalid/c", user=self.user
        )
        self.assertTrue(created)
        self.assertEqual((reference.identifier, reference.link), ("CVE-2026-1234", "https://example.invalid/c"))
        again, created = integration.add_reference(task=task, scheme="cve", identifier="CVE-2026-1234", user=self.user)
        self.assertEqual((again.pk, created), (reference.pk, False))

    def test_hidden_task_is_not_found(self):
        hidden = Task.objects.create(board=self.other_board, status=self.other_board.statuses.first(), title="x")
        for task in (hidden.pk, 999999):
            with self.assertRaises(ValidationError) as caught:
                integration.link_objects(task=task, objects=[self.core], user=self.user)
            message = caught.exception.message_dict["task"][0]
            self.assertEqual(message, f"Related object not found using the provided attributes: {task}")

    def test_find_tasks(self):
        task, _ = self.ensure()
        integration.link_objects(task=task, objects=[self.core], user=self.user)
        integration.add_reference(task=task, scheme="cve", identifier="CVE-2026-1234", user=self.user)
        other = Task.objects.create(board=self.other_board, status=self.other_board.statuses.first(), title="Hidden")
        TaskObject.objects.create(task=other, object=self.core)
        TaskObject.objects.create(task=task, object=self.secret)

        def found(**kwargs):
            return list(integration.find_tasks(user=self.user, **kwargs).values_list("pk", flat=True))

        self.assertEqual(found(source=SOURCE, external_id="finding:1"), [task.pk])
        self.assertEqual(found(reference="cve-2026-1234"), [task.pk])
        self.assertEqual(found(reference="CVE-2026-1234", scheme="ghsa"), [])
        self.assertEqual(found(linked_to=self.core), [task.pk])  # the hidden task is not listed
        self.assertEqual(found(linked_to=self.secret), [])  # the hidden site's link does not count
        self.assertEqual(found(linked_to=self.user), [])  # not a linkable type
        self.assertEqual(found(board="acme-noc", open=True), [task.pk])
        self.assertEqual(found(open=False), [])


@override_settings(EXEMPT_VIEW_PERMISSIONS=[])
class ConcurrentIntegrationTest(TransactionTestCase):
    """Eight threads, each with its own database connection, call the API for one key at the same moment."""

    serialized_rollback = True
    THREADS = 8

    def setUp(self):
        self.user = User.objects.create_user(username="integrator")
        integrator(self.user)
        self.board = Board.objects.create(name="Race", slug="race")
        self.core = Site.objects.create(name="Core", slug="core")

    def race(self, call):
        barrier = threading.Barrier(self.THREADS)
        results, errors = [], []

        def run():
            try:
                user = User.objects.get(pk=self.user.pk)
                barrier.wait(timeout=30)
                results.append(call(user))
            except Exception as exc:  # noqa: BLE001 - reported by the assertion below
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=run) for _ in range(self.THREADS)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(errors, [])
        return results

    def test_one_task_per_key(self):
        results = self.race(
            lambda user: integration.ensure_task(
                source=SOURCE, external_id="finding:race", board="race", title="Race", user=user
            )
        )
        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual(len({task.pk for task, _ in results}), 1)
        self.assertEqual(Task.objects.filter(source=SOURCE, external_id="finding:race").count(), 1)

    def test_one_link_and_reference(self):
        task, _ = integration.ensure_task(source=SOURCE, external_id="x", board="race", title="x", user=self.user)

        def call(user):
            links = integration.link_objects(task=task.pk, objects=[self.core], user=user)
            _, created = integration.add_reference(task=task.pk, scheme="cve", identifier="CVE-2026-1", user=user)
            return len(links.created), created

        results = self.race(call)
        self.assertEqual(sum(links for links, _ in results), 1)
        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual(TaskObject.objects.filter(task=task).count(), 1)
        self.assertEqual(TaskReference.objects.filter(task=task).count(), 1)
