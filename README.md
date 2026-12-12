# tasfirewx

A personal one-page summary of Tasmanian fire weather, with TasALERT kept as
the primary source and a link back to the official page beside every block.

It is a copy of official products, not a source. Check TasALERT.

## What it shows

- One map: sub-area fire danger rating and FBI for today plus seven days
  (BoM IDT13152 via the LIST), or cHaines / wind change danger index for the
  four forecast days; district wind arrows with temperature and humidity;
  TasALERT warning areas and points. Select an area for everything known
  about it. Hobart City is selected by default.
- Current warnings (TasALERT data replicated on the LIST)
- Fire danger ratings and FBI for all districts, next four days (BoM IDT13151)
- Fire weather forecast by district for today and the next three days
  (BoM IDT13130 to IDT13133): rating, FBI, cHaines, wind change danger index,
  TAL, max temp, min RH, wind, 1500 m wind, mixing height, rain; select a
  district for sub-areas and fuel types
- A status table: when each item was last copied and whether the last attempt failed

## How it works

    scripts/harvest.py            fetch + parse to site/data/*.json (stdlib only)
    site/index.html               static page, reads data/*.json
    .github/workflows/harvest.yml runs the harvest at :07 and :37, deploys to Pages
    tests/                        offline parser test with a synthetic fixture

Nothing is committed back to the repo. Each run downloads the previously
published data, harvests over the top of it, and redeploys, so a failed fetch
keeps the last good copy and the page says so.

The page also asks the LIST server directly for warnings when it loads, and
falls back to the harvested copy if the browser is refused.

## Setup

1. Create a repo and push these files to `main`.
2. Settings > Pages > Build and deployment > Source: GitHub Actions.
3. Actions > harvest-and-deploy > Run workflow (or just push).
4. Open https://OWNER.github.io/REPO/ and look at the Data status table.

Run locally:

    python scripts/harvest.py --out site/data
    python -m http.server -d site 8000
    python tests/test_parse.py

## Known limits

- The forecast parser was written against a description of the TFS pages, not
  tested against the live HTML. If a table is not recognised the harvest marks
  that item FAILED, and the raw tables are still listed under Data status.
- GitHub cron is best effort: runs can be late, and schedules are disabled
  after 60 days without repo activity.
- BoM material is under the Bureau's copyright terms (personal or
  within-organisation use). Product ids, issue times and source links are
  shown throughout; check the terms before sharing the site widely.
- Dates on the LIST layers are Tasmanian wall-clock time stored as UTC; the
  page prints them without a zone shift.
- The basemap is OpenStreetMap's public tile server: fine for personal use,
  swap the tile URL in site/index.html if the page gets real traffic.
- To change the home area, edit HOME, HOME_SUB and HOME_VIEW in site/index.html.
