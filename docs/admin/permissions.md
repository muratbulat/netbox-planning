# Permissions for workspaces (administrator guide)

How to make boards visible only to the people they are for, using NetBox
object permissions, groups and owners. Read [Workspaces](../workspaces.md)
first for what users see.

**This guide describes the configuration in
[`docs/examples/workspace-permissions.json`](../examples/workspace-permissions.json).
It is the configuration the automated tests load and verify**
(`tests/test_workspaces.py`): a copy of the file is created as real
ObjectPermissions and checked against synthetic users, boards, tasks, comments,
change records, notifications, search, the REST API, GraphQL and the calendar.
The tests were run against plain NetBox groups. **Real LDAP or Active Directory
was not tested**: directory groups were simulated with NetBox groups of the same
names, so the directory mapping below is a description of how it should work,
not a verified setup.

All names (`planning-users`, `team-network`, `Team workspaces`, `example.com`)
are synthetic. Rename them, but keep the constraints consistent with your
names.

## How access is decided

1. NetBox object permissions decide everything. A permission lists object
   types, actions (`view`, `add`, `change`, `delete`, plus custom actions) and
   optional **constraints**, and is granted to groups or users. A user may do an
   action on a row if **any** permission allows it. NetBox has **no deny rule**.
2. A **board's owner** is its audience: the permissions in this guide say
   "boards whose owner includes me" (`owner__users` is `$user`, or
   `owner__user_groups__user` is `$user`).
