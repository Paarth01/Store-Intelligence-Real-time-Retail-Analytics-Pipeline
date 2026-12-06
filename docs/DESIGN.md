# Store Intelligence — System Design

## 1. System Overview

### High-Level Architecture (ASCII)

```
┌─────────────────────────────────────────────────────────────────┐
│                        DATA SOURCES                             │
│  ┌──────────────────────┐    ┌────────────────────────────────┐ │
│  │  5 CCTV Video Clips  │    │  pos_transactions.csv (POS)    │ │
│  │  (.mp4 files)        │    │  ~N transactions, 10-Apr-2026  │ │
│  └──────────┬───────────┘    └──────────────┬─────────────────┘ │
└─────────────│───────────────────────────────│───────────────────┘
              │                               │
              ▼                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                    DETECTION PIPELINE                           │
│  detect.py ──► tracker.py ──► emit.py ──► *.jsonl              │
│  (YOLOv8n)    (VisitorTracker)  (EventEmitter)                 │
│  ByteTrack    Re-ID / zones      Schema + POS correlation      │
│  CPU-only     StaffClassifier                                   │
└─────────────────────────────────┬───────────────────────────────┘
                                  │  ingest_to_api.py
                                  │  (batched POST /events/ingest)
                                  ▼
┌─────────────────────────────────────────────────────────────────┐
│                     FASTAPI APPLICATION                         │
│  ┌────────────┐  ┌──────────┐  ┌──────────┐  ┌─────────────┐  │
│  │ /ingestion │  │ /metrics │  │ /funnel  │  │ /anomalies  │  │
│  └────────────┘  └──────────┘  └──────────┘  └─────────────┘  │
│  ┌────────────┐  ┌──────────┐  ┌──────────────────────────┐   │
│  │ /heatmap   │  │ /health  │  │  /stream (SSE)           │   │
│  └────────────┘  └──────────┘  └──────────────────────────┘   │
│                     SQLite (aiosqlite)                          │
└─────────────────────────────────┬───────────────────────────────┘
                                  │  SSE / REST
                                  ▼
┌─────────────────────────────────────────────────────────────────┐
│                      DASHBOARD                                  │
│  dashboard/index.html  (Vanilla JS + SVG, no frameworks)       │
│  ─ Metric cards  ─ Funnel chart  ─ Heatmap  ─ Anomaly list    │
└─────────────────────────────────────────────────────────────────┘
```

### Data Flow

1. **Video ingestion**: Each `.mp4` is processed by `detect.py`. Frames are sampled every 3 frames at 640px width for CPU feasibility.
2. **Detection & tracking**: YOLOv8n detects persons; ByteTrack assigns stable `track_id` values across frames.
3. **Session resolution**: `VisitorTracker` maps each `track_id` to a `visitor_id` (persistent across re-entries), resolves zones from bounding box position, and tracks dwell time.
4. **Event emission**: `EventEmitter` writes schema-conformant JSONL events. POS data is loaded at startup for billing abandon detection.
5. **Ingestion**: `ingest_to_api.py` batches JSONL events into the REST API with exponential backoff.
6. **Analytics computation**: The FastAPI app queries SQLite on demand — no pre-aggregation. All metrics are computed on read.
7. **Live dashboard**: A single HTML file connects to the SSE stream for real-time updates, falling back to 30-second polling.

---

## 2. Detection Pipeline Design

### Why YOLOv8n on CPU

This system targets retail store environments running on commodity hardware without a GPU. YOLOv8n (the "nano" model) is the smallest member of the YOLOv8 family at ~6MB. At 640px input resolution on a modern laptop CPU, it achieves approximately 3–8 FPS. Combined with frame-skip-3 (processing every third frame), we reduce the effective inference demand to roughly 1–2 FPS of wall time per camera — acceptable for batch post-processing of pre-recorded clips.

YOLOv8s would improve accuracy on partially occluded subjects by roughly 3–5 mAP points, but at roughly 2–3× the CPU inference cost. For this challenge, the accuracy trade-off is justified.

### Frame Sampling Strategy and Trade-offs

- **Frame skip = 3**: At 25 FPS source video, this yields ~8 inference calls per second of footage. Combined with ByteTrack's trajectory prediction, tracks remain stable even across skipped frames.
- **Input resolution = 640px wide**: Preserves the aspect ratio while fitting YOLO's native input window. Halving to 320px would roughly double speed but reduce small-person detection quality significantly.
- **Trade-off accepted**: Fast-moving subjects near the frame edge may briefly lose track IDs between sampled frames. ByteTrack's Kalman filter compensates for up to ~10 skipped frames before track loss.

### ByteTrack Integration

ByteTrack is built into `ultralytics` and invoked via `model.track(..., tracker="bytetrack.yaml")`. It maintains low-confidence "tentative" tracks that are recovered when a detection reappears within a predicted location window — reducing ghost tracks and ID switches in occlusion-heavy retail environments.

