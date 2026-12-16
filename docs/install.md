# Installing NetBox Planning

## Requirements

| Component | Version |
|---|---|
| NetBox | 4.7.0 to 4.7.x (tested on 4.7.6 and 4.7.7) |
| Python | 3.12, 3.13 or 3.14 |
| PostgreSQL and Redis | as required by your NetBox 4.7 |

The plugin has no runtime dependencies beyond NetBox itself. All JavaScript
and CSS are bundled in the package: nothing is loaded from the internet.

## Install

Activate the virtual environment of your NetBox installation (usually
`/opt/netbox/venv`), then install the package from PyPI:

```bash
pip install netbox-planning==0.3.0
```

or the wheel attached to the
[GitHub release](https://github.com/muratbulat/netbox-planning/releases/tag/v0.3.0):

```bash
pip install netbox_planning-0.3.0-py3-none-any.whl
```

On a machine without internet access (air-gapped), copy the wheel over and
install it without an index; NetBox's own dependencies are already present:

```bash
pip install --no-index --no-deps netbox_planning-0.3.0-py3-none-any.whl
```

Check the wheel against the `SHA256SUMS` file published next to it
(`sha256sum -c SHA256SUMS`).

To load the plugin on every NetBox upgrade, add it to NetBox's
`local_requirements.txt`.

Enable it in `configuration.py`:

```python
PLUGINS = ["netbox_planning"]
PLUGINS_CONFIG = {
    "netbox_planning": {
        # every key is optional, see configuration.md
    },
}
```

Apply the database migrations, collect the static files and restart:

```bash
cd /opt/netbox/netbox
python3 manage.py migrate
python3 manage.py collectstatic --no-input
sudo systemctl restart netbox netbox-rq
```

Restart `netbox-rq` too: the RQ worker runs the hourly reminder job and the
e-mail jobs ([notifications](notifications.md)).

## Verify

- Sign in as an administrator: **Planning** is in the menu.
- The *Plugins* page of the Admin menu lists *Planning* with version
  0.3.0.
- Give a group permissions on the *Planning* object types
  ([permissions](security.md#permissions)); superusers see everything.

## Upgrade

1. Back up the database (`pg_dump`) and NetBox's media directory.
2. Install the new wheel in the same virtual environment.
3. `manage.py migrate`, then `manage.py collectstatic --no-input`.
4. Restart `netbox` and `netbox-rq`.

Read the [release notes](release-notes/0.3.0.md) of the version first.
From 0.2.0 to 0.3.0: migration `0007` (planned-change history); 0.3.0 also changes
who can see and do what, so follow the transition checklist in the
[administrator guide](admin/permissions.md) before giving users access.
From 0.1.0 (or a release candidate) to 0.2.0: no new migration; run
`manage.py migrate` anyway (it refreshes NetBox's object-type features, see the
release notes).

## Roll back

Migrations of 0.3.0 are `0001` to `0007` (`0007` keeps decided planned changes when a task
is deleted); those of 0.2.0 and 0.1.0 (including its release candidates) are `0001` to
`0006` (`0006` adds planned changes).

- **Same schema** (the previous version has the same migrations): reinstall
  the previous wheel and restart.
- **Past a migration**: first run `manage.py migrate netbox_planning
  <previous migration>` with the **newer** package still installed, then
  install the older wheel. Data in tables dropped by the migration is lost;
  for example, `migrate netbox_planning 0005` deletes all planned changes.
  Alternatively restore the database backup from before the upgrade; that
  also rewinds NetBox and every other plugin to the time of the backup, so
  only do it when nothing else was deployed or changed since.
- **Remove the plugin completely** (deletes all boards, tasks, windows and
  planned changes; back up first):
  1. `manage.py planning_uninstall` with the plugin still installed: deletes
     NetBox's notifications, subscriptions, bookmarks, journal entries, image
     attachments and tag assignments of planning objects (`--dry-run` only
     counts, `--no-input` skips the confirmation, `--changelog` also deletes
     their change log records). Without this step NetBox's journal,
     notification and subscription pages fail once the plugin is gone.
  2. `manage.py migrate netbox_planning zero` (drops the plugin's tables).
  3. Remove `netbox_planning` from `PLUGINS`, `pip uninstall netbox-planning`,
     restart `netbox` and `netbox-rq`.

  Left behind on purpose: the change log records (unless `--changelog`), the
  plugin's content types, and object permissions that name its object types.
  These steps were tested on an isolated
  database.
