"""
Calendar feed tokens and the iCalendar feed (M5; AD-9, SECURITY T6, T7, T10, T12, API_SPECIFICATION 7).

A token is a random 40-character URL-safe secret. Only its SHA-256 is stored, with the first 8 characters as a
display prefix; the secret is returned once, by ``create_token``. A token is usable while it is enabled, not
expired and its owner is active; the feed then runs with the owner's *current* permissions. Tokens are not
change-logged; creation, change, enabling/disabling and revocation are logged on the ``netbox_planning.security``
logger with the token's pk and prefix, never the secret.

Scope: ``all_boards`` = every board the owner can view; otherwise only the token's ``boards`` the owner can still
view. A scoped token whose boards were all deleted or hidden gives an empty calendar; it never widens.

The iCalendar document (``render_ics``) is built here from querysets restricted by the owner's view permission
(tasks, milestones, maintenance windows). Related names (board, status, milestone, team, provider) appear only when
the owner may view that object; people are never named. At most ``MAX_EVENTS`` events per feed; the range is
today − 7 days … today + min(days, ``calendar_max_days``). The rendered document is cached for ``CACHE_SECONDS``
(SECURITY T12), keyed by token pk and a digest of the token's settings, never by the secret.

Owner: the lead wrote the token lifecycle; the integration agent owns this module from M5 on.
"""

import datetime
import hashlib
import hmac
import logging
import re
import secrets
import unicodedata
from urllib.parse import urljoin

from circuits.models import Provider
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from netbox.plugins import get_plugin_config
from users.models import Group

from ..choices import MaintenanceStatusChoices
from ..models import Board, CalendarFeedToken, MaintenanceWindow, Milestone, Task, TaskStatus
from ..models.personal import FEED_DAYS_DEFAULT, FEED_DAYS_MAX, FEED_DAYS_MIN, FEED_KINDS
from . import calendar

logger = logging.getLogger("netbox_planning.security")

SECRET_LENGTH = 40
PREFIX_LENGTH = 8
MAX_TOKENS_PER_USER = 20
#: Hard cap on events in one feed (tasks first, then milestones, then maintenance windows).
MAX_EVENTS = 1000
#: Server-side cache lifetime of a rendered feed (SECURITY T12); clients get ``max-age`` of the same length.
CACHE_SECONDS = 300
#: ``Cache-Control: private, max-age`` sent to calendar clients.
CLIENT_MAX_AGE = 300
#: Bump to invalidate every cached feed when the rendering changes.
RENDER_VERSION = 1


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


def _clean_days(days):
    if isinstance(days, bool):
        return None
    if isinstance(days, int):
        return days
    if isinstance(days, str) and days.strip().isdigit():
        return int(days.strip())
    return None


