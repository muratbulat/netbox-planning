"""Calendar feed token management pages (M5). Owner: frontend. Placeholder until the implementation is merged."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.views import View


class FeedTokenListView(LoginRequiredMixin, View):
    def get(self, request):
        return HttpResponse(status=501)


class FeedTokenAddView(LoginRequiredMixin, View):
    def get(self, request):
        return HttpResponse(status=501)


class FeedTokenRevokeView(LoginRequiredMixin, View):
    def post(self, request, pk):
        return HttpResponse(status=501)
