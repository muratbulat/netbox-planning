"""
Calendar feed tokens (M5; AD-9, SECURITY T7, API_SPECIFICATION 7).

A token is a random 40-character URL-safe secret. Only its SHA-256 is stored, with the first 8 characters as a
display prefix; the secret is returned once, by ``create_token``. A token is usable while it is enabled, not
expired and its owner is active; the feed then runs with the owner's *current* permissions. Tokens are not
change-logged; creation and revocation are logged on the ``netbox_planning.security`` logger (without the secret).

Owner: the lead wrote the token lifecycle; the integration agent owns this module from M5 on (ICS rendering,
``last_used`` throttling, ``update_token``).

The iCalendar document (``render_ics``) is built from services.calendar.collect, so it never shows a record the
JSON calendar would not show the owner: every source is restricted by the owner's *current* view permission.
Board names, status names and providers appear only when the owner may view them.
"""

import datetime
import hashlib
import hmac
import logging
import re
import secrets
import unicodedata

from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from ..choices import MaintenanceStatusChoices
from ..models import Board, CalendarFeedToken, TaskStatus
from ..models.personal import FEED_DAYS_DEFAULT, FEED_DAYS_MAX, FEED_DAYS_MIN, FEED_KINDS
from . import calendar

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


#: Sentinel for "field not given" in ``update_token``.
_UNSET = object()


def update_token(
    user, token, *, name=_UNSET, boards=_UNSET, include=_UNSET, days=_UNSET, expires=_UNSET, enabled=_UNSET
):
    """
    Change one of ``user``'s tokens (the caller fetched it through ``user_tokens``). Only the given fields change;
    validation is the same as ``create_token``. The secret never changes (revoke and create a new token instead).
    """
    if token.user_id != getattr(user, "pk", None):
        raise ValidationError(_("This is not your calendar feed."))
    current_boards = list(token.boards.values_list("pk", flat=True))
    given_boards = boards is not _UNSET
    if expires is not _UNSET and expires == token.expires:
        expires = _UNSET  # unchanged; an expiry already in the past may stay as it is
    name, board_ids, include, days = _clean(
        user,
        token.name if name is _UNSET else name,
        boards if given_boards else (),
        token.include if include is _UNSET else include,
        token.days if days is _UNSET else days,
        None if expires is _UNSET else expires,
    )
    token.name, token.include, token.days = name, include, days
    if expires is not _UNSET:
        token.expires = expires
    if enabled is not _UNSET:
        token.enabled = bool(enabled)
    with transaction.atomic(using=router.db_for_write(CalendarFeedToken)):
        token.save(update_fields=("name", "include", "days", "expires", "enabled"))
        if given_boards and set(board_ids) != set(current_boards):
            token.boards.set(board_ids)
    logger.info("calendar feed token changed: user=%s token=%s", user.pk, token.pk)
    return token


#: ``last_used`` is written at most this often per token (one conditional UPDATE, no read-modify-write race).
LAST_USED_INTERVAL = datetime.timedelta(minutes=1)


def touch(token, now=None):
    """Record use of ``token``; returns True when the row was updated (at most once per ``LAST_USED_INTERVAL``)."""
    now = now or timezone.now()
    updated = (
        CalendarFeedToken.objects.filter(pk=token.pk)
        .filter(Q(last_used__isnull=True) | Q(last_used__lte=now - LAST_USED_INTERVAL))
        .update(last_used=now)
    )
    if updated:
        token.last_used = now
    return bool(updated)


# --- RFC 5545 -------------------------------------------------------------------------------------------------

PRODID = "-//netbox-planning//EN"
CRLF = "\r\n"
#: Lines longer than this many octets (without the CRLF) are folded (RFC 5545 3.1).
FOLD_OCTETS = 75
# Control characters other than HTAB are not allowed in TEXT values (RFC 5545 3.3.11); CR/LF become "\n".
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_NEWLINE_RE = re.compile(r"\r\n|\r|\n|\u2028|\u2029|\x85")