def _clean(user, name, boards, include, days, expires):
    """Validate token fields; raises ``ValidationError`` with field errors (never a server error for bad input)."""
    errors = {}
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        errors["name"] = _("A name is required.")
    elif len(name) > 100:
        errors["name"] = _("Use at most 100 characters.")

    if include is None:
        include = list(FEED_KINDS)
    if not isinstance(include, (list, tuple)) or not all(isinstance(kind, str) for kind in include):
        include = []
    include = list(dict.fromkeys(include))
    if not include or any(kind not in FEED_KINDS for kind in include):
        errors["include"] = _("Choose at least one of: tasks, milestones, maintenance.")

    days = _clean_days(days)
    if days is None or not FEED_DAYS_MIN <= days <= FEED_DAYS_MAX:
        errors["days"] = _("Choose between {low} and {high} days.").format(low=FEED_DAYS_MIN, high=FEED_DAYS_MAX)

    if expires is not None:
        if not isinstance(expires, datetime.datetime):
            errors["expires"] = _("Enter a valid date and time.")
        elif timezone.is_naive(expires):
            errors["expires"] = _("Include a time zone in the expiry.")
        elif expires <= timezone.now():
            errors["expires"] = _("The expiry must be in the future.")

    board_ids = set()
    for board in boards or ():
        value = getattr(board, "pk", board)
        if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).strip().isdigit():
            errors["boards"] = _("Choose only boards you can view.")
            break
        board_ids.add(int(value))
    board_ids = sorted(board_ids)
    if board_ids and "boards" not in errors:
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
    again. No boards = every board the owner can view (``all_boards``). Raises ``ValidationError`` (field errors)
    for invalid input or when the user already has ``MAX_TOKENS_PER_USER`` tokens.
    """
    if user is None or not user.is_authenticated or not user.is_active:
        raise ValidationError(_("Sign in to create a calendar feed."))
    name, board_ids, include, days = _clean(user, name, boards, include, days, expires)
    with transaction.atomic(using=router.db_for_write(CalendarFeedToken)):
        # Lock the owner's row so concurrent creates cannot exceed the limit.
        list(get_user_model().objects.select_for_update().filter(pk=user.pk).values_list("pk", flat=True))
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
            all_boards=not board_ids,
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
    try:
        pk = int(pk)
    except (TypeError, ValueError):
        return False
    prefix = CalendarFeedToken.objects.filter(user=user, pk=pk).values_list("key_prefix", flat=True).first()
    deleted, _rows = CalendarFeedToken.objects.filter(user=user, pk=pk).delete()
    if deleted:
        logger.info("calendar feed token revoked: user=%s token=%s prefix=%s", user.pk, pk, prefix)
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
    validation is the same as ``create_token`` (including the board visibility check). Giving ``boards`` also sets
    the scope: an empty list means every board the owner can view. The secret never changes (revoke and create a
    new token instead).
    """
    if user is None or token.user_id != getattr(user, "pk", None):
        raise ValidationError(_("This is not your calendar feed."))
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
    was_enabled = token.enabled
    token.name, token.include, token.days = name, include, days
    if expires is not _UNSET:
        token.expires = expires
    if enabled is not _UNSET:
        token.enabled = bool(enabled)
    fields = ["name", "include", "days", "expires", "enabled"]
    if given_boards:
        token.all_boards = not board_ids
        fields.append("all_boards")
    with transaction.atomic(using=router.db_for_write(CalendarFeedToken)):
        token.save(update_fields=fields)
        if given_boards:
            token.boards.set(board_ids)
    changed = [
        field
        for field, value in (
            ("name", name),
            ("boards", boards),
            ("include", include),
            ("days", days),
            ("expires", expires),
            ("enabled", enabled),
        )
        if value is not _UNSET
    ]
    logger.info(
        "calendar feed token changed: user=%s token=%s prefix=%s fields=%s",
        user.pk,
        token.pk,
        token.key_prefix,
        ",".join(changed),
    )
    if token.enabled != was_enabled:
        logger.info(
            "calendar feed token %s: user=%s token=%s prefix=%s",
            "enabled" if token.enabled else "disabled",
            user.pk,
            token.pk,
            token.key_prefix,
        )
    return token


#: ``last_used`` is written at most this often per token (one conditional UPDATE, no read-modify-write race).
LAST_USED_INTERVAL = datetime.timedelta(minutes=1)


def touch(token, now=None):
    """Record use of ``token``; returns True when the row was updated (at most once per ``LAST_USED_INTERVAL``)."""
    now = now or timezone.now()
    updated = (
        CalendarFeedToken.objects.filter(pk=token.pk)
        .filter(Q(last_used__isnull=True) | Q(last_used__lt=now - LAST_USED_INTERVAL))
        .update(last_used=now)
    )
    if updated:
        token.last_used = now
    return bool(updated)


def absolute_url(path, request=None):
    """
    ``path`` as an absolute URL: from the plugin setting ``base_url`` when set, else from the request's host (which
    Django validates against ALLOWED_HOSTS; with ``ALLOWED_HOSTS = ['*']`` set ``base_url``). Path only without both.
    """
    base = get_plugin_config("netbox_planning", "base_url")
    if base:
        return urljoin(base if base.endswith("/") else base + "/", path)
    if request is not None:
        return request.build_absolute_uri(path)
    return path


def feed_host(request=None):
    """The host part of the feed's UIDs (``task-<id>@<host>``)."""
    from urllib.parse import urlsplit

    from django.http.request import split_domain_port

    base = get_plugin_config("netbox_planning", "base_url")
    if base:
        return urlsplit(base).hostname or "localhost"
    if request is not None:
        return split_domain_port(request.get_host())[0] or "localhost"
    return "localhost"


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


