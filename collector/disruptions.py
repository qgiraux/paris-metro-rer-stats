"""Record the traffic-info messages (incidents, works...) active right now on the tracked lines.

Source: PRIM "Messages Info Trafic - requête globale" (disruptions_bulk). One call per run.
Writes data/disruptions/YYYY-MM-DD.json: {disruption_id: {lines, title, message, cause, severity, first_seen, last_seen}}
Never fails the workflow: if the API isn't reachable (e.g. not subscribed), it just logs and exits.
"""

import argparse
import gzip
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from collect import LINES, PARIS, service_day

API_URL = "https://prim.iledefrance-mobilites.fr/marketplace/disruptions_bulk/disruptions/v2"
MAX_MESSAGE = 600


def fetch(api_key):
    req = urllib.request.Request(API_URL, headers={"apikey": api_key, "Accept": "application/json", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


def parse_period(s):
    # "20240102T051500", Paris local time
    try:
        return datetime.strptime(s, "%Y%m%dT%H%M%S").replace(tzinfo=PARIS)
    except (TypeError, ValueError):
        return None


def clean(text):
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", text or "", flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>|</p>", "\n", text, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()
    return text if len(text) <= MAX_MESSAGE else text[:MAX_MESSAGE].rsplit(" ", 1)[0] + "…"


def active(d, now):
    periods = d.get("applicationPeriods") or []
    if not periods:
        return True
    for p in periods:
        b, e = parse_period(p.get("begin")), parse_period(p.get("end"))
        if (b is None or b <= now) and (e is None or now <= e):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sample", help="read a saved response instead of calling the API (testing)")
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    try:
        if args.sample:
            data = json.loads(Path(args.sample).read_text())
        else:
            key = os.environ.get("PRIM_API_KEY")
            if not key:
                print("info trafic: PRIM_API_KEY not set, skipped")
                return
            data = fetch(key)
    except urllib.error.HTTPError as e:
        print(f"info trafic: HTTP {e.code} — is the 'Messages Info Trafic - requête globale' API enabled on your PRIM account? Skipped.")
        return
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        print(f"info trafic: failed ({e}), skipped")
        return

    # which disruptions touch which of our lines
    by_disruption = {}
    for line in data.get("lines", []):
        lid = (line.get("id") or "").split(":")[-1]
        if lid not in LINES:
            continue
        for obj in line.get("impactedObjects", []):
            for did in obj.get("disruptionIds", []):
                by_disruption.setdefault(did, set()).add(lid)

    date, _ = service_day(now)
    path = Path(args.data_dir) / "disruptions" / f"{date}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    day = json.loads(path.read_text()) if path.exists() else {}
    stamp = now.isoformat(timespec="seconds")

    kept = 0
    for d in data.get("disruptions", []):
        did = d.get("id")
        if did not in by_disruption or not active(d, now.astimezone(PARIS)):
            continue
        kept += 1
        entry = day.setdefault(did, {"first_seen": stamp})
        entry.update({
            "lines": sorted(set(entry.get("lines", [])) | by_disruption[did]),
            "title": clean(d.get("title")),
            "message": clean(d.get("message")),
            "cause": d.get("cause"),
            "severity": d.get("severity"),
            "last_seen": stamp,
        })

    path.write_text(json.dumps(day, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    causes = {}
    for d in day.values():
        causes[d.get("cause")] = causes.get(d.get("cause"), 0) + 1
    print(f"info trafic: {len(data.get('disruptions', []))} messages on the network, {kept} active on our lines now; "
          f"{len(day)} recorded today, by cause: {causes}")


if __name__ == "__main__":
    main()
