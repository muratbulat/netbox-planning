"""
Compare query-count baselines recorded on another NetBox release with the committed ones (CI, minimum row):
    python tools/compare_query_counts.py <committed.json> <recorded.json> --allow N
Fails when a recorded count exceeds the committed one by more than N, or a committed key was not recorded.
Prints every difference.
"""

import argparse
import json
import sys


def flatten(data, prefix=""):
    if isinstance(data, dict):
        for key, value in data.items():
            yield from flatten(value, f"{prefix}/{key}" if prefix else key)
    else:
        yield prefix, data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("committed")
    parser.add_argument("recorded")
    parser.add_argument("--allow", type=int, default=0)
    args = parser.parse_args()
    with open(args.committed, encoding="utf-8") as fh:
        committed = dict(flatten(json.load(fh)))
    with open(args.recorded, encoding="utf-8") as fh:
        recorded = dict(flatten(json.load(fh)))
    bad = 0
    for key, expected in sorted(committed.items()):
        got = recorded.get(key)
        if got is None:
            print(f"MISSING {key} (committed {expected})")
            bad += 1
        elif got != expected:
            verdict = "OVER" if got > expected + args.allow else "ok"
            bad += verdict == "OVER"
            print(f"{verdict:7} {key}: committed {expected}, recorded {got} ({got - expected:+d})")
    print(f"{len(committed)} baselines compared, {bad} beyond +{args.allow}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
