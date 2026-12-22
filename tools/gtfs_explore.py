"""One-off exploration of the IDFM GTFS for our lines (prints only, writes nothing to the repo).
Checks: route ids, stop id formats, join with SIRI StopPointRef, metro planned departures per half-hour,
and the RER station topology (to derive branches)."""
import csv, io, json, os, sys, zipfile, statistics, collections, urllib.request
from datetime import date

sys.path.insert(0, "collector")
from collect import LINES, fetch, iter_calls

Z = zipfile.ZipFile(sys.argv[1])
print("files:", [ (i.filename, i.file_size) for i in Z.infolist()])

def rows(name):
    with Z.open(name) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, "utf-8-sig"))

ours = {f"IDFM:{k}": k for k in LINES}
routes = {r["route_id"]: r for r in rows("routes.txt") if r["route_id"] in ours}
print("routes found:", {LINES[ours[k]]["name"]: (v.get("route_short_name"), v.get("route_type"), v.get("agency_id")) for k, v in routes.items()})
missing = [LINES[v]["name"] for k, v in ours.items() if k not in routes]
print("routes missing:", missing)

today = date.today().strftime("%Y%m%d"); dow = ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"][date.today().weekday()]
active = set()
for c in rows("calendar.txt"):
    if c["start_date"] <= today <= c["end_date"] and c[dow] == "1": active.add(c["service_id"])
for c in rows("calendar_dates.txt"):
    if c["date"] == today:
        (active.add if c["exception_type"] == "1" else active.discard)(c["service_id"])
trips = {t["trip_id"]: t for t in rows("trips.txt") if t["route_id"] in routes}
today_trips = {k: t for k, t in trips.items() if t["service_id"] in active}
print("trips (all / today):", len(trips), len(today_trips))

times = collections.defaultdict(list)  # trip -> [(seq, stop, dep)]
for st in rows("stop_times.txt"):
    if st["trip_id"] in trips:
        times[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"], st["departure_time"]))
print("stop_times rows kept:", sum(len(v) for v in times.values()))

stops = {}
for s in rows("stops.txt"):
    stops[s["stop_id"]] = s
used = {st for v in times.values() for _, st, _ in v}
print("stop id samples (used):", list(used)[:8])
print("stop examples:", [ {k: stops[s].get(k) for k in ("stop_id","stop_name","parent_station","location_type")} for s in list(used)[:4] if s in stops])

# SIRI join
siri = fetch(os.environ["PRIM_API_KEY"])
siri_stops = collections.defaultdict(set)
for c in iter_calls(siri):
    siri_stops[c["line"]].add(c["stop"])
def num(x): return [p for p in x.replace("::", ":").split(":") if p][-1]
gtfs_nums = collections.defaultdict(set)
for tid, v in times.items():
    lid = ours[trips[tid]["route_id"]]
    for _, st, _ in v:
        gtfs_nums[lid].add(num(st))
        p = stops.get(st, {}).get("parent_station")
        if p: gtfs_nums[lid].add(num(p))
# also map children -> parent for zone-level GTFS stops
child_parent = {num(s["stop_id"]): num(s["parent_station"]) for s in stops.values() if s.get("parent_station")}
for lid in LINES:
    ss = siri_stops.get(lid, set())
    direct = sum(1 for s in ss if num(s) in gtfs_nums[lid])
    viaparent = sum(1 for s in ss if num(s) not in gtfs_nums[lid] and child_parent.get(num(s)) in gtfs_nums[lid])
    print(f"join {LINES[lid]['name']:6}: SIRI stops {len(ss):3} direct {direct:3} via-parent {viaparent:3} | sample {sorted(ss)[:2]}")

# metro planned departures / half-hour today, and headway at one station
for lid in [k for k, v in LINES.items() if v["kind"] == "metro"]:
    per_slot = collections.Counter(); deps = collections.defaultdict(list)
    for tid, t in today_trips.items():
        if ours[t["route_id"]] != lid: continue
        for seq, st, dep in times[tid]:
            h, m, _ = map(int, dep.split(":")); per_slot[f"{h:02d}:{0 if m < 30 else 30:02d}"] += 1
            deps[(st, t.get("direction_id"))].append(h * 60 + m)
    busiest = max(deps, key=lambda k: len(deps[k])) if deps else None
    hw = {}
    if busiest:
        d = sorted(deps[busiest])
        for a, b in zip(d, d[1:]):
            hw.setdefault(f"{a // 60:02d}h", []).append(b - a)
    print(f"{LINES[lid]['name']:6} departures/half-hour 08:00={per_slot.get('08:00',0)} 11:00={per_slot.get('11:00',0)} 22:00={per_slot.get('22:00',0)} | "
          f"headway at {stops.get(busiest[0],{}).get('stop_name') if busiest else '-'}: " + " ".join(f"{h}:{statistics.median(v):.1f}" for h, v in sorted(hw.items()) if h in ('06h','08h','11h','17h','21h','23h')))

# RER topology: graph of consecutive stations (by parent / zone)
def zone(st):
    p = stops.get(st, {}).get("parent_station")
    return p or st
for lid in [k for k, v in LINES.items() if v["kind"] == "rer"]:
    adj = collections.defaultdict(set)
    for tid, t in trips.items():
        if ours[t["route_id"]] != lid: continue
        seq = [zone(s) for _, s, _ in sorted(times[tid])]
        for a, b in zip(seq, seq[1:]):
            if a != b: adj[a].add(b); adj[b].add(a)
    name = lambda z: stops.get(z, {}).get("stop_name", z)
    leaves = [name(z) for z, n in adj.items() if len(n) == 1]
    junctions = [name(z) for z, n in adj.items() if len(n) > 2]
    print(f"{LINES[lid]['name']}: {len(adj)} stations, termini: {leaves}")
    print(f"   junctions: {junctions}")
