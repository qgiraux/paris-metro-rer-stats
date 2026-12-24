"""Combine data/daily/*.json into data/summary.json (one total per line per day) for the web page."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).parent
LINES = {k: v for k, v in json.loads((HERE / "lines.json").read_text()).items() if not k.startswith("_")}
for i, v in enumerate(LINES.values()):
    v["order"] = i  # keep lines.json order (JSON keys get sorted on output)


def load_branches(data):
    """Map each RER station to a branch name. For every train serving a station, plan.py records the end of
    the trip closest to it ("near"). A station on a branch has the termini of that branch closest; a station
    on the common section has termini of both sides. Branch termini are listed in branches.json."""
    groups = json.loads((HERE / "branches.json").read_text())
    ref_p = data / "ref" / "stations.json"
    ref = json.loads(ref_p.read_text()) if ref_p.exists() else {}
    out = {}
    for line, cfg in groups.items():
        if line.startswith("_"):
            continue
        trunk = cfg.get("_trunk", "Tronc commun")
        sides = {side: brs for side, brs in cfg.items() if not side.startswith("_")}
        term = {t: (side, name) for side, brs in sides.items() for name, ts in brs.items() for t in ts}
        force = cfg.get("_force", {})
        for stop, r in ref.get(line, {}).items():
            if r.get("name") in force:
                out.setdefault(line, {})[stop] = force[r["name"]]
                continue
            near = {term[e]: n for e, n in r.get("near", {}).items() if e in term}  # common-section termini ignored
            tot = sum(near.values())
            if not tot:
                out.setdefault(line, {})[stop] = trunk
                continue
            per_side = {}
            for (side, name), n in near.items():
                per_side.setdefault(side, {})[name] = per_side.setdefault(side, {}).get(name, 0) + n
            side, names = max(per_side.items(), key=lambda kv: sum(kv[1].values()))
            if sum(names.values()) / tot < 0.8:
                out.setdefault(line, {})[stop] = trunk          # closest termini on both sides
                continue
            keep = sorted(n for n, c in names.items() if c / sum(names.values()) >= 0.1)
            if len(keep) == len(sides[side]) and len(sides[side]) > 1:
                out.setdefault(line, {})[stop] = trunk          # before the split on that side
            else:
                out.setdefault(line, {})[stop] = " / ".join(keep)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)

    branch_of = load_branches(data)
    days = {}
    for f in sorted((data / "daily").glob("*.json")):
        d = json.loads(f.read_text())
        live = d.get("live", {})
        totals = {}
        for line, hours in d["lines"].items():
            t = {}
            for counts in hours.values():
                for b, n in counts.items():
                    t[b] = t.get(b, 0) + n
            totals[line] = t
        days[f.stem] = {"lines": totals, "polls": d.get("polls", {})}
        # RER by branch (stations grouped with branches.json), metro extra wait vs plan per period
        br = {}
        for line, stops in live.get("rer_stations", {}).items():
            for stop, c in stops.items():
                name = branch_of.get(line, {}).get(stop)
                if not name:
                    continue
                t = br.setdefault(line, {}).setdefault(name, [0] * len(c))
                br[line][name] = [a + b for a, b in zip(t, c)]
        if br:
            days[f.stem]["branches"] = br
        # metro vs plan: only gaps checked against missed trains (from 24 Dec 2026, "metro_excess2").
        # To also show the first days (biased by missed trains), use live.get("metro_excess") as a fallback.
        if live.get("metro_excess2"):
            days[f.stem]["metro_ex"] = live["metro_excess2"]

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
