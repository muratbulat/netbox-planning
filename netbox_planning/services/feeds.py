"""
Calendar feed tokens (M5; AD-9, SECURITY T7, API_SPECIFICATION 7).

A token is a random 40-character URL-safe secret. Only its SHA-256 is stored, with the first 8 characters as a
display prefix; the secret is returned once, by ``create_token``. A token is usable while it is enabled, not
expired and its owner is active; the feed then runs with the owner's *current* permissions. Tokens are not
change-logged; creation and revocation are logged on the ``netbox_planning.security`` logger (without the secret).

Owner: the lead wrote the token lifecycle; the integration agent owns this module from M5 on (ICS rendering,
``last_used`` throttling).
"""

import hashlib
import hmac
import logging
import secrets

from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from ..models import Board, CalendarFeedToken
from ..models.personal import FEED_DAYS_DEFAULT, FEED_DAYS_MAX, FEED_DAYS_MIN, FEED_KINDS

logger = logging.getLogger("netbox_planning.security")

SECRET_LENGTH = 40
PREFIX_LENGTH = 8
MAX_TOKENS_PER_USER = 20


def hash_secret(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def new_secret():
    # token_urlsafe(30) gives exactly 40 characters of [A-Za-z0-9_-] (240 bits).
    return secrets.token_urlsafe(30)


def user_tokens(user):
    """The user's own tokens; nobody, superusers included, sees or manages another user's tokens."""
    if user is None or not user.is_authenticated:
        return CalendarFeedToken.objects.none()
    return CalendarFeedToken.objects.filter(user=user).prefetch_related("boards")


def _clean(user, name, boards, include, days, expires):
    errors = {}
    name = (name or "").strip()
    if not name:
        errors["name"] = _("A name is required.")
    elif len(name) > 100:
        errors["name"] = _("Use at most 100 characters.")
    include = list(dict.fromkeys(include if include is not None else FEED_KINDS))
    if not include or any(kind not in FEED_KINDS for kind in include):
        errors["include"] = _("Choose at least one of: tasks, milestones, maintenance.")
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = None
    if days is None or not FEED_DAYS_MIN <= days <= FEED_DAYS_MAX:
        errors["days"] = _("Choose between {low} and {high} days.").format(low=FEED_DAYS_MIN, high=FEED_DAYS_MAX)
    if expires is not None and expires <= timezone.now():
        errors["expires"] = _("The expiry must be in the future.")
    board_ids = sorted({int(getattr(board, "pk", board)) for board in boards or ()})
    if board_ids:
        visible = set(Board.objects.restrict(user, "view").filter(pk__in=board_ids).values_list("pk", flat=True))
        if visible != set(board_ids):
            # A hidden board is reported like an unknown one (no existence oracle).
            errors["boards"] = _("Choose only boards you can view.")
    if errors:
        raise ValidationError(errors)
    return name, board_ids, include, days


def create_token(user, *, name, boards=(), include=None, days=FEED_DAYS_DEFAULT, expires=None):
    """
    Create a token for ``user`` and return ``(token, secret)``. The secret is not stored and cannot be shown
    again. Raises ``ValidationError`` (field errors) for invalid input or when the user already has
    ``MAX_TOKENS_PER_USER`` tokens.
    """
    if user is None or not user.is_authenticated or not user.is_active:
        raise ValidationError(_("Sign in to create a calendar feed."))
    name, board_ids, include, days = _clean(user, name, boards, include, days, expires)
    with transaction.atomic(using=router.db_for_write(CalendarFeedToken)):
        if CalendarFeedToken.objects.filter(user=user).count() >= MAX_TOKENS_PER_USER:
            raise ValidationError(
                _("You already have {count} calendar feeds. Revoke one first.").format(count=MAX_TOKENS_PER_USER)
            )
        secret = new_secret()
        token = CalendarFeedToken.objects.create(
            user=user,
            name=name,
            key_prefix=secret[:PREFIX_LENGTH],
            key_hash=hash_secret(secret),
            include=include,
            days=days,
            expires=expires,
        )
        if board_ids:
            token.boards.set(board_ids)
    logger.info("calendar feed token created: user=%s token=%s prefix=%s", user.pk, token.pk, token.key_prefix)
    return token, secret


def revoke_token(user, pk):
    """Delete one of ``user``'s tokens. Returns False if ``pk`` is not one of theirs (callers answer 404)."""
    if user is None or not user.is_authenticated:
        return False
    deleted, _rows = CalendarFeedToken.objects.filter(user=user, pk=pk).delete()
    if deleted:
        logger.info("calendar feed token revoked: user=%s token=%s", user.pk, pk)
    return bool(deleted)


def authenticate(secret, now=None):
    """
    The usable token for ``secret``, or None (unknown, disabled, expired, malformed, or the owner is inactive).
    Callers answer every None the same way (401), so the reason is never disclosed.
    """
    if not isinstance(secret, str) or len(secret) != SECRET_LENGTH:
        return None
    digest = hash_secret(secret)
    token = CalendarFeedToken.objects.select_related("user").filter(key_hash=digest).first()
    if token is None or not hmac.compare_digest(token.key_hash, digest):
        return None
    now = now or timezone.now()
    if not token.enabled or (token.expires is not None and token.expires <= now) or not token.user.is_active:
        return None
    return token
