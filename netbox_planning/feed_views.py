"""
iCalendar feed endpoint (M5, API_SPECIFICATION 7; SECURITY T7, T10, T12).

``GET /plugins/planning/calendar.ics?token=<secret>``: a plain Django view (no login mixin, so no login redirect
whose ``?next=`` would carry the secret; no session use). Every unusable token (missing, malformed, unknown,
disabled, expired, inactive owner) gets the same 401 text/plain answer, which never echoes the token. The feed runs
as the token's owner with the owner's current permissions (services.feeds.render_ics).

Token hygiene: this view logs only the token's pk and prefix. Errors are caught here and answered with a generic
500, logged without the request (Django's error mails and Sentry would otherwise record the query string with the
secret). Responses carry ``Referrer-Policy: no-referrer`` and ``X-Robots-Tag: noindex``.
"""

import logging
import traceback

from django.core.exceptions import SuspiciousOperation
from django.http import HttpResponse
from django.utils.translation import gettext as _
from django.views import View

from .services import feeds

__all__ = ("CalendarFeedView",)

logger = logging.getLogger("netbox_planning.security")


def _harden(response):
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _plain(message, status):
    response = HttpResponse(message, status=status, content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "no-store"
    return _harden(response)


class CalendarFeedView(View):
    http_method_names = ["get", "head"]

    def get(self, request):
        token = None
        try:
            token = feeds.authenticate(request.GET.get("token"))
            if token is None:
                logger.debug("calendar feed: unusable token")
                return _plain(_("A valid calendar feed token is required."), 401)
            feeds.touch(token)
            body = feeds.render_ics(
                token,
                host=feeds.feed_host(request),
                absolute_url=lambda path: feeds.absolute_url(path, request),
            )
        except SuspiciousOperation:
            # e.g. DisallowedHost: answered here so Django does not log the request (with its query string).
            return _plain(_("Bad request."), 400)
        except Exception:
            logger.error(
                "calendar feed failed: token=%s prefix=%s\n%s",
                getattr(token, "pk", None),
                getattr(token, "key_prefix", None),
                traceback.format_exc(),
            )
            return _plain(_("The calendar feed is unavailable."), 500)
        response = HttpResponse(body.encode("utf-8"), content_type="text/calendar; charset=utf-8")
        response["Cache-Control"] = f"private, max-age={feeds.CLIENT_MAX_AGE}"
        response["Content-Disposition"] = 'inline; filename="planning.ics"'
        return _harden(response)
