#!/usr/bin/env python3
"""Haalt wekelijks de IMDb 'Most Popular' lijsten (films + tv) op
en houdt een cumulatieve totaalscore bij.

Score per week: plaats 1 = 100 punten ... plaats 100 = 1 punt.
Resultaat:
  data/history.csv  -> elke week, elke notering
  data/totals.csv   -> totaalscore per titel (per lijst)

Ophalen gebeurt eerst via IMDb's eigen data-API (GraphQL);
lukt dat niet, dan via de gewone chartpagina.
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
    "film": ("MOST_POPULAR_MOVIES", "https://www.imdb.com/chart/moviemeter/"),
    "tv": ("MOST_POPULAR_TV_SHOWS", "https://www.imdb.com/chart/tvmeter/"),
}
GRAPHQL_URL = "https://caching.graphql.imdb.com/"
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
SITE = DATA / "site.json"
HIST_FIELDS = ["week", "chart", "rank", "points", "id", "title", "year"]


def points(rank: int) -> int:
    return max(0, 101 - rank)


# ---------- Methode 1: IMDb GraphQL API ----------

def fetch_graphql(chart_type: str) -> list[dict]:
    query = (
        "query { chartTitles(first: 100, chart: {chartType: %s}) {"
        " edges { currentRank node { id titleText { text } releaseYear { year } } } } }"
        % chart_type
    )
    r = requests.post(
        GRAPHQL_URL,
        json={"query": query},
        headers={
            **HEADERS,
            "Content-Type": "application/json",
            "Origin": "https://www.imdb.com",
            "Referer": "https://www.imdb.com/",
            "x-imdb-client-name": "imdb-web-next-localized",
        },
        timeout=30,
    )
    print(f"  GraphQL status: {r.status_code}")
    r.raise_for_status()
    data = r.json()
    if data.get("errors"):
        raise RuntimeError(f"GraphQL-fout: {data['errors'][0].get('message')}")

    rows = []
    for e in data["data"]["chartTitles"]["edges"]:
        n = e.get("node") or {}
        if not e.get("currentRank") or not n.get("id"):
            continue
        rows.append(
            {
                "rank": int(e["currentRank"]),
                "id": n["id"],
                "title": (n.get("titleText") or {}).get("text", ""),
                "year": (n.get("releaseYear") or {}).get("year") or "",
            }
        )
    return rows


# ---------- Methode 2: chartpagina (HTML) ----------

def _find_titles(obj, found):
    if isinstance(obj, dict):
        if obj.get("id") and "meterRanking" in obj and "titleText" in obj:
            found.append(obj)
        for v in obj.values():
            _find_titles(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _find_titles(v, found)


def fetch_html(url: str) -> list[dict]:
    r = requests.get(url, headers=HEADERS, timeout=30)
    print(f"  HTML status: {r.status_code}, {len(r.text)} tekens")
    r.raise_for_status()
    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        r.text,
        re.S,
    )
    if not m:
        raise RuntimeError("Geen pagina-data gevonden (waarschijnlijk geblokkeerd)")

    nodes: list[dict] = []
    _find_titles(json.loads(m.group(1)), nodes)
    rows = []
    for n in nodes:
        rank = (n.get("meterRanking") or {}).get("currentRank")
        if not rank:
            continue
        rows.append(
            {
                "rank": int(rank),
                "id": n["id"],
                "title": (n.get("titleText") or {}).get("text", ""),
                "year": (n.get("releaseYear") or {}).get("year") or "",
            }
        )
    return rows


def fetch_chart(chart: str) -> list[dict]:
    chart_type, url = CHARTS[chart]
    errors = []
    for name, fn, arg in (("GraphQL", fetch_graphql, chart_type),
                          ("HTML", fetch_html, url)):
        try:
            rows = fn(arg)
            # dubbels eruit, sorteren, top 100
            seen, clean = set(), []
            for r in sorted(rows, key=lambda x: x["rank"]):
                if r["id"] not in seen:
                    seen.add(r["id"])
                    clean.append(r)
            if len(clean) < 50:
                raise RuntimeError(f"slechts {len(clean)} titels gevonden")
            print(f"  {chart}: {len(clean[:100])} titels via {name}")
            return clean[:100]
        except Exception as e:
            print(f"  {name} mislukt: {e}")
            errors.append(f"{name}: {e}")
    raise RuntimeError(f"Ophalen van '{chart}' mislukt -> " + " | ".join(errors))


# ---------- Opslaan en totalen ----------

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
        a = agg[(h["chart"], h["id"])]
        a["title"], a["year"] = h["title"], h["year"]
        a["points"] += int(h["points"])
        a["weeks"] += 1
        a["best"] = min(a["best"], int(h["rank"]))
        a["last_rank"], a["last_week"] = h["rank"], h["week"]

    rows = [{"chart": c, "id": i, **a} for (c, i), a in agg.items()]
    rows.sort(key=lambda x: (x["chart"], -x["points"]))
    fields = ["chart", "points", "title", "year", "weeks", "best",
              "last_rank", "last_week", "id"]
    with TOTALS.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    write_site(history)


def write_site(history: list[dict]) -> None:
    """Compacte versie van de historiek voor de website (veel sneller dan de CSV).
    Per lijst: de weken, per week de IMDb-nummers op volgorde van plaats
    (positie 0 = plaats 1, leeg = ontbrekende plaats), en per titel [naam, jaar]."""
    out = {"generated": datetime.date.today().isoformat(), "charts": {}}
    per_chart: dict = {}
    for h in history:
        c = per_chart.setdefault(h["chart"], {"weeks": {}, "titles": {}})
        c["weeks"].setdefault(h["week"], {})[int(h["rank"])] = h["id"]
    for h in sorted(history, key=lambda x: x["week"]):   # laatste naam wint
        per_chart[h["chart"]]["titles"][h["id"]] = [h["title"], h["year"]]
    for chart, c in per_chart.items():
        weeks = sorted(c["weeks"])
        ranks = []
        for w in weeks:
            pos = c["weeks"][w]
            arr = [None] * max(pos)
            for rank, tid in pos.items():
                arr[rank - 1] = tid
            ranks.append(arr)
        out["charts"][chart] = {"weeks": weeks, "ranks": ranks, "titles": c["titles"]}
    SITE.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main() -> int:
    DATA.mkdir(exist_ok=True)
    y, wk, _ = datetime.date.today().isocalendar()
    week = f"{y}-W{wk:02d}"

    history = load_history()
    done = {(h["week"], h["chart"]) for h in history}

    new_rows = []
    for chart in CHARTS:
        if (week, chart) in done:
            print(f"{chart}: week {week} staat er al in, overgeslagen")
            continue
        print(f"{chart}: ophalen voor {week} ...")
        for t in fetch_chart(chart):
            new_rows.append({"week": week, "chart": chart,
                             "points": points(t["rank"]), **t})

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
