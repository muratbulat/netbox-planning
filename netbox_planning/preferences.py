"""
User preferences (NetBox loads ``preferences`` and stores values as ``plugins.netbox_planning.<name>``).

The ``email_*`` preferences switch each kind of notification e-mail off; the bell entry is always created.
An unset preference means "send" (services.notifications.wants_email). ``email_language`` is not such a switch: it
chooses the language of those e-mails (services.notifications.email_language).
"""

import zoneinfo

from django.utils.translation import gettext_lazy as _
from users.preferences import UserPreference

#: Languages offered for planning e-mails, each named in itself. Add one together with its catalogue in ``locale/``.
EMAIL_LANGUAGES = (("en", "English"), ("tr", "Türkçe"))
#: ``email_language`` value that asks for the NetBox language even when the installation sets a plugin default.
NETBOX_LANGUAGE = "netbox"


def _email_choices():
    return (("on", _("Send")), ("off", _("Do not send")))


def _email_preference(label, description):
    return UserPreference(label=label, choices=_email_choices(), default="on", description=description)


def _timezone_choices():
    names = sorted(name for name in zoneinfo.available_timezones() if "/" in name or name == "UTC")
    return (("", _("NetBox default")), *((name, name) for name in names))


preferences = {
    "timezone": UserPreference(
        label=_("Calendar time zone"),
        choices=_timezone_choices(),
        description=_("Decides what “today” and “now” are on the planning calendar. Task times are shown as entered."),
    ),
    "email_language": UserPreference(
        label=_("E-mail language"),
        choices=(("", _("Use plugin default")), (NETBOX_LANGUAGE, _("Use NetBox language")), *EMAIL_LANGUAGES),
        default="",
        description=_("The language of planning e-mails."),
    ),
    "email_assigned": _email_preference(
        _("E-mail when assigned"), _("An e-mail when you are assigned to a planning task.")
    ),
    "email_queued": _email_preference(
        _("E-mail when queued for my team"), _("An e-mail when a planning task is queued for one of your teams.")
    ),
    "email_commented": _email_preference(
        _("E-mail on comments"),
        _("An e-mail when a planning task you are assigned to, created or commented on gets a new comment."),
    ),
    "email_mentioned": _email_preference(
        _("E-mail when mentioned"), _("An e-mail when someone mentions you (@username) on a planning task.")
    ),
    "email_reminder": _email_preference(
        _("Daily planning reminder"), _("A daily e-mail with your overdue and soon due planning tasks.")
    ),
}
