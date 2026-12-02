#!/usr/bin/env python3
"""
Vendor pinned frontend assets for air-gapped installations.

The plugin never loads JavaScript or CSS from a CDN. Third-party assets are
downloaded once by a maintainer, checked against SHA-256 digests recorded in
``tools/vendor.lock.json`` and committed under
``netbox_planning/static/netbox_planning/vendor/``. They ship inside the
wheel, so installing the plugin needs no network access beyond the package
itself.

Usage:

    python tools/vendor_assets.py verify      # CI: committed files match the lock
    python tools/vendor_assets.py fetch       # maintainer: download, check, write
    python tools/vendor_assets.py fetch --update-lock
                                              # maintainer: record digests of a
                                              # newly pinned version (review the diff!)

Lock file format (``assets`` list), one entry per file:

    {"package": "sortablejs", "version": "1.15.7", "license": "MIT",
     "url": "https://registry.npmjs.org/...tgz or https://cdn.jsdelivr.net/npm/...",
     "member": "package/Sortable.min.js",   # optional: path inside an npm tarball
     "dest": "sortablejs/Sortable.min.js",  # relative to the vendor directory
     "sha256": "<hex digest of the extracted file>"}
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "tools" / "vendor.lock.json"
VENDOR = ROOT / "netbox_planning" / "static" / "netbox_planning" / "vendor"


def _load() -> list[dict]:
    return json.loads(LOCK.read_text(encoding="utf-8"))["assets"]


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _download(entry: dict) -> bytes:
    if not entry["url"].startswith("https://"):
        raise SystemExit(f"FAIL: {entry['dest']}: only https URLs are allowed")
    with urllib.request.urlopen(entry["url"], timeout=60) as resp:  # noqa: S310 (https enforced above)
        payload = resp.read()
    member = entry.get("member")
    if not member:
        return payload
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tf:
        extracted = tf.extractfile(member)
        if extracted is None:
            raise SystemExit(f"FAIL: {member} not found in {entry['url']}")
        return extracted.read()


def verify() -> int:
    assets = _load()
    ok = True
    for entry in assets:
        path = VENDOR / entry["dest"]
        if not path.is_file():
            print(f"FAIL: missing {path.relative_to(ROOT)}")
            ok = False
            continue
        actual = _digest(path.read_bytes())
        if actual != entry["sha256"]:
            print(f"FAIL: {entry['dest']} sha256 {actual} != lock {entry['sha256']}")
            ok = False
    tracked = {entry["dest"] for entry in assets}
    for path in VENDOR.rglob("*"):
        rel = path.relative_to(VENDOR).as_posix()
        if path.is_file() and path.name != ".gitkeep" and rel not in tracked:
            print(f"FAIL: {rel} is vendored but not in the lock file")
            ok = False
    print(f"{'OK' if ok else 'FAIL'}: {len(assets)} vendored asset(s) checked")
    return 0 if ok else 1


def fetch(update_lock: bool) -> int:
    data = json.loads(LOCK.read_text(encoding="utf-8"))
    for entry in data["assets"]:
        content = _download(entry)
        digest = _digest(content)
        if entry.get("sha256") and entry["sha256"] != digest and not update_lock:
            print(f"FAIL: {entry['dest']} downloaded digest {digest} != lock {entry['sha256']}")
            return 1
        entry["sha256"] = digest
        dest = VENDOR / entry["dest"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        print(f"wrote {dest.relative_to(ROOT)} ({len(content)} bytes, sha256 {digest[:12]}…)")
    if update_lock:
        LOCK.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print("lock file updated: review the diff before committing")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("verify", help="Check committed vendored files against the lock")
    p_fetch = sub.add_parser("fetch", help="Download pinned assets")
    p_fetch.add_argument("--update-lock", action="store_true", help="Record digests of newly pinned versions")
    args = parser.parse_args()
    if args.command == "verify":
        return verify()
    return fetch(args.update_lock)


if __name__ == "__main__":
    sys.exit(main())
