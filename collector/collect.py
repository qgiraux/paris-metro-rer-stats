"""Poll IDFM PRIM's estimated-timetable (whole network) and turn it into daily stats.

Each poll returns, for every train currently running, its upcoming stops with the
planned time (Aimed*) and the live estimate (Expected*). We keep the latest estimate
for every (train, stop) in a state file; once a train has left a stop, that passage is
"final" and gets counted:

  * RER lines   -> delay = expected - planned, bucketed <5 / 5-10 / 10-15 / 15+ min,
                   or "cancelled" when the stop is marked cancelled.
  * Metro lines -> no real timetable, so we count the gap since the previous train
                   at the same stop and direction, bucketed the same way.

Usage: PRIM_API_KEY=... python collect.py --data-dir ../data-branch --state state/state.json
"""

import argparse
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

API_URL = "https://prim.iledefrance-mobilites.fr/marketplace/estimated-timetable?LineRef=ALL"
PARIS = ZoneInfo("Europe/Paris")
HERE = Path(__file__).parent
LINES = {k: v for k, v in json.loads((HERE / "lines.json").read_text()).items() if not k.startswith("_")}

BUCKETS = ["lt5", "5to10", "10to15", "ge15", "cancelled"]
MAX_GAP_MIN = 45        # metro gaps longer than this = start of service / closure, not counted
STALE_AFTER = timedelta(minutes=40)   # drop a pending passage not seen for this long
SERVICE_DAY_CUTOFF_H = 4  # passages before 04:00 belong to the previous service day


# ---------------------------------------------------------------- helpers

def val(x):
    """SIRI Lite JSON wraps many strings as {"value": "..."}."""
    if isinstance(x, dict):
        return x.get("value")
    if isinstance(x, list):
        return val(x[0]) if x else None
    return x


