"""
The Tasks tab on NetBox object pages and the Add task button (UI_UX.md sections 5 and 8): only tasks the viewer may
see, through links the viewer may see, are listed and counted; Add task / Link existing task need the matching
permissions; empty states; pagination; query counts independent of the number of tasks.
"""

from circuits.models import Circuit, CircuitType, Provider
from core.models import ObjectType
from dcim.models import Device, DeviceRole, DeviceType, Interface, Manufacturer, Rack, Site
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from ipam.models import VLAN, IPAddress, Prefix
from users.models import ObjectPermission
from utilities.testing import TestCase
from virtualization.models import Cluster, ClusterType, VirtualMachine

from netbox_planning.models import Board, Task, TaskObject
from netbox_planning.views import OBJECT_TAB_MODELS

TAB = "dcim:site_planning_tasks"


@override_settings(EXEMPT_VIEW_PERMISSIONS=[], LOGIN_REQUIRED=True)
class TasksTabTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.board = Board.objects.create(name="NOC", slug="noc")
        cls.secret_board = Board.objects.create(name="Secret", slug="secret")
        cls.todo = cls.board.statuses.get(name="To do")
        cls.done = cls.board.statuses.get(name="Done")
        cls.site = Site.objects.create(name="Core", slug="core")
        cls.open_task = Task.objects.create(board=cls.board, status=cls.todo, title="Open visible")
        cls.closed_task = Task.objects.create(board=cls.board, status=cls.done, title="Closed visible")
        cls.hidden_task = Task.objects.create(
            board=cls.secret_board, status=cls.secret_board.statuses.first(), title="Hidden secret task"
        )
        for task in (cls.open_task, cls.closed_task, cls.hidden_task):
            TaskObject.objects.create(task=task, object=cls.site)

    def grant(self, model, actions, constraints=None):
        perm = ObjectPermission.objects.create(
            name=f"{model._meta.label_lower} {'/'.join(actions)}", actions=list(actions), constraints=constraints
        )
        perm.object_types.add(ObjectType.objects.get_for_model(model))
        perm.users.add(self.user)

    def viewer(self, *task_actions):
        self.grant(Site, ["view"])
        self.grant(Board, ["view"])
        self.grant(Task, ["view", *task_actions], {"board__slug": "noc"})
        self.grant(TaskObject, ["view"])

    def tab(self, query=""):
        return self.client.get(reverse(TAB, args=[self.site.pk]) + query)

    def titles(self, response):
        return sorted(task.title for task in response.context["table"].data)

    def test_registered_for_configured_models(self):
        self.assertEqual(
            sorted(OBJECT_TAB_MODELS),
            sorted(
                [
                    "dcim.device",
                    "dcim.site",
                    "dcim.rack",
                    "dcim.interface",
                    "circuits.circuit",
                    "ipam.prefix",
                    "ipam.ipaddress",
                    "ipam.vlan",
                    "virtualization.virtualmachine",
                ]
            ),
        )

    def test_open_by_default_and_all(self):
        self.viewer()
        response = self.tab()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), ["Open visible"])
        self.assertEqual((response.context["open_count"], response.context["all_count"]), (1, 2))
        self.assertNotContains(response, "Hidden secret task")
        self.assertEqual(self.titles(self.tab("?state=all")), ["Closed visible", "Open visible"])

    def test_tab_and_badge_on_object_page(self):
        self.viewer()
        page = self.client.get(self.site.get_absolute_url())
        self.assertContains(page, reverse(TAB, args=[self.site.pk]))
        tab = next(t for t in page.context["tabs"] if t["url"] == reverse(TAB, args=[self.site.pk]))
        self.assertEqual(tab["badge"], 1)  # open visible tasks only: not the hidden or the closed one

    def test_hidden_link_target_hides_nothing_else(self):
        self.viewer()
        ObjectPermission.objects.filter(object_types=ObjectType.objects.get_for_model(TaskObject)).delete()
        self.user.__dict__.pop("_object_perm_cache", None)
        self.assertEqual(self.titles(self.tab("?state=all")), [])

    def test_empty_states(self):
        self.viewer()
        Task.objects.filter(pk=self.open_task.pk).delete()
        self.assertContains(self.tab(), "No open tasks are linked to this object.")
        TaskObject.objects.all().delete()
        self.assertContains(self.tab("?state=all"), "No tasks are linked to this object.")

    def test_needs_view_task_and_view_object(self):
        self.grant(Site, ["view"])
        self.assertEqual(self.tab().status_code, 403)
        page = self.client.get(self.site.get_absolute_url())
        self.assertNotContains(page, reverse(TAB, args=[self.site.pk]))
        ObjectPermission.objects.all().delete()
        self.user.__dict__.pop("_object_perm_cache", None)
        self.grant(Task, ["view"])
        self.assertEqual(self.tab().status_code, 403)  # no view permission on sites at all (core's rule)
        self.grant(Site, ["view"], {"slug": "elsewhere"})
        self.user.__dict__.pop("_object_perm_cache", None)
        self.assertEqual(self.tab().status_code, 404)  # this site is hidden: same as a missing one

    def test_buttons_follow_permissions(self):
        self.viewer()
        response = self.tab()
        self.assertIsNone(response.context["add_task_url"])
        self.assertIsNone(response.context["link_task_url"])
        self.assertNotContains(response, 'data-testid="planning-add-task"')
        ObjectPermission.objects.all().delete()
        self.user.__dict__.pop("_object_perm_cache", None)
        self.viewer("add", "change")
        self.grant(TaskObject, ["add"])
        response = self.tab()
        site_type = ContentType.objects.get_for_model(Site).pk
        self.assertIn(f"link_object_type={site_type}&link_object_id={self.site.pk}", response.context["add_task_url"])
        self.assertIn(f"object_type={site_type}&objects={self.site.pk}", response.context["link_task_url"])
        self.assertContains(response, 'data-testid="planning-add-task"')
        page = self.client.get(self.site.get_absolute_url())
        self.assertContains(page, 'data-testid="planning-add-task-button"')

    def test_add_button_hidden_without_permissions(self):
        self.viewer()
        page = self.client.get(self.site.get_absolute_url())
        self.assertNotContains(page, 'data-testid="planning-add-task-button"')

    def test_pagination(self):
        self.viewer()
        for number in range(10):  # core's paginator keeps up to 5 orphans on the last page
            task = Task.objects.create(board=self.board, status=self.todo, title=f"Extra {number}")
            TaskObject.objects.create(task=task, object=self.site)
        response = self.tab("?per_page=2")
        self.assertEqual(len(response.context["table"].page.object_list), 2)
        self.assertEqual(response.context["table"].page.paginator.count, 11)

    def test_query_count_independent_of_tasks(self):
        self.viewer()

        def count():
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.tab("?state=all").status_code, 200)
            return len(queries)

        before = count()
        for number in range(10):
            task = Task.objects.create(board=self.board, status=self.todo, title=f"More {number}")
            task.assignees.add(self.user)
            TaskObject.objects.create(task=task, object=self.site)
        self.assertEqual(count(), before)

    def test_every_configured_type_renders(self):
        self.user.is_superuser = True
        self.user.save()
        manufacturer = Manufacturer.objects.create(name="M", slug="m")
        device = Device.objects.create(
            name="sw1",
            site=self.site,
            device_type=DeviceType.objects.create(manufacturer=manufacturer, model="T", slug="t"),
            role=DeviceRole.objects.create(name="R", slug="r"),
        )
        provider = Provider.objects.create(name="P", slug="p")
        cluster = Cluster.objects.create(name="C", type=ClusterType.objects.create(name="CT", slug="ct"))
        objects = [
            device,
            Rack.objects.create(name="R1", site=self.site),
            Interface.objects.create(device=device, name="eth0", type="1000base-t"),
            Circuit.objects.create(
                cid="C-1", provider=provider, type=CircuitType.objects.create(name="Fibre", slug="fibre")
            ),
            Prefix.objects.create(prefix="10.0.0.0/24"),
            IPAddress.objects.create(address="10.0.0.1/24"),
            VLAN.objects.create(vid=10, name="v10"),
            VirtualMachine.objects.create(name="vm1", cluster=cluster),
        ]
        for obj in objects:
            TaskObject.objects.create(task=self.open_task, object=obj)
            route = f"{obj._meta.app_label}:{obj._meta.model_name}_planning_tasks"
            response = self.client.get(reverse(route, args=[obj.pk]))
            self.assertEqual(response.status_code, 200, route)
            self.assertEqual(self.titles(response), ["Open visible"], route)
