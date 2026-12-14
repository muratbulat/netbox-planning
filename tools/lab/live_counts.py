# Read-only: row count of every managed model (tools/lab/backup.sh and verify_live.sh feed it to manage.py shell).
import json

from django.apps import apps

out = {}
for m in apps.get_models():
    if m._meta.proxy or not m._meta.managed:
        continue
    try:
        out[m._meta.label] = m._base_manager.count()
    except Exception as e:  # noqa: BLE001
        out[m._meta.label] = f"error {type(e).__name__}"
print("COUNTS " + json.dumps(out, sort_keys=True))
