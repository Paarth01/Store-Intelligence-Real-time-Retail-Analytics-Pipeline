# Store Intelligence — Architectural Decision Records

## DECISION 1: Detection Model Selection

### Options Considered

| Model | Size | CPU FPS (640px) | mAP50 (COCO) |
|-------|------|-----------------|--------------|
| YOLOv8n | 6 MB | 3–8 FPS | 52.9 |
| YOLOv8s | 22 MB | 1–3 FPS | 61.8 |
| RT-DETR-l | 67 MB | <1 FPS | 53.0 |
| MediaPipe BlazePose | ~5 MB | 5–10 FPS | N/A (pose only) |

### Constraints
- CPU-only (no CUDA)
- 5 video clips to process in a reasonable batch time
- 48-hour challenge deadline
- Python-first ecosystem

### What AI Suggested
When I asked Claude: *"What YOLO model should I use for person detection on CPU in a retail analytics pipeline?"*, it responded with a recommendation for YOLOv8s for its better accuracy, noting that YOLOv8n is an option if CPU inference speed is the primary constraint. It also mentioned RT-DETR as a transformer-based alternative with similar accuracy to DETR but faster inference. It did not spontaneously recommend MediaPipe.

### What I Chose: YOLOv8n

### Why
YOLOv8n runs at approximately 3–8 FPS on a modern Intel/AMD CPU at 640px input. With a frame-skip of 3, processing 25-FPS video at ~8 FPS inference speed means each camera clip takes roughly 3× real-time to process — acceptable for batch post-processing. YOLOv8s would take 6–8× real-time on the same hardware.

The 8–9 mAP difference between YOLOv8n and YOLOv8s is meaningful for academic benchmarks but translates to roughly 5–8% more detections in difficult conditions (heavy occlusion, small bounding boxes far from camera). In a retail store context — well-lit, controlled environment, overhead CCTV perspective — YOLOv8n's practical accuracy gap is smaller. Most missed detections are for partially obscured subjects, which ByteTrack's trajectory prediction partially compensates for.

### Trade-offs Accepted
- Lower recall on partially occluded subjects vs YOLOv8s (~5–8%)
- No depth estimation or 3D positioning
- Single-class (person) detection only — product interaction detection would require a separate model

---

## DECISION 2: Event Schema Design

### Why `visitor_id` Is Per-Person (With Re-ID), Not Per-Session

The initial design considered making `visitor_id` purely per-session (a new UUID on every ENTRY event). This is simpler to implement but loses cross-session continuity. If a visitor enters, browses SKIN zone, exits to take a call, then re-enters and buys — a session-only approach would count this as two separate visitors, inflating the unique visitor count and halving the apparent conversion rate.

The chosen design generates `visitor_id` once per physical person (via Re-ID) and reuses it on re-entry. This means the funnel correctly counts each person once per day even across multiple entries.

### Why Confidence Is Never Suppressed

Every event carries the `confidence` score from YOLO, even for marginal detections (confidence down to `CONF_THRESHOLD = 0.4`). The rationale:
- The API consumer is better positioned than the pipeline to decide what confidence threshold matters for their use case.
- Low-confidence events that are later confirmed (e.g., the same visitor appears with high confidence shortly after) can be retroactively interpreted.
- Suppressing low-confidence events creates silent data gaps that are harder to diagnose than visible low-confidence records.

### Why `session_seq` Was Included

During design review, the question arose: if events from multiple cameras are merged into a single JSONL file and then batch-ingested, can the consumer reconstruct the per-visitor timeline? Timestamps have millisecond precision, but clock drift between camera systems can introduce ordering ambiguities. `session_seq` provides a per-visitor monotonic counter that is immune to clock issues — it is incremented locally by the tracker for each event emitted for a given visitor, regardless of the absolute timestamp.

### Alternatives Rejected

- **Per-session visitor_id**: Simpler but loses re-entry context, inflates visitor counts.
- **Suppressing confidence for high-confidence-only events**: Creates silent data gaps.
- **No session_seq**: Makes timeline reconstruction ambiguous under clock drift.

---

## DECISION 3: API Architecture

### Why SQLite Over PostgreSQL

**PostgreSQL** is the obvious production choice for a multi-store, multi-tenant analytics platform. It offers: full ACID guarantees under concurrent writes, mature query planner, native JSON columns, and horizontal read scaling via read replicas.

**For this system**, none of those advantages are relevant:
- **Single store, single day**: The event volume for one store on one day is ~50,000–200,000 rows. SQLite handles 10M+ row tables with proper indexing at >100k reads/sec — orders of magnitude beyond our workload.
- **No concurrent writes**: Events are ingested in sequential batches from a single pipeline process. SQLite's write lock is never contended.
- **Zero operational overhead**: SQLite is a file. The entire database can be backed up with `cp`. No container, no connection string configuration, no init SQL, no migration framework. `docker compose up` starts the entire system with one command.

The migration path to PostgreSQL is straightforward: swap `aiosqlite` for `asyncpg`, change `DATABASE_URL`, update parameterisation syntax (`?` → `$1`). The schema is intentionally simple to facilitate this.

### Why SSE Over WebSockets for Dashboard

Both SSE (Server-Sent Events) and WebSockets support real-time push from server to client. The key differences:

| Criteria | SSE | WebSocket |
|----------|-----|-----------|
| Direction | Server → Client only | Bidirectional |
| Protocol | HTTP/1.1 | Upgraded TCP |
| Reconnection | Built-in (browser auto-reconnects) | Manual |
| Framework support | Native `EventSource` JS API | Requires library |
| Proxy/firewall compatibility | High (it's HTTP) | Medium |

The dashboard only needs server→client updates — it never sends data to the server. SSE is the simpler, more compatible solution. The `EventSource` API handles reconnection automatically, and the stream works through standard HTTP reverse proxies. `sse-starlette` integrates cleanly with FastAPI's async architecture.

### Why FastAPI Over Flask/Django

- **Async-first**: The database layer uses `aiosqlite` with async queries. Flask's WSGI model requires awkward thread-pool workarounds for async I/O. FastAPI is built on Starlette and runs natively on asyncio.
- **Automatic schema validation**: Pydantic models provide automatic request validation, serialization, and OpenAPI documentation with zero boilerplate. This is critical for the ingestion endpoint where malformed events must be rejected gracefully.
- **SSE support**: `sse-starlette` integrates directly with FastAPI's response model. Implementing SSE in Flask requires monkey-patching the response generator.
- **Performance**: FastAPI benchmarks 2–10× faster than Flask on I/O-bound endpoints due to async handling, relevant for the high-throughput `/events/ingest` endpoint.

Django was not considered seriously: its ORM, admin panel, and full-stack conventions are appropriate for complex web applications, not a focused analytics microservice.
