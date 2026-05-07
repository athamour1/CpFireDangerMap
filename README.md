# 🔥 Greek Daily Fire Risk Map Analyzer

A small Python service that scrapes the **daily fire-danger map** published by
the [Greek General Secretariat for Civil Protection](https://civilprotection.gov.gr/),
samples the colour at the centre of every Forest Service (Δασαρχείο)
boundary, and exposes the result as a clean JSON API.

It also ships a coordinate **editor** for calibrating the sampling points on
top of the map and an **archive browser** for analysing any historical date.

---

## Features

- 🛰️ Auto-downloads today's map from `civilprotection.gov.gr`.
- 🎨 Colour-recognition (OpenCV) maps each pixel to one of the five official
  danger categories: **Low / Medium / High / Very High / Alert**.
- 🌐 JSON API with current and historical risks.
- 🗺️ Browser UI (`/archive`) to scroll through the full archive (~5 500 maps,
  back to 2021) and analyse any date on demand.
- ✏️ Optional drag-and-drop coordinate editor (`/`) for calibrating the 103
  sampling points against the printed map. 4-corner perspective warp + a
  GIS overlay sourced from
  [ΟΡΙΑ ΔΑΣΑΡΧΕΙΩΝ](https://gis-perslab.topo.auth.gr/portal/home/item.html?id=8bc0649252f34c06bff9b4e3c1ad1a2b)
  let you snap markers to polygon centroids automatically.
- 🐳 Single Docker image, single `docker compose up`.

---

## Quick start

### Run with Docker Compose (recommended)

```bash
docker compose up -d
curl http://localhost:8000/api/risks | jq .
```

This starts the API in production mode (`ENABLE_EDITOR=false`).
Today's map is downloaded lazily on the first `/api/risks` request and cached
in-process until a newer one is published.

### Open the coordinate editor (only when calibrating)

```bash
docker compose --profile editor up editor
# → http://localhost:8000/
```

### Run locally without Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m fire_risk_analyzer.server --host 127.0.0.1 --port 8000
```

---

## Endpoints

| Method | Path | Purpose |
| ------ | ---- | ------- |
| `GET` | `/api/risks` | Risk level for every region, computed from today's map. Cached per image mtime. |
| `GET` | `/api/risks?refresh=1` | Force a re-download from upstream and recompute. |
| `GET` | `/api/archive?page=N` | Paginated index of archived dates (16 per page). |
| `GET` | `/api/archive/risks?date=YYYY-MM-DD` | Risks for one historical map (analysed on demand, cached after). |
| `GET` | `/api/archive/image?date=YYYY-MM-DD` | Raw archived map image (cached on disk under `output/archive/`). |
| `GET` | `/archive` | Interactive archive browser (HTML). |
| `GET` | `/healthz` | Health check. |
| `GET` | `/` | Status page (or coordinate editor when `ENABLE_EDITOR=true`). |

### Sample response — `GET /api/risks`

```jsonc
{
  "date": "2026-05-07",
  "computed_at": "2026-05-07T12:00:00Z",
  "image": "daily_map.jpg",
  "image_mtime": "2026-05-07T11:58:42Z",
  "levels": {
    "1": "Low", "2": "Medium", "3": "High",
    "4": "Very High", "5": "Alert"
  },
  "regions": {
    "Athinon D.D":    { "level": 1, "label": "Low" },
    "Patron":         { "level": 2, "label": "Medium" },
    "Lasithiou D.D.": { "level": 3, "label": "High" }
  }
}
```

`level` is `null` and `label` is `"Unknown"` when the sampled pixel doesn't
match any palette colour (e.g. a marker has drifted onto the legend box).

---

## Configuration

Configured via environment variables. All have sensible defaults.

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `ENABLE_EDITOR` | `false` (Docker) / `true` (local) | Enables `/` editor and `/region_coordinates.json`, `/overlay_polygons.json`, `/daily_map.jpg`. |

---

## Project layout

```
fire_risk_analyzer/
  __main__.py              # python -m fire_risk_analyzer  (one-shot CLI)
  analyzer.py              # OpenCV pixel sampling + colour → risk-level mapping
  config.py                # URLs, paths, palette, region-coords loader
  scraper.py               # downloads today's map + archive index
  server.py                # HTTP server: API + editor + archive browser
  region_coordinates.json  # 103 (x, y) sampling centres on the 1384×1453 map
  overlay_polygons.json    # forest-service boundaries (for the editor overlay)
output/                    # downloaded maps + archive/ + JSON results (gitignored)
docker-compose.yml
Dockerfile
pyproject.toml
requirements.txt
```

### Where do the 103 regions come from?

The names and polygon shapes come from the
**Forest Service (Δασαρχείο) boundaries** published as ArcGIS Feature Service
on the Aristotle University GIS portal. The editor projects those polygons
onto the daily map; the saved `(x, y)` per region is the pixel at the
polygon centroid (after a 4-point perspective alignment).

Re-calibration workflow:

1. `docker compose --profile editor up editor`
2. Open <http://localhost:8000/>, drag the four cyan handles to align the
   blue overlay with Greece.
3. Click **Snap markers → polygons**, then **Download .json**.
4. Replace [`fire_risk_analyzer/region_coordinates.json`](fire_risk_analyzer/region_coordinates.json).

---

## How the colour recognition works

For each `(x, y)` in `region_coordinates.json`:

1. Sample the median RGB in a 3-pixel neighbourhood, **discarding** near-white
   pixels (sea / whitespace) and low-chroma greys (anti-aliased borders, label
   boxes). If no chromatic pixels are found, expand the search radius up to
   60 px.
2. Compute Euclidean distance to each entry of the official palette
   (`config.RISK_COLORS`). Match if distance ≤ 110.
3. If no palette entry is close enough, fall back to a hue-direction
   classifier that recovers heavily JPEG-desaturated island colours.
4. If both fail, return `Unknown` (`level: null`).

See [analyzer.py](fire_risk_analyzer/analyzer.py) for the implementation.

---

## Caching & performance

| Layer | Where | Lifetime |
| ----- | ----- | -------- |
| Today's risks | in-memory dict, keyed by image mtime | Until a newer image arrives |
| Archived risks | in-memory dict, keyed by ISO date | Process lifetime |
| Archived images | `output/archive/<date>.jpg` on disk | Persistent (volume) |
| Archive index page | none currently | Re-scraped on every page load |

A typical fresh `/api/risks` call takes ~150 ms (download + OpenCV).
Cached calls return in <5 ms. The whole archive (5 500 maps) would occupy
~30 MB of derived JSON if fully expanded — no database needed.

---

## License & data sources

- The **map images** belong to the Greek General Secretariat for Civil
  Protection (`civilprotection.gov.gr`). This project only re-publishes
  derived per-region risk levels.
- The **forest-service boundaries** come from the Aristotle University of
  Thessaloniki GIS-PersLab portal (LIFE programme).
- The code in this repository is yours; the data is theirs. Be a good
  citizen — don't hammer the upstream site.
