# Métro & RER de Paris : les stats

Independent punctuality stats for Paris metro and RER lines, computed from Île-de-France Mobilités' live data (PRIM) instead of the official monthly reports.

- **RER**: delay at each stop vs. the planned time: on time (<5 min), 5–10, 10–15, 15+ min late, cancelled.
- **Metro**: the metro runs on frequency, not a timetable, so we measure the **gap between consecutive trains** at each station (<5, 5–10, 10–15, 15+ min).

## How it works

1. `.github/workflows/collect.yml` runs about every 5 minutes on GitHub Actions and polls PRIM's `estimated-timetable` (whole network, 4 polls 2 min apart per run ≈ 650 calls/day, under the 1,000/day quota).
2. `collector/collect.py` keeps every train's latest estimate per stop. When a train leaves a stop, that passage is counted into `daily/YYYY-MM-DD.json` (per line, per hour).
3. `collector/build_summary.py` writes `summary.json` (per line, per day).
4. Stats are committed to the **`data`** branch. The in-flight state lives in the Actions cache.
   Per-station counts (`stations/YYYY-MM-DD.json`, by raw IDFM stop ID, buckets in the order given in the file) are kept in the state during the day and written once the service day is over (after 04:00), to keep the git history small. Not shown on the page yet.
   `detail/YYYY-MM-DD.json` (same rhythm) adds: per-station counts by period of the day (`periods`: before 7:30, morning peak 7:30–9:30, off-peak, evening peak 16:30–19:30, evening), RER counts by destination (= branch) and hour, metro departures per half-hour, and the distribution of metro gaps per line and half-hour in 30-second bins (`metro_gaps`, key = gap×2 rounded down), to compare with the planned interval.
5. `.github/workflows/plan.yml` runs daily at ~04:17 Paris: `collector/plan.py` reads IDFM's GTFS (planned timetable) and writes `planned/YYYY-MM-DD.json` (planned metro interval per quay and half-hour) and `ref/stations.json` (station names, trains' termini). The collector compares each metro gap with the planned interval (`metro_excess`).
6. `docs/index.html` (GitHub Pages) shows the last 7 days / 30 days / 12 months.

## Setup

1. Create an account on [PRIM](https://prim.iledefrance-mobilites.fr) and generate an API key.
2. In the repo: **Settings → Secrets and variables → Actions → New repository secret**, name `PRIM_API_KEY`.
3. **Actions** tab → *collect* → **Run workflow** to test it once.
4. **Settings → Pages** → Source: *Deploy from a branch*, branch `main`, folder `/docs`.

## Limits

- Stats start the day the collector starts. There's no history before that.
- GitHub's scheduler is best-effort, so runs can be late or skipped. The page shows how many polls succeeded.
- A delay is the last live estimate before the train left the stop, not a measured departure time.
- Line IDs are in `collector/lines.json`.
