"""Smoke tests: the plugin loads inside NetBox with its documented defaults."""

from django.apps import apps
from django.conf import settings
from django.test import SimpleTestCase

import netbox_planning


class PluginConfigTests(SimpleTestCase):
    def test_app_is_installed(self):
        self.assertTrue(apps.is_installed("netbox_planning"))

    def test_version_matches_package(self):
        config = apps.get_app_config("netbox_planning")
        self.assertEqual(config.version, netbox_planning.__version__)

    def test_base_url_avoids_other_plugins_prefixes(self):
        # "calendar", "maintenance" and "notices" are used by other plugins.
        self.assertEqual(apps.get_app_config("netbox_planning").base_url, "planning")

    def test_netbox_version_bounds(self):
        config = apps.get_app_config("netbox_planning")
        self.assertEqual((config.min_version, config.max_version), ("4.7.0", "4.7.99"))

    def test_default_settings_are_applied(self):
        plugin_settings = settings.PLUGINS_CONFIG["netbox_planning"]
        self.assertTrue(plugin_settings["require_approval"])
        self.assertFalse(plugin_settings["allow_self_approval"])
        self.assertEqual(plugin_settings["calendar_max_days"], 800)
        self.assertIn("dcim.device", plugin_settings["object_tab_models"])
