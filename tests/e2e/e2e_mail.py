"""
E-mail delivery through the real code path to a local SMTP sink (tests/e2e/README.md, docs/development.md).

No browser. The isolated instance is configured (e2e_configuration.py, ``NBP_E2E_EMAIL_PORT``) to send to
``tools/lab/smtp_sink.py`` on 127.0.0.1, which stores each message as an .eml file. The suite makes the plugin send
its notifications the way production does: the change is saved (signals), the e-mail job is queued on the ``low`` RQ
queue of this instance's Redis database, a burst worker (``e2e.sh rqworker``) runs it, and the plugin's hourly
reminder job is enqueued and run the same way. Then it reads the received messages.

Checked: recipients (only the eligible users, only ``@example.invalid`` addresses), one message per recipient and
event, subject and body in each recipient's language (English, Turkish), links built from ``base_url`` (absolute,
pointing at the task and at My work), board/status/due date in the body, the sender, no secrets or tokens, no HTML
and no header injection from a title; opted-out users, users without an address and users who may not view the task
get nothing (the bell for the opted-out user is still created); a second run of the reminder job sends nothing more.
Synthetic data only (tests/e2e/seed_m7.py).
"""

import datetime
import email
import email.policy
import json
import os
import re
import subprocess
import sys
import time
import zoneinfo

from e2e_common import E2E_DIR, PORT, check, e2e, finish, output_dir, record, seed

OUT = output_dir("mail")
INBOX = OUT / "inbox"
SINK = E2E_DIR.parent.parent / "tools" / "lab" / "smtp_sink.py"
BASE_URL = f"http://127.0.0.1:{PORT}"
SECRET_WORDS = re.compile(r"token|secret|password|passwd|sessionid|csrf|api[_-]?key|bearer", re.I)

