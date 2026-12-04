#!/bin/bash
# Milestone timeline, measured instead of estimated:
#   tools/lab/timeline.sh <milestone> <event...>    append "<ISO time> <event>" to ~/netbox-planning-dev/timeline/<milestone>.txt
#   tools/lab/timeline.sh <milestone>               print it with minutes since the first entry and the total duration
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
milestone=${1:?milestone}; shift
file=$LAB_DEV/timeline/$milestone.txt
mkdir -p "$(dirname "$file")"
if [[ $# -gt 0 ]]; then echo "$(date -Iseconds) $*" >> "$file"; tail -1 "$file"; exit 0; fi
[[ -s $file ]] || { echo "no timeline for $milestone"; exit 1; }
python3 - "$file" <<'P'
import sys
from datetime import datetime
rows = [line.rstrip("\n").split(" ", 1) for line in open(sys.argv[1]) if line.strip()]
start = datetime.fromisoformat(rows[0][0])
for stamp, event in rows:
    print(f"{(datetime.fromisoformat(stamp) - start).total_seconds() / 60:7.1f} min  {event}")
print(f"total: {(datetime.fromisoformat(rows[-1][0]) - start).total_seconds() / 60:.1f} min")
P
