# imdb-tracker

Houdt elke week de IMDb-lijsten "Most Popular Movies" en "Most Popular TV Shows" bij
en telt een totaalscore op (plaats 1 = 100 punten, plaats 100 = 1 punt).

## Bestanden

- `imdb_tracker.py`: haalt de lijsten van deze week op.
- `backfill.py`: haalt oude weken op uit het Internet Archive.
- `enrich.py`: haalt genres en streamingdiensten in België op via TMDB (secret `TMDB_TOKEN` nodig).
- `index.html`: de website (GitHub Pages) met lijsten, filters en gezien-status.
- `data/history.csv`: alle wekelijkse noteringen.
- `data/totals.csv`: totaalstand per titel.
- `data/titles.json`: genres en streamingdiensten per titel.

## Workflows (tab Actions)

- **IMDb wekelijkse top 100**: draait vanzelf elke dinsdag, of handmatig via Run workflow.
- **IMDb historische data ophalen**: handmatig, met een begin en einde als jaar (`2025`)
  of jaar-maand (`2025-03`). Weken die er al zijn, worden overgeslagen.

## Opnieuw beginnen

Verwijder `data/history.csv` en `data/totals.csv` en start daarna de workflows opnieuw.