#: Window status → VEVENT STATUS. Closed statuses that did not happen as planned are CANCELLED.
WINDOW_STATUS = {
    MaintenanceStatusChoices.TENTATIVE: "TENTATIVE",
    MaintenanceStatusChoices.CANCELLED: "CANCELLED",
    MaintenanceStatusChoices.RESCHEDULED: "CANCELLED",
}


def escape_text(value):
    """RFC 5545 TEXT escaping: backslash, semicolon, comma and newlines; other control characters are dropped."""
    value = unicodedata.normalize("NFC", str(value))
    value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    value = _NEWLINE_RE.sub("\\\\n", value)
    return _CONTROL_RE.sub("", value)


def fold(line):
    """
    Fold a content line into lines of at most 75 octets (continuations start with one space), never splitting a
    UTF-8 sequence. Returns the folded line without the final CRLF.
    """
    encoded = line.encode("utf-8")
    if len(encoded) <= FOLD_OCTETS:
        return line
    parts, current, size, limit = [], [], 0, FOLD_OCTETS
    for char in line:
        octets = len(char.encode("utf-8"))
        if size + octets > limit:
            parts.append("".join(current))
            current, size, limit = [], 0, FOLD_OCTETS - 1  # the leading space counts
        current.append(char)
        size += octets
    parts.append("".join(current))
    return (CRLF + " ").join(parts)