3. Tasks, columns, milestones, links, references and planned changes need their
   own permission **and** access to their board (task, for links and
   references). The plugin enforces the parent rule itself, so these
   permissions can be left unconstrained. See
   [SECURITY_AND_PERMISSIONS §1.4](../architecture/SECURITY_AND_PERMISSIONS.md#14-parent-visibility).
4. NetBox's own comments (journal entries) and change log are not scoped by
   board. The plugin gives them lookups so you can constrain them
   ([journal and change-log permissions](#journal-and-change-log-permissions)).
5. Superusers bypass everything.

## Prerequisites

- `EXEMPT_VIEW_PERMISSIONS` must **not** contain `*`, or any
  `netbox_planning.*`, `extras.journalentry`, `core.objectchange`,
  `extras.notification`, `extras.subscription` or `users.owner` entry. The system
  checks below warn about it.
- Users must sign in: keep NetBox's default `LOGIN_REQUIRED = True`
  (anonymous access is deprecated in NetBox).
- Do not leave an old broad grant in place (for example a *Planning viewer*
  permission with no constraints): it silently reaches every board. Replace
  those grants ([transition checklist](#transition-checklist)).

## Owner groups and owners

NetBox groups owners in **owner groups** (*Users > Owner Groups*). The reference
configuration uses three, matched by name in the constraints:

| Owner group | Owners in it | Members of each owner |
|---|---|---|
| **Team workspaces** | one owner per team | exactly one user group (for example `team-network`) and no users |
| **Shared workspaces** | owners for cross-team boards | two or more groups |
| **Personal workspaces** | one owner per person, created on demand | exactly that user and no groups |

Create **Team workspaces** and **Shared workspaces** and their owners yourself
(*Users > Owners*). Create **Personal workspaces** too and set
`personal_owner_group` to its name ([configuration](../configuration.md)): the
plugin then files the personal owners it creates there. The plugin never
creates an owner group; if `personal_owner_group` names a missing one, personal
board creation fails with a message asking for an administrator.

Owners are the audience: a team owner reaches everyone in its group, so keep
the membership of owners and groups under the same control as permissions. Whoever may
add or change owners (`users.add_owner`, `users.change_owner`) can widen any
board's audience, so give those permissions to administrators only. The
[audit command](#audit-command) lists them.

## Groups and directory (LDAP / AD) mapping

The permissions are granted to NetBox **groups**. Map each one to a group in
your directory, so that membership is managed where your organisation already
manages it:

| NetBox group | Purpose | Example directory group |
|---|---|---|
| `planning-users` | see their workspaces, work on tasks | `CN=NB-Planning-Users,OU=Groups,DC=example,DC=com` |
| `planning-readonly` | see their workspaces, change nothing | `CN=NB-Planning-ReadOnly,...` |
| `planning-managers` | manage boards and columns of their teams | `CN=NB-Planning-Managers,...` |
| `planning-personal` | create personal boards | `CN=NB-Planning-Personal,...` |
| `planning-sharers` | give boards to shared owners | `CN=NB-Planning-Sharers,...` |
| `planning-owner-admins` | move boards between workspaces | `CN=NB-Planning-OwnerAdmins,...` |
| `team-network`, `team-systems`, ... | **the audience** of a team board: members of the group are members of its team owner | `CN=Team-Network,...` |

Group membership is cumulative: an ordinary planner is in `planning-users` and
in one or more team groups; a team lead is also in `planning-managers`.

With NetBox's LDAP backend (django-auth-ldap) the usual way to get directory
groups into NetBox is group mirroring, as in NetBox's LDAP installation guide:

```python
# configuration.py or ldap_config.py (not tested with this plugin)
AUTH_LDAP_GROUP_TYPE = GroupOfNamesType()       # NestedGroupOfNamesType() for nested AD groups
AUTH_LDAP_MIRROR_GROUPS = True                   # mirror directory groups as NetBox groups at login
AUTH_LDAP_FIND_GROUP_PERMS = True
```

Things to confirm in your own environment, because they were **not** tested
here:

- Mirrored groups appear in *Users > Groups* under the directory group's name;
  the owners and ObjectPermissions refer to those NetBox groups. Create the
  owners (`owner__user_groups`) after the first user has signed in, or create
  the groups by hand with the same names.
- Mirroring runs when a user **signs in**. A user removed from a directory group
  keeps access until the next sign-in (and an open session is not interrupted).
  Combine group changes with deactivating leavers.
- `AUTH_LDAP_MIRROR_GROUPS` can be limited to named groups in
  django-auth-ldap; make sure the team and `planning-*` groups are included.

## Reference permissions

Create these ObjectPermissions (*Admin > Permissions > Object permissions*, or
`POST /api/users/permissions/`; the REST API takes object types as
`app_label.model` strings and groups as ids). Constraints are the JSON of the
form's *Constraints* field. A list of objects is an OR; keys within one object
are an AND. `"$user"` is the requesting user. A permission with no constraints
is shown as such.

The custom actions `create_personal`, `share` and `transfer` appear as
checkboxes for *Planning | board* in the permission form.

### 1. Planning: view boards of my workspaces

A board is visible to the users and the group members of its owner.

| | |
|---|---|
| Object types | `netbox_planning.board` |
| Actions | `view` |
| Groups | `planning-users`, `planning-readonly`, `planning-managers`, `planning-personal` |

Constraints (a list of objects is an OR):

```json
[
  {"owner__users": "$user"},
  {"owner__user_groups__user": "$user"}
]
```

### 2. Planning: view board content

No constraint needed: the plugin limits every child to boards the user may view.

| | |
|---|---|
| Object types | `netbox_planning.taskstatus`, `netbox_planning.milestone`, `netbox_planning.task`, `netbox_planning.taskobject`, `netbox_planning.taskreference`, `netbox_planning.plannedchange` |
| Actions | `view` |
| Groups | `planning-users`, `planning-readonly`, `planning-managers`, `planning-personal` |

Constraints: none.

### 3. Planning: work on tasks

Create, edit, move and link tasks on the boards the user may view.

| | |
|---|---|
| Object types | `netbox_planning.task`, `netbox_planning.taskobject`, `netbox_planning.taskreference` |
| Actions | `add`, `change`, `delete` |
| Groups | `planning-users`, `planning-managers`, `planning-personal` |

Constraints: none.

### 4. Planning: comments

Journal entries of other objects as before; planning comments only on boards of the user's workspaces.

| | |
|---|---|
| Object types | `extras.journalentry` |
| Actions | `view` |
| Groups | `planning-users`, `planning-readonly`, `planning-managers`, `planning-personal` |

Constraints (a list of objects is an OR):

```json
[
  {"assigned_object_type__app_label__regex": "^(?!netbox_planning$)"},
  {"netbox_planning_board__owner__users": "$user"},
  {"netbox_planning_board__owner__user_groups__user": "$user"},
  {"netbox_planning_task__board__owner__users": "$user"},
  {"netbox_planning_task__board__owner__user_groups__user": "$user"},
  {"netbox_planning_milestone__board__owner__users": "$user"},
  {"netbox_planning_milestone__board__owner__user_groups__user": "$user"},
  {"netbox_planning_taskstatus__board__owner__users": "$user"},
  {"netbox_planning_taskstatus__board__owner__user_groups__user": "$user"},
  {"netbox_planning_plannedchange__task__board__owner__users": "$user"},
  {"netbox_planning_plannedchange__task__board__owner__user_groups__user": "$user"},
  {"assigned_object_type__app_label": "netbox_planning", "assigned_object_type__model": "maintenancewindow"}
]
```

### 5. Planning: write comments

Same scope as reading comments.

| | |
|---|---|
| Object types | `extras.journalentry` |
| Actions | `add` |
| Groups | `planning-users`, `planning-managers`, `planning-personal` |

Constraints (a list of objects is an OR):

```json
[
  {"assigned_object_type__app_label__regex": "^(?!netbox_planning$)"},
  {"netbox_planning_board__owner__users": "$user"},
  {"netbox_planning_board__owner__user_groups__user": "$user"},
  {"netbox_planning_task__board__owner__users": "$user"},
  {"netbox_planning_task__board__owner__user_groups__user": "$user"},
  {"netbox_planning_milestone__board__owner__users": "$user"},
  {"netbox_planning_milestone__board__owner__user_groups__user": "$user"},
  {"netbox_planning_taskstatus__board__owner__users": "$user"},
  {"netbox_planning_taskstatus__board__owner__user_groups__user": "$user"},
  {"netbox_planning_plannedchange__task__board__owner__users": "$user"},
  {"netbox_planning_plannedchange__task__board__owner__user_groups__user": "$user"},
  {"assigned_object_type__app_label": "netbox_planning", "assigned_object_type__model": "maintenancewindow"}
]
```

### 6. Planning: change history

Change records of other objects as before; planning history only for boards of the user's workspaces.

| | |
|---|---|
| Object types | `core.objectchange` |
| Actions | `view` |
| Groups | `planning-users`, `planning-readonly`, `planning-managers`, `planning-personal` |

Constraints (a list of objects is an OR):

```json
[
  {"changed_object_type__app_label__regex": "^(?!netbox_planning$)"},
  {"netbox_planning_board__owner__users": "$user"},
  {"netbox_planning_board__owner__user_groups__user": "$user"},
  {"netbox_planning_task__board__owner__users": "$user"},
  {"netbox_planning_task__board__owner__user_groups__user": "$user"},
  {"netbox_planning_milestone__board__owner__users": "$user"},
  {"netbox_planning_milestone__board__owner__user_groups__user": "$user"},
  {"netbox_planning_taskstatus__board__owner__users": "$user"},
  {"netbox_planning_taskstatus__board__owner__user_groups__user": "$user"},
  {"netbox_planning_taskobject__task__board__owner__users": "$user"},
  {"netbox_planning_taskobject__task__board__owner__user_groups__user": "$user"},
  {"netbox_planning_taskreference__task__board__owner__users": "$user"},
  {"netbox_planning_taskreference__task__board__owner__user_groups__user": "$user"},
  {"netbox_planning_plannedchange__task__board__owner__users": "$user"},
  {"netbox_planning_plannedchange__task__board__owner__user_groups__user": "$user"},
  {"changed_object_type__app_label": "netbox_planning", "changed_object_type__model__in": ["maintenancewindow", "maintenanceimpact"]}
]
```

### 7. Planning: see people and teams

Needed to pick assignees and teams. Constrain it if user names are confidential in your organisation.

| | |
|---|---|
| Object types | `users.user`, `users.group` |
| Actions | `view` |
| Groups | `planning-users`, `planning-readonly`, `planning-managers`, `planning-personal` |

Constraints: none.

### 8. Planning: manage boards of my teams

Boards of team owners (owner group 'Team workspaces') that include one of the manager's groups.

| | |
|---|---|
| Object types | `netbox_planning.board` |
| Actions | `add`, `change`, `delete` |
| Groups | `planning-managers` |

Constraints (a list of objects is an OR):

```json
[
  {"owner__group__name": "Team workspaces", "owner__user_groups__user": "$user"}
]
```

### 9. Planning: manage columns and milestones of my teams

Columns and milestones on boards of the manager's groups (template columns stay with administrators).

| | |
|---|---|
| Object types | `netbox_planning.taskstatus`, `netbox_planning.milestone` |
| Actions | `add`, `change`, `delete` |
| Groups | `planning-managers` |

Constraints (a list of objects is an OR):

```json
[
  {"board__owner__group__name": "Team workspaces", "board__owner__user_groups__user": "$user"}
]
```

### 10. Planning: personal boards

Self-service personal workspace: boards whose owner is only the user.

| | |
|---|---|
| Object types | `netbox_planning.board` |
| Actions | `add`, `change`, `delete`, `create_personal` |
| Groups | `planning-personal` |

Constraints (a list of objects is an OR):

```json
[
  {"owner__users": "$user", "owner__user_groups__isnull": true}
]
```

### 11. Planning: columns and milestones of personal boards

Columns and milestones of the user's personal boards.

| | |
|---|---|
| Object types | `netbox_planning.taskstatus`, `netbox_planning.milestone` |
| Actions | `add`, `change`, `delete` |
| Groups | `planning-personal` |

Constraints (a list of objects is an OR):

```json
[
  {"board__owner__users": "$user", "board__owner__user_groups__isnull": true}
]
```

### 12. Planning: shared boards

Boards for owners in the 'Shared workspaces' owner group that include one of the user's groups.

| | |
|---|---|
| Object types | `netbox_planning.board` |
| Actions | `add`, `change`, `share` |
| Groups | `planning-sharers` |

Constraints (a list of objects is an OR):

```json
[
  {"owner__group__name": "Shared workspaces", "owner__user_groups__user": "$user"}
]
```

### 13. Planning: transfer boards

Move a board of the user's teams to another workspace. Combine with 'share' to move it to a shared owner.

| | |
|---|---|
| Object types | `netbox_planning.board` |
| Actions | `change`, `transfer` |
| Groups | `planning-owner-admins` |

Constraints (a list of objects is an OR):

```json
[
  {"owner__user_groups__user": "$user"}
]
```

## Journal and change-log permissions

NetBox does not scope comments (*extras.journalentry*) or the change log
(*core.objectchange*) by anything but their own ObjectPermissions, whose
constraints cannot follow a generic foreign key. To let you constrain them, the
plugin gives both models named reverse lookups to every planning model (a
`GenericRelation` with `related_query_name`; no database change):

| On | Lookups |
|---|---|
| `extras.JournalEntry` and `core.ObjectChange` | `netbox_planning_board`, `netbox_planning_task`, `netbox_planning_milestone`, `netbox_planning_taskstatus`, `netbox_planning_plannedchange` |
| `core.ObjectChange` only | `netbox_planning_taskobject`, `netbox_planning_taskreference` |

A constraint such as `{"netbox_planning_task__board__owner__users": "$user"}`
therefore means "comments on tasks of boards whose owner includes me". The
reference configuration (permissions 4 to 6) keeps entries for other NetBox
objects as before with
`{"assigned_object_type__app_label__regex": "^(?!netbox_planning$)"}` and adds
one clause per planning model, plus an open clause for maintenance windows
(which have no board).

Consequences to know:

- **Replace unconstrained grants.** One permission that grants `view` on
  `extras.journalentry` or `core.objectchange` with no constraints defeats the
  scoping, because NetBox cannot deny. The audit reports them.
- **Change records outlive objects.** They are never deleted with a planning
  object, so history stays. For a deleted object the lookup join no longer
  matches: **users with constrained permissions cannot see the change records of
  deleted planning objects**, while users with an unconstrained grant and
  superusers can. Deleting a planning object still deletes its comments, as before.
- **Subscriptions, bookmarks and notifications.** New subscriptions and
  bookmarks on planning objects the user may not view are refused (UI and REST;
  reported like a missing object). NetBox's "object changed / deleted"
  notifications are removed for subscribers who cannot view the object. Existing
  rows are not deleted automatically; the audit counts them.

## System checks

`manage.py check` (and the checks Django runs before `migrate`, `runserver`
and similar commands) report two warnings, read from settings only, no database
access:

| Id | Raised when |
|---|---|
| `netbox_planning.W001` | `EXEMPT_VIEW_PERMISSIONS` contains `*`: every user may view every planning object, comment and change record |
| `netbox_planning.W002` | `EXEMPT_VIEW_PERMISSIONS` names a planning model, `extras.journalentry`, `core.objectchange`, `extras.notification`, `extras.subscription` or `users.owner` |

## Audit command

```bash
python3 manage.py planning_access_audit            # human readable
python3 manage.py planning_access_audit --json      # machine readable
python3 manage.py planning_access_audit --fail-on-warning   # exit status 1 on any warning (CI, cron)
python3 manage.py planning_access_audit --skip-users        # skip the per-user checks
```

It changes nothing (no board, owner, permission, assignment, subscription or
bookmark is written) and prints **counts and object IDs only**, never names (at
most 50 IDs per list, then `...`). It reports:

| Report key | Meaning |
|---|---|
| `exempt_view_permissions` | exempt entries that expose planning objects |
| `boards` | boards per workspace kind |
| `ownerless_board_ids` | boards without an owner |
| `users_with_several_personal_owners` | users whose personal workspace is ambiguous |
| `unconstrained_planning_view_permission_ids` | permissions that grant `view` on planning models with no constraints |
| `unconstrained_journal_or_changelog_view_permission_ids` | the same for journal entries and change records |
| `owner_add_or_change_permission_ids` | permissions that let holders add or change owners |
| `unconstrained_share_or_transfer_permission_ids` | `share` or `transfer` grants without constraints |
| `tasks_with_team_outside_board_owner` | tasks whose team is not one of the board owner's groups |
| `assignments_not_visible_to_assignee`, `tasks_with_assignees_who_may_not_view_them` | assignees who cannot view their task (needs the per-user checks) |
| `subscriptions_on_hidden_planning_objects`, `bookmarks_on_hidden_planning_objects` | rows whose user may not view the object (per-user checks) |
| `warnings` | one sentence per problem found |

Per-user checks run permission queries per user involved; use `--skip-users` on
very large installations. A clean audit means the *configuration* has no
unconstrained grants; it does not replace testing with real accounts.

## Transition checklist

Do this on a test copy first. Nothing is assigned automatically: existing boards
keep whatever owner (or none) they have.

1. **Inventory.** Run `planning_access_audit --json`. Note boards without an
   owner, unconstrained permissions (planning, journal, change log, owners),
   assignments and subscriptions the audit flags.
2. **Groups.** Create or map the `planning-*` groups and each team group
   ([mapping](#groups-and-directory-ldap--ad-mapping)).
3. **Owner groups and owners.** Create *Team workspaces*, *Shared workspaces*
   and *Personal workspaces*. Create one team owner per team (members: that one
   group) and any shared owners. Set `personal_owner_group` and restart NetBox.
4. **Assign owners to boards manually**, board by board (edit, bulk edit or
   import). Choose each workspace deliberately; the plugin does not guess. As a
   superuser or **transfer** holder you can set any owner. Re-run the audit:
   `ownerless_board_ids` should be empty.
5. **Add the new permissions** from the reference configuration, adjusted to
   your names. Keep the old ones for the moment.
6. **Replace unconstrained grants.** Remove or constrain every old permission
   the audit lists (view on boards, tasks and the other planning models; view on
   journal entries and change records; owner add or change). Do this in one
   maintenance window, because between steps 5 and 6 old grants still reveal
   everything.
7. **Verify with test accounts**, one per role: a member of team A, a member of
   team B, a read-only user, a personal-workspace user, a user in no group.
   For each: list boards, open a board of another team by URL (404 expected),
   search for a title of another team's task, open the task's comments and
   *Changelog* tab, check the calendar and the REST `/api/plugins/planning/tasks/`.
   Test the old unconstrained users too.
8. **Clean up what was already granted.** Delete or review subscriptions and
   bookmarks the audit reports; fix assignments and teams that no longer match
   (the task page alerts people who may change the task).
9. **Monitor.** Run `planning_access_audit --fail-on-warning` regularly (for
   example from cron or CI) and `manage.py check` after configuration changes.
   Review changes to permissions, owners and group membership like code.

## Known limitations

- **No deny rule.** One unconstrained grant of any of the following reaches
  everything the grant covers: view on a planning model, on `extras.journalentry`,
  on `core.objectchange`, on `extras.notification` or `extras.subscription`, or
  `EXEMPT_VIEW_PERMISSIONS`.
- **Change records of deleted objects** are invisible to constrained users and
  visible to unconstrained users and superusers (the join to the object fails).
- **Existing subscriptions and bookmarks** are not removed; new ones are refused.
- **Native NetBox surfaces keep NetBox's rules:** the owner list and owner names
  in owner pickers (`users.view_owner`), user and group names (`users.view_user`,
  `users.view_group`), global search rows of other plugins, and the names in
  existing notifications (NetBox stores the title when it sends the
  notification).
- Event rules, webhooks and notification groups configured by administrators are
  not filtered per recipient ([NETBOX_EXTENSION_POINTS](../architecture/NETBOX_EXTENSION_POINTS.md) A25).
- Writes outside a web or API request (scripts, management commands) are trusted
  and not checked by the workspace rules.
- Directory (LDAP/AD) group mirroring was not tested.
