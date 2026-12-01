# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Print the scoreboard from saved benchmark runs: right answers per question and approach, and how each approach failed.

    uv run scoreboard.py results/legacy-raw.json results/legacy-raw-samples.json results/legacy-ontology.json
    uv run scoreboard.py results/legacy-*.json --only w-customers,region,cancelled        # just these questions
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

LABELS = {"raw": "no ontology", "raw-samples": "+ samples", "ontology": "ontology", "ontology-reviewed": "+ my fix"}


def main(paths: list[str], only: set[str] | None = None) -> None:
    runs = [r for p in paths for r in json.loads(Path(p).read_text()) if not only or r["question"] in only]
    arms = [a for a in LABELS if any(r["approach"] == a for r in runs)]
    questions = list(dict.fromkeys(r["question"] for r in runs))
    print(f"{'question':14}" + "".join(f"{LABELS[a]:>14}" for a in arms))
    for q in questions:
        cells = []
        for a in arms:
            mine = [r for r in runs if r["question"] == q and r["approach"] == a]
            cells.append(f"{sum(r['outcome'] == 'right' for r in mine)}/{len(mine)}" if mine else "-")
        print(f"{q:14}" + "".join(f"{c:>14}" for c in cells))
    print(f"{'TOTAL':14}" + "".join(
        f"{sum(r['outcome'] == 'right' for r in runs if r['approach'] == a)}/{sum(r['approach'] == a for r in runs)}".rjust(14) for a in arms))
    print("\nHow each approach failed:")
    for a in arms:
        tally = collections.Counter(r["outcome"] for r in runs if r["approach"] == a and r["outcome"] != "right")
        print(f"  {LABELS[a]:12} " + (", ".join(f"{n} {name}" for name, n in tally.most_common()) or "none"))


if __name__ == "__main__":
    args = sys.argv[1:]
    keep = None
    if "--only" in args:
        at = args.index("--only")
        keep = set(args[at + 1].split(","))
        args = args[:at] + args[at + 2:]
    main(args or sys.exit(__doc__), keep)
