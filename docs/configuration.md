# Configuration

All settings are optional and go in `PLUGINS_CONFIG["netbox_planning"]` in
NetBox's `configuration.py`. Restart `netbox` (and `netbox-rq`) after a
change.

```python
PLUGINS_CONFIG = {
    "netbox_planning": {
        "base_url": "https://netbox.example.com",
        "require_approval": True,
    },
}
```

| Key | Default | Meaning |
|---|---|---|
| `object_tab_models` | `dcim.device`, `dcim.site`, `dcim.rack`, `dcim.interface`, `circuits.circuit`, `ipam.prefix`, `ipam.ipaddress`, `ipam.vlan`, `virtualization.virtualmachine` | Models whose object pages get the *Tasks* and *Planned changes* tabs, the *Plan change* and *Add task* buttons, the overdue and planned-change alerts and the upcoming-maintenance panel. Registered at startup. |
| `linkable_models` | `None` (all public models) | Restrict the object types tasks and maintenance impacts can link to; a list of `"app_label.model"` strings. A fixed deny-list always applies. |
| `plannable_models` | `None` (all public models with a REST API) | Restrict the object types that planned changes can edit or create; a list of `"app_label.model"` strings. A hard deny-list (users, permissions, tokens, core internals, scripts, webhooks and similar) always applies ([planned changes](planned-changes.md)). |
| `require_approval` | `True` | A planned change must be approved before it is applied. `False` lets a planned change be applied without approval. |
| `allow_self_approval` | `False` | `True` lets the person who planned a change approve it. |
| `column_page_size` | `100` | Cards loaded per Kanban column at first; the rest load on request ([Kanban](kanban.md)). |
| `calendar_max_days` | `800` | Longest date range the calendar JSON and iCalendar feeds will serve. |
| `reminder_lookahead_days` | `7` | Tasks due within this many days count as *Due soon* in *My work* and in the daily reminder. |
| `email_notifications` | `True` | Send notification e-mails (needs NetBox mail settings and the RQ worker; users can opt out individually). `False` leaves only the bell. |
| `default_email_language` | `None` | Language of planning e-mails for users who did not choose one: `"en"`, `"tr"`, or `None` for each recipient's NetBox language. See [notifications.md](notifications.md#e-mail-language). |
| `notification_max_recipients` | `200` | At most this many users are notified per event. |
| `base_url` | `None` | Absolute base URL, for example `https://netbox.example.com`. Used for the links in notification e-mails (without it they are paths) and for calendar feed addresses and event links (without it the request's host is used, which needs a restrictive `ALLOWED_HOSTS`). Set it when you enable e-mail or use feeds. |
| `personal_owner_group` | `None` | Name of an existing NetBox **owner group** (*Users > Owner Groups*, for example `Personal workspaces`) in which the plugin files the personal owners it creates for users who pick *My personal workspace* ([workspaces](workspaces.md#creating-a-board)). `None` creates them without a group. The group is never created automatically: a name that does not exist makes personal board creation fail with a message asking for an administrator. Existing personal owners are not moved. |

## Per-user preferences

In **user menu > Preferences**, section *Plugins*:

- **Calendar time zone**: decides what "today" and "now" are on the calendar
  and in *My work*; empty uses NetBox's `TIME_ZONE`.
- Five e-mail switches (assigned, queued for my team, comments, mentions,
  daily reminder), see [notifications](notifications.md#opting-out).

## E-mail

E-mail uses NetBox's own mail configuration (`MAILERS` in NetBox 4.7). The
plugin sends nothing unless a default mailer is configured. See
[notifications](notifications.md).
