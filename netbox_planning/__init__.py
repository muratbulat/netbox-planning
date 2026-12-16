"""NetBox Planning: planning boards, tasks, maintenance windows, planned changes and a calendar for NetBox."""

from django.utils.translation import gettext_lazy as _
from netbox.plugins import PluginConfig

__version__ = "0.2.0"


class NetBoxPlanningConfig(PluginConfig):
    name = "netbox_planning"
    # Product name, shown untranslated in the installed plugins list.
    verbose_name = "NetBox Planning"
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
        # Language of planning e-mails for users who kept "Use plugin default": "en", "tr", or None for each
        # recipient's NetBox language (services.notifications.email_language).
        "default_email_language": None,
        "reminder_lookahead_days": 7,
        # Absolute base URL for the links in notification e-mails (e.g. "https://netbox.example.com"); without it the
        # links are paths. The request's host is never used (services.notifications).
        "base_url": None,
        # At most this many users are notified per event (assignment, team queue, comment, mention).
        "notification_max_recipients": 200,
        # Owner group (users.OwnerGroup name) for the owners created by personal workspace self-service; None
        # creates them without a group. The group must exist: it is never created (docs/workspaces.md).
        "personal_owner_group": None,
    }

    def ready(self):
        super().ready()
        # Event types, system jobs and dashboard widgets have no PluginConfig resource: importing the modules
        # registers them (NETBOX_EXTENSION_POINTS findings 8, 10). Signal receivers: linked-object cleanup (M2),
        # notifications (M5). The Tasks tabs on core models are registered by views.py, which urls.py imports; the
        # GraphQL schema (graphql/) is loaded by NetBox at schema assembly.
        from . import checks, events, jobs, signals, widgets  # noqa: F401

        signals.connect()
        from .services.workspaces import register_actions

        register_actions()
        _exclude_from_branching()


def planning_models_not_branched(model):
    """
    netbox-branching resolver (ARCHITECTURE AD-15): planning models always live in the main schema, so tasks,
    windows and approvals are the same for everyone whatever branch is active. False for this app's models, None
    (no opinion) for every other model.
    """
    return False if model._meta.app_label == "netbox_planning" else None


def _exclude_from_branching():
    """Register the resolver when netbox-branching is installed (the plugin never requires it)."""
    from django.apps import apps

    if not apps.is_installed("netbox_branching"):
        return
    try:
        from netbox_branching.utilities import register_branching_resolver
    except ImportError:  # a netbox-branching without resolvers (before 1.2): its default rules apply
        return
    register_branching_resolver(planning_models_not_branched)


config = NetBoxPlanningConfig
