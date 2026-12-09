# Shared settings for tools/lab/*.sh (sourced). Maintainer tooling for the WSL NetBox-Lab install only: native Linux,
# no Windows executables, nothing in temporary directories that must survive a session.
set -euo pipefail
LAB_REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)   # this checkout (main tree or an agent worktree)
LAB_DEV=${NBP_DEV:-$HOME/netbox-planning-dev}                   # buildenv, conf, release/<commit>, site, timeline
LAB_BACKUPS=$HOME/netbox-backups
NB=/opt/netbox
LIVE_URL=http://127.0.0.1:8000
LIVE_MANAGE=(sudo -n -u netbox "$NB/venv/bin/python" "$NB/netbox/manage.py")

lab_require_netbox_lab() {
  [[ ${WSL_DISTRO_NAME:-} == NetBox-Lab ]] || {
    echo "refusing: run inside the WSL distro NetBox-Lab (WSL_DISTRO_NAME=${WSL_DISTRO_NAME:-unset})" >&2
    exit 2
  }
}

lab_release_dir() {  # lab_release_dir <commit> -> ~/netbox-planning-dev/release/<short commit>
  local short
  short=$(git -C "$LAB_REPO" rev-parse --short "${1:?commit}")
  echo "$LAB_DEV/release/$short"
}

# The live installation is shared with other plugins and their deployments (netbox-ip-history, netbox-vulnerabilities,
# netbox-rq-extra). netbox-planning tools only ever change netbox-planning: its package, its migrations, its static
# namespace. Everything else is compared, never installed, downgraded or overwritten.
lab_other_packages() {  # pip freeze of the live venv without netbox-planning
  "$NB/venv/bin/pip" freeze | grep -v -i '^netbox[-_]planning' || true
}
lab_other_migrations() {  # applied migrations of every app except netbox_planning (from `showmigrations` output on stdin)
  awk '/^[a-z_]+$/ {app=$0} app != "netbox_planning"' | grep -E '^[a-z_]+$|\[X\]' || true
}
lab_sync_planning_static() {  # copy only the static/netbox_planning namespace of the installed package into STATIC_ROOT
  # (StaticFilesStorage: the same result as collectstatic for this app; other plugins' files are never touched).
  local site changes
  site=$(ls -d "$NB"/venv/lib/python3*/site-packages)
  changes=$(sudo -n -u netbox rsync -r --checksum --delete --exclude='.*' --itemize-changes \
    "$site/netbox_planning/static/netbox_planning/" "$NB/netbox/static/netbox_planning/") || return 1
  echo "$(printf '%s' "$changes" | grep -c . || true) change(s) in static/netbox_planning/ (other plugins untouched)"
}
