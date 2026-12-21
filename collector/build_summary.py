"""Combine data/daily/*.json into data/summary.json (one total per line per day) for the web page."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).parent
LINES = {k: v for k, v in json.loads((HERE / "lines.json").read_text()).items() if not k.startswith("_")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)

    days = {}
    for f in sorted((data / "daily").glob("*.json")):
        d = json.loads(f.read_text())
        totals = {}
        for line, hours in d["lines"].items():
            t = {}
            for counts in hours.values():
                for b, n in counts.items():
                    t[b] = t.get(b, 0) + n
            totals[line] = t
        days[f.stem] = {"lines": totals, "polls": d.get("polls", {})}

    firsts = [v["polls"]["first"] for v in days.values() if v["polls"].get("first")]
    lasts = [v["polls"]["last"] for v in days.values() if v["polls"].get("last")]
    (data / "summary.json").write_text(json.dumps(
        {"lines": LINES, "days": days,
         "first_poll": min(firsts) if firsts else None,
         "last_poll": max(lasts) if lasts else None},
        separators=(",", ":"), sort_keys=True))
    print(f"summary: {len(days)} days")


if __name__ == "__main__":
    main()
