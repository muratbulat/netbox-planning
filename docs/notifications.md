# Notifications

> **Status:** the notification backend is still being integrated in M5.
> Items marked *(to be confirmed)* follow the specification and will be
> checked against the implementation before the milestone is accepted.

The plugin tells people about work that concerns them through NetBox's own
notifications (the bell in the top bar) and, optionally, by e-mail.

## Events and recipients

Recipients are always active users who may view the task when the
notification is sent; the person who made the change is never notified
about it.

| What happens | Event type | Who is notified | Channel |
|---|---|---|---|
| Someone is added as an assignee (form, bulk edit, REST, Kanban drawer, integration API) | `netbox_planning.task_assigned` | The new assignees | Bell + e-mail |
| A team is set or changed on a task (also on create) | `netbox_planning.task_queued` | Active members of the team who are not already assigned | Bell + e-mail |
| A journal entry (comment) is added to a task | `netbox_planning.task_commented` | Assignees, the creator and earlier commenters, except those mentioned in it | Bell + e-mail |
| `@username` in that journal entry | `netbox_planning.task_mentioned` | The mentioned users (unknown or ineligible names are ignored silently) | Bell + e-mail |
| Daily reminder | `netbox_planning.task_due` | Users with open work that is overdue or due within `reminder_lookahead_days` | E-mail digest; a bell notification for each newly overdue task |

"Work" follows the *My work* rule ([my-work.md](my-work.md)): tasks
assigned to you, and tasks queued on your team with nobody assigned.

Nobody is notified twice for the same thing: a repeated save, a retried
job or a second reminder run on the same day does not send again. A bell
notification for a task replaces the previous unread one for the same
task.

## Bell and e-mail

- **Bell**: always created; it cannot be turned off. It appears in NetBox's
  notification list and links to the task. NetBox stores the task title
  with the notification, so a later rename does not change it.
- **E-mail**: sent only when the administrator enabled it
  (`email_notifications`), NetBox has a mail server configured (`EMAIL`),
  you have an e-mail address in your profile, and you have not opted out.
  Mails are plain text, in your NetBox language, and contain the task
  title, board and status (only if you may view them), the due date and a
  link. They are sent by a background job (low-priority queue), or directly
  if the job queue is unavailable.

## Opting out

In your NetBox preferences (**user menu › Preferences**,
`/user/preferences/`), section *Planning*, switch off the e-mails you do
not want: assigned, queued on your team, comments, mentions, daily
reminder. All are on by default. The bell notifications stay. *(to be
confirmed: preference labels)*

## Daily reminder

A NetBox system job runs every hour and sends each user at most one digest
per day, in the user's calendar time zone, listing their overdue tasks and
tasks due within `reminder_lookahead_days`. A task that has become overdue
also gets one bell notification per due date; rescheduling it re-arms the
reminder. No cron job is needed; NetBox's RQ worker must be running.
*(to be confirmed: the local hour of the digest and the job name shown
under System › Jobs)*

## Settings

In `PLUGINS_CONFIG["netbox_planning"]`:

| Setting | Default | Meaning |
|---|---|---|
| `email_notifications` | `True` | Master switch for planning e-mails; the bell is unaffected |
| `reminder_lookahead_days` | `7` | "Due soon": reminders and the *Due soon* bucket of My work cover this many days |
| `base_url` | `None` | Absolute base for links in e-mails and calendar feeds, e.g. `"https://netbox.example.com"`. Without it, links outside a request (the reminder job) are paths only. Set it whenever `ALLOWED_HOSTS = ['*']` |

## Event rules

The planning event types can trigger NetBox **event rules** (webhooks,
scripts, notification groups). Unlike the plugin's own notifications,
event rules do not check whether each recipient may view the task: every
member of a notification group is notified and a webhook receives the
task. Target them accordingly. *(to be confirmed: which events reach the
event pipeline, and what happens outside a web request)*

Design and security details: [security T6, T11](architecture/SECURITY_AND_PERMISSIONS.md),
[extension points A25](architecture/NETBOX_EXTENSION_POINTS.md).
