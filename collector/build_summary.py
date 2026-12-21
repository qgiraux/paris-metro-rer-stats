"""Combine data/daily/*.json into data/summary.json (one total per line per day) for the web page."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).parent
LINES = {k: v for k, v in json.loads((HERE / "lines.json").read_text()).items() if not k.startswith("_")}
for i, v in enumerate(LINES.values()):
    v["order"] = i  # keep lines.json order (JSON keys get sorted on output)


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

    # traffic-info messages: per day, which ones were seen; details merged once
    disruptions = {}
    for f in sorted((data / "disruptions").glob("*.json")):
        day = json.loads(f.read_text())
        days.setdefault(f.stem, {"lines": {}, "polls": {}})["disruptions"] = sorted(day)
        for did, d in day.items():
            m = disruptions.setdefault(did, dict(d))
            m["first_seen"] = min(m["first_seen"], d["first_seen"])
            m["last_seen"] = max(m["last_seen"], d["last_seen"])
            m["lines"] = sorted(set(m["lines"]) | set(d["lines"]))
            for k in ("title", "message", "cause", "severity"):
                m[k] = d.get(k)  # keep the latest wording

    firsts = [v["polls"]["first"] for v in days.values() if v["polls"].get("first")]
    lasts = [v["polls"]["last"] for v in days.values() if v["polls"].get("last")]
    (data / "summary.json").write_text(json.dumps(
        {"lines": LINES, "days": days, "disruptions": disruptions,
         "first_poll": min(firsts) if firsts else None,
         "last_poll": max(lasts) if lasts else None},
        ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    print(f"summary: {len(days)} days")


if __name__ == "__main__":
    main()
