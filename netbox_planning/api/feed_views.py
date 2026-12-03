"""REST: the caller's own calendar feed tokens (M5, API_SPECIFICATION 3). Owner: integration. Placeholder."""

from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response


class FeedTokenViewSet(viewsets.ViewSet):
    permission_classes = (IsAuthenticated,)

    def list(self, request):
        return Response(status=501)