def feed_days(token):
    """The token's days, clamped to the ``calendar_max_days`` plugin setting."""
    limit = get_plugin_config("netbox_planning", "calendar_max_days") or FEED_DAYS_MAX
    return max(1, min(token.days, int(limit)))


def feed_window(user, token, now=None):
    """The feed's date range ``[start, end)`` in the owner's calendar time zone: today − 7 … today + days."""
    today = calendar.local_now(user, now).date()
    return today - datetime.timedelta(days=7), today + datetime.timedelta(days=feed_days(token) + 1)


class FeedRecords:
    def __init__(self, tz, tasks=(), milestones=(), windows=(), truncated=False):
        self.timezone = tz
        self.tasks, self.milestones, self.windows = list(tasks), list(milestones), list(windows)
        self.truncated = truncated


def scoped_boards(token):
    """
    None for an all-boards token; otherwise the IDs of the token's boards the owner can view now (possibly empty,
    which means an empty feed).
    """
    if token.all_boards:
        return None
    return sorted(
        Board.objects.restrict(token.user, "view").filter(pk__in=token.boards.values("pk")).values_list("pk", flat=True)
    )


def feed_records(token, now=None, board_ids=None):
    """
    The records of ``token``'s feed, each source restricted by the owner's current view permission and limited to
    the token's kinds, scope and window; at most ``MAX_EVENTS`` in all.
    """
    user = token.user
    tz = calendar.get_timezone(user)
    if not token.all_boards and not board_ids:
        return FeedRecords(tz)
    start, end = feed_window(user, token, now)
    include = set(token.include or ())
    budget = MAX_EVENTS
    tasks, milestones, windows = [], [], []
    if "tasks" in include:
        queryset = Task.objects.restrict(user, "view").in_range(start, end)
        if board_ids:
            queryset = queryset.filter(board_id__in=board_ids)
        tasks = list(queryset.order_by("_span_start", "pk")[: budget + 1])
        budget -= len(tasks)
    if "milestones" in include and budget > 0:
        queryset = Milestone.objects.restrict(user, "view").filter(due_date__gte=start, due_date__lt=end)
        if board_ids:
            queryset = queryset.filter(board_id__in=board_ids)
        milestones = list(queryset.order_by("due_date", "pk")[: budget + 1])
        budget -= len(milestones)
    if "maintenance" in include and budget > 0:
        range_start = datetime.datetime.combine(start, datetime.time(), tzinfo=tz)
        range_end = datetime.datetime.combine(end, datetime.time(), tzinfo=tz)
        windows = list(
            MaintenanceWindow.objects.restrict(user, "view")
            .overlapping(range_start, range_end)
            .order_by("starts_at", "pk")[: budget + 1]
        )
        budget -= len(windows)
    truncated = budget < 0
    if truncated:
        # One record too many was read to detect the cap; drop it from the last source that was read.
        for records in (windows, milestones, tasks):
            if records:
                records.pop()
                break
    return FeedRecords(tz, tasks, milestones, windows, truncated)


def _visible(model, user, pks, field="name"):
    pks = {pk for pk in pks if pk}
    if not pks:
        return {}
    return dict(model.objects.restrict(user, "view").filter(pk__in=pks).values_list("pk", field))


def _cache_key(token, board_ids, language, host, base, today):
    parts = (
        RENDER_VERSION,
        token.name,
        sorted(token.include or ()),
        feed_days(token),
        token.all_boards,
        board_ids,
        token.expires.isoformat() if token.expires else "",
        language,
        host,
        base,
        today.isoformat(),
    )
    digest = hashlib.sha256(repr(parts).encode()).hexdigest()[:32]
    return f"netbox_planning:ics:{token.pk}:{digest}"


