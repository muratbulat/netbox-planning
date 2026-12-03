"""My work page (M5). Owner: frontend. Placeholder until the frontend agent's implementation is merged."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.views import View


class MyWorkView(LoginRequiredMixin, View):
    def get(self, request):
        return HttpResponse(status=501)
