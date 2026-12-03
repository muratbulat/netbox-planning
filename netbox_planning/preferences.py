"""User preferences (NetBox loads ``preferences`` and stores values as ``plugins.netbox_planning.<name>``)."""

import zoneinfo

from django.utils.translation import gettext_lazy as _
from users.preferences import UserPreference


def _timezone_choices():
    names = sorted(name for name in zoneinfo.available_timezones() if "/" in name or name == "UTC")
    return (("", _("NetBox default")), *((name, name) for name in names))


preferences = {
    "timezone": UserPreference(
        label=_("Calendar time zone"),
        choices=_timezone_choices(),
        description=_("Decides what “today” and “now” are on the planning calendar. Task times are shown as entered."),
    ),
}