def render_ics(token, *, host, absolute_url, now=None, use_cache=True):
    """
    The iCalendar document (str) for ``token`` (API_SPECIFICATION 7). ``host`` builds the UIDs
    (``task-<id>@<host>``), ``absolute_url(path)`` the URL properties. Rendered in the owner's language and cached
    for ``CACHE_SECONDS`` per token and settings.
    """
    user = token.user
    now = now or timezone.now()
    language = user.config.get("locale.language") or translation.get_language() or "en"
    board_ids = scoped_boards(token)
    key = None
    if use_cache and CACHE_SECONDS:
        today = calendar.local_now(user, now).date()
        key = _cache_key(token, board_ids, language, host, absolute_url("/"), today)
        try:
            cached = cache.get(key)
        except Exception:  # a cache outage must not break the feed
            cached = None
        if cached is not None:
            return cached
    with translation.override(language):
        body = _render(token, board_ids, host=host, absolute_url=absolute_url, now=now)
    if key is not None:
        try:
            cache.set(key, body, CACHE_SECONDS)
        except Exception:  # a cache outage must not break the feed
            logger.debug("calendar feed cache unavailable: token=%s", token.pk)
    return body


def _render(token, board_ids, *, host, absolute_url, now):
    user = token.user
    data = feed_records(token, now, board_ids)
    tz = data.timezone
    tasks, milestones, windows = data.tasks, data.milestones, data.windows
    boards = _visible(Board, user, [t.board_id for t in tasks] + [m.board_id for m in milestones])
    statuses = _visible(TaskStatus, user, [t.status_id for t in tasks])
    task_milestones = _visible(Milestone, user, [t.milestone_id for t in tasks])
    teams = _visible(Group, user, [t.team_id for t in tasks])
    providers = _visible(Provider, user, [w.provider_id for w in windows])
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

    def labelled(label, value):
        return label.format(value=value) if value else None

    for task in tasks:
        begin("task", task)
        span = calendar.task_span(task)
        if span["allDay"]:
            cal.prop("DTSTART;VALUE=DATE", _date(datetime.date.fromisoformat(span["start"])))
            cal.prop("DTEND;VALUE=DATE", _date(datetime.date.fromisoformat(span["end"])))
        else:
            # Task times are wall-clock values in the owner's calendar time zone.
            cal.prop("DTSTART", _utc(datetime.datetime.fromisoformat(span["start"]).replace(tzinfo=tz)))
            if span["end"]:
                cal.prop("DTEND", _utc(datetime.datetime.fromisoformat(span["end"]).replace(tzinfo=tz)))
        cal.text("SUMMARY", task.title)
        board = boards.get(task.board_id)
        details = [
            labelled(_("Board: {value}"), board),
            labelled(_("Status: {value}"), statuses.get(task.status_id)),
            labelled(_("Priority: {value}"), task.get_priority_display()),
            labelled(_("Milestone: {value}"), task_milestones.get(task.milestone_id)),
            labelled(_("Team: {value}"), teams.get(task.team_id)),
        ]
        if task.description:
            details += ["", task.description]
        end(task, details, [_("Task"), board])

    for milestone in milestones:
        begin("milestone", milestone)
        cal.prop("DTSTART;VALUE=DATE", _date(milestone.due_date))
        cal.prop("DTEND;VALUE=DATE", _date(milestone.due_date + datetime.timedelta(days=1)))
        cal.text("SUMMARY", milestone.name)
        board = boards.get(milestone.board_id)
        end(milestone, [labelled(_("Board: {value}"), board), milestone.description or None], [_("Milestone"), board])

    for window in windows:
        begin("maintenance", window)
        cal.prop("DTSTART", _utc(window.starts_at))
        cal.prop("DTEND", _utc(window.effective_end))
        cal.text("SUMMARY", window.name)
        cal.prop("STATUS", WINDOW_STATUS.get(window.status, "CONFIRMED"))
        details = [
            f"{window.get_kind_display()} · {window.get_status_display()}",
            labelled(_("Provider: {value}"), providers.get(window.provider_id)),
        ]
        end(window, details, [str(window.get_kind_display())])

    cal.prop("END", "VCALENDAR")
    return cal.render()


def escape_uri(value):
    """A URI value: no escaping in RFC 5545, but control characters and spaces are never allowed."""
    return re.sub(r"[\x00-\x20\x7f]", "", value)
