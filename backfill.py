#!/usr/bin/env python3
"""Vult data/history.csv aan met oude weken uit het Internet Archive
(Wayback Machine) en berekent daarna de totalen opnieuw.

Gebruik:  python backfill.py --van 2024 --tot 2026        (hele jaren)
          python backfill.py --van 2025-03 --tot 2025-05  (per maand)
          python backfill.py --van 2025-03 --tot 2025-03  (één maand)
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
PAUZE = 4  # seconden tussen verzoeken, om het Archive niet te overbelasten
MAX_MISLUKT_OP_RIJ = 5  # daarna stoppen: het Archive blokkeert ons tijdelijk


def get(url, params=None, tries=4):
    for i in range(tries):
        wacht = 10 * (i + 1)
        try:
            r = requests.get(url, params=params, headers=UA, timeout=90)
            if r.status_code == 200:
                return r
            if r.status_code in (429, 503):
                wacht = 60 * (i + 1)  # afgeremd: langer wachten
            print(f"    status {r.status_code}, over {wacht}s opnieuw...")
        except requests.ConnectionError:
            wacht = 60 * (i + 1)
            print(f"    Archive weigert verbinding, over {wacht}s opnieuw...")
        except requests.RequestException as e:
            print(f"    fout: {type(e).__name__}, over {wacht}s opnieuw...")
        time.sleep(wacht)
    return None


def is_gewone_lijst(original: str, pad: str) -> bool:
    """Alleen de standaardlijst, geen gesorteerde of gefilterde varianten."""
    parts = urlsplit(original if "://" in original else "http://" + original)
    if parts.path.rstrip("/").lower() != pad:
        return False
    return set(parse_qs(parts.query).keys()) <= {"ref_"}


def periode(tekst: str) -> str:
    """'2025' -> '2025', '2025-3' of '2025-03' -> '202503' (formaat van het Archive)."""
    m = re.fullmatch(r"\s*(\d{4})(?:-(\d{1,2}))?\s*", tekst or "")
    if not m or (m.group(2) and not 1 <= int(m.group(2)) <= 12):
        raise SystemExit(f"Ongeldige periode '{tekst}'. Gebruik een jaar (2025) "
                         f"of jaar-maand (2025-03).")
    return m.group(1) + (f"{int(m.group(2)):02d}" if m.group(2) else "")


def snapshots_per_week(page_url: str, van: str, tot: str) -> dict:
    domein_pad = page_url.split("://", 1)[1].replace("www.", "").rstrip("/")
    pad = "/" + domein_pad.split("/", 1)[1]
    r = get(CDX, {
        "url": domein_pad, "matchType": "prefix",
        "from": van, "to": tot,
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
    if len(rows) >= 50:
        return rows[:100]

    # Onbekende (oudere) opmaak: alle titellinks in volgorde van de pagina
    return parse_generiek(page)


def parse_generiek(page: str) -> list[dict]:
    """Noodoplossing voor opmaak die we niet kennen: neem de titellinks
    met tekst in de volgorde waarin ze op de pagina staan. Alleen
    aanvaard als dat ongeveer 100 unieke titels oplevert."""
    # Navigatie en zijbalken zoveel mogelijk wegknippen
    for begin in ('id="main"', "id='main'", 'class="chart', 'id="pagecontent"'):
        i = page.find(begin)
        if i != -1:
            page = page[i:]
            break
    rows, seen = [], set()
    patroon = re.compile(
        r'<a\b[^>]*href="(?:https?://(?:www\.)?imdb\.com)?/title/(tt\d+)/?[^"]*"[^>]*>(.*?)</a>',
        re.S | re.I,
    )
    for m in patroon.finditer(page):
        tekst = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        if not tekst or m.group(1) in seen:
            continue  # posterlinks zonder tekst, of dubbels
        seen.add(m.group(1))
        na = re.match(r"\s*(?:<[^>]+>\s*)*\(?(\d{4})", page[m.end():m.end() + 120])
        rows.append({
            "rank": len(rows) + 1, "id": m.group(1), "title": tekst,
            "year": na.group(1) if na else "",
        })
    return rows[:100] if 80 <= len(rows) <= 140 else []


def bewaar(nieuwe_rijen: list[dict]) -> None:
    is_new = not HISTORY.exists()
    with HISTORY.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HIST_FIELDS)
        if is_new:
            w.writeheader()
        w.writerows(nieuwe_rijen)
    write_totals(load_history())  # totalen meteen mee bijwerken


def main() -> int:
    ap = argparse.ArgumentParser()
    nu = datetime.date.today()
    ap.add_argument("--van", default=str(nu.year), help="begin: jaar (2025) of jaar-maand (2025-03)")
    ap.add_argument("--tot", default=f"{nu.year}-{nu.month:02d}", help="einde: jaar of jaar-maand (inclusief)")
    args = ap.parse_args()
    van, tot = periode(args.van), periode(args.tot)
    if van.ljust(6, "0") > tot.ljust(6, "9"):
        raise SystemExit("Het begin ligt na het einde.")
    DATA.mkdir(exist_ok=True)

    done = {(h["week"], h["chart"]) for h in load_history()}
    totaal_toegevoegd = 0

    for chart, (_, page_url) in CHARTS.items():
        print(f"\n=== {chart}: kopieën zoeken van {args.van} tot en met {args.tot} ===")
        weeks = snapshots_per_week(page_url, van, tot)
        todo = {w: v for w, v in weeks.items() if (w, chart) not in done}
        print(f"{len(weeks)} weken gevonden, {len(todo)} nog niet in de data")

        buffer, mislukt, op_rij = [], [], 0
        for week, (ts, original) in sorted(todo.items()):
            time.sleep(PAUZE)
            r = get(f"https://web.archive.org/web/{ts}id_/{original}")
            if r is None:
                op_rij += 1
                mislukt.append(week)
                print(f"  {week}: niet bereikbaar")
                if op_rij >= MAX_MISLUKT_OP_RIJ:
                    print("\nHet Internet Archive blokkeert ons tijdelijk. Wat al binnen is"
                          " wordt bewaard; start de workflow over een uur opnieuw"
                          " om de rest op te halen.")
                    if buffer:
                        bewaar(buffer); totaal_toegevoegd += len(buffer)
                    write_totals(load_history())
                    return 0
                continue
            op_rij = 0
            rows = parse_pagina(r.text)
            if len(rows) < 50:
                print(f"  {week}: overgeslagen ({len(rows)} titels herkend)"
                      f" -> https://web.archive.org/web/{ts}/{original}")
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