---

## 3. Re-ID Approach

### Bounding Box Trajectory Matching

When a track_id disappears (detected as lost by the pipeline) and a new track_id appears:
- The centroid `(cx, cy)` of the last known bbox for the exited visitor is compared against the centroid of the new detection.
- If the Euclidean distance in normalised frame coordinates is ≤ 0.15, the new track is assigned the exited visitor's `visitor_id` and a `REENTRY` event is emitted instead of `ENTRY`.

### 30-Minute Re-Entry Window Rationale

The 30-minute window was chosen to cover practical re-entry scenarios in a beauty retail store:
- A visitor who briefly steps out to the corridor (< 5 min) and returns.
- A visitor who makes a phone call outside (5–15 min) and comes back.
- A visitor who visits a neighbouring store and returns (up to 30 min).

Beyond 30 minutes, the probability of a returning visitor being the same physical person who left is lower, and the store context (who is in which zone) will have shifted enough that the Re-ID adds more confusion than clarity.

---

## 4. Event Schema Design

### Why `session_seq` Matters

`session_seq` is an incrementing integer within each visitor session. It enables:
- **Out-of-order event reconstruction**: Events may arrive at the API out of insertion order (multiple cameras, parallel processing). `session_seq` allows the consumer to reconstruct the correct temporal sequence for a visitor without relying solely on `timestamp`.
- **Session completeness checking**: A consumer can detect missing events by checking for gaps in `session_seq`.

### How Confidence is Propagated

The `confidence` field carries the raw YOLO detection confidence, optionally modulated by the staff classifier (`effective_conf = yolo_conf * (1 - staff_conf * 0.5)`). It is never suppressed or zeroed even for low-confidence detections — the consuming application can filter by threshold at query time. Keeping all confidence values in the event log preserves auditability.

---

## 5. API Design

### Why SQLite (Not PostgreSQL)

- **Zero operational overhead**: No separate database container, no connection pooling configuration, no migrations toolchain. The entire store's one-day event volume fits comfortably within SQLite's performance envelope.
- **Single-store, single-day workload**: At 25 FPS × 5 cameras × ~30% frame-skip detection rate, we estimate ~50,000–150,000 events per day. SQLite handles 10M+ row tables efficiently with appropriate indexes.
- **Docker simplicity**: The database is a single file in the `/app/data` volume. Backups are `cp`. Moving to PostgreSQL would require a docker-compose service, init scripts, and health-check coordination — all unjustified overhead at this scale.

### Session-Based Funnel vs Event-Based

The funnel counts *distinct visitor_ids* per stage, not raw event counts. This means:
- A visitor who enters BILLING 3 times counts once in the BILLING_ZONE stage.
- Re-entries are deduplicated — a `visitor_id` with both `ENTRY` and `REENTRY` events contributes exactly one count to the ENTRY stage.

This is the correct retail analytics convention: the funnel measures *how many people reached each stage*, not *how many times events of that type were triggered*.

---

## 6. AI-Assisted Decisions

### a. Re-ID Approach

I asked Claude to suggest a Re-ID approach for multi-camera visitor tracking. It recommended OSNet or torchreid — appearance-based embedding models that learn person re-identification from ResNet-style features. This is the state-of-the-art approach. **I chose bounding box trajectory matching instead** because:
- OSNet requires a GPU for practical inference speed (it's a deep network that runs at ~0.5–2 FPS on CPU for a single crop).
- The challenge specifies CPU-only.
- For a single-camera entry threshold, trajectory-based Re-ID is sufficient: people re-enter through the same doorway, and their position at re-entry is spatially predictable.

### b. POS Correlation Logic

I asked an LLM to design the POS correlation logic for determining whether a visitor converted. It suggested matching `customer_id` between the visitor event stream and POS records. **I overrode this**: the real POS dataset (`pos_transactions.csv`) has no field shared with the camera tracks — it records transactions by store, date/time, and invoice number, and nothing in it maps to a `visitor_id`. The intended approach is **time-window correlation**: a visitor counts as converted if a POS transaction's `order_time` falls within 5 minutes after their first BILLING-zone timestamp. Only the `/funnel` `PURCHASE` stage implements this today (`app/funnel.py`); `/metrics` uses a coarser prototype rule (every non-staff visitor who reached BILLING counts as converted if the store has any POS transaction that date), because the sample clips' timestamps don't line up with real POS times — see the README's "POS-Based Conversion (Prototype Rule)". It is a heuristic proxy, and its accuracy has not been measured.

### c. Database Technology Choice

When asked about the database architecture, Claude suggested PostgreSQL with async asyncpg for production-grade throughput. I evaluated this against the system constraints: a single store, one day of data, no concurrent write load (events are ingested in batches from a single pipeline). **SQLite with aiosqlite** was the correct choice: it removes an entire infrastructure layer (the database service), makes the system runnable with `docker compose up` in a single command, and the performance difference is irrelevant at this data volume.
