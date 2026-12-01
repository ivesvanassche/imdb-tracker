#!/usr/bin/env python3
"""Vult data/history.csv aan met oude weken uit het Internet Archive
(Wayback Machine) en berekent daarna de totalen opnieuw.

Gebruik:  python backfill.py --van 2024 --tot 2026
Weken die al in history.csv staan worden overgeslagen, dus je kunt
het script gerust meerdere keren draaien.
"""
import argparse
import csv
import datetime
import html
import json
import re
import sys
import time
from urllib.parse import urlsplit, parse_qs

import requests

from imdb_tracker import (
    CHARTS, DATA, HISTORY, HIST_FIELDS,
    points, load_history, write_totals, _find_titles,
)

CDX = "https://web.archive.org/cdx/search/cdx"
UA = {"User-Agent": "imdb-tracker-backfill (persoonlijk project)"}
PAUZE = 2  # seconden tussen verzoeken, om het Archive niet te overbelasten


def get(url, params=None, tries=4):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=90)
            if r.status_code == 200:
                return r
            print(f"    status {r.status_code}, opnieuw proberen...")
        except requests.RequestException as e:
            print(f"    fout: {e}, opnieuw proberen...")
        time.sleep(10 * (i + 1))
    return None


def is_gewone_lijst(original: str, pad: str) -> bool:
    """Alleen de standaardlijst, geen gesorteerde of gefilterde varianten."""
    parts = urlsplit(original if "://" in original else "http://" + original)
    if parts.path.rstrip("/").lower() != pad:
        return False
    return set(parse_qs(parts.query).keys()) <= {"ref_"}


def snapshots_per_week(page_url: str, van: int, tot: int) -> dict:
    domein_pad = page_url.split("://", 1)[1].replace("www.", "").rstrip("/")
    pad = "/" + domein_pad.split("/", 1)[1]
    r = get(CDX, {
        "url": domein_pad, "matchType": "prefix",
        "from": str(van), "to": str(tot),
        "output": "json", "fl": "timestamp,original",
        "filter": "statuscode:200",
    })
    if not r:
        raise RuntimeError("Internet Archive (CDX) niet bereikbaar")
    rows = r.json()[1:] if r.text.strip() else []
    weeks = {}
    for ts, original in sorted(rows):
        if not is_gewone_lijst(original, pad):
            continue
        d = datetime.datetime.strptime(ts[:8], "%Y%m%d").date()
        y, w, _ = d.isocalendar()
        weeks.setdefault(f"{y}-W{w:02d}", (ts, original))  # eerste kopie van die week
    return weeks


def parse_pagina(page: str) -> list[dict]:
    # Huidige opmaak (vanaf 2023): JSON in de pagina
    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        page, re.S,
    )
    if m:
        nodes = []
        _find_titles(json.loads(m.group(1)), nodes)
        rows, seen = [], set()
        for n in nodes:
            rank = (n.get("meterRanking") or {}).get("currentRank")
            if rank and n["id"] not in seen:
                seen.add(n["id"])
                rows.append({
                    "rank": int(rank), "id": n["id"],
                    "title": (n.get("titleText") or {}).get("text", ""),
                    "year": (n.get("releaseYear") or {}).get("year") or "",
                })
        if len(rows) >= 50:
            return sorted(rows, key=lambda x: x["rank"])[:100]

    # Oudere opmaak (tot 2023): HTML-tabel, volgorde = plaats
    rows, seen = [], set()
    for cel in re.findall(r'<td class="titleColumn">(.*?)</td>', page, re.S):
        a = re.search(r'href="/title/(tt\d+)/?[^"]*"[^>]*>(.*?)</a>', cel, re.S)
        if not a or a.group(1) in seen:
            continue
        seen.add(a.group(1))
        jaar = re.search(r"\((\d{4})\)", cel)
        rows.append({
            "rank": len(rows) + 1, "id": a.group(1),
            "title": html.unescape(re.sub(r"<[^>]+>", "", a.group(2))).strip(),
            "year": jaar.group(1) if jaar else "",
        })
    return rows[:100]


def bewaar(nieuwe_rijen: list[dict]) -> None:
    is_new = not HISTORY.exists()
    with HISTORY.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HIST_FIELDS)
        if is_new:
            w.writeheader()
        w.writerows(nieuwe_rijen)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--van", type=int, default=2024, help="beginjaar")
    ap.add_argument("--tot", type=int, default=datetime.date.today().year, help="eindjaar")
    args = ap.parse_args()
    DATA.mkdir(exist_ok=True)

    done = {(h["week"], h["chart"]) for h in load_history()}
    totaal_toegevoegd = 0

    for chart, (_, page_url) in CHARTS.items():
        print(f"\n=== {chart}: kopieën zoeken {args.van}-{args.tot} ===")
        weeks = snapshots_per_week(page_url, args.van, args.tot)
        todo = {w: v for w, v in weeks.items() if (w, chart) not in done}
        print(f"{len(weeks)} weken gevonden, {len(todo)} nog niet in de data")

        buffer, mislukt = [], []
        for week, (ts, original) in sorted(todo.items()):
            time.sleep(PAUZE)
            r = get(f"https://web.archive.org/web/{ts}id_/{original}")
            rows = parse_pagina(r.text) if r else []
            if len(rows) < 50:
                print(f"  {week}: overgeslagen ({len(rows)} titels herkend)")
                mislukt.append(week)
                continue
            print(f"  {week}: {len(rows)} titels")
            buffer += [{"week": week, "chart": chart,
                        "points": points(t["rank"]), **t} for t in rows]
            if len(buffer) >= 1000:  # tussentijds opslaan
                bewaar(buffer); totaal_toegevoegd += len(buffer); buffer = []
        if buffer:
            bewaar(buffer); totaal_toegevoegd += len(buffer)
        if mislukt:
            print(f"Niet gelukt voor {chart}: {', '.join(mislukt)}")

    write_totals(load_history())
    print(f"\nKlaar: {totaal_toegevoegd} noteringen toegevoegd, totalen herberekend.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
