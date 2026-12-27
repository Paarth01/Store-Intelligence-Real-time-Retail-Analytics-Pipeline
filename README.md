# Store Intelligence

> Turns store CCTV clips into visitor events (YOLOv8n + ByteTrack) and serves footfall, funnel and queue analytics.

![Python](https://img.shields.io/badge/python-3.11-0ea5e9)
![FastAPI](https://img.shields.io/badge/FastAPI-SSE-0ea5e9)
![YOLOv8n](https://img.shields.io/badge/YOLOv8n-ByteTrack-0ea5e9)
![SQLite](https://img.shields.io/badge/SQLite-aiosqlite-0ea5e9)
[![CI](https://github.com/Paarth01/Store-Intelligence-Real-time-Retail-Analytics-Pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/Paarth01/Store-Intelligence-Real-time-Retail-Analytics-Pipeline/actions/workflows/ci.yml)

Built for the Purplle Tech Challenge 2026 under a 48-hour deadline ([`docs/CHOICES.md`](docs/CHOICES.md)). The bundled store layout and POS sample describe one beauty-retail store, `ST1008`.

<!-- TODO: add screenshot of the dashboard running on the seed data at docs/dashboard.png -->

## Problem

Online stores know how many visitors browsed, reached checkout and bought. Physical stores mostly don't. The CCTV cameras record video, not events, and the POS records sales with no link to who walked in. Questions like "which zone gets traffic", "how long is the billing queue" and "how many people left without buying" go unanswered.

## Solution

The system has two decoupled halves. An **offline CV pipeline** runs person detection and tracking on each camera's footage and writes a typed event log: entries, exits, re-entries, zone visits and dwell, billing-queue join and abandon. A **FastAPI service** ingests those events in idempotent batches and computes store metrics on read. Because no identifier links a camera track to a POS row, conversion is inferred by matching billing-zone time against POS transaction time.

## Key features

- **Detection + tracking:** YOLOv8n person detection with ByteTrack IDs, every 3rd frame at 640 px width, CPU only ([`pipeline/detect.py`](pipeline/detect.py)).
- **Event model:** 8 event types, validated by Pydantic. Each carries a `confidence` and a per-visitor `session_seq` ([`app/models.py`](app/models.py)). `confidence` is the detection confidence reduced for likely staff, except on `EXIT`, where it is the staff-vote fraction ([`pipeline/detect.py`](pipeline/detect.py)).
- **Re-entry detection:** a new track whose centroid is within 0.15 (normalized) of a visitor who exited less than 30 minutes ago reuses that `visitor_id` and emits `REENTRY` ([`pipeline/tracker.py`](pipeline/tracker.py)).
- **Staff filter:** four heuristics: 3+ zones in 10 minutes, more than 45 minutes on the floor, first seen before 12:30, fast movement. The zone rule alone is decisive; otherwise 3 of 4 must agree ([`pipeline/staff_classifier.py`](pipeline/staff_classifier.py)).
- **Idempotent ingestion:** up to 500 events per request, de-duplicated by `event_id`. The client sends batches of 100 and retries 429/503 with exponential backoff ([`app/ingestion.py`](app/ingestion.py), [`pipeline/ingest_to_api.py`](pipeline/ingest_to_api.py)).
- **Analytics API:**
  - metrics, funnel, heatmap and anomaly endpoints;
  - a health endpoint with per-store feed status;
  - a Server-Sent Events stream every 5 s.
- **Anomaly rules:** billing queue > 5 (WARN) or > 10 (CRITICAL) in the last 10 minutes, conversion drop, dead zone (30 min), stale camera feed (10 min) ([`app/anomalies.py`](app/anomalies.py)).
- **Operability:**
  - an `X-Trace-ID` header on every response;
  - JSON request logs with latency;
  - a 500 handler that never returns a stack trace;
  - a Docker healthcheck.
- **Tests:** 60 pytest tests; 93% line coverage of `app/`. CI runs them on Python 3.11 and 3.12, then starts the API under Docker Compose and checks the sample day.

## Tech stack

| Layer | Tech |
|---|---|
| Computer vision | ultralytics YOLOv8n, ByteTrack (`bytetrack.yaml`), OpenCV (headless), NumPy |
| API | Python 3.11, FastAPI, Pydantic v2, sse-starlette, python-json-logger |
| Storage | SQLite via aiosqlite |
| Dashboard | Single HTML file, vanilla JS (`fetch` + `EventSource`), no framework |
| Infra | Docker (separate API and pipeline images), Docker Compose |
| Testing | pytest, pytest-cov, FastAPI `TestClient` |

## Architecture

```mermaid
flowchart LR
    subgraph CV["Offline CV pipeline (per camera)"]
        V["CCTV clip .mp4<br/>+ optional .time sidecar"] --> D["detect.py<br/>YOLOv8n + ByteTrack, CPU"]
        D --> T["tracker.py<br/>sessions, zones, Re-ID, staff rules"]
        T --> E["emit.py<br/>typed events, queue depth"]
        E --> J[("data/events/*.jsonl")]
    end
    J --> I["ingest_to_api.py<br/>batches of 100, retry + backoff"]
    I -->|"POST /events/ingest"| API["FastAPI app"]
    API --> DB[("SQLite<br/>events, pos_transactions")]
    CSV["data/pos_transactions.csv"] -->|"loaded at startup"| DB
    CSV -.->|"abandon check"| E
    API -->|"REST + SSE"| UI["dashboard/index.html"]
```

Each clip is processed by its own tracker. Clips sorted by name map to the five cameras in [`data/store_layout.json`](data/store_layout.json): entry, two floor cameras covering two zones each, and two billing cameras. The API stores raw events only and computes every metric at query time; there is no pre-aggregation. The dashboard treats each SSE message as a refresh signal and re-fetches its four panels. It also polls every 30 s.

| Endpoint | Returns | Date used |
|---|---|---|
| `POST /events/ingest` | Accepted / rejected counts | — |
| `GET /stores/{id}/metrics?date=` | Visitors, conversion, dwell per zone, queue depth, abandonment, GMV, transactions | `date` param (default: today), except queue depth: last 5 min of wall clock |
| `GET /stores/{id}/funnel?date=` | ENTRY → ZONE_VISIT → BILLING_ZONE → PURCHASE with drop-off % | `date` param (default: today) |
| `GET /stores/{id}/heatmap?date=` | Per-zone visitors, average dwell, 0–100 score, LOW/HIGH confidence (< 20 / ≥ 20 visitors) | `date` param (default: today) |
| `GET /stores/{id}/anomalies` | Active anomalies with severity and suggested action | Wall clock |
| `GET /stores/{id}/stream?date=` | SSE every 5 s: the day's visitors and its latest billing-queue depth | `date` param (default: today, followed past midnight) |
| `GET /health` | DB status; per-store `LIVE` / `STALE` / `NO_DATA` | Wall clock |
| `GET /dashboard`, `/docs` | Dashboard HTML, interactive OpenAPI docs | — |

## Getting started

### Run the API on the bundled sample data

```bash
git clone https://github.com/Paarth01/Store-Intelligence-Real-time-Retail-Analytics-Pipeline.git
cd Store-Intelligence-Real-time-Retail-Analytics-Pipeline

# Option A: Docker (the first start copies the sample database into ./data)
docker compose up -d --build

# Option B: local Python
python -m venv venv && source venv/bin/activate                 # Windows: venv\Scripts\activate
pip install -r requirements.api.txt
[ -f data/store_intelligence.db ] || cp data/store_intelligence_seed.db data/store_intelligence.db
uvicorn app.main:app --reload
```

Open <http://localhost:8000/dashboard> and <http://localhost:8000/docs>. On Windows, `run_local.bat` or `run_local.ps1` starts uvicorn from `.\venv` and opens the dashboard.

**Seeding.** Compose bind-mounts `./data` over the image's `data/` directory, and Render mounts a disk there. So the image keeps the sample database in `/app/seed` and sets `SEED_DB_PATH`. On startup, if no database exists at `DATABASE_URL` yet, the API copies the sample there. An existing database is never replaced; startup only corrects POS totals that an older loader stored from each invoice's first line. Set `SEED_DB_PATH=` (empty) to start with an empty database instead. Locally, either copy the seed as above or set `SEED_DB_PATH=data/store_intelligence_seed.db`. To reset to the sample data, stop the API, delete `data/store_intelligence.db`, and start it again with `SEED_DB_PATH` set (the Docker image sets it). This deletes every event you have ingested. If an earlier version started under Compose without the copy step, its `data/store_intelligence.db` is empty, so delete it once.

### What the sample data shows

The seed DB holds 279 events from 4 cameras between 12:00:00 and 12:02:24 on 2026-04-10. The POS file holds 24 invoices (101 line items) between 12:15:05 and 21:39:55. The values below come from running each endpoint's SQL against the committed seed DB, not from a live server:

| Request | Result |
|---|---|
| `curl "localhost:8000/stores/ST1008/metrics?date=2026-04-10"` | 11 unique visitors, 7 converted (prototype rule, see below), 24 transactions, ₹34,331.71 GMV |
| `curl "localhost:8000/stores/ST1008/funnel?date=2026-04-10"` | ENTRY 11 → ZONE_VISIT 20 → BILLING_ZONE 7 → PURCHASE 0 |
| `curl "localhost:8000/stores/ST1008/heatmap?date=2026-04-10"` | Visitors per zone: SKIN 3, MAKEUP 7, BATH_AND_BODY 3, PERSONAL_CARE 7, BILLING 4 (all LOW confidence, under 20) |
| `curl -N "localhost:8000/stores/ST1008/stream?date=2026-04-10"` | 11 visitors and queue depth 7 (the day's last billing reading), every 5 s |

### Run the CV pipeline on your own footage

No video or model weights are committed. ultralytics fetches `yolov8n.pt` on first use.

```bash
pip install -r requirements.pipeline.txt
mkdir -p data/videos && cp /path/to/clips/*.mp4 data/videos/
# Optional: data/videos/<clip>.time holding the clip's real start time (ISO 8601);
# without it every clip is assumed to start at 2026-04-10T12:00:00Z
bash pipeline/run.sh            # detect → data/events/*.jsonl → POST /events/ingest
# or, with the API running in Compose: docker compose --profile pipeline up pipeline
```

## Testing

```bash
pip install -r requirements.api.txt
pytest tests -q --cov=app       # 60 tests
```

| Test file | Tests | What it covers |
|---|---|---|
| `tests/test_api.py` | 19 | Health feed states, ingestion (dedup, invalid type/UUID, whole-batch rejection, empty batch), heatmap thresholds, queue/abandonment metrics, dashboard, OpenAPI |
| `tests/test_pipeline.py` | 7 | Entry/exit event schema, re-entry, staff classifier, group entry, queue depth, unique event IDs |
| `tests/test_metrics.py` | 5 | Empty store, conversion rate, staff exclusion, dwell aggregation, zero purchases |
| `tests/test_anomalies.py` | 5 | Queue spike WARN/CRITICAL, dead zone, stale feed, clean store |
| `tests/test_funnel.py` | 4 | Stage order, re-entry not double-counted, drop-off maths, all-staff traffic |
| `tests/test_audit_fixes.py` | 20 | `?date=` on heatmap and stream (and the day's latest queue reading), malformed dates rejected with 422, POS lines summed per invoice and old totals repaired, an unreadable CSV or amount, the committed seed DB's totals, first-start seeding (never a partial copy), `DATABASE_URL` forms, no database details in 503 responses |

Coverage is 93% of `app/` (`database.py` 95%, `main.py` 87%). `pipeline/` isn't in the coverage report, and `detect.py` has no tests because it needs video and weights. GitHub Actions ([`ci.yml`](.github/workflows/ci.yml)) runs the tests on Python 3.11 and 3.12 for every pull request and push to `main`. It then starts the API with `docker compose up` on a fresh `./data` and checks the sample day's visitors, GMV and heatmap.

## Project structure

```
app/            FastAPI service: main (heatmap, SSE, dashboard, middleware), ingestion, metrics,
                funnel, anomalies, health, models (Pydantic), database (SQLite + POS loader)
pipeline/       detect.py, tracker.py, staff_classifier.py, emit.py, ingest_to_api.py, run.sh
dashboard/      index.html (vanilla JS dashboard)
data/           store_layout.json, pos_transactions.csv, store_intelligence_seed.db
docs/           DESIGN.md (system design), CHOICES.md (decision records)
tests/          60 tests
Dockerfile.api, Dockerfile.pipeline, docker-compose.yml, render.yaml
```

## Technical implementation

**Conversion without a shared key.** `/funnel` counts a visitor as a purchase if a POS `order_time` falls 0–5 minutes after that visitor's first `BILLING` event ([`app/funnel.py`](app/funnel.py)). The default clip start time (12:00) doesn't line up with real POS times, so this strict match finds no purchases on the sample. `/metrics` therefore uses a prototype rule: if any POS transaction exists that day, every visitor who reached billing counts as converted. That overstates conversion. The `.time` sidecar is the hook for aligning clip time with POS time.

**Re-ID by trajectory.** When a track is lost, its session moves to an "exited" map. A new track first checks exited visitors from the last 30 minutes and takes over the closest one within 0.15 normalized centroid distance. Appearance embeddings (e.g. OSNet) were rejected because the challenge required CPU-only inference ([`docs/DESIGN.md`](docs/DESIGN.md)).

**Queue and abandonment.** Queue depth is the number of tracks currently in the billing zone. Entering an occupied zone emits `BILLING_QUEUE_JOIN`. Leaving after joining, with no POS transaction in the following 5 minutes, emits `BILLING_QUEUE_ABANDON` ([`pipeline/emit.py`](pipeline/emit.py)).

## Design decisions & trade-offs

| Decision | Why | Trade-off |
|---|---|---|
| YOLOv8n instead of larger models | CPU-only constraint; footage is processed in batches | Lower recall on occluded people |
| Trajectory Re-ID instead of appearance embeddings | Runs on CPU; people re-enter through the same doorway | Only works within one camera; false merges when two people exit and enter close together |
| Offline batch pipeline → REST ingestion | Decouples slow CV from the API; JSONL can be replayed | Not live: metrics update only after a clip is processed |
| SQLite instead of PostgreSQL | One store, one writer, zero setup; the DB is a file | Single writer; no path to multi-store concurrency without migrating |
| Compute on read instead of pre-aggregation | Simple; every metric is always consistent with the raw events | Each dashboard refresh runs every query again |
| SSE instead of WebSockets | One-way updates; the browser `EventSource` reconnects automatically | Server-to-client only |
| Emit events only on state changes (entry, re-entry, zone change, dwell interval, exit), from detections ≥ 0.4 | A compact event log of transitions, not per-frame detections | Per-frame detections aren't kept, so a consumer can't re-threshold them later |

## Limitations & future work

Known issues in the current code, most visible on the sample data:

- **No cross-camera identity:** `visitor_id` is assigned per camera. In the seed DB, no ID appears on more than one camera. The funnel stages therefore count different people, which is why ZONE_VISIT (20) exceeds ENTRY (11) and the drop-off goes negative.
- **Conversion:** `/metrics` uses the prototype rule above, and `/funnel` finds 0 purchases on the sample. Per-visitor matching needs clip timestamps aligned with POS time.
- **Wall-clock checks:** anomalies, health and the metrics' queue depth compare against the current time, so on historical data every zone reads as dead and every camera as stale.
- **Conversion-drop baseline:** the docstring says "7-day average", but the code compares against all-time POS transactions ÷ all-time visitors. The 7-day figure it computes is never used.
- **Staff rules:**
  - each camera covers at most two zones, so the decisive "3+ zones" rule can't fire on a single-camera track;
  - with the default 12:00 clip start, the "before 12:30" rule fires for everyone.
- **Day boundaries:** `?date=` matches the date as written in each event's timestamp, so a client that sends non-UTC offsets can have events counted on its local day. The pipeline sends UTC (`Z`) only.
- **POS returns:** return invoices count as transactions; the sample CSV has none.
- **Stream errors:** if the database is unavailable, `/stream` logs and retries every 5 s without telling the client, so the dashboard still shows Live.
- **Track fragmentation:** the sample has 97 `REENTRY` and 108 `EXIT` events against 11 `ENTRY` in 2.4 minutes. This suggests most "exits" are ByteTrack fragments being re-linked, not people leaving.
- **Code hygiene:**
  - `get_db()` is iterated with `async for` inside the heatmap and stream handlers;
  - the centroid helpers are duplicated;
  - CORS allows `*`.
- **Not deployed:** `render.yaml` is a Render blueprint only; no deployment is claimed.
- **Next:**
  - aligning clip time and implementing per-visitor matching in `/metrics`;
  - cross-camera hand-off.

## License

MIT — see [LICENSE](LICENSE).
