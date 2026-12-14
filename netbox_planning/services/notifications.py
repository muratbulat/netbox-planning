"""
Planning notifications (M5; ARCHITECTURE 4.4, NETBOX_EXTENSION_POINTS 7-8, A8).

Triggers (receivers in ``signals.py``; the reminder job in ``jobs.py``):

========================  ==============  ======================================================================
Trigger                   Event           Recipients
========================  ==============  ======================================================================
assignee added            TASK_ASSIGNED   the new assignees (still assigned when the change commits)
team set or changed       TASK_QUEUED     active members of the team who are not assigned to the task
journal entry on a task   TASK_COMMENTED  assignees, creator and earlier commenters, minus anyone mentioned
``@username`` in it       TASK_MENTIONED  the mentioned users; unknown names are ignored silently (T11)
hourly system job         TASK_DUE        users with open work overdue or due soon: one e-mail digest per local
                                          day, a bell entry per newly overdue task (once per due moment)
========================  ==============  ======================================================================

Every recipient must be active, must not be the person who acted, and must be allowed to view the task *when the
notification is delivered* (after the change committed) and again when its e-mail is sent; otherwise they get
nothing, neither bell nor e-mail (SECURITY_AND_PERMISSIONS T6, T11). ``is_active`` is checked explicitly: NetBox's
``restrict()`` treats an inactive superuser as a superuser. Mentions resolve by exact username, at most
``MAX_MENTIONS`` per journal entry; unknown, inactive and hidden names are all ignored alike, and nothing tells the
author which names matched. At most ``notification_max_recipients`` users (plugin setting, default 200) are
notified per event; the rest are skipped with a warning in the log. Neither the bell nor the e-mail contains the
comment text.

Delivery. Receivers only register ``transaction.on_commit`` callbacks: a rolled-back change notifies nobody. The
bell (``extras.Notification``, one row per task and user; a newer planning event replaces the older one, unread)
is written inline. E-mail goes through ``jobs.EmailNotificationJob`` on the ``low`` queue; when the queue cannot be
reached (Redis down) the mail is sent inline instead. Mail is sent only if the plugin setting
``email_notifications`` is on, a mailer is configured, the recipient has an address and has not opted out
(preferences ``email_*``), with ``send_mail()`` (finding 7), as a plain-text message with an HTML alternative, in the
language of ``email_language()``. It names the task, its board and status only if the recipient may view them, its ID,
priority and due moment, the person who acted only if the recipient may view that user, and a link; "assigned" and
"queued" mails add the start of the task description.
Links are absolute only when the plugin setting ``base_url`` is set, otherwise they are paths; the request's host
is never used (the Host header can be spoofed when ``ALLOWED_HOSTS`` is permissive). Subjects never contain line
breaks. A failing send is logged and skips that recipient only. Job arguments, names and logs carry ids and receipt
keys only, never titles, addresses or comment text (``core.Job`` is visible to anyone with ``core.view_job``).

Idempotency. Each delivery first claims a ``NotificationReceipt`` (user, key); only a new receipt delivers.
Keys: ``<event>:<task>:<occurrence>`` where the occurrence is the journal entry for comments and mentions, and for
assignments and team changes the id of the request (or of the integration call's change-logging context) that
made the change, else an id fixed on the task instance. The reminder digest uses ``reminder:<local date>``, the
overdue bell ``due:<task>:<due_key>``, and every e-mail ``mail:<key>``. A receipt and its bell entry are written in
one transaction. The e-mail receipt is claimed by the job (or the inline fallback), not before enqueueing, in one
transaction with the send: a repeated or concurrent delivery of the same key finds the receipt and sends nothing,
and a failed send leaves no receipt, so the mail is sent at most once (a failed send is not retried
automatically). Receipts older than ``RECEIPT_RETENTION_DAYS`` are pruned, except ``due:`` receipts of tasks that
are still open and past due (so the overdue bell is not repeated).

Event rules. Registered event types do not fire by themselves (finding 8). When a request context is active
(a web or API request, a NetBox script, the integration API and the plugin's jobs, which run in
``utils.context.change_logging``) the delivery adds one event per task and event type to NetBox's event queue;
it is processed with the request's other events, so event rules (webhooks, scripts, notifications) selecting the
planning event type and the Task object type run. A change made with no request context at all (plain ORM code in a
shell or another process) delivers bell and e-mail but pushes no event.
"""

