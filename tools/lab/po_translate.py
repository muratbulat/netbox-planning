#!/usr/bin/env python3
"""Fill translations in a gettext catalogue from a JSON file (standard library only).

    python3 tools/lab/po_translate.py <django.po> <translations.json> [--list]

The JSON maps a msgid (prefixed with ``<msgctxt>\\u0004`` for an entry with a context) to the translation: a string,
or for a plural entry a list (``msgstr[0]``, ``msgstr[1]``, ...). A filled entry loses its ``fuzzy`` flag and its
``#|`` previous-msgid comments. Entries that are not in the catalogue are reported and make the exit status 1, so a
typo never passes silently. ``--list`` prints the untranslated and fuzzy msgids (with contexts) as JSON keys and
changes nothing.
"""

import json
import re
import sys
from pathlib import Path


def unquote(lines):
    return "".join(json.loads(line) for line in lines)


def quote(text):
    if "\n" not in text[:-1] and len(text) < 70:
        return [json.dumps(text, ensure_ascii=False)]
    parts = re.findall(r"[^\n]*\n|[^\n]+$", text)
    return ['""'] + [json.dumps(p, ensure_ascii=False) for p in parts]


def parse(block):
    """-> (comments, {keyword: [quoted lines]}, keyword order)."""
    comments, fields, order, current = [], {}, [], None
    for line in block.splitlines():
        if line.startswith("#"):
            comments.append(line)
            continue
        m = re.match(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+(".*")$', line)
        if m:
            current = m.group(1)
            fields[current] = [m.group(2)]
            order.append(current)
        elif line.startswith('"') and current:
            fields[current].append(line)
    return comments, fields, order


def key_of(fields):
    msgid = unquote(fields["msgid"])
    return f"{unquote(fields['msgctxt'])}\x04{msgid}" if "msgctxt" in fields else msgid


def render(comments, fields, order):
    out = list(comments)
    for kw in order:
        lines = fields[kw]
        out.append(f"{kw} {lines[0]}")
        out.extend(lines[1:])
    return "\n".join(out)


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    po = Path(sys.argv[1])
    blocks = po.read_text(encoding="utf-8").split("\n\n")
    if sys.argv[2] == "--list":
        todo = []
        for block in blocks[1:]:
            comments, fields, _ = parse(block)
            if "msgid" not in fields or any(c.startswith("#~") for c in comments):
                continue
            strs = [unquote(v) for k, v in fields.items() if k.startswith("msgstr")]
            if any(c.startswith("#,") and "fuzzy" in c for c in comments) or not all(strs):
                todo.append(key_of(fields))
        print(json.dumps(dict.fromkeys(todo, ""), ensure_ascii=False, indent=1))
        return 0
    wanted = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    done = set()
    for i, block in enumerate(blocks):
        if i == 0:
            continue
        comments, fields, order = parse(block)
        if "msgid" not in fields or any(c.startswith("#~") for c in comments):
            continue
        key = key_of(fields)
        if key not in wanted:
            continue
        value = wanted[key]
        if "msgid_plural" in fields:
            if not isinstance(value, list):
                raise SystemExit(f"plural entry needs a list: {key!r}")
            for n, text in enumerate(value):
                fields[f"msgstr[{n}]"] = quote(text)
                if f"msgstr[{n}]" not in order:
                    order.append(f"msgstr[{n}]")
        else:
            fields["msgstr"] = quote(value)
        comments = [c for c in comments if not c.startswith("#|")]
        cleaned = []
        for c in comments:
            if c.startswith("#,"):
                flags = [f.strip() for f in c[2:].split(",") if f.strip() and f.strip() != "fuzzy"]
                if flags:
                    cleaned.append("#, " + ", ".join(flags))
            else:
                cleaned.append(c)
        blocks[i] = render(cleaned, fields, order)
        done.add(key)
    po.write_text("\n\n".join(blocks), encoding="utf-8")
    missing = [k for k in wanted if k not in done]
    print(f"translated {len(done)} entries in {po}")
    for k in missing:
        print(f"NOT IN CATALOGUE: {k!r}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
