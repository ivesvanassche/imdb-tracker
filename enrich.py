#!/usr/bin/env python3
"""Vult data/titles.json aan met genres en streamingdiensten in België,
via TMDB (The Movie Database). De streaminggegevens van TMDB komen van JustWatch.

Nodig: een gratis TMDB-sleutel in de omgevingsvariabele TMDB_TOKEN
(de "API Read Access Token" of de kortere "API Key", beide werken).

- Titels die nog niet in titles.json staan, worden opgezocht.
- Het streamingaanbod verandert, dus het wordt regelmatig opnieuw gecontroleerd:
  titels in de lijsten van de laatste week elke week, alle andere titels
  elke 4 weken (de oudste eerst, maximaal MAX_OUD_PER_RUN per run).
"""
import csv
import datetime
import json
import os
import sys
import time

import requests

from imdb_tracker import DATA, HISTORY

TITLES = DATA / "titles.json"
API = "https://api.themoviedb.org/3"
LAND = "BE"
TAAL = "nl-BE"
VERNIEUW_HUIDIG_DAGEN = 6    # titels in de huidige lijsten
VERNIEUW_OUD_DAGEN = 28      # alle andere titels
MAX_OUD_PER_RUN = 500        # zodat een run niet te lang duurt


def maak_sessie(token: str) -> requests.Session:
    s = requests.Session()
    s.headers["Accept"] = "application/json"
    if token.startswith("ey"):            # lange "Read Access Token"
        s.headers["Authorization"] = f"Bearer {token}"
    else:                                  # korte "API Key"
        s.params = {"api_key": token}
    return s


def get(s, pad, **params):
    for i in range(4):
        try:
            r = s.get(API + pad, params=params, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code == 404:
                return None
            if r.status_code == 401:
                raise SystemExit("TMDB weigert de sleutel (401). Controleer het secret TMDB_TOKEN.")
            if r.status_code == 429:
                time.sleep(5 * (i + 1))
                continue
            print(f"    TMDB status {r.status_code} voor {pad}")
        except requests.RequestException as e:
            print(f"    fout bij TMDB: {type(e).__name__}")
        time.sleep(3 * (i + 1))
    return None


def zoek(s, imdb_id: str, chart: str):
    """IMDb-nummer -> (soort, TMDB-nummer)."""
    f = get(s, f"/find/{imdb_id}", external_source="imdb_id")
    if not f:
        return None, None
    volgorde = [("tv", "tv_results"), ("movie", "movie_results")]
    if chart == "film":
        volgorde.reverse()
    for soort, sleutel in volgorde:
        if f.get(sleutel):
            return soort, f[sleutel][0]["id"]
    return None, None


def details(s, soort: str, tmdb_id: int):
    d = get(s, f"/{soort}/{tmdb_id}", language=TAAL, append_to_response="watch/providers")
    if not d:
        return None
    aanbod = ((d.get("watch/providers") or {}).get("results") or {}).get(LAND) or {}
    providers, gezien = [], set()
    for soort_aanbod in ("flatrate", "free", "ads"):   # abonnement, gratis, met reclame
        for p in aanbod.get(soort_aanbod) or []:
            if p["provider_id"] in gezien:
                continue
            gezien.add(p["provider_id"])
            providers.append({"name": p["provider_name"], "logo": p.get("logo_path") or ""})
    return {
        "genres": [g["name"] for g in d.get("genres") or []],
        "providers": providers,
        "link": aanbod.get("link", ""),
    }


def opslaan(db: dict) -> None:
    TITLES.write_text(
        json.dumps(db, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
        encoding="utf-8",
    )


def main() -> int:
    token = os.environ.get("TMDB_TOKEN", "").strip()
    if not token:
        print("Geen TMDB_TOKEN ingesteld: genres en streamingdiensten worden overgeslagen.")
        return 0
    if not HISTORY.exists():
        print("Nog geen history.csv, niets te doen.")
        return 0

    with HISTORY.open(newline="", encoding="utf-8") as f:
        hist = list(csv.DictReader(f))
    laatste = {}
    for h in hist:
        laatste[h["chart"]] = max(laatste.get(h["chart"], ""), h["week"])
    chart_van, huidig = {}, set()
    for h in hist:
        chart_van.setdefault(h["id"], h["chart"])
        if h["week"] == laatste[h["chart"]]:
            huidig.add(h["id"])

    db = json.loads(TITLES.read_text(encoding="utf-8")) if TITLES.exists() else {}
    vandaag = datetime.date.today()

    def leeftijd(e):
        try:
            return (vandaag - datetime.date.fromisoformat(e.get("updated", ""))).days
        except ValueError:
            return 10_000

    nieuw = [i for i in chart_van if i not in db]
    huidig_oud = [i for i in chart_van if i in db and i in huidig
                  and leeftijd(db[i]) >= VERNIEUW_HUIDIG_DAGEN]
    overig_oud = sorted(
        (i for i in chart_van if i in db and i not in huidig
         and leeftijd(db[i]) >= VERNIEUW_OUD_DAGEN),
        key=lambda i: -leeftijd(db[i]),
    )
    todo = nieuw + huidig_oud + overig_oud[:MAX_OUD_PER_RUN]
    print(f"{len(chart_van)} titels in de data: {len(nieuw)} nieuw, "
          f"{len(huidig_oud)} uit de huidige lijsten te vernieuwen, "
          f"{min(len(overig_oud), MAX_OUD_PER_RUN)} van {len(overig_oud)} oudere titels te vernieuwen")

    s = maak_sessie(token)
    niet_gevonden = 0
    for n, imdb_id in enumerate(todo, 1):
        e = dict(db.get(imdb_id) or {})
        if not e.get("tmdb"):
            soort, tid = zoek(s, imdb_id, chart_van[imdb_id])
            if not tid:
                niet_gevonden += 1
                db[imdb_id] = {"tmdb": None, "updated": vandaag.isoformat()}
                continue
            e = {"type": soort, "tmdb": tid}
        d = details(s, e["type"], e["tmdb"])
        if d:
            e.update(d)
        e["updated"] = vandaag.isoformat()
        db[imdb_id] = e
        if n % 100 == 0:
            print(f"  {n}/{len(todo)} verwerkt")
            opslaan(db)
        time.sleep(0.05)

    opslaan(db)
    print(f"Klaar. {niet_gevonden} titels niet gevonden bij TMDB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