import datetime
import logging
import re
import uuid
from functools import partial

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.text import Truncator
from django.utils.translation import gettext as _
from netbox.context import current_request, events_queue
from netbox.plugins import get_plugin_config

from .. import events
from ..choices import TaskPriorityChoices
from ..models import Board, NotificationReceipt, Task, TaskStatus
from ..preferences import EMAIL_LANGUAGES, NETBOX_LANGUAGE
from .visibility import visible_user_ids

__all__ = (
    "EVENT_KEYS",
    "PREFERENCES",
    "deliver",
    "mentioned_usernames",
    "prune_receipts",
    "queue_emails",
    "send_emails",
    "send_reminders",
)

logger = logging.getLogger("netbox_planning.notifications")
User = get_user_model()

#: Short names used in receipt keys.
EVENT_KEYS = {
    events.TASK_ASSIGNED: "assigned",
    events.TASK_QUEUED: "queued",
    events.TASK_COMMENTED: "commented",
    events.TASK_MENTIONED: "mentioned",
    events.TASK_DUE: "due",
}
#: Opt-out preference per event (preferences.py; stored as ``plugins.netbox_planning.<name>``).
PREFERENCES = {
    events.TASK_ASSIGNED: "email_assigned",
    events.TASK_QUEUED: "email_queued",
    events.TASK_COMMENTED: "email_commented",
    events.TASK_MENTIONED: "email_mentioned",
    events.TASK_DUE: "email_reminder",
}
OPT_OUT = "off"
RECEIPT_RETENTION_DAYS = 90
#: ``@mentions`` resolved per journal entry; further names are ignored.
MAX_MENTIONS = 20
#: Default of the ``notification_max_recipients`` plugin setting (users notified per event).
DEFAULT_MAX_RECIPIENTS = 200
#: Digests are sent on the first run of the reminder job at or after this local hour.
REMINDER_LOCAL_HOUR = 6
DIGEST_MAX_TASKS = 20
#: Length of the task description shown in "assigned" and "queued" e-mails.
DESCRIPTION_EXCERPT_CHARS = 300
EMAIL_QUEUE = "low"

# ``@name``: Django usernames allow letters, digits and ``@.+-_``. Not preceded by a word character (e-mail
# addresses), and a trailing dot (end of a sentence) is not part of the name.
MENTION_RE = re.compile(r"(?<![\w@])@([\w.+-]+)")


#
# Helpers
#


def _setting(name, default=None):
    try:
        value = get_plugin_config("netbox_planning", name)
    except Exception:  # noqa: BLE001 - plugin config missing in odd contexts
        return default
    return default if value is None else value


def current_actor():
    """The user of the active request context, if any (also the integration API's and jobs' context)."""
    request = current_request.get()
    user = getattr(request, "user", None)
    return user if user is not None and getattr(user, "is_authenticated", False) else None


def occurrence_id(instance=None):
    """
    Identifies one change for the receipt keys: the active request's id, else an id fixed on ``instance`` so a
    repeated signal for the same change maps to the same key.
    """
    request = current_request.get()
    request_id = getattr(request, "id", None)
    if request_id:
        return str(request_id)
    if instance is not None:
        if not getattr(instance, "_nbp_occurrence", None):
            instance._nbp_occurrence = uuid.uuid4().hex
        return instance._nbp_occurrence
    return uuid.uuid4().hex


def configured_base_url():
    return str(_setting("base_url", "") or "").rstrip("/")


