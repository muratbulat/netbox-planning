# Workspaces and board access

A **workspace** says whom a board is for. It is not a new object: it is the
board's NetBox **owner** (*Users > Owners*), shown with a plain label such as
*Personal*, *Team* or *Shared*. Who may actually open a board is still decided
by NetBox object permissions, which administrators usually write against the
owner (see [Permissions for workspaces](admin/permissions.md)). The label
describes the owner's membership; it never grants access and never promises
that a board is private.

This page is for planners and administrators. It describes what the plugin
enforces. Design and threats are in
[SECURITY_AND_PERMISSIONS](architecture/SECURITY_AND_PERMISSIONS.md) (§1.4 to
§1.7).

## What you can see

A board is visible when your permission to view boards includes it. Everything
on a board follows it:

- A **task, column (status) or milestone** needs its own *view* permission **and**
  permission to view its board. A direct permission on tasks never reaches a
  task on a board you may not view. Template columns (columns without a board)
  need only the status permission.
- A **link or reference** on a task needs its own permission and permission to
  view the task (to see it) or to *change* the task (to add, edit or remove it).
  A user who can only view a task can no longer attach links or references.
- A **planned change** is visible only with its task (and, as before, with its
  target object).
- **Maintenance windows and outages** belong to no board and keep their own
  permissions.

So administrators can give child permissions (tasks, links, comments) without
constraints and decide the audience once, on the board. Lists, counts, the
calendar, calendar feeds, My work, notifications, exports, GraphQL and the REST
API all follow the same rule.

## Kinds of workspace

The kind is worked out from the board's owner:

| Label | Owner of the board | Example |
|---|---|---|
| **Personal** | exactly one user and no groups | `alice (personal)` |
| **Team** | exactly one group and no users | group `team-network` |
| **Shared** | two or more groups, or two or more users (and not both) | groups `team-network` and `team-security` |
| **Custom** | users and groups mixed | one user plus group `team-network` |
| **No members** | an owner without users and groups | a newly created, empty owner |
| **Owner not set** | no owner | a board that was never given one |

The label appears as a badge with an icon and text in the board list (column
*Workspace*), on the board page, under the Kanban board title and on the Kanban board
chooser ([Kanban](kanban.md)). The owner's name is shown next to it only if you
may view that owner (`users.view_owner`); the kind is shown to everyone who
sees the board.

Filter by kind with `?workspace=personal`, `team`, `shared` or `unset` (several
values allowed) on the board list, the task list and in the REST API. *Shared*
there covers every owner that is neither personal nor a single team: shared,
custom and without members.

