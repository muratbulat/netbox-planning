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
