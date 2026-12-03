"""Overdue alert actions on object pages (M5, UI_UX 8). Owner: integration. Placeholder until implemented."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.views import View


class TaskDismissOverdueView(LoginRequiredMixin, View):
    def post(self, request, pk):
        return HttpResponse(status=501)