"Owner not set" boards are reachable only through permissions that do not
mention the owner: an administrator who constrains permissions by owner has
effectively hidden them from everyone except superusers and holders of
unconstrained grants. Assign owners first (see the
[transition checklist](admin/permissions.md#transition-checklist)).

## Creating a board

**Planning > Boards > Add** has a **Workspace** field that replaces NetBox's
owner and owner group fields. It lists only workspaces you may use, grouped by
kind. What you need for each kind:

| You choose | You need |
|---|---|
| **A team owner** (one group) | to be a member of that group now, and the *add* permission for boards that allows the new board |
| **My personal workspace** | the custom board action **create_personal** (and *add*) |
| **A shared or custom owner** (or any other owner) | the custom board action **share** |
| **Owner not set** | an *add* permission for boards that does not constrain the owner (it is offered only then) |

The custom actions `create_personal`, `share` and `transfer` appear as
checkboxes in NetBox's permission form for *Planning | board*
(permission names `netbox_planning.create_personal_board`,
`share_board`, `transfer_board`). Their constraints are checked against the
saved board, so `{"owner__group__name": "Shared workspaces"}` on `share`
limits sharing to owners in that owner group.

**Personal workspace.** *My personal workspace* is always offered to users who
hold **create_personal**; it stands for your own personal owner, which is not
listed a second time among the other owners, and the edit form of a personal
board preselects it. The first time you save with it, NetBox creates an owner
for you (named after your username, for example `alice (personal)`) with you as
its only member, and reuses it afterwards. If your administrator set
[`personal_owner_group`](configuration.md), the owner is placed in that owner
group; the group must already exist (it is never created automatically). If
you somehow have two personal owners the choice is ambiguous and the plugin
refuses until an administrator keeps one.

The same rules apply to every way of saving a board: the form, the REST API
(`owner` field), bulk edit, CSV import and clone. They are enforced when the
board is saved, so a refused save leaves nothing behind. Messages:

- *You are not allowed to create personal boards.*
- *You are not allowed to give a board to this workspace.*
- *You are not allowed to change the workspace of this board.*
- *Select a valid workspace.* (form only)

The REST API answers HTTP 400 for these. A board owner the API user may not
use is rejected with NetBox's usual "Related object not found" error; you do
not need permission to view owners to use a workspace you are allowed to give.
Superusers are not checked. Scripts, management commands and migrations
(writes outside a web or API request) are not checked either.

## Moving a board to another workspace

Changing or removing the owner of an existing board needs the custom action
**transfer**, in addition to the *change* permission and the permission for the
kind you move it to (for example **share** to move it to a shared owner). The
**Workspace** field is read-only without **transfer**. Moving a board changes
its audience at once, and everything on it moves with it, including comments
and change history; assignments that no longer fit are kept and flagged (see
below).

## Assignments

Assigning a task never lets anyone see it, so the plugin refuses assignments
that cannot work:

- **Users.** You cannot newly assign a user who may not view the task (board
  included). The error names the user only if you may view them. Existing
  assignments are never removed.
- **Teams.** When the board has an owner, the task's team must be one of the
  owner's groups. This is checked only when the team or the board changes.
- **Assignments that became invalid** (someone left the team, the board moved)
  are kept. People who may change the task see a warning on the task page,
  *Some assignments no longer reach anyone*, listing the assignees who may not
  view it (only those you may see) and a team outside the workspace. Fix it by
  reassigning, or ask an administrator for access. Unrelated edits of such a
  task still save.

Assignees who cannot view a task are not notified about it.

## My work

*My work* has a **Workspace** filter (*All*, *Personal*, *Team*, *Shared*, in
`?workspace=`) that narrows your open tasks by the kind of their board
([My work](my-work.md#workspace-filter)).

## What is confidential, and what is not

Confidential, when permissions are configured as in the
[reference configuration](admin/permissions.md):

- Boards, columns, milestones, tasks, links, references, planned changes and
  calendar entries of workspaces you do not belong to.
- Comments (journal entries) and change history of those objects.
- Notifications, bell and e-mail: no new subscription or bookmark on a
  planning object you may not view, and NetBox's "object changed" notices are
  removed for subscribers who cannot view the object.
- Search result details: a search hit for a board, task or window no longer
  shows tenant, status or provider.
- Filters are not an oracle: the calendar's status, team and assignee filters
  ignore ids you may not view, and the task filters by assignee and team match
  only users and groups you may view.
- Who created, approved or applied a maintenance window or planned change is
  masked unless you may view that user.

Not confidential:

- **NetBox has no deny rule.** Any one permission that grants *view* on boards,
  journal entries or change records without constraints reaches everything. The
  confidentiality of a board depends on replacing unconstrained grants
  ([audit command](admin/permissions.md#audit-command)).
- Superusers see everything.
- Change records of a **deleted** planning object are hidden from users whose
  permissions are constrained by the board, and visible to users with an
  unconstrained change-log grant and to superusers. Change records are never
  deleted with the object.
- Existing subscriptions and bookmarks are not removed automatically; the audit
  command reports them.
- Search and pickers elsewhere in NetBox (the owner list, user and group
  selectors, global search rows) follow NetBox's own permissions.
- Setting `EXEMPT_VIEW_PERMISSIONS` to `*` makes everything visible; a system
  check warns about it.
