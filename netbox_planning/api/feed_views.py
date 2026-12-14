"""
REST: the caller's own calendar feed tokens (M5, API_SPECIFICATION 3; SECURITY_AND_PERMISSIONS 3).

``/api/plugins/planning/feed-tokens/``. Owner-only: everyone, superusers included, lists and manages only their own
tokens; another user's token answers 404. The secret is returned once, in the create response, together with the
feed URL (from the ``base_url`` plugin setting when set); list and retrieve show the 8-character prefix only and
never the hash. ``boards`` empty on create or PATCH = every board the caller can view (``all_boards``). DELETE revokes
the token. Validation and logging go through services.feeds. A NetBox API token needs ``write_enabled`` for unsafe
methods (NetBox's TokenWritePermission is not used: it rejects session requests). A feed token never authenticates
this API (NetBox's TokenAuthentication reads only NetBox API tokens from the Authorization header).
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.response import Response
from users.models import Token

from ..models import Board, CalendarFeedToken
from ..models.personal import FEED_DAYS_DEFAULT, FEED_DAYS_MAX, FEED_DAYS_MIN, FEED_KINDS
from ..services import feeds

__all__ = ("FeedTokenCreatedSerializer", "FeedTokenSerializer", "FeedTokenViewSet")


class WriteEnabledTokenPermission(BasePermission):
    """A NetBox API token must be write-enabled for unsafe methods; session requests are left to CSRF."""

    def has_permission(self, request, view):
        if isinstance(request.auth, Token) and request.method not in SAFE_METHODS:
            return bool(request.auth.write_enabled)
        return True


class VisibleBoardsField(serializers.PrimaryKeyRelatedField):
    """Board IDs; only boards the caller can view are accepted, and only those are shown."""

    def get_queryset(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        return Board.objects.restrict(user, "view") if user is not None else Board.objects.none()


class FeedTokenSerializer(serializers.ModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_planning-api:feedtoken-detail")
    boards = VisibleBoardsField(many=True, required=False, help_text=_("Leave empty for every board you can see."))
    include = serializers.ListField(
        child=serializers.ChoiceField(choices=FEED_KINDS), required=False, allow_empty=False
    )
    days = serializers.IntegerField(min_value=FEED_DAYS_MIN, max_value=FEED_DAYS_MAX, default=FEED_DAYS_DEFAULT)

    class Meta:
        model = CalendarFeedToken
        fields = (
            "id",
            "url",
            "name",
            "key_prefix",
            "all_boards",
            "boards",
            "include",
            "days",
            "expires",
            "enabled",
            "created",
            "last_used",
        )
        read_only_fields = ("key_prefix", "all_boards", "created", "last_used")

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # A board the owner can no longer view is not shown (its feed omits it as well). ``all_boards`` tells an
        # all-boards token from a scoped one whose boards are all gone (an empty feed).
        request = self.context.get("request")
        visible = (
            set(Board.objects.restrict(request.user, "view").filter(pk__in=data["boards"]).values_list("pk", flat=True))
            if data["boards"]
            else set()
        )
        data["boards"] = [pk for pk in data["boards"] if pk in visible]
        return data


class FeedTokenCreatedSerializer(FeedTokenSerializer):
    secret = serializers.CharField(read_only=True, help_text=_("Shown only in this response."))
    feed_url = serializers.CharField(read_only=True, help_text=_("Shown only in this response."))

    class Meta(FeedTokenSerializer.Meta):
        fields = (*FeedTokenSerializer.Meta.fields, "secret", "feed_url")


def _raise(error):
    if hasattr(error, "error_dict"):
        raise ValidationError(error.message_dict)
    raise ValidationError({"non_field_errors": error.messages})


@extend_schema_view(
    create=extend_schema(request=FeedTokenSerializer, responses={201: FeedTokenCreatedSerializer}),
)
class FeedTokenViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = (IsAuthenticated, WriteEnabledTokenPermission)
    serializer_class = FeedTokenSerializer
    queryset = CalendarFeedToken.objects.none()
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    brief_prefetch_fields = ()

    def get_view_name(self):
        return _("Calendar feed tokens")

    def get_queryset(self):
        return feeds.user_tokens(self.request.user).order_by("name", "pk")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            token, secret = feeds.create_token(
                request.user,
                name=values.get("name"),
                boards=values.get("boards", ()),
                include=values.get("include"),
                days=values.get("days", FEED_DAYS_DEFAULT),
                expires=values.get("expires"),
            )
        except DjangoValidationError as error:
            _raise(error)
        if values.get("enabled") is False:
            feeds.update_token(request.user, token, enabled=False)
        token.secret = secret
        token.feed_url = (
            feeds.absolute_url(reverse("plugins:netbox_planning:calendar_ics"), request) + "?token=" + secret
        )
        data = FeedTokenCreatedSerializer(token, context=self.get_serializer_context()).data
        response = Response(data, status=status.HTTP_201_CREATED)
        response["Cache-Control"] = "no-store"
        return response

    def update(self, request, *args, **kwargs):
        if not kwargs.get("partial"):
            raise Http404  # PUT is not offered (http_method_names); kept for safety
        token = self.get_object()
        serializer = self.get_serializer(token, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        changes = {
            name: serializer.validated_data[name]
            for name in ("name", "boards", "include", "days", "expires", "enabled")
            if name in serializer.validated_data and name in request.data
        }
        try:
            feeds.update_token(request.user, token, **changes)
        except DjangoValidationError as error:
            _raise(error)
        token = self.get_queryset().get(pk=token.pk)
        return Response(self.get_serializer(token).data)

    def destroy(self, request, *args, **kwargs):
        token = self.get_object()  # 404 for another user's token or a malformed ID
        if not feeds.revoke_token(request.user, token.pk):
            raise Http404
        return Response(status=status.HTTP_204_NO_CONTENT)
