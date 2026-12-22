"""Daily: read IDFM's GTFS (planned timetable) and write what the collector and the page need for one service day.

data/planned/YYYY-MM-DD.json
  metro: {line: {quay: {"HH:MM": planned interval in seconds}}}  (median planned headway at that quay, per half-hour)
data/ref/stations.json (overwritten)
  {line: {stop: {"name": ..., "ends": {terminus: trips}}}}  station names, and where the trains serving it go
  (used to group RER stations into branches)

Usage: python plan.py --gtfs gtfs.zip --data-dir ../data-branch [--date YYYY-MM-DD]
"""
import argparse, collections, csv, io, json, statistics, zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from collect import LINES, PARIS


def rows(z, name):
    with z.open(name) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, "utf-8-sig"))


def num(stop_id):
    # "IDFM:22074" / "IDFM:monomodalStopPlace:43082" -> "22074" / "43082" (same number as in SIRI refs)
    return [p for p in stop_id.split(":") if p][-1]


def siri_ref(line, n):
    return f"STIF:StopArea:SP:{n}:" if LINES[line]["kind"] == "rer" else f"STIF:StopPoint:Q:{n}:"


def slot_of(minutes):
    h, m = divmod(minutes, 60)
    return f"{h % 24:02d}:{0 if m < 30 else 30:02d}"   # 24:30 (after midnight) -> 00:30, same service day


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gtfs", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--date", help="service day, default today (Paris)")
    a = ap.parse_args()
    day = date.fromisoformat(a.date) if a.date else datetime.now(PARIS).date()
    ymd = day.strftime("%Y%m%d")
    dow = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][day.weekday()]
    z = zipfile.ZipFile(a.gtfs)

    ours = {f"IDFM:{k}": k for k in LINES}
    active = {c["service_id"] for c in rows(z, "calendar.txt") if c["start_date"] <= ymd <= c["end_date"] and c[dow] == "1"}
    for c in rows(z, "calendar_dates.txt"):
        if c["date"] == ymd:
            (active.add if c["exception_type"] == "1" else active.discard)(c["service_id"])
    trips = {t["trip_id"]: t for t in rows(z, "trips.txt") if t["route_id"] in ours}
    names = {s["stop_id"]: s["stop_name"] for s in rows(z, "stops.txt")}

    calls = collections.defaultdict(list)  # trip -> [(seq, stop_id, minutes)]
    for st in rows(z, "stop_times.txt"):
        if st["trip_id"] in trips:
            h, m, s = map(int, (st["departure_time"] or st["arrival_time"]).split(":"))
            calls[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"], h * 60 + m + s / 60))

    # metro: planned headway at each quay, per half-hour, for this service day
    deps = collections.defaultdict(list)
    ref = collections.defaultdict(dict)
    for tid, t in trips.items():
        line = ours[t["route_id"]]
        seq = sorted(calls[tid])
        if not seq:
            continue
        first, last = names.get(seq[0][1], "?"), names.get(seq[-1][1], "?")
        for i, (_, sid, mins) in enumerate(seq):
            r = ref[line].setdefault(siri_ref(line, num(sid)), {"name": names.get(sid, "?"), "ends": {}, "near": {}})
            if t["service_id"] in active:  # where today's trains serving this station come from / go to
                for e in (first, last):
                    r["ends"][e] = r["ends"].get(e, 0) + 1
                # the end of the trip closest to this station (in stops): tells which side the station is on
                if i != len(seq) - 1 - i:
                    near = first if i < len(seq) - 1 - i else last
                    r["near"][near] = r["near"].get(near, 0) + 1
            if LINES[line]["kind"] == "metro" and t["service_id"] in active:
                deps[(line, siri_ref(line, num(sid)))].append(mins)

    metro = collections.defaultdict(dict)
    for (line, quay), ms in deps.items():
        ms.sort()
        per_slot = collections.defaultdict(list)
        for prev, cur in zip(ms, ms[1:]):
            if 0 < cur - prev <= 45:
                per_slot[slot_of(int(cur))].append(cur - prev)
        if per_slot:
            metro[line][quay] = {s: round(statistics.median(v) * 60) for s, v in sorted(per_slot.items())}

    out = Path(a.data_dir)
    (out / "planned").mkdir(parents=True, exist_ok=True)
    (out / "ref").mkdir(parents=True, exist_ok=True)
    (out / "planned" / f"{day.isoformat()}.json").write_text(json.dumps({"date": day.isoformat(), "metro": metro}, separators=(",", ":"), sort_keys=True))
    (out / "ref" / "stations.json").write_text(json.dumps(ref, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    print(f"planned {day}: {sum(len(v) for v in metro.values())} metro quays on {len(metro)} lines; ref: {sum(len(v) for v in ref.values())} stops")
    for line in [k for k, v in LINES.items() if v["kind"] == "rer"]:
        ends = collections.Counter()
        for r in ref[line].values():
            ends.update(r["ends"])
        print(f"  {LINES[line]['name']} trip ends today: " + ", ".join(f"{e} ({n})" for e, n in ends.most_common(30)))


if __name__ == "__main__":
    main()
