#!/usr/bin/env python3
"""Haalt wekelijks de IMDb 'Most Popular' lijsten (films + tv) op
en houdt een cumulatieve totaalscore bij.

Score per week: plaats 1 = 100 punten ... plaats 100 = 1 punt.
Resultaat:
  data/history.csv  -> elke week, elke notering
  data/totals.csv   -> totaalscore per titel (per lijst)
"""
import csv
import datetime
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import requests

CHARTS = {
    "film": "https://www.imdb.com/chart/moviemeter/",
    "tv": "https://www.imdb.com/chart/tvmeter/",
}
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
DATA = Path("data")
HISTORY = DATA / "history.csv"
TOTALS = DATA / "totals.csv"
HIST_FIELDS = ["week", "chart", "rank", "points", "id", "title", "year"]


def points(rank: int) -> int:
    return max(0, 101 - rank)


def _find_titles(obj, found):
    """Zoekt recursief alle titel-objecten met een meterRanking in de pagina-JSON."""
    if isinstance(obj, dict):
        if obj.get("id") and "meterRanking" in obj and "titleText" in obj:
            found.append(obj)
        for v in obj.values():
            _find_titles(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _find_titles(v, found)


def fetch_chart(url: str) -> list[dict]:
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        r.text,
        re.S,
    )
    if not m:
        raise RuntimeError(f"Geen pagina-data gevonden op {url} (geblokkeerd?)")

    nodes: list[dict] = []
    _find_titles(json.loads(m.group(1)), nodes)

    rows, seen = [], set()
    for n in nodes:
        rank = (n.get("meterRanking") or {}).get("currentRank")
        if not rank or n["id"] in seen:
            continue
        seen.add(n["id"])
        rows.append(
            {
                "rank": int(rank),
                "id": n["id"],
                "title": (n.get("titleText") or {}).get("text", ""),
                "year": (n.get("releaseYear") or {}).get("year") or "",
            }
        )
    rows.sort(key=lambda x: x["rank"])
    if len(rows) < 50:
        raise RuntimeError(f"Slechts {len(rows)} titels gevonden op {url}")
    return rows[:100]


def load_history() -> list[dict]:
    if not HISTORY.exists():
        return []
    with HISTORY.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_totals(history: list[dict]) -> None:
    agg = defaultdict(
        lambda: {"points": 0, "weeks": 0, "best": 999, "last_rank": "", "last_week": ""}
    )
    for h in sorted(history, key=lambda x: x["week"]):
        key = (h["chart"], h["id"])
        a = agg[key]
        a["title"], a["year"] = h["title"], h["year"]
        a["points"] += int(h["points"])
        a["weeks"] += 1
        a["best"] = min(a["best"], int(h["rank"]))
        a["last_rank"], a["last_week"] = h["rank"], h["week"]

    rows = [
        {"chart": c, "id": i, **a} for (c, i), a in agg.items()
    ]
    rows.sort(key=lambda x: (x["chart"], -x["points"]))
    fields = ["chart", "points", "title", "year", "weeks", "best",
              "last_rank", "last_week", "id"]
    with TOTALS.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    DATA.mkdir(exist_ok=True)
    y, wk, _ = datetime.date.today().isocalendar()
    week = f"{y}-W{wk:02d}"

    history = load_history()
    done = {(h["week"], h["chart"]) for h in history}

    new_rows = []
    for chart, url in CHARTS.items():
        if (week, chart) in done:
            print(f"{chart}: week {week} staat er al in, overgeslagen")
            continue
        for t in fetch_chart(url):
            new_rows.append({"week": week, "chart": chart,
                             "points": points(t["rank"]), **t})
        print(f"{chart}: {week} opgehaald")

    if new_rows:
        is_new = not HISTORY.exists()
        with HISTORY.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=HIST_FIELDS)
            if is_new:
                w.writeheader()
            w.writerows(new_rows)
        history += [{k: str(v) for k, v in r.items()} for r in new_rows]

    write_totals(history)
    print(f"Totalen bijgewerkt: {TOTALS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
