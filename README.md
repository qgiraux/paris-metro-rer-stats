# Métro & RER de Paris : les stats

**What does a passenger actually lose at their station when trains are late or cancelled?**
This project measures it from open data, continuously, for every metro and RER line in Paris.

Live site: **https://qgiraux.github.io/paris-metro-rer-stats/** (in French)

---

## The problem

Every month, Île-de-France Mobilités (IDFM) publishes official punctuality figures. They are
contractual indicators, built to pay bonuses and penalties to the operators, and they answer a
different question from the one a passenger asks on the platform:

| | Official figures | What a passenger feels |
|---|---|---|
| **RER** | Share of *passengers* arriving less than 5 min late at their destination, for the whole line | *My* train, at *my* station, on *my* branch: late, cancelled, or on time? |
| **Metro** | Peak-hour production compared with a contractual target; lines can score above 100 % | How long did I wait compared with the service that was announced? |
| **Timing** | One figure per line per month, published about two months later | Today, this week, this branch, the evening rush |

The data needed to answer the passenger's question is public: IDFM's real-time API (PRIM) and
its planned timetable (GTFS). The goal of this project is to turn it into a tool anyone can read.

**The question behind it.** For a given station, what is the felt impact of delays and
cancellations: how often is the train on time, how often does it not come at all, and how much
extra waiting does that cause? The tool answers this today per line, per RER branch and per time
of day; the per-station view is the next step (see [Next: the station view](#next-the-station-view)).

## What the tool shows

- **RER A–E**: for every stop of every train, the delay against the planned time, in bands
  (on time < 5 min, 5–10, 10–15, 15+ min) plus cancelled stops. Each line expands into its
  **branches** and common section.
- **Metro 1–14, 3bis, 7bis**: every gap between two trains at a platform, compared with the
  **interval planned at that platform at that time**. "Conforming" means at most 1 minute more
  than planned; then +1–3 min, +3–5 min, +5 min or more. Each line expands **by time of day**
  (morning peak, off-peak, evening peak, evening).
- **Traffic messages** (incidents, works) recorded alongside, so a bad day can be explained.
- Any period: 7 days, 30 days, 12 months, or a custom date range. Favourite lines are kept on
  the device.

## How it works

Everything runs on free GitHub infrastructure: no server, no database.

```mermaid
flowchart LR
  subgraph IDFM["IDFM open data"]
    RT["PRIM real-time API<br/>(SIRI estimated timetable)"]
    INFO["PRIM traffic messages"]
    GTFS["GTFS planned timetable"]
  end
  subgraph GHA["GitHub Actions"]
    COL["collect.yml<br/>every ~5–10 min, 4 polls 2 min apart"]
    PLAN["plan.yml<br/>daily, 04:17"]
  end
  CACHE[("Actions cache<br/>trains in progress")]
  DATA[("data branch<br/>daily stats, plans, summary.json")]
  SITE["GitHub Pages<br/>static page"]
  RT --> COL
  INFO --> COL
  GTFS --> PLAN
  PLAN -->|"planned interval per platform"| DATA
  COL <--> CACHE
  COL --> DATA
  DATA -->|"summary.json"| SITE
```

- **`collector/collect.py`** polls the whole network in one call (~14,000 upcoming stops per
  poll), keeps the latest estimate for each train at each stop, and counts the passage when the
  train has left. For the RER it uses the *measured* departure time when the feed provides it.
- **`collector/plan.py`** reads the GTFS every night and saves, for each metro platform and each
  half-hour, the planned interval of the day. The GTFS only covers the coming days, so this is
  also how past plans are kept.
- **`collector/build_summary.py`** groups stations into RER branches and builds the small file
  the page loads (`summary.json`, a few tens of KB).
- **`docs/index.html`** is a single static page, no framework, no build step.

API quota: about 650 calls a day for 1,000 allowed. Visitors never call the API: they only read
a static file, so traffic on the site costs nothing and cannot exhaust the quota.

## Method

**RER.** Each stop of each train counts once, delay = departure time − planned time. The plan
is the operator's timetable for the day, so planned service changes (holidays, works announced
in advance) are not counted as cancellations; same-day cancellations, strikes included, are.

**Metro.** The metro runs on frequency, not on a timetable, so delays make no sense. Instead,
each real gap between two trains at a platform is compared with the interval planned at that
platform for that half-hour (from the GTFS). Comparing platform by platform matters: on lines
that fork (7, 10, 13), trains are half as frequent on the branches as on the common section.

**RER branches.** Each station is assigned to a branch from the GTFS: for every train serving
it, the trip end closest to the station tells which side it is on. Stations whose closest
termini belong to several branches form the common section. About thirty stations between two
junctions (RER C, D, E) are set by hand in `collector/branches.json`.

**Time of day** follows the operator's peak hours (7:30–9:30 and 16:30–19:30).

## The bias I found, and how I fixed it

The first metro figures looked too pessimistic: about 25 % of gaps were "non-conforming", even
on line 14, which is fully automated and very reliable.

**Measuring it.** I compared the number of trains counted with the number planned, for each
half-hour, against how long the collector had gone without polling during that half-hour:

| Longest gap between two polls in the half-hour | Line 14 (counted / planned) | Line 1 |
|---|---|---|
| 6 min or less | 1.01 | 0.94 |
| 6 to 10 min | 1.00 | 0.92 |
| more than 10 min | 0.96 | **0.83** |

When polls were close together, every line 14 train was counted. When GitHub's scheduler left
long gaps (up to 28 minutes), trains went missing. Each missed train merges two gaps into one,
which then looks like an abnormal wait.

**Root cause.** A one-off probe of the feed showed why:

| | Upcoming trains visible per platform | How far ahead |
|---|---|---|
| Metro | **3 or 4** | 9 to 16 min |
| RER | 20 to 50 | about 4 hours |

For the metro, the feed only lists the next 3–4 trains of each platform, which can be as little as
5–6 minutes ahead on line 14 at peak. Anything that passes during a longer polling gap is never seen.

**Fix.**
1. A metro gap is only counted if, between the two trains, the collector never went longer than
   2.5 planned intervals without polling (what the platform reliably shows). Otherwise it is
   skipped: the tool says nothing rather than something wrong.
2. Polling went from 2 calls 2.5 min apart per run to 4 calls 2 min apart.

**Effect** (first 6-minute test on real data, to be confirmed over full days): line 14 went from ~95 % to 100 % conforming, line 1 from
89 % to 98 %, line 4 from 87 % to 96 %. Lines 2, 6, 7 and 13 stayed clearly lower: the
differences between lines are real, not an artefact. Metro figures shown on the site start after
the fix (24 December 2026); the earlier ones are kept in storage but not displayed.

Other checks: passage times are to the second (no rounding effect); 7.8 % of gaps fall just
above the tolerance (+1 to +1.5 min), so the 1-minute tolerance is meaningful but not over-tight.

## Results so far

Collection started on 21 December 2026, so these are early figures over a few days.

- **RER, 21–24 December:** RER C 94.5 % of stops on time, RER A 90.2 %, RER E 90.1 %, RER D 81.7 %.
  RER B 47.3 %, with 31 % of stops cancelled: a fire near the tracks on the 21st, then an
  interruption between Antony and Le Guichet for most of the 23rd, both visible in the recorded
  traffic messages. The branch view shows the gap: over 22–24 December, 39 % on time on the
  Saint-Rémy branch, directly hit by the interruption, against 69 % on the Robinson branch.
- **Metro, first hours after the fix:** line 14 98 % conforming, line 1 93 %, line 4 92 %; lines
  8 and 9 around 70 %. Line 7bis was at 27 % on the afternoon of the 24th, during three successive
  incidents recorded in the traffic messages. On normal days it also runs about 12 % fewer trains
  than planned (170 gaps measured against 193 planned departures per platform on the 23rd),
  which makes it sensitive to any disruption.

## Limits

- No history before collection started; the official figures remain the only long-term source.
- For the metro, passage times are real-time *estimates*, not measurements at the platform.
- RER figures count stops, not passengers: a stop at Châtelet weighs the same as one in the suburbs.
- GitHub's scheduler is best-effort; the page shows how many polls succeeded over the period.

## Next: the station view

The collector already stores, for every station and every time of day, the delay bands and
cancellations (RER) and the gaps compared with the plan (metro), written once per day in
`stations/` and `detail/`. That is the raw material for the question this project started from:

> *I take the RER B at Bourg-la-Reine every morning. How much time do delays and cancellations
> cost me, compared with the timetable?*

A first definition of the **felt impact at a station**, for a passenger arriving at a random time:

- **RER:** expected extra time = average delay of the trains that run, plus, for each cancelled
  train, the wait for the next one (the planned interval at that time).
- **Metro:** expected extra wait = average of (real gap − planned gap), weighted by the gap
  length, since a passenger is more likely to arrive during a long gap than a short one.
- Shown per station and per time of day: "morning peak at Bourg-la-Reine: on average 4 min lost
  per trip this month".

Open questions before building it: weighting by passenger numbers (IDFM publishes station
entries as open data), and how many weeks of data a single station needs before its figure is
stable.

## Running it

- Collection runs on GitHub Actions; the PRIM API key is stored as a repository secret
  (`PRIM_API_KEY`), never in the code.
- Locally: `python collector/collect.py --data-dir <dir> --sample <saved SIRI JSON>` runs the
  collector on a saved response, without an API key. `.github/workflows/dryrun.yml` tests changes
  on real data in a pull request without writing anything.
- Data layout (on the `data` branch): `daily/` (per line and hour), `stations/` and `detail/`
  (per station, branch, half-hour; written once per day), `planned/` (planned metro intervals per
  day), `disruptions/` (traffic messages), `summary.json` (what the page loads).

## Data and licence

Source data: Île-de-France Mobilités (PRIM real-time API, GTFS, traffic messages), under the
Open Database License (ODbL). The statistics derived here are published under the same licence.
Independent project, not affiliated with RATP, SNCF or Île-de-France Mobilités.

Built by [Quentin Giraux](https://github.com/qgiraux).
