# Security overview

For operators. The detailed model, threats and operation matrix are in
[SECURITY_AND_PERMISSIONS](architecture/SECURITY_AND_PERMISSIONS.md).

## Permissions

NetBox object permissions decide everything: viewing, creating, changing,
deleting and exporting boards, tasks, windows and planned changes, with
constraints (for example `{"board__slug": "noc"}` on tasks, or
`{"task__board__slug": "noc"}` on planned changes). The plugin adds one
custom action, `approve`, on planned changes, and `create_personal`, `share`
and `transfer` on boards (workspace ownership). Superusers see everything.
Planning something never grants a right on the target object.

## Boards, workspaces and parent visibility

A board's NetBox **owner** is its audience, shown as a *workspace* (personal,
team, shared; [workspaces](workspaces.md)). Everything on a board follows it: a
task, column or milestone needs its own permission **and** permission to view
its board; a link or reference needs its own permission and the task (*view* to
see it, *change* to add or remove one); a planned change is bounded by its task.
So tasks and other child permissions can stay unconstrained and the audience is
decided on the board.

Comments (journal entries) and the change log are NetBox's own models. The
plugin lets administrators constrain them by board (reverse lookups
`netbox_planning_task`, `netbox_planning_board` and so on). NetBox has no deny
rule: one unconstrained *view* grant on them, or `EXEMPT_VIEW_PERMISSIONS` set
to `*`, reaches everything. Two system checks (`netbox_planning.W001`,
`W002`) and the read-only command `manage.py planning_access_audit` report
such settings. Setting a board's owner is itself security relevant and is
controlled by the board actions `create_personal`, `share` and `transfer`.
The tested reference configuration, group mapping, transition checklist and
limitations are in [permissions for workspaces](admin/permissions.md); the
design is in
[SECURITY_AND_PERMISSIONS](architecture/SECURITY_AND_PERMISSIONS.md) §1.4 to
§1.7.

## What a user can see

A page, list, count, export, REST response, GraphQL result, calendar, feed
or notification contains only objects the viewer may view. A related object
the viewer may not view (a board, a status, a milestone, a person, a team,
a linked device, an impacted object) is left out or shown as "Restricted
object" everywhere, without its name or count. People and teams need
`users.view_user` and `users.view_group`; you always see yourself. A hidden
object and a missing one get the same answer. Task filters by assignee or
team match only users and groups the requester may view; search results no
longer show a tenant, status or provider, and the person who created, approved
or applied a window or planned change is masked unless you may view that user.
New subscriptions and bookmarks on a planning object you may not view are
refused.

## Planned changes

- Users, groups, permissions, tokens, core internals, scripts, webhooks,
  event rules, templates, custom links and fields, and this plugin's own
  objects can never be planned (fixed deny-list, whatever the settings).
- Secret fields (password, secret, token and similar, and write-only fields)
  are never recorded; payloads are never logged.
- Related objects in a payload must be numeric IDs and visible to the
  planner.
- Approval is the separate `approve` permission; by default nobody approves
  their own change (`allow_self_approval`, `require_approval`).
- Applying needs `change_plannedchange` **and** the target's own `change`
  (or `add`) permission, checked before the write and again after it; the
  result must stay inside the applier's constrained scope or it is rolled
  back. The write is logged under the applier. A date change revokes an
  approval. Applying is refused while a netbox-branching branch is active.
- A change you may not view answers 404, also for approve, apply and cancel.

## Calendar feed tokens

A feed address contains a secret token. Only its hash is stored; it is shown
once and never logged by the plugin. It grants read access to that one feed,
never to the REST API or the web UI, runs with its owner's current
permissions and can be revoked at any time; at most 20 per user. A feed
limited to boards omits maintenance windows. The token is in the query
string, so **scrub `token=` from reverse-proxy and web server access logs**
([how](calendar-feeds.md#the-address-is-the-key)). Set `base_url` if
`ALLOWED_HOSTS` is `['*']`.

## What the plugin does not do

It does not run commands, scripts or jobs on devices, push configuration or
talk to network devices. A planned change only edits NetBox's own data
through NetBox's REST serializers. All JavaScript and CSS ship in the
package, so it works air-gapped and loads nothing from the internet.

## Reporting a problem

Report vulnerabilities privately as described in
[SECURITY.md](../SECURITY.md); do not open a public issue, and remove
passwords, tokens and feed addresses from anything you send.
