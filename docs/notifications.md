# Notifications

The plugin tells people about work that concerns them through NetBox's own
notifications (the bell in the top bar) and, optionally, by e-mail.

## Events and recipients

Recipients are always active users who may view the task when the
notification is delivered (after the change is saved); the person who made
the change is never notified about it. A change that is rolled back
notifies nobody.

| What happens | Event type | Who is notified | Channel |
|---|---|---|---|
| Someone is added as an assignee (form, bulk edit, REST, Kanban drawer, integration API) | `netbox_planning.task_assigned` | The new assignees | Bell + e-mail |
| A team is set or changed on a task (also on create) | `netbox_planning.task_queued` | Members of the team who are not assigned to the task | Bell + e-mail |
| A journal entry (comment) is added to a task | `netbox_planning.task_commented` | Assignees, the creator and earlier commenters, except those mentioned in it | Bell + e-mail |
| `@username` in that journal entry | `netbox_planning.task_mentioned` | The mentioned users (unknown or ineligible names are ignored silently) | Bell + e-mail |
| Reminder job | `netbox_planning.task_due` | Users with open work that is overdue or due within `reminder_lookahead_days` | Daily e-mail digest; a bell notification for each newly overdue task |

"Work" follows the *My work* rule ([my-work.md](my-work.md)): tasks
assigned to you, and tasks queued on your team with nobody assigned.
Journal entries without an author (such as the plugin's own note when a
linked object is deleted) notify nobody.

Nobody is notified twice for the same thing: a repeated save, a retried
job or a second reminder run on the same day does not send again.

## Bell and e-mail

- **Bell**: always created; it cannot be turned off. There is one entry per
  task: a newer planning event for the same task replaces the older one and
  marks it unread again. NetBox stores the task title with the
  notification, so a later rename does not change it, and it stays readable
  even if you later lose access to the task.
- **E-mail**: sent only when the administrator enabled it
  (`email_notifications`), NetBox has a mail server configured (`EMAIL`),
  you have an e-mail address in your profile, and you have not opted out.
  Mails have an HTML part and a plain-text alternative, in your e-mail
  language (below). They are sent by a background job on the `low` queue, or directly
  if the job queue (Redis) is unavailable; the NetBox RQ worker must
  process the `low` queue.
- **Links in e-mails** need the plugin setting `base_url`. With it, a mail
  has a *View task* (or *My work*) button and a link to your preferences.
  Without it there is no button or link, only the path as text (e.g.
  `/plugins/planning/tasks/42/`): NetBox has no setting for its own public
  address, and the request's `Host` header can be spoofed, so it is never
  used. Set `base_url` if you enable e-mail. Following a link requires the
  usual NetBox sign-in and `view` permission on the task.

## What an e-mail contains

| Item | Shown |
|---|---|
| Task title, ID, due date and time | Always (due date if the task has one) |
| Priority | Unless it is *None* |
| Board, status | Only if you may view them |
| Name of the person who acted | Only if you may view that user (`users.view_user`) |
| Start of the description (300 characters) | "Assigned" and "queued" mails |
| Comment text | Never |

Names you and your colleagues typed (tasks, boards, statuses, descriptions)
are not translated.

![Assignment e-mail in English](images/email-assigned-en.png)

![Assignment e-mail in Turkish](images/email-assigned-tr.png)

The layout uses tables and inline styles, loads nothing from the network and
follows the mail client's dark mode where the client supports it. It was
checked in Chromium only, not in Outlook, Gmail or Apple Mail.

## E-mail language

The first of these that applies decides the language of your planning
e-mails:

1. your **E-mail language** preference, if you chose English or Türkçe;
2. the plugin setting `default_email_language`, if the administrator set it
   (skipped if you chose *Use NetBox language*);
3. your NetBox language;
4. the installation's `LANGUAGE_CODE`.

The preference is in your NetBox preferences, section *Plugins*:

| Value | Meaning |
|---|---|
| Use plugin default (default) | Steps 2 to 4 |
| Use NetBox language | Steps 3 and 4 |
| English / Türkçe | That language |

The language is chosen per recipient when the mail is written, whoever caused
it and whichever worker sends it. If your NetBox language has no planning
translation, the plugin's own texts are in English. To add a language, see
[development.md](development.md#adding-an-e-mail-language).

## Opting out

In your NetBox preferences (**user menu › Preferences**,
`/user/preferences/`), section *Plugins*, set any of these to *Do not
send*:

| Preference | E-mail |
|---|---|
| E-mail when assigned | You are assigned to a planning task |
| E-mail when queued for my team | A task is queued for one of your teams |
| E-mail on comments | A new comment on a task you are assigned to, created or commented on |
| E-mail when mentioned | Someone mentions you (`@username`) |
| Daily planning reminder | The daily digest |

All are *Send* by default. The bell notifications stay. The same page has
*Calendar time zone*, which decides what "today" means for reminders and
My work.

## Reminders

The system job **Planning reminders** runs every hour (listed under
*Operations › Jobs*; no cron job is needed, but NetBox's RQ worker must be
running). On each run, for every user with open work:

- each task that has become overdue gets one bell notification, once per
  due moment (rescheduling the task re-arms it);
- from **06:00 in the user's calendar time zone**, the first run sends one
  digest e-mail per local day: counts of overdue, due today and due soon
  tasks, the first 20 tasks with links, and a link to My work. Nothing is
  sent on days without such work.

The job also deletes delivery records older than 90 days.

## Settings

In `PLUGINS_CONFIG["netbox_planning"]`:

| Setting | Default | Meaning |
|---|---|---|
| `email_notifications` | `True` | Master switch for planning e-mails; the bell is unaffected |
| `default_email_language` | `None` | E-mail language for users who did not choose one: `"en"`, `"tr"`, or `None` for their NetBox language |
| `reminder_lookahead_days` | `7` | "Due soon": reminders and the *Due soon* bucket of My work cover this many days |
| `base_url` | `None` | Absolute base for links in e-mails and calendar feeds, e.g. `"https://netbox.example.com"`. Without it, e-mail links are paths. Set it whenever `ALLOWED_HOSTS = ['*']` |

## Event rules

The planning event types can trigger NetBox **event rules** (webhooks,
scripts, notifications to groups) that select the event type and the
*Task* object type. The plugin pushes the event into NetBox's event
pipeline whenever a request context exists: web and REST requests, NetBox
scripts, the integration API and the plugin's own jobs (so reminder events
are included). A change made by plain code with no request context (for
example in `nbshell`) still delivers bell and e-mail but triggers no event
rule.

Unlike the plugin's own notifications, event rules do not check whether
each recipient may view the task: every member of a notification group is
notified and a webhook receives the task. Target them accordingly.

Design and security details: [security 2c, T6, T11](architecture/SECURITY_AND_PERMISSIONS.md),
[extension points A25](architecture/NETBOX_EXTENSION_POINTS.md).
