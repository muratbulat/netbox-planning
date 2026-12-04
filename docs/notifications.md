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
  Mails are plain text, in your NetBox language, and contain the task
  title, board and status (only if you may view them), the due date and a
  link. They are sent by a background job on the `low` queue, or directly
  if the job queue (Redis) is unavailable; the NetBox RQ worker must
  process the `low` queue.
- **Links in e-mails** are absolute only when the plugin setting `base_url`
  is set; otherwise they are paths (e.g. `/plugins/planning/tasks/42/`).
  Set `base_url` if you enable e-mail.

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
