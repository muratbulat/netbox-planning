"""
Django system checks for settings that defeat board confidentiality (SECURITY_AND_PERMISSIONS 1.5). Settings only:
no database access, so ``manage.py check`` works before migrations. ``manage.py planning_access_audit`` inspects
the permissions themselves.
"""

from django.conf import settings
from django.core.checks import Warning, register

__all__ = ("check_exempt_view_permissions",)

#: Models whose rows reveal planning content when they may be viewed without a permission.
SENSITIVE = (
    "extras.journalentry",
    "core.objectchange",
    "extras.notification",
    "extras.subscription",
    "users.owner",
)


@register()
def check_exempt_view_permissions(app_configs=None, **kwargs):
    exempt = [str(name).lower() for name in getattr(settings, "EXEMPT_VIEW_PERMISSIONS", []) or []]
    if "*" in exempt:
        return [
            Warning(
                "EXEMPT_VIEW_PERMISSIONS is '*': every user may view every planning board, task, comment and change "
                "record, so board workspaces cannot keep anything confidential.",
                hint="Remove '*' and grant view permissions with ObjectPermissions (docs/workspaces.md).",
                id="netbox_planning.W001",
            )
        ]
    hits = sorted(name for name in exempt if name.startswith("netbox_planning.") or name in SENSITIVE)
    if not hits:
        return []
    return [
        Warning(
            f"EXEMPT_VIEW_PERMISSIONS includes {', '.join(hits)}: these rows are visible to every user, whatever the "
            "board's workspace, so planning content can be read outside its board.",
            hint="Remove them and grant view permissions with ObjectPermissions (docs/workspaces.md).",
            id="netbox_planning.W002",
        )
    ]
