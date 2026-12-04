"""
iCalendar feed endpoint (M5, API_SPECIFICATION 7; SECURITY T7, T10, T12).

``GET /plugins/planning/calendar.ics?token=<secret>``: no session needed. Every unusable token (missing, malformed,
unknown, disabled, expired, inactive owner) gets the same 401 text/plain answer, so the response is no oracle. The
feed runs as the token's owner with the owner's current permissions (services.feeds.render_ics). The secret is
never logged by this view; Django's request logging records only the path, not the query string.
"""

from django.http import HttpResponse
from django.http.request import split_domain_port
from django.utils.translation import gettext as _
from django.views import View

from .services import feeds

__all__ = ("CalendarFeedView",)


def _no_referrer(response):
    response["Referrer-Policy"] = "no-referrer"
    response["X-Content-Type-Options"] = "nosniff"
    return response


class CalendarFeedView(View):
    http_method_names = ["get", "head"]

    def get(self, request):
        token = feeds.authenticate(request.GET.get("token"))
        if token is None:
            response = HttpResponse(
                _("A valid calendar feed token is required."), status=401, content_type="text/plain; charset=utf-8"
            )
            response["Cache-Control"] = "no-store"
            return _no_referrer(response)
        feeds.touch(token)
        host = split_domain_port(request.get_host())[0] or "localhost"
        body = feeds.render_ics(token, host=host, absolute_url=request.build_absolute_uri)
        response = HttpResponse(body.encode("utf-8"), content_type="text/calendar; charset=utf-8")
        response["Cache-Control"] = "private, max-age=300"
        response["Content-Disposition"] = 'inline; filename="planning.ics"'
        return _no_referrer(response)