def mentioned_usernames(text):
    """The first ``MAX_MENTIONS`` distinct ``@names`` of ``text`` (exact spelling)."""
    names = []
    for match in MENTION_RE.finditer(text or ""):
        name = match.group(1).rstrip(".")
        if name and name not in names:
            names.append(name)
            if len(names) >= MAX_MENTIONS:
                break
    return set(names)


def max_recipients():
    try:
        return max(1, int(_setting("notification_max_recipients", DEFAULT_MAX_RECIPIENTS)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_RECIPIENTS


def may_view(user, model, pk):
    """``user`` is active and may view the row (restrict() alone lets an inactive superuser through)."""
    if pk is None or user is None or not user.is_active:
        return False
    return model.objects.restrict(user, "view").filter(pk=pk).exists()


def claim(user, key):
    """Claim the receipt (user, key); True only for the first claim. Safe under concurrency (unique constraint)."""
    _receipt, created = NotificationReceipt.objects.get_or_create(user=user, key=key[:100])
    return created


def bell(user, task, event_type):
    from extras.models import Notification

    Notification.objects.update_or_create(
        object_type=ContentType.objects.get_for_model(Task),
        object_id=task.pk,
        user=user,
        defaults={"event_type": event_type, "read": None},
    )


def push_event(event_type, task):
    """Queue the planning event for NetBox's event pipeline (event rules) if a request context is active."""
    request = current_request.get()
    if request is None:
        return False
    from core.models import ObjectType
    from extras.events import EventContext

    queue = events_queue.get()
    queue[f"{task._meta.label_lower}:{task.pk}:{event_type}"] = EventContext(
        object_type=ObjectType.objects.get_for_model(task),
        object_id=task.pk,
        object=task,
        event_type=event_type,
        snapshots={"prechange": None, "postchange": None},
        object_change_ids=[],
        request=request,
        user=getattr(request, "user", None),
    )
    return True


def _candidates(user_ids, actor_id):
    return User.objects.filter(pk__in=set(user_ids), is_active=True).exclude(pk=actor_id).order_by("pk")


#
# Task events
#


def schedule(event_type, task, *, actor=None, user_ids=(), team_id=None, entry_id=None, occurrence=None):
    """Deliver ``event_type`` for ``task`` once the current transaction commits (immediately outside one)."""
    callback = partial(
        deliver,
        event_type,
        task.pk,
        actor_id=getattr(actor, "pk", None),
        occurrence=occurrence or _occurrence(task, entry_id, team_id),
        user_ids=tuple(user_ids),
        team_id=team_id,
        entry_id=entry_id,
    )
    transaction.on_commit(callback)


def _occurrence(task, entry_id, team_id):
    if entry_id:
        return str(entry_id)
    occurrence = occurrence_id(task)
    return f"{occurrence}:{team_id}" if team_id else occurrence


def recipients(event_type, task, *, actor_id=None, user_ids=(), team_id=None, entry_id=None):
    """Recipients of a task event before the per-user checks (active, not the actor, may view the task)."""
    assigned = set(task.assignees.values_list("pk", flat=True))
    if event_type == events.TASK_ASSIGNED:
        ids = set(user_ids) & assigned
    elif event_type == events.TASK_QUEUED:
        if not team_id or task.team_id != team_id:
            return []
        ids = set(User.objects.filter(groups__pk=team_id).values_list("pk", flat=True)) - assigned
    elif event_type in (events.TASK_COMMENTED, events.TASK_MENTIONED):
        entry = _journal_entry(entry_id)
        if entry is None:
            return []
        mentioned = set(
            User.objects.filter(username__in=mentioned_usernames(entry.comments)).values_list("pk", flat=True)
        )
        if event_type == events.TASK_MENTIONED:
            ids = mentioned
        else:
            from extras.models import JournalEntry

            earlier = JournalEntry.objects.filter(
                assigned_object_type=ContentType.objects.get_for_model(Task),
                assigned_object_id=task.pk,
                pk__lt=entry.pk,
                created_by__isnull=False,
            ).values_list("created_by_id", flat=True)
            ids = (assigned | {task.created_by_id} | set(earlier)) - mentioned
    else:
        ids = set(user_ids)
    candidates = _candidates(ids - {None}, actor_id)
    limit = max_recipients()
    users = list(candidates[: limit + 1])
    if len(users) > limit:
        logger.warning("Task %s: %s recipients capped at %d", task.pk, EVENT_KEYS[event_type], limit)
        users = users[:limit]
    return users


def _journal_entry(entry_id):
    if not entry_id:
        return None
    from extras.models import JournalEntry

    return JournalEntry.objects.filter(pk=entry_id).first()


def deliver(event_type, task_id, *, actor_id=None, occurrence, user_ids=(), team_id=None, entry_id=None):
    """
    Deliver one task event: for each recipient who may view the task now, claim the receipt, write the bell entry
    and queue the e-mail. Returns the users notified (new receipts only).
    """
    task = Task.objects.filter(pk=task_id).select_related("board", "status").first()
    if task is None:
        return []
    push_event(event_type, task)
    key_prefix = f"{EVENT_KEYS[event_type]}:{task.pk}:{occurrence}"
    delivered = []
    mails = []
    for user in recipients(event_type, task, actor_id=actor_id, user_ids=user_ids, team_id=team_id, entry_id=entry_id):
        if not may_view(user, Task, task.pk):
            continue
        with transaction.atomic():
            if not claim(user, key_prefix):
                continue
            bell(user, task, event_type)
        delivered.append(user)
        if wants_email(user, event_type):
            mails.append({"user": user.pk, "key": key_prefix, "event": event_type, "task": task.pk, "actor": actor_id})
    if mails:
        queue_emails(mails)
    return delivered


#
# E-mail
#


def mailer_configured():
    mailers = getattr(settings, "MAILERS", None)
    if mailers is None:
        return bool(getattr(settings, "EMAIL_BACKEND", ""))
    default = mailers.get("default") or {}
    backend = default.get("BACKEND", "")
    if not backend:
        return False
    if backend.endswith("smtp.EmailBackend"):
        return bool((default.get("OPTIONS") or {}).get("host"))
    return True


def email_enabled():
    return bool(_setting("email_notifications", True)) and mailer_configured()


def wants_email(user, event_type):
    if not email_enabled() or not user.email:
        return False
    preference = PREFERENCES.get(event_type)
    if preference is None:
        return False
    return user.config.get(f"plugins.netbox_planning.{preference}") != OPT_OUT


def _enqueue(items):
    """Enqueue ``jobs.EmailNotificationJob`` on the ``low`` queue; raises when the queue cannot be reached."""
    from core.choices import JobNotificationChoices
    from core.models import Job
    from django_rq import get_connection

    from ..jobs import EmailNotificationJob

    get_connection(EMAIL_QUEUE).ping()
    job = None
    try:
        # Job.enqueue() pushes to RQ on commit: the inner atomic block makes that happen here, so a failure is
        # raised to the caller (and the job row of the failed attempt can be removed).
        with transaction.atomic():
            job = EmailNotificationJob.enqueue(
                queue_name=EMAIL_QUEUE, notifications=JobNotificationChoices.NOTIFICATION_NEVER, items=items
            )
    except Exception:
        if job is not None and job.pk:
            Job.objects.filter(pk=job.pk).delete()
        raise
    return job


def queue_emails(items):
    """Send ``items`` through the e-mail job; inline when the queue is unreachable (Redis down)."""
    try:
        return _enqueue(items)
    except Exception as error:  # noqa: BLE001 - any queue failure falls back to inline delivery
        logger.warning("E-mail queue unavailable (%s); sending %d notification e-mail(s) inline", error, len(items))
        return send_emails(items)


def send_emails(items):
    """Send each e-mail once (receipt ``mail:<key>``). Returns the number of mails sent. Used by the job and inline."""
    sent = 0
    for item in items:
        try:
            sent += _send_email(item)
        except Exception:  # noqa: BLE001 - one failing recipient must not stop the others
            logger.exception("Notification e-mail %s for user %s failed", item.get("key"), item.get("user"))
    return sent


def _send_email(item):
    # Checked again at send time: active, address and opt-in (wants_email), may view the task (render_email).
    user = User.objects.filter(pk=item.get("user"), is_active=True).first()
    if user is None or not wants_email(user, item.get("event")):
        return 0
    message = render_email(user, item)
    if message is None:
        return 0
    subject, body, html = message
    # M7: no database transaction stays open during the SMTP exchange. The receipt is committed first (concurrent
    # senders see it and skip the mail); a failed send removes it so a later attempt retries. A crash between the
    # two loses that one mail rather than sending it twice.
    key = f"mail:{item['key']}"
    with transaction.atomic():
        if not claim(user, key):
            return 0
    try:
        sender = getattr(settings, "SERVER_EMAIL", None) or None
        send_mail(subject, body, sender, [user.email], html_message=html)
    except Exception:
        NotificationReceipt.objects.filter(user=user, key=key[:100]).delete()
        raise
    return 1


def clean_subject(text):
    """One line: CR, LF and other line breaks would let a title inject mail headers or break the subject."""
    return " ".join(str(text).split())


def email_language(user):
    """
    The language of the e-mails to ``user``, first match: their own e-mail language; the plugin setting
    ``default_email_language`` (skipped if they chose the NetBox language); their NetBox language; ``LANGUAGE_CODE``.
    """
    offered = dict(EMAIL_LANGUAGES)
    chosen = user.config.get("plugins.netbox_planning.email_language")
    if chosen in offered:
        return chosen
    if chosen != NETBOX_LANGUAGE:
        default = _setting("default_email_language")
        if default in offered:
            return default
        if default:
            logger.warning("Ignoring unsupported default_email_language setting")
    return user.config.get("locale.language") or settings.LANGUAGE_CODE


def _link(base, path):
    return f"{base or ''}{path}"


def _due_text(task):
    if not task.due_date:
        return ""
    text = task.due_date.isoformat()
    if task.due_time:
        text += " " + task.due_time.strftime("%H:%M")
    return text


def _display_name(user):
    return user.get_full_name() or user.get_username()


def _actor_name(recipient, actor_id):
    """The acting user's name, only if the recipient may view that user (the rule of services.visibility)."""
    if actor_id not in visible_user_ids(recipient, {actor_id}):
        return ""
    actor = User.objects.filter(pk=actor_id).first()
    return _display_name(actor) if actor is not None else ""


def _preferences_path():
    from django.urls import NoReverseMatch, reverse

    try:
        return reverse("account:preferences")
    except NoReverseMatch:
        return "/user/preferences/"


def _render(template, user, base, subject, context):
    """(subject, text body, HTML body) of the e-mail ``template``, rendered in the active language."""
    preferences_url = _link(base, _preferences_path())
    context = {
        **context,
        "name": _display_name(user),
        "language": translation.get_language(),
        "subject": subject,
        "preferences_url": preferences_url,
        # A path is not a usable link in a mail client: buttons and links need the ``base_url`` setting.
        "linked": context["url"].startswith(("https://", "http://")),
    }
    subject = clean_subject(getattr(settings, "EMAIL_SUBJECT_PREFIX", "") + subject)
    text = render_to_string(f"netbox_planning/email/{template}.txt", context)
    return subject, text, render_to_string(f"netbox_planning/email/{template}.html", context)


def task_context(user, task, base):
    """What a recipient may read about a task: board and status only if they may view them."""
    return {
        "id": task.pk,
        "reference": f"#{task.pk}",
        "priority": task.get_priority_display() if task.priority != TaskPriorityChoices.NONE else "",
        "title": task.title,
        "board": task.board.name if may_view(user, Board, task.board_id) else "",
        "status": task.status.name if may_view(user, TaskStatus, task.status_id) else "",
        "due": _due_text(task),
        "url": _link(base, task.get_absolute_url()),
    }


def render_email(user, item):
    """(subject, text, HTML) for ``item`` in the recipient's language, or None if there is nothing to send anymore."""
    event_type = item.get("event")
    with translation.override(email_language(user)):
        if event_type == events.TASK_DUE:
            context = digest_context(user, configured_base_url(), now=item.get("now"))
            if context is None:
                return None
            subject = _("Your work: {overdue} overdue, {today} due today, {soon} due soon").format(**context["counts"])
            return _render("reminder", user, configured_base_url(), subject, context)
        task = Task.objects.filter(pk=item.get("task")).select_related("board", "status").first()
        if task is None or not may_view(user, Task, task.pk):
            return None
        headlines = {
            events.TASK_ASSIGNED: _("You were assigned to a task."),
            events.TASK_QUEUED: _("A task was queued for your team."),
            events.TASK_COMMENTED: _("A task you follow has a new comment."),
            events.TASK_MENTIONED: _("You were mentioned in a comment on a task."),
        }
        subjects = {
            events.TASK_ASSIGNED: _("Assigned to you: {title}"),
            events.TASK_QUEUED: _("Queued for your team: {title}"),
            events.TASK_COMMENTED: _("New comment: {title}"),
            events.TASK_MENTIONED: _("You were mentioned: {title}"),
        }
        if event_type not in subjects:
            return None
        actor_labels = {
            events.TASK_ASSIGNED: _("Assigned by"),
            events.TASK_QUEUED: _("Queued by"),
            events.TASK_COMMENTED: _("Comment by"),
            events.TASK_MENTIONED: _("Mentioned by"),
        }
        context = task_context(user, task, configured_base_url())
        context["headline"] = headlines[event_type]
        context["actor_label"] = actor_labels[event_type]
        context["actor"] = _actor_name(user, item.get("actor"))
        if event_type in (events.TASK_ASSIGNED, events.TASK_QUEUED):
            excerpt = " ".join(task.description.split())
            context["description"] = Truncator(excerpt).chars(DESCRIPTION_EXCERPT_CHARS)
        subject = subjects[event_type].format(title=task.title)
        return _render("task", user, configured_base_url(), subject, context)


#
# Reminders (hourly system job)
#


def digest_context(user, base, *, now=None):
    """The reminder digest for ``user``: counts and the first tasks per group, or None if nothing is due."""
    from . import calendar, my_work

    if isinstance(now, str):
        now = datetime.datetime.fromisoformat(now)
    local = calendar.local_now(user, now)
    filters = my_work.bucket_filters(local.date(), local.time(), my_work.lookahead_days())
    queryset = my_work.scope_queryset(user, "mine")
    base_qs = Task.objects.filter(pk__in=queryset.values("pk"))
    counts = base_qs.aggregate(**{key: Count("pk", filter=filters[key]) for key in ("overdue", "today", "upcoming")})
    counts = {"overdue": counts["overdue"], "today": counts["today"], "soon": counts["upcoming"]}
    if not any(counts.values()):
        return None
    due = filters["overdue"] | filters["today"] | filters["upcoming"]
    tasks = list(my_work.ordered(base_qs.filter(due)).select_related("board", "status")[:DIGEST_MAX_TASKS])
    boards = set(
        Board.objects.restrict(user, "view").filter(pk__in={t.board_id for t in tasks}).values_list("pk", flat=True)
    )
    rows = []
    for task in tasks:
        rows.append(
            {
                "title": task.title,
                "board": task.board.name if task.board_id in boards else "",
                "due": _due_text(task),
                "overdue": task.is_overdue(local.date(), local.time()),
                "url": _link(base, task.get_absolute_url()),
            }
        )
    return {
        "counts": counts,
        "tasks": rows,
        "more": max(0, sum(counts.values()) - len(rows)),
        "url": _link(base, _my_work_path()),
    }


def _my_work_path():
    from django.urls import NoReverseMatch, reverse

    try:
        return reverse("plugins:netbox_planning:my_work")
    except NoReverseMatch:
        return "/"


def reminder_candidates(now=None):
    """Active users who may have open dated work within the lookahead (a superset; per-user checks follow)."""
    from . import my_work

    now = now or timezone.now()
    # Any time zone's local date lies within a day of the UTC date.
    horizon = now.date() + datetime.timedelta(days=my_work.lookahead_days() + 1)
    dated = Task.objects.open().filter(due_date__lte=horizon)
    assigned = dated.filter(assignees__isnull=False).values("assignees")
    teams = dated.filter(assignees__isnull=True, team__isnull=False).values("team")
    return User.objects.filter(Q(pk__in=assigned) | Q(groups__in=teams), is_active=True).distinct().order_by("pk")


def send_reminders(now=None):
    """
    One pass of the reminder job. Per user and local day at most one digest e-mail (receipt ``reminder:<date>``,
    sent from ``REMINDER_LOCAL_HOUR``); a bell entry per overdue task once per due moment (``due:<task>:<key>``).
    Returns ``{"users": n, "bells": n, "digests": n}``.
    """
    from . import calendar, my_work

    now = now or timezone.now()
    stats = {"users": 0, "bells": 0, "digests": 0}
    mails = []
    for user in reminder_candidates(now):
        if not user.is_active:
            continue
        stats["users"] += 1
        local = calendar.local_now(user, now)
        overdue = list(my_work.scope_queryset(user, "mine").overdue(local.date(), local.time()).order_by("pk"))
        for task in overdue:
            # The receipt and the bell commit together (M7): a failing bell leaves no receipt, so the next pass
            # retries it; one failing bell does not stop the others.
            try:
                with transaction.atomic():
                    if not claim(user, f"due:{task.pk}:{task.due_key}"):
                        continue
                    bell(user, task, events.TASK_DUE)
                    push_event(events.TASK_DUE, task)
            except Exception:  # noqa: BLE001
                logger.exception("Due bell for task %s and user %s failed", task.pk, user.pk)
                continue
            stats["bells"] += 1
        if local.hour < REMINDER_LOCAL_HOUR:
            continue
        has_work = (
            overdue
            or my_work.scope_queryset(user, "mine")
            .filter(
                due_date__gte=local.date(),
                due_date__lte=local.date() + datetime.timedelta(days=my_work.lookahead_days()),
            )
            .exists()
        )
        if not has_work:
            continue
        key = f"reminder:{local.date().isoformat()}"
        if not claim(user, key):
            continue
        stats["digests"] += 1
        if wants_email(user, events.TASK_DUE):
            mails.append({"user": user.pk, "key": key, "event": events.TASK_DUE, "now": now.isoformat()})
    if mails:
        queue_emails(mails)
    return stats


def prune_receipts(now=None):
    """
    Delete receipts older than ``RECEIPT_RETENTION_DAYS``, except ``due:`` receipts of tasks that are still open and
    past due (in any time zone) for the same due moment. Returns the number deleted.
    """
    now = now or timezone.now()
    old = NotificationReceipt.objects.filter(created__lt=now - datetime.timedelta(days=RECEIPT_RETENTION_DAYS))
    keep = set()
    due = list(old.filter(key__startswith="due:").values_list("pk", "key"))
    if due:
        task_ids = set()
        for _pk, key in due:
            part = key.split(":")[1] if key.count(":") >= 2 else ""
            if part.isdigit():
                task_ids.add(int(part))
        # Any time zone's local date is at most a day ahead of the UTC date.
        horizon = now.date() + datetime.timedelta(days=1)
        still_due = {
            f"due:{task.pk}:{task.due_key}"
            for task in Task.objects.open().filter(pk__in=task_ids, due_date__lte=horizon)
        }
        keep = {pk for pk, key in due if key in still_due}
    deleted, _detail = old.exclude(pk__in=keep).delete()
    return deleted
