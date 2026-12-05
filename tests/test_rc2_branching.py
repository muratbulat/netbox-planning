"""ARCHITECTURE AD-15: planning models are excluded from netbox-branching (a branching resolver)."""

import sys
import types
from unittest import mock

from dcim.models import Site
from django.test import SimpleTestCase

import netbox_planning
from netbox_planning.models import PlannedChange, Task


class BranchingResolverTest(SimpleTestCase):
    def test_resolver_answers_only_for_planning_models(self):
        self.assertIs(netbox_planning.planning_models_not_branched(Task), False)
        self.assertIs(netbox_planning.planning_models_not_branched(PlannedChange), False)
        self.assertIsNone(netbox_planning.planning_models_not_branched(Site))

    def _fake_branching(self):
        registered = []
        utilities = types.ModuleType("netbox_branching.utilities")
        utilities.register_branching_resolver = registered.append
        package = types.ModuleType("netbox_branching")
        package.utilities = utilities
        return registered, {"netbox_branching": package, "netbox_branching.utilities": utilities}

    def test_registered_when_netbox_branching_is_installed(self):
        registered, modules = self._fake_branching()
        with mock.patch.dict(sys.modules, modules), mock.patch("django.apps.apps.is_installed", return_value=True):
            netbox_planning._exclude_from_branching()
        self.assertEqual(registered, [netbox_planning.planning_models_not_branched])

    def test_nothing_without_netbox_branching(self):
        registered, modules = self._fake_branching()
        with mock.patch.dict(sys.modules, modules), mock.patch("django.apps.apps.is_installed", return_value=False):
            netbox_planning._exclude_from_branching()
        self.assertEqual(registered, [])