def parse_time(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def line_id(line_ref):
    # "STIF:Line::C01742:" -> "C01742"
    if not line_ref:
        return None
    parts = [p for p in line_ref.split(":") if p]
    return parts[-1] if parts else None


def service_day(t):
    local = t.astimezone(PARIS)
    if local.hour < SERVICE_DAY_CUTOFF_H:
        local -= timedelta(days=1)
    return local.date().isoformat(), local.hour


def bucket_minutes(minutes):
    if minutes < 5:
        return "lt5"
    if minutes < 10:
        return "5to10"
    if minutes < 15:
        return "10to15"
    return "ge15"


# ---------------------------------------------------------------- fetching

def fetch(api_key):
    req = urllib.request.Request(API_URL, headers={
        "apikey": api_key,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


DIAG = {"by_line": {}, "samples": {}}


def diagnose(lid, j, calls, journey_cancelled):
    """Count where 'cancelled' flags come from, and keep one example journey per RER line (printed in the log)."""
    d = DIAG["by_line"].setdefault(lid, {"journeys": 0, "journey_cancel": 0, "calls": 0, "status": {}, "call_cancel_field": 0})
    d["journeys"] += 1
    d["journey_cancel"] += journey_cancelled
    flagged = False
    for c in calls:
        d["calls"] += 1
        s = str(c.get("DepartureStatus") or c.get("ArrivalStatus") or "-").lower()
        d["status"][s] = d["status"].get(s, 0) + 1
        if c.get("Cancellation"):
            d["call_cancel_field"] += 1
        flagged = flagged or s == "cancelled" or bool(c.get("Cancellation"))
    if (flagged or journey_cancelled) and LINES[lid]["kind"] == "rer" and lid not in DIAG["samples"]:
        DIAG["samples"][lid] = {k: v for k, v in j.items() if k != "EstimatedCalls"} | {"EstimatedCall (first 6)": calls[:6]}


def print_diag():
    print("--- diagnostics (last poll) ---")
    for lid, d in DIAG["by_line"].items():
        if LINES[lid]["kind"] == "rer":
            print(f'{LINES[lid]["name"]}: {d["journeys"]} journeys, {d["journey_cancel"]} journey-level Cancellation, '
                  f'{d["calls"]} calls, call Cancellation field: {d["call_cancel_field"]}, statuses: {d["status"]}')
    for lid, s in DIAG["samples"].items():
        print(f'sample {LINES[lid]["name"]}: {json.dumps(s, ensure_ascii=False)[:3000]}')


def iter_calls(siri):
    """Yield one dict per (journey, stop) for the lines we track."""
    deliveries = siri.get("Siri", {}).get("ServiceDelivery", {}).get("EstimatedTimetableDelivery", [])
    for d in deliveries:
        for frame in d.get("EstimatedJourneyVersionFrame", []):
            for j in frame.get("EstimatedVehicleJourney", []):
                lid = line_id(val(j.get("LineRef")))
                if lid not in LINES:
                    continue
                journey = val(j.get("DatedVehicleJourneyRef")) or val(
                    (j.get("FramedVehicleJourneyRef") or {}).get("DatedVehicleJourneyRef"))
                direction = val(j.get("DirectionRef")) or val(j.get("DestinationRef")) or val(j.get("DirectionName")) or "?"
                # destination (= branch for the RER), e.g. "Saint-Rémy-lès-Chevreuse"
                dest = val(j.get("DestinationName")) or val(j.get("DestinationRef")) or "?"
                journey_cancelled = bool(j.get("Cancellation"))
                calls = (j.get("EstimatedCalls") or {}).get("EstimatedCall", [])
                recorded = (j.get("RecordedCalls") or {}).get("RecordedCall", [])
                diagnose(lid, j, calls, journey_cancelled)
                # RecordedCalls = stops already served, often with the measured (Actual*) time.
                for c, is_recorded in [(r, True) for r in recorded] + [(c, False) for c in calls]:
                    stop = val(c.get("StopPointRef"))
                    if not stop or not journey:
                        continue
                    aimed = parse_time(c.get("AimedDepartureTime") or c.get("AimedArrivalTime"))
                    actual = parse_time(c.get("ActualDepartureTime") or c.get("ActualArrivalTime")) if is_recorded else None
                    expected = actual or parse_time(c.get("ExpectedDepartureTime") or c.get("ExpectedArrivalTime"))
                    status = (c.get("DepartureStatus") or c.get("ArrivalStatus") or "").lower()
                    cancelled = journey_cancelled or status == "cancelled" or bool(c.get("Cancellation"))
                    when = expected or aimed
                    if when is None:
                        continue
                    yield {
                        "line": lid, "journey": journey, "stop": stop, "dir": direction, "dest": dest,
                        "aimed": aimed.isoformat() if aimed else None,
                        "expected": when.isoformat(),
                        "cancelled": cancelled,
                        "actual": actual is not None,
                    }


# ---------------------------------------------------------------- state & stats

class Stats:
    def __init__(self, data_dir):
        self.dir = Path(data_dir) / "daily"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cache = {}

    def day(self, date):
        if date not in self.cache:
            p = self.dir / f"{date}.json"
            self.cache[date] = json.loads(p.read_text()) if p.exists() else {"lines": {}, "polls": {"ok": 0, "failed": 0}}
        return self.cache[date]

    def add(self, date, hour, line, bucket):
        hours = self.day(date)["lines"].setdefault(line, {})
        h = hours.setdefault(f"{hour:02d}", {b: 0 for b in BUCKETS})
        h[bucket] += 1

    def poll(self, ok, now):
        date, _ = service_day(now)
        polls = self.day(date)["polls"]
        polls["ok" if ok else "failed"] += 1
        if ok:
            ts = now.isoformat(timespec="seconds")
            polls["first"] = min(polls.get("first", ts), ts)
            polls["last"] = max(polls.get("last", ts), ts)

    def save(self):
        for date, d in self.cache.items():
            (self.dir / f"{date}.json").write_text(json.dumps(d, separators=(",", ":"), sort_keys=True))


# Periods of the day (Paris time), following RATP's peak hours: 7:30-9:30 and 16:30-19:30.
PERIODS = ["avant_hpm", "hpm", "creuse", "hps", "soir"]


def period(t):
    local = t.astimezone(PARIS)
    m = local.hour * 60 + local.minute
    if local.hour < SERVICE_DAY_CUTOFF_H:
        return "soir"  # after midnight: end of the previous service day
    if m < 7 * 60 + 30:
        return "avant_hpm"
    if m < 9 * 60 + 30:
        return "hpm"
    if m < 16 * 60 + 30:
        return "creuse"
    if m < 19 * 60 + 30:
        return "hps"
    return "soir"


def half_hour(t):
    local = t.astimezone(PARIS)
    return f"{local.hour:02d}:{0 if local.minute < 30 else 30:02d}"


def _bump(d, keys, bucket):
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    c = d.setdefault(keys[-1], [0] * len(BUCKETS))
    c[BUCKETS.index(bucket)] += 1


def count_station(state, date, line, stop, bucket, t=None, dest=None):
    """Per-station (and per-period, per-branch) counts for the day, kept in the state (Actions cache)
    and written once the day is over."""
    st = state.setdefault("stations", {}).setdefault(date, {}).setdefault(line, {})
    c = st.setdefault(stop, [0] * len(BUCKETS))
    c[BUCKETS.index(bucket)] += 1
    if t is None:
        return
    det = state.setdefault("detail", {}).setdefault(date, {})
    _bump(det.setdefault("stations", {}), [line, stop, period(t)], bucket)
    if dest is not None:  # RER: by destination (branch) and hour
        _bump(det.setdefault("branches", {}), [line, dest, f"{t.astimezone(PARIS).hour:02d}"], bucket)


def count_metro_passage(state, date, line, t):
    """Every metro departure, per half-hour: to compare later with the planned number of trains."""
    det = state.setdefault("detail", {}).setdefault(date, {}).setdefault("metro_passages", {}).setdefault(line, {})
    slot = half_hour(t)
    det[slot] = det.get(slot, 0) + 1


PLANS, DATA_DIR = {}, None


def planned_interval(date, line, quay, slot):
    """Planned interval (minutes) at this quay and half-hour, from data/planned/<date>.json (written by plan.py)."""
    if date not in PLANS:
        p = Path(DATA_DIR or ".") / "planned" / f"{date}.json"
        PLANS[date] = json.loads(p.read_text()).get("metro", {}) if p.exists() else None
    sec = ((PLANS[date] or {}).get(line, {}).get(quay) or {}).get(slot)
    return sec / 60 if sec else None


def longest_poll_gap(state, start, end):
    """Longest time (minutes) without a successful poll between two moments."""
    polls = [parse_time(p) for p in state.get("polls", [])]
    longest, prev = 0.0, None
    for p in polls:
        if prev is not None and p > start and prev < end:
            longest = max(longest, (p - prev).total_seconds() / 60)
        prev = p
    if prev is not None and prev < end:   # no poll yet after the end: not observed
        longest = max(longest, (end - prev).total_seconds() / 60)
    return longest


# The metro feed only lists the next 3-4 trains of each quay. If we went longer than this many planned
# intervals without polling, a train may have passed unseen and merged two gaps into one: such gaps are skipped.
VISIBLE_TRAINS = 2.5
DEFAULT_MAX_POLL_GAP = 6  # minutes, when no planned interval is known


def count_metro_gap(state, date, line, t, gap_min, quay=None, prev=None):
    """Distribution of metro gaps per line and half-hour, in 30-second bins ("7" = 3:30 to 3:59),
    so gaps can later be compared with the planned interval at that time."""
    plan = planned_interval(date, line, quay, half_hour(t)) if quay else None
    if prev is not None:
        limit = VISIBLE_TRAINS * plan if plan else DEFAULT_MAX_POLL_GAP
        if longest_poll_gap(state, prev, t) > limit:
            sk = state.setdefault("detail", {}).setdefault(date, {}).setdefault("metro_skipped", {})
            sk[line] = sk.get(line, 0) + 1
            return
    det = state.setdefault("detail", {}).setdefault(date, {}).setdefault("metro_gaps", {})
    bins = det.setdefault(line, {}).setdefault(half_hour(t), {})
    b = str(int(gap_min * 2))
    bins[b] = bins.get(b, 0) + 1
    # extra wait compared with the planned interval at this quay ("2" = 1:00 to 1:29 more than planned;
    # "-2" = a minute or more shorter than planned). "metro_excess2": gaps checked against missed trains
    # (24 Dec 2026 on); the older "metro_excess" did not skip doubtful gaps.
    if plan:
        ex = state["detail"][date].setdefault("metro_excess2", {}).setdefault(line, {}).setdefault(half_hour(t), {})
        e = str(max(int((gap_min - plan) * 2 // 1), -2))
        ex[e] = ex.get(e, 0) + 1


EXCESS_BUCKETS = ["ok", "1to3", "3to5", "ge5"]  # extra wait vs planned interval: <= +1 min, +1-3, +3-5, > +5


def excess_bucket(k):
    k = int(k)  # bin = floor(extra minutes * 2)
    return 0 if k <= 1 else 1 if k <= 5 else 2 if k <= 9 else 3


def period_of_slot(slot):
    h, m = map(int, slot.split(":"))
    return period(datetime(2000, 1, 1, h, m, tzinfo=PARIS))


def live_summaries(state, stats):
    """Small per-day aggregates written into daily/<date>.json at every run, for the page:
    RER counts per station (grouped into branches by build_summary) and metro extra waits per period."""
    for date, det in state.get("detail", {}).items():
        live = {"rer_stations": {}, "metro_excess2": {}, "metro_skipped": det.get("metro_skipped", {})}
        for line, stops in det.get("stations", {}).items():
            if LINES[line]["kind"] != "rer":
                continue
            live["rer_stations"][line] = {stop: [sum(c[i] for c in per.values()) for i in range(len(BUCKETS))]
                                          for stop, per in stops.items()}
        for line, slots in det.get("metro_excess2", {}).items():
            per = {}
            for slot, bins in slots.items():
                c = per.setdefault(period_of_slot(slot), [0] * len(EXCESS_BUCKETS))
                for k, n in bins.items():
                    c[excess_bucket(k)] += n
            live["metro_excess2"][line] = per
        stats.day(date)["live"] = live


def _merge(a, b):
    """Add nested counts b into a (lists element-wise, ints summed, dicts recursively)."""
    for k, v in b.items():
        if k not in a:
            a[k] = v
        elif isinstance(v, dict):
            _merge(a[k], v)
        elif isinstance(v, list):
            a[k] = [x + y for x, y in zip(a[k], v)]
        else:
            a[k] = a[k] + v


def flush_stations(state, data_dir, now):
    """Write data/stations/<date>.json for every service day that is over; keep today's in the state."""
    today, _ = service_day(now)
    out = Path(data_dir) / "stations"
    for date in sorted(d for d in state.get("stations", {}) if d < today):
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{date}.json"
        day = state["stations"].pop(date)
        if path.exists():  # merge late passages into an already written day
            old = json.loads(path.read_text())["lines"]
            for line, stops in old.items():
                for stop, c in stops.items():
                    cur = day.setdefault(line, {}).setdefault(stop, [0] * len(BUCKETS))
                    day[line][stop] = [a + b for a, b in zip(cur, c)]
        path.write_text(json.dumps({"buckets": BUCKETS, "lines": day}, separators=(",", ":"), sort_keys=True))
        print(f"stations: wrote {path.name} ({sum(len(v) for v in day.values())} stops)")

    # detail/<date>.json: stations by period, RER branches by hour, metro departures per half-hour
    out = Path(data_dir) / "detail"
    for date in sorted(d for d in state.get("detail", {}) if d < today):
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{date}.json"
        day = state["detail"].pop(date)
        if path.exists():
            old = json.loads(path.read_text())
            for k in ("stations", "branches", "metro_passages", "metro_gaps", "metro_excess", "metro_excess2", "metro_skipped"):
                _merge(day.setdefault(k, {}), old.get(k, {}))
        day["buckets"], day["periods"] = BUCKETS, PERIODS
        path.write_text(json.dumps(day, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
        print(f"detail: wrote {path.name}")


def finalize(p, state, stats):
    t = parse_time(p["expected"])
    date, hour = service_day(t)
    kind = LINES[p["line"]]["kind"]
    dest = p.get("dest", "?") if kind == "rer" else None
    if p["cancelled"]:
        stats.add(date, hour, p["line"], "cancelled")
        count_station(state, date, p["line"], p["stop"], "cancelled", t, dest)
        return
    if kind == "rer":
        if not p["aimed"]:
            return  # no plan to compare with
        delay_min = (t - parse_time(p["aimed"])).total_seconds() / 60
        b = bucket_minutes(max(delay_min, 0))
        stats.add(date, hour, p["line"], b)
        count_station(state, date, p["line"], p["stop"], b, t, dest)
    else:
        count_metro_passage(state, date, p["line"], t)
        key = f'{p["line"]}|{p["stop"]}|{p["dir"]}'
        prev = state["last_pass"].get(key)
        state["last_pass"][key] = p["expected"]
        if prev:
            gap = (t - parse_time(prev)).total_seconds() / 60
            if 0 < gap <= MAX_GAP_MIN:
                count_metro_gap(state, date, p["line"], t, gap, p["stop"], parse_time(prev))
                b = bucket_minutes(gap)
                stats.add(date, hour, p["line"], b)
                count_station(state, date, p["line"], p["stop"], b, t)


def process(siri, now, state, stats):
    polls = state.setdefault("polls", [])
    polls.append(now.isoformat())
    cutoff = now - timedelta(hours=3)
    state["polls"] = [p for p in polls if parse_time(p) > cutoff]
    pending = state["pending"]
    counted = state.setdefault("done", {})  # RER passages already counted (key -> time), to never count twice
    seen, measured = set(), 0
    for c in iter_calls(siri):
        key = f'{c["line"]}|{c["journey"]}|{c["stop"]}'
        if key in counted:
            continue
        seen.add(key)
        old = pending.get(key)
        # keep the planned time from the first sighting (it shouldn't change, but be safe)
        if old and old.get("aimed") and not c["aimed"]:
            c["aimed"] = old["aimed"]
        c["cancelled"] = c["cancelled"] or bool(old and old["cancelled"])
        c["seen"] = now.isoformat()
        if c.pop("actual"):
            # measured departure: count it right away
            pending.pop(key, None)
            finalize(c, state, stats)
            counted[key] = c["expected"]
            measured += 1
            continue
        pending[key] = c

    done, dropped = [], []
    for key, p in pending.items():
        t = parse_time(p["expected"])
        gone = key not in seen and t <= now
        stale = now - parse_time(p["seen"]) > STALE_AFTER
        if gone or (stale and t <= now):
            done.append(key)
        elif stale:
            dropped.append(key)  # vanished from the feed before its time: don't count it
    for key in dropped:
        pending.pop(key)
    # finalize in time order so metro gaps are computed between consecutive trains
    for key in sorted(done, key=lambda k: pending[k]["expected"]):
        p = pending.pop(key)
        finalize(p, state, stats)
        if LINES[p["line"]]["kind"] == "rer":
            counted[key] = p["expected"]
    # forget counted keys after 6 h (trains are long gone)
    cutoff = now - timedelta(hours=6)
    for k in [k for k, v in counted.items() if parse_time(v) < cutoff]:
        del counted[k]
    return len(seen), len(done) + measured, measured


def load_state(path):
    if path.exists():
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError:
            pass
    return {"pending": {}, "last_pass": {}, "done": {}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--state", default="state/state.json")
    ap.add_argument("--polls", type=int, default=2)
    ap.add_argument("--interval", type=int, default=150, help="seconds between polls")
    ap.add_argument("--sample", help="read a saved SIRI JSON instead of calling the API (testing)")
    args = ap.parse_args()

    api_key = os.environ.get("PRIM_API_KEY")
    if not api_key and not args.sample:
        sys.exit("PRIM_API_KEY is not set")

    global DATA_DIR
    DATA_DIR = args.data_dir
    state_path = Path(args.state)
    state = load_state(state_path)
    stats = Stats(args.data_dir)

    for i in range(args.polls):
        if i:
            time.sleep(args.interval)
        now = datetime.now(timezone.utc)
        DIAG["by_line"].clear(); DIAG["samples"].clear()
        try:
            siri = json.loads(Path(args.sample).read_text()) if args.sample else fetch(api_key)
            n, d, m = process(siri, now, state, stats)
            stats.poll(True, now)
            print(f"{now:%H:%M:%S} poll ok: {n} calls tracked, {d} passages counted ({m} with measured time), {len(state['pending'])} pending")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            stats.poll(False, now)
            print(f"{now:%H:%M:%S} poll failed: {e}", file=sys.stderr)

    print_diag()

    # forget metro "last passage" entries older than a day
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    state["last_pass"] = {k: v for k, v in state["last_pass"].items() if parse_time(v) > cutoff}

    live_summaries(state, stats)
    stats.save()
    flush_stations(state, args.data_dir, datetime.now(timezone.utc))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, separators=(",", ":")))


if __name__ == "__main__":
    main()