# ------------------------------------------------------------------ the sink
sink = subprocess.Popen([sys.executable, str(SINK), "--dir", str(INBOX)], stdout=subprocess.PIPE, text=True)
try:
    port = int(sink.stdout.readline().split()[1])
    os.environ["NBP_E2E_EMAIL_PORT"] = str(port)  # inherited by every e2e.sh call below (shell, seed, rqworker)
    seed()

    def py(code):
        return e2e("shell", stdin=code)

    def run_worker():
        out = e2e("rqworker")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (INBOX.exists()):
            time.sleep(0.1)  # (the sink writes before the worker's SMTP reply: this only guards the very first start)
        return out

    def inbox():
        messages = []
        for path in sorted(INBOX.glob("*.eml")):
            raw = path.read_bytes()
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            body = msg.get_body(preferencelist=("plain", "html"))
            messages.append(
                {
                    "file": path.name,
                    "msg": msg,
                    "to": str(msg["To"]),
                    "envelope_to": str(msg["X-Sink-Envelope-To"]).strip("<> "),
                    "subject": str(msg["Subject"]),
                    "body": body.get_content() if body else "",
                    "type": body.get_content_type() if body else "",
                    "raw": raw.decode("utf-8", "replace"),
                }
            )
        return messages

    def to(messages, address):
        return [m for m in messages if address in m["to"]]

    # ============================================================ 1. assignment e-mails through the RQ job
    out = py(
        "import json\n"
        "from django.contrib.auth import get_user_model\n"
        "from netbox_planning.models import Board, Task\n"
        "U = get_user_model()\n"
        "ops = Board.objects.get(slug='ops')\n"
        "task = Task.objects.create(board=ops, status=ops.statuses.get(name='To do'),"
        " title='M7 Rack the new switch', due_date=__import__('datetime').date(2030, 1, 15))\n"
        "task.assignees.add(*U.objects.filter(username__startswith='e2e-mail-'))\n"
        "from django_rq import get_queue\n"
        "print('QUEUED ' + str(get_queue('low').count))\n"
        "print('TASK ' + str(task.pk))\n"
    )
    queued = int(re.search(r"^QUEUED (\d+)", out, re.M).group(1))
    task_pk = int(re.search(r"^TASK (\d+)", out, re.M).group(1))
    check("assigned: the e-mail job is queued on the low queue (nothing is sent inline)", lambda: (queued >= 1, queued))
    check("assigned: nothing was delivered before the worker ran", lambda: (not inbox(), len(inbox())))
    worker_output = run_worker()
    check(
        "assigned: the worker ran the job",
        lambda: (
            "EmailNotificationJob" in worker_output or "handle" in worker_output or "Job OK" in worker_output,
            worker_output[-300:],
        ),
    )
    messages = inbox()
    addresses = sorted(m["envelope_to"] for m in messages)
    check(
        "assigned: only eligible users get a message (not opted out, with an address, may view the task)",
        lambda: (addresses == ["mail-en@example.invalid", "mail-tr@example.invalid"], addresses),
    )
    check(
        "assigned: every recipient address is @example.invalid",
        lambda: (all(a.endswith("@example.invalid") for a in addresses), addresses),
    )
    en = to(messages, "mail-en@")
    tr = to(messages, "mail-tr@")
    en_msg, tr_msg = (en or [None])[0], (tr or [None])[0]
    if en_msg and tr_msg:
        check(
            "assigned (en): subject",
            lambda: (en_msg["subject"] == "[NetBox] Assigned to you: M7 Rack the new switch", en_msg["subject"]),
        )
        check(
            "assigned (en): body is English",
            lambda: ("You were assigned to a task." in en_msg["body"], en_msg["body"][:120]),
        )
        check(
            "assigned (tr): subject and body are Turkish, not English",
            lambda: (
                "Assigned to you" not in tr_msg["subject"]
                and "You were assigned" not in tr_msg["body"]
                and "M7 Rack the new switch" in tr_msg["subject"],
                tr_msg["subject"] + " | " + tr_msg["body"][:100],
            ),
        )
        for label, m in (("en", en_msg), ("tr", tr_msg)):
            url = f"{BASE_URL}/plugins/planning/tasks/{task_pk}/"
            check(
                f"assigned ({label}): the link is absolute, built from base_url, and points at the task",
                lambda m=m, url=url: (url in m["body"], m["body"]),
            )
            check(
                f"assigned ({label}): board, status and due date are in the body",
                lambda m=m: (all(x in m["body"] for x in ("Ops", "To do", "2030-01-15")), m["body"]),
            )
            check(
                f"assigned ({label}): plain text, UTF-8, sender is the configured address",
                lambda m=m: (
                    m["type"] == "text/plain" and "planning@example.invalid" in str(m["msg"]["From"]),
                    (m["type"], str(m["msg"]["From"])),
                ),
            )
            check(
                f"assigned ({label}): no secrets, tokens or session data",
                lambda m=m: (
                    not SECRET_WORDS.search(m["raw"].split("\n\n", 1)[0] + m["body"].replace("preferences", "")),
                    SECRET_WORDS.findall(m["body"]),
                ),
            )
            check(
                f"assigned ({label}): no header injection (one Subject, no Bcc/Cc)",
                lambda m=m: (
                    len(m["msg"].get_all("Subject")) == 1 and not m["msg"]["Bcc"] and not m["msg"]["Cc"],
                    list(m["msg"].keys()),
                ),
            )
    else:
        record("assigned: both messages arrived", False, f"en={bool(en_msg)} tr={bool(tr_msg)}")
    bell = py(
        "from extras.models import Notification\n"
        "print('BELLS ' + ','.join(f'{n.user.username}:{n.event_type}' for n in Notification.objects"
        ".filter(user__username__startswith='e2e-mail-').order_by('user__username')))\n"
    )
    bells = re.search(r"^BELLS (.*)$", bell, re.M).group(1)
    check(
        "assigned: the opted-out user still has the bell notification; the user who may not view the task has none",
        lambda: ("e2e-mail-off:" in bells and "e2e-mail-blind:" not in bells, bells),
    )

    # ============================================================ 2. a title cannot inject headers
    before = len(inbox())
    py(
        "from django.contrib.auth import get_user_model\n"
        "from netbox_planning.models import Board, Task\n"
        "ops = Board.objects.get(slug='ops')\n"
        "task = Task.objects.create(board=ops, status=ops.statuses.get(name='To do'),"
        " title='M7 Evil <b>bold</b>\\r\\nBcc: attacker@example.invalid')\n"
        "task.assignees.add(get_user_model().objects.get(username='e2e-mail-en'))\n"
    )
    run_worker()
    fresh = inbox()[before:]
    check("title: one more message for the assignee", lambda: (len(fresh) == 1, len(fresh)))
    if fresh:
        m = fresh[0]
        check(
            "title: line breaks in the title do not add headers (no Bcc, single Subject)",
            lambda: (
                not m["msg"]["Bcc"] and len(m["msg"].get_all("Subject")) == 1 and "attacker@" not in m["envelope_to"],
                m["envelope_to"],
            ),
        )

    # ============================================================ 3. the reminder job (RQ) and its idempotence
    zone = next(
        (
            name
            for name in ("Pacific/Kiritimati", "Pacific/Auckland", "Europe/Copenhagen", "America/Los_Angeles", "UTC")
            if 7 <= datetime.datetime.now(zoneinfo.ZoneInfo(name)).hour <= 21
        ),
        "UTC",
    )  # a calendar zone where it is past 06:00 now: the digest is sent from 06:00 local time
    before = len(inbox())
    py(
        "import datetime\n"
        "from django.contrib.auth import get_user_model\n"
        "from netbox_planning.models import Board, Task\n"
        "from netbox_planning.services.calendar import TIMEZONE_PREFERENCE, local_now\n"
        "U = get_user_model()\n"
        "ops = Board.objects.get(slug='ops')\n"
        "for name in ('e2e-mail-en', 'e2e-mail-tr'):\n"
        "    user = U.objects.get(username=name)\n"
        f"    user.config.set(TIMEZONE_PREFERENCE, '{zone}', commit=True)\n"
        "    local = local_now(user).date()\n"
        "    t = Task.objects.create(board=ops, status=ops.statuses.get(name='To do'), title='M7 Late work ' + name,"
        " due_date=local - datetime.timedelta(days=2))\n"
        "    t.assignees.add(user)\n"
        "from netbox_planning.jobs import PlanningReminderJob\n"
        "PlanningReminderJob.enqueue(queue_name='default')\n"
    )
    run_worker()  # runs the queued assignment e-mails of the setup and the reminder job (which queues the digests)
    run_worker()  # runs the digest e-mail job
    digests = [
        m for m in inbox()[before:] if "M7 Late work" not in m["subject"]
    ]  # the setup's assignment e-mails excluded
    digest_to = sorted(m["envelope_to"] for m in digests)
    check(
        "reminder: one digest per user with open work (en and tr), none for the others",
        lambda: (digest_to == ["mail-en@example.invalid", "mail-tr@example.invalid"], digest_to),
    )
    d_en = (to(digests, "mail-en@") or [None])[0]
    d_tr = (to(digests, "mail-tr@") or [None])[0]
    if d_en and d_tr:
        check(
            "reminder (en): subject counts and English body",
            lambda: (
                re.search(r"Your work: \d+ overdue", d_en["subject"]) is not None and "overdue" in d_en["body"].lower(),
                d_en["subject"],
            ),
        )
        check(
            "reminder (tr): subject and body are Turkish",
            lambda: ("Your work" not in d_tr["subject"] and "overdue" not in d_tr["body"].lower(), d_tr["subject"]),
        )
        for label, m in (("en", d_en), ("tr", d_tr)):
            check(
                f"reminder ({label}): links to My work and to the task are absolute (base_url)",
                lambda m=m: (
                    f"{BASE_URL}/plugins/planning/my-work/" in m["body"]
                    and f"{BASE_URL}/plugins/planning/tasks/" in m["body"],
                    m["body"],
                ),
            )
            check(
                f"reminder ({label}): no secrets, tokens or session data",
                lambda m=m: (
                    not SECRET_WORDS.search(m["body"].replace("preferences", "")),
                    SECRET_WORDS.findall(m["body"]),
                ),
            )
    else:
        record("reminder: both digests arrived", False, f"en={bool(d_en)} tr={bool(d_tr)}")
    after_first = len(inbox())
    py("from netbox_planning.jobs import PlanningReminderJob\nPlanningReminderJob.enqueue(queue_name='default')\n")
    run_worker()
    run_worker()
    check(
        "reminder: a second run on the same day sends nothing more",
        lambda: (len(inbox()) == after_first, (after_first, len(inbox()))),
    )
    check(
        "all received messages are for @example.invalid addresses only",
        lambda: (
            all(m["envelope_to"].endswith("@example.invalid") for m in inbox()),
            sorted({m["envelope_to"] for m in inbox()}),
        ),
    )
    (OUT / "summary.json").write_text(
        json.dumps(
            [{"file": m["file"], "to": m["envelope_to"], "subject": m["subject"]} for m in inbox()],
            indent=1,
            ensure_ascii=False,
        ),
        "utf-8",
    )
finally:
    sink.terminate()
    sink.wait(timeout=10)

finish("mail")
