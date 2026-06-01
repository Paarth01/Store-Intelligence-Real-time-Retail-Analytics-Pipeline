# Store Intelligence

Real-time retail analytics for **Brigade Road, Bangalore** — CCTV-based visitor tracking, conversion funnels, zone heatmaps, and anomaly detection.

---

## Quick Start (5 commands)

```bash
# 1. Clone and enter the repo
git clone <repo-url> && cd store-intelligence

# 2. Place your POS data
cp /path/to/pos_transactions.csv data/pos_transactions.csv

# 3. Place your video clips
cp /path/to/videos/*.mp4 data/videos/

# 4. Start the API
docker compose up -d

# 5. Run the detection pipeline
bash pipeline/run.sh
```

---

## Viewing the Dashboard

Once the pipeline completes and events are ingested:

```
http://localhost:8000/dashboard
```

The dashboard auto-connects via SSE and updates in real time as events flow in.

---

## Running Tests

```bash
docker compose exec api pytest tests/ -v --cov=app --cov-report=term-missing
```

Target coverage: **>70% statement coverage** on the `app/` directory.

---

## Checking Health

```bash
curl http://localhost:8000/health | python3 -m json.tool
```

Expected response when healthy:
```json
{
  "status": "ok",
  "database": "connected",
  "stores": {
    "ST1008": {
      "feed_status": "LIVE",
      "event_count_today": 1234
    }
  }
}
```

---

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/events/ingest` | Batch ingest up to 500 visitor events |
| `GET`  | `/stores/{store_id}/metrics` | Store-level analytics (visitors, conversion, GMV, queue) |
| `GET`  | `/stores/{store_id}/funnel` | Visitor conversion funnel (ENTRY→PURCHASE) |
| `GET`  | `/stores/{store_id}/heatmap` | Zone-level visit counts and dwell times |
| `GET`  | `/stores/{store_id}/anomalies` | Active operational anomalies |
| `GET`  | `/stores/{store_id}/stream` | SSE stream of live metrics (every 5 seconds) |
| `GET`  | `/health` | API and database health status |

All `{store_id}` endpoints accept `?date=YYYY-MM-DD` to filter by date (default: today).

Interactive API docs are available at: `http://localhost:8000/docs`

---

## Repository Structure

```
store-intelligence/
├── data/
│   ├── videos/              ← Place .mp4 files here
│   ├── pos_transactions.csv ← Place POS CSV here
│   └── store_layout.json    ← Camera/zone configuration
├── pipeline/
│   ├── detect.py            ← YOLOv8n + ByteTrack detection
│   ├── tracker.py           ← Visitor session management + Re-ID
│   ├── emit.py              ← Event schema production
│   ├── staff_classifier.py  ← Heuristic staff detection
│   ├── ingest_to_api.py     ← Batch API ingestion with backoff
│   └── run.sh               ← Full pipeline entrypoint
├── app/
│   ├── main.py              ← FastAPI app, middleware, SSE
│   ├── models.py            ← Pydantic schemas
│   ├── database.py          ← SQLite setup and POS loading
│   ├── ingestion.py         ← POST /events/ingest
│   ├── metrics.py           ← GET /stores/{id}/metrics
│   ├── funnel.py            ← GET /stores/{id}/funnel
│   ├── anomalies.py         ← GET /stores/{id}/anomalies
│   └── health.py            ← GET /health
├── dashboard/
│   └── index.html           ← Live dashboard (vanilla JS)
├── tests/
│   ├── test_pipeline.py
│   ├── test_metrics.py
│   ├── test_funnel.py
│   └── test_anomalies.py
├── docs/
│   ├── DESIGN.md            ← Architecture document
│   └── CHOICES.md           ← Decision records
├── docker-compose.yml
├── Dockerfile.api
├── Dockerfile.pipeline
├── requirements.api.txt
├── requirements.pipeline.txt
└── README.md
```

---

## Store Configuration

| Field | Value |
|-------|-------|
| Store ID | ST1008 |
| Store Name | Brigade_Bangalore |
| City | Bangalore |
| Hours | 12:00 – 22:00 |
| Cameras | 5 (entry, floor ×2, billing ×2) |
| Zones | ENTRY_EXIT, SKIN, MAKEUP, BATH_AND_BODY, PERSONAL_CARE, BILLING |

---

## Known Limitations

1. **CPU inference speed**: Processing 5 video clips at 640px with YOLOv8n takes approximately 3–5× real-time per clip on a modern laptop CPU. A GPU would reduce this to near real-time.

2. **No cross-camera Re-ID**: Re-identification is performed per-camera only. A visitor tracked on `CAM_FLOOR_01` and later detected on `CAM_FLOOR_02` will receive two different `visitor_id` values unless they pass through the entry camera.

3. **Single store**: The system is designed for one store (ST1008). Supporting multiple stores requires no schema changes but does require a separate pipeline run per store and updating the `KNOWN_STORES` list in `app/health.py`.

4. **POS correlation is probabilistic**: Without a customer-level identifier in the POS data, conversion is attributed using time-window correlation (visitor in BILLING zone within 5 minutes of a transaction). This may over- or under-count conversions during very busy or very quiet periods.

5. **No appearance-based Re-ID**: The bounding box trajectory Re-ID approach works reliably for single-camera re-entry but cannot track a person across cameras or after significant appearance changes.