def _utc(value):
    return value.astimezone(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")


def _date(value):
    return value.strftime("%Y%m%d")


class _Calendar:
    def __init__(self):
        self.lines = []

    def prop(self, name, value):
        self.lines.append(fold(f"{name}:{value}"))

    def text(self, name, value):
        self.prop(name, escape_text(value))

    def categories(self, values):
        values = [escape_text(v) for v in values if v]
        if values:
            self.prop("CATEGORIES", ",".join(values))

    def render(self):
        return CRLF.join(self.lines) + CRLF


def feed_window(user, token, now=None):
    """The feed's date range ``[start, end)`` in the owner's calendar time zone: today − 7 … today + days."""
    today = calendar.local_now(user, now).date()
    return today - datetime.timedelta(days=7), today + datetime.timedelta(days=token.days + 1)


def feed_data(token, now=None):
    """
    The records of ``token``'s feed: ``services.calendar.collect`` as the owner, limited to the token's kinds and
    to the token's boards the owner can still view (a token whose boards are all hidden now shows no tasks or
    milestones, never "every board"). Maintenance windows belong to no board and are not board-scoped.
    """
    user = token.user
    start, end = feed_window(user, token, now)
    include = set(token.include or ())
    board_kinds = {calendar.KIND_TASK} if "tasks" in include else set()
    if "milestones" in include:
        board_kinds.add(calendar.KIND_MILESTONE)
    board_ids = ()
    token_boards = [board.pk for board in token.boards.all()]
    if token_boards and board_kinds:
        board_ids = tuple(
            sorted(Board.objects.restrict(user, "view").filter(pk__in=token_boards).values_list("pk", flat=True))
        )
        if not board_ids:
            board_kinds = set()
    data = calendar.collect(user, calendar.CalendarQuery(start, end, frozenset(board_kinds), board_ids=board_ids))
    if "maintenance" in include:
        windows = calendar.collect(user, calendar.CalendarQuery(start, end, frozenset({calendar.KIND_MAINTENANCE})))
        data.windows, data.window_conflicts = windows.windows, windows.window_conflicts
    else:
        data.windows, data.window_conflicts = [], {}
    return data


def _visible_names(model, user, pks):
    pks = {pk for pk in pks if pk}
    if not pks:
        return {}
    return dict(model.objects.restrict(user, "view").filter(pk__in=pks).values_list("pk", "name"))


def render_ics(token, *, host, absolute_url, now=None):
    """
    The iCalendar document (str) for ``token`` (API_SPECIFICATION 7). ``host`` builds the UIDs
    (``task-<id>@<host>``), ``absolute_url(path)`` the URL properties. Rendered in the owner's language.
    """
    from circuits.models import Provider

    user = token.user
    now = now or timezone.now()
    language = user.config.get("locale.language") or translation.get_language()
    with translation.override(language):
        data = feed_data(token, now)
        tz = data.timezone
        boards = _visible_names(Board, user, [t.board_id for t in data.tasks] + [m.board_id for m in data.milestones])
        statuses = _visible_names(TaskStatus, user, [t.status_id for t in data.tasks])
        providers = _visible_names(Provider, user, [w.provider_id for w in data.windows])
        stamp = _utc(now)

        cal = _Calendar()
        cal.prop("BEGIN", "VCALENDAR")
        cal.prop("VERSION", "2.0")
        cal.text("PRODID", PRODID)
        cal.prop("CALSCALE", "GREGORIAN")
        cal.prop("METHOD", "PUBLISH")
        cal.text("X-WR-CALNAME", _("Planning: {name}").format(name=token.name))
        cal.text("X-WR-TIMEZONE", str(tz))
        cal.prop("REFRESH-INTERVAL;VALUE=DURATION", "PT1H")
        cal.prop("X-PUBLISHED-TTL", "PT1H")

        def begin(kind, obj):
            cal.prop("BEGIN", "VEVENT")
            cal.text("UID", f"{kind}-{obj.pk}@{host}")
            cal.prop("DTSTAMP", stamp)
            if getattr(obj, "last_updated", None):
                cal.prop("LAST-MODIFIED", _utc(obj.last_updated))

        def end(obj, details, categories):
            cal.text("DESCRIPTION", "\n".join(line for line in details if line is not None).strip())
            cal.prop("URL", escape_uri(absolute_url(obj.get_absolute_url())))
            cal.categories(categories)
            cal.prop("END", "VEVENT")

        for task in data.tasks:
            begin("task", task)
            span = calendar.task_span(task)
            if span["allDay"]:
                cal.prop("DTSTART;VALUE=DATE", _date(datetime.date.fromisoformat(span["start"])))
                cal.prop("DTEND;VALUE=DATE", _date(datetime.date.fromisoformat(span["end"])))
            else:
                # Task times are wall-clock values in the owner's calendar time zone.
                start = datetime.datetime.fromisoformat(span["start"]).replace(tzinfo=tz)
                cal.prop("DTSTART", _utc(start))
                if span["end"]:
                    cal.prop("DTEND", _utc(datetime.datetime.fromisoformat(span["end"]).replace(tzinfo=tz)))
            cal.text("SUMMARY", task.title)
            board = boards.get(task.board_id)
            status = statuses.get(task.status_id)
            details = [
                _("Board: {board}").format(board=board) if board else None,
                _("Status: {status}").format(status=status) if status else None,
                _("Priority: {priority}").format(priority=task.get_priority_display()),
            ]
            if task.description:
                details += ["", task.description]
            end(task, details, [_("Task"), board])

        for milestone in data.milestones:
            begin("milestone", milestone)
            cal.prop("DTSTART;VALUE=DATE", _date(milestone.due_date))
            cal.prop("DTEND;VALUE=DATE", _date(milestone.due_date + datetime.timedelta(days=1)))
            cal.text("SUMMARY", milestone.name)
            board = boards.get(milestone.board_id)
            details = [_("Board: {board}").format(board=board) if board else None, milestone.description or None]
            end(milestone, details, [_("Milestone"), board])

        for window in data.windows:
            begin("maintenance", window)
            cal.prop("DTSTART", _utc(window.starts_at))
            cal.prop("DTEND", _utc(window.effective_end))
            cal.text("SUMMARY", window.name)
            cal.prop("STATUS", WINDOW_STATUS.get(window.status, "CONFIRMED"))
            provider = providers.get(window.provider_id)
            details = [
                f"{window.get_kind_display()} · {window.get_status_display()}",
                _("Provider: {provider}").format(provider=provider) if provider else None,
            ]
            end(window, details, [str(window.get_kind_display())])

        cal.prop("END", "VCALENDAR")
        return cal.render()


def escape_uri(value):
    """A URI value: no escaping in RFC 5545, but control characters and spaces are never allowed."""
    return re.sub(r"[\x00-\x20\x7f]", "", value)
