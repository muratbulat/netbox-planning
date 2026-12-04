"""
Calendar feed token pages (M5; SECURITY_AND_PERMISSIONS T7, AD-9). Owner: frontend.

Every user manages only their own tokens, superusers included (``services.feeds.user_tokens`` /
``revoke_token``); another user's token answers 404. The secret exists only in the response to the POST that
created it: it is not stored (only its hash), not logged, not put in a URL or a redirect, not kept in the session or
in a message, and never shown again. That response carries ``Cache-Control: no-store`` and
``Referrer-Policy: no-referrer``, so neither the browser cache nor a Referer header keeps the feed URL. The list and
the form, which hold no secret but post forms, use ``Referrer-Policy: same-origin``: with ``no-referrer`` browsers
send ``Origin: null`` on the form's POST and Django's CSRF check refuses it; ``same-origin`` still sends nothing to
other sites.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.translation import gettext as _
from django.views import View

from .forms_m5 import FEED_KIND_LABELS, FeedTokenForm
from .models import Board
from .services import feeds

__all__ = ("FeedTokenAddView", "FeedTokenListView", "FeedTokenRevokeView", "feed_url")


def feed_url(request, secret):
    return request.build_absolute_uri(reverse("plugins:netbox_planning:calendar_ics")) + "?token=" + secret


def _private(response, *, secret=False):
    """No Referer to other sites; for the page that shows a secret, no Referer at all and no caching."""
    response["Referrer-Policy"] = "no-referrer" if secret else "same-origin"
    if secret:
        add_never_cache_headers(response)  # Cache-Control: max-age=0, no-cache, no-store, must-revalidate, private
    return response


class FeedTokenListView(LoginRequiredMixin, View):
    template_name = "netbox_planning/feed_tokens.html"

    def get(self, request):
        user = request.user
        tokens = list(feeds.user_tokens(user).order_by("name", "pk"))
        chosen = {board.pk for token in tokens for board in token.boards.all()}
        visible = set(Board.objects.restrict(user, "view").filter(pk__in=chosen).values_list("pk", flat=True))
        for token in tokens:
            boards = list(token.boards.all())
            token.visible_boards = [board for board in boards if board.pk in visible]
            token.hidden_boards = len(boards) - len(token.visible_boards)
            token.include_labels = [str(FEED_KIND_LABELS.get(kind, kind)) for kind in token.include or ()]
        return _private(
            render(
                request,
                self.template_name,
                {"tokens": tokens, "limit": feeds.MAX_TOKENS_PER_USER},
            )
        )


class FeedTokenAddView(LoginRequiredMixin, View):
    template_name = "netbox_planning/feed_token_add.html"
    result_template_name = "netbox_planning/feed_token_created.html"

    @staticmethod
    def context(request, form):
        # A superuser's feed shows every board and window in NetBox: say so before the token is created.
        return {"form": form, "superuser": request.user.is_superuser}

    def get(self, request):
        return _private(render(request, self.template_name, self.context(request, FeedTokenForm(user=request.user))))

    def post(self, request):
        form = FeedTokenForm(request.POST, user=request.user)
        if form.is_valid():
            data = form.cleaned_data
            try:
                token, secret = feeds.create_token(
                    request.user,
                    name=data["name"],
                    boards=list(data["boards"]),
                    include=data["include"],
                    days=data["days"],
                    expires=data["expires"],
                )
            except ValidationError as error:
                if hasattr(error, "error_dict"):
                    for field, errors in error.message_dict.items():
                        form.add_error(field if field in form.fields else None, errors)
                else:
                    form.add_error(None, error)
            else:
                # Rendered here, not redirected to: the secret must not travel in a URL or be stored anywhere.
                return _private(
                    render(request, self.result_template_name, {"token": token, "feed_url": feed_url(request, secret)}),
                    secret=True,
                )
        return _private(render(request, self.template_name, self.context(request, form)))


class FeedTokenRevokeView(LoginRequiredMixin, View):
    def post(self, request, pk):
        if not feeds.revoke_token(request.user, pk):
            raise Http404
        messages.success(request, _("The calendar feed was revoked. Calendar apps using it stop updating."))
        return _private(redirect("plugins:netbox_planning:feedtoken_list"))
