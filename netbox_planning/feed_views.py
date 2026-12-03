"""iCalendar feed endpoint (M5, API_SPECIFICATION 7). Owner: integration. Placeholder until implemented."""

from django.http import HttpResponse
from django.views import View


class CalendarFeedView(View):
    def get(self, request):
        return HttpResponse(status=501)
