"""One poll: how many upcoming trains does each quay see, and how far ahead?"""
import collections, os, sys, statistics
from datetime import datetime, timezone
sys.path.insert(0, "collector")
from collect import LINES, fetch, iter_calls, parse_time
now = datetime.now(timezone.utc)
per_stop = collections.defaultdict(list)
for c in iter_calls(fetch(os.environ["PRIM_API_KEY"])):
    t = parse_time(c["expected"])
    if t >= now:
        per_stop[(c["line"], c["stop"])].append((t - now).total_seconds() / 60)
for kind in ("metro", "rer"):
    print(f"== {kind}")
    for line in [k for k, v in LINES.items() if v["kind"] == kind]:
        stops = [v for (l, s), v in per_stop.items() if l == line]
        if not stops: continue
        n = [len(v) for v in stops]; h = [max(v) for v in stops]
        dist = collections.Counter(min(x, 6) for x in n)
        print(f"  {LINES[line]['name']:6} quays {len(stops):3} | upcoming trains per quay: median {statistics.median(n)}, "
              f"distribution {dict(sorted(dist.items()))} (6 = 6+) | horizon median {statistics.median(h):.1f} min")
