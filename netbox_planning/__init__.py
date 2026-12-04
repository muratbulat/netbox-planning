"""NetBox Planning: planning boards, tasks, maintenance windows, planned changes and a calendar for NetBox."""

from django.utils.translation import gettext_lazy as _
from netbox.plugins import PluginConfig

__version__ = "0.1.0rc1"


class NetBoxPlanningConfig(PluginConfig):
    name = "netbox_planning"
    verbose_name = _("Planning")
    description = _("Planning boards, tasks, milestones, maintenance windows, planned changes and a calendar")
    version = __version__
    author = "Murat Bulat"
    base_url = "planning"
    # 4.7-only: see docs/architecture/COMPATIBILITY_MATRIX.md
    min_version = "4.7.0"
    max_version = "4.7.99"
    required_settings = []
    # Documented in docs/architecture/ARCHITECTURE.md section 7.
    default_settings = {
        "object_tab_models": [
            "dcim.device",
            "dcim.site",
            "dcim.rack",
            "dcim.interface",
            "circuits.circuit",
            "ipam.prefix",
            "ipam.ipaddress",
            "ipam.vlan",
            "virtualization.virtualmachine",
        ],
        "linkable_models": None,
        "plannable_models": None,
        "require_approval": True,
        "allow_self_approval": False,
        "column_page_size": 100,
        "calendar_max_days": 800,
        "email_notifications": True,
        "reminder_lookahead_days": 7,
        # Absolute base URL for the links in notification e-mails (e.g. "https://netbox.example.com"); without it the
        # links are paths. The request's host is never used (services.notifications).
        "base_url": None,
        # At most this many users are notified per event (assignment, team queue, comment, mention).
        "notification_max_recipients": 200,
    }

    def ready(self):
        super().ready()
        # Event types, system jobs and dashboard widgets have no PluginConfig resource: importing the modules
        # registers them (NETBOX_EXTENSION_POINTS findings 8, 10). Signal receivers: linked-object cleanup (M2),
        # notifications (M5). The Tasks tabs on core models are registered by views.py, which urls.py imports; the
        # GraphQL schema (graphql/) is loaded by NetBox at schema assembly.
        from . import events, jobs, signals, widgets  # noqa: F401

        signals.connect()


config = NetBoxPlanningConfig
