"""
Store Intelligence FastAPI application.

Provides REST API for store analytics, event ingestion, and a live dashboard.
"""

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date as date_type
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncGenerator, Optional

import aiosqlite
from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pythonjsonlogger import jsonlogger
from sse_starlette.sse import EventSourceResponse

from app.anomalies import router as anomalies_router
from app.database import create_tables, get_db, load_pos_data, seed_database
from app.funnel import router as funnel_router
from app.health import router as health_router
from app.ingestion import router as ingestion_router
from app.metrics import router as metrics_router
from app.models import HeatmapResponse, ZoneHeatmapEntry

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

handler = logging.StreamHandler()
formatter = jsonlogger.JsonFormatter(
    "%(asctime)s %(name)s %(levelname)s %(message)s"
)
handler.setFormatter(formatter)
logging.basicConfig(level=logging.INFO, handlers=[handler])
logger = logging.getLogger(__name__)

DASHBOARD_PATH = Path("dashboard/index.html")
ALL_ZONES = ["SKIN", "MAKEUP", "BATH_AND_BODY", "PERSONAL_CARE", "BILLING", "ENTRY_EXIT"]


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create DB tables and load POS data on startup."""
    logger.info("Starting up Store Intelligence API…")
    seed_database()
    await create_tables()
    await load_pos_data()
    logger.info("Startup complete.")
    yield
    logger.info("Shutting down.")


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Store Intelligence API",
    description="Real-time retail analytics for Brigade Bangalore store.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Middleware — trace ID + structured logging
# ---------------------------------------------------------------------------

@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    """Add X-Trace-ID header and log every request with latency."""
    trace_id = str(uuid.uuid4())
    request.state.trace_id = trace_id
    start = time.monotonic()

    response = await call_next(request)

    latency_ms = round((time.monotonic() - start) * 1000, 2)
    response.headers["X-Trace-ID"] = trace_id

    logger.info(
        "request",
        extra={
            "trace_id": trace_id,
            "store_id": request.path_params.get("store_id"),
            "endpoint": str(request.url.path),
            "latency_ms": latency_ms,
            "status_code": response.status_code,
            "method": request.method,
        },
    )
    return response


# ---------------------------------------------------------------------------
# Exception handlers
# ---------------------------------------------------------------------------

@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    """Return structured error — never expose raw stack traces."""
    logger.error("Unhandled exception: %s", exc, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"error": "internal_error", "message": "An unexpected error occurred."},
    )


@app.exception_handler(aiosqlite.Error)
async def db_exception_handler(request: Request, exc: aiosqlite.Error):
    """Return 503 when the database is unavailable."""
    logger.error("Database error: %s", exc)
    return JSONResponse(  # the details stay in the log, not in the response
        status_code=503,
        content={"error": "database_unavailable", "message": "The database is unavailable."},
    )


# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

app.include_router(ingestion_router)
app.include_router(metrics_router)
app.include_router(funnel_router)
app.include_router(anomalies_router)
app.include_router(health_router)


# ---------------------------------------------------------------------------
# Heatmap endpoint (inline — no separate router needed)
# ---------------------------------------------------------------------------

@app.get("/stores/{store_id}/heatmap", response_model=HeatmapResponse)
async def get_heatmap(
    store_id: str,
    date: Optional[date_type] = Query(default=None, description="YYYY-MM-DD (default: today)"),
):
    """
    Return zone-level heatmap data for one date.

    Normalizes visit counts and dwell times to a 0-100 score.
    Sets data_confidence to LOW if fewer than 20 sessions for a zone.
    """
    day = (date or date_type.today()).isoformat()
    async for conn in get_db():
        zone_data = []

        for zone in ALL_ZONES:
            if zone == "ENTRY_EXIT":
                continue  # Not meaningful for heatmap

            cursor = await conn.execute(
                """SELECT COUNT(DISTINCT visitor_id), AVG(dwell_ms)
                   FROM events
                   WHERE store_id = ? AND zone_id = ?
                     AND event_type IN ('ZONE_DWELL', 'ZONE_ENTER')
                     AND timestamp LIKE ?""",
                (store_id, zone, f"{day}%"),
            )
            row = await cursor.fetchone()
            visit_count = row[0] if row and row[0] else 0
            avg_dwell = row[1] if row and row[1] else 0.0

            zone_data.append({
                "zone_id": zone,
                "visit_count": visit_count,
                "avg_dwell_ms": round(avg_dwell, 2),
            })

        # Normalize scores to 0-100 based on visit_count
        max_visits = max((z["visit_count"] for z in zone_data), default=1) or 1
        zones_out = []
        for z in zone_data:
            norm_score = round((z["visit_count"] / max_visits) * 100, 2)
            confidence = "HIGH" if z["visit_count"] >= 20 else "LOW"
            zones_out.append(
                ZoneHeatmapEntry(
                    zone_id=z["zone_id"],
                    visit_count=z["visit_count"],
                    avg_dwell_ms=z["avg_dwell_ms"],
                    normalized_score=norm_score,
                    data_confidence=confidence,
                )
            )

        return HeatmapResponse(store_id=store_id, zones=zones_out)


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    """Serve the live analytics dashboard HTML file."""
    if DASHBOARD_PATH.exists():
        return FileResponse(str(DASHBOARD_PATH), media_type="text/html")
    return HTMLResponse("<h1>Dashboard not found</h1>", status_code=404)


# ---------------------------------------------------------------------------
# SSE streaming endpoint
# ---------------------------------------------------------------------------

async def _metrics_stream(store_id: str, date: Optional[date_type] = None) -> AsyncGenerator[dict, None]:
    """
    Async generator that yields the date's metrics as SSE events every 5 seconds. Without a date
    it follows the current day (re-read on each tick, so it moves on at midnight).
    """
    while True:
        try:
            async for conn in get_db():
                day = (date or date_type.today()).isoformat()

                # Gather quick stats inline to avoid circular imports
                cursor = await conn.execute(
                    """SELECT COUNT(DISTINCT visitor_id) FROM events
                       WHERE store_id=? AND is_staff=0 AND event_type='ENTRY'
                         AND timestamp LIKE ?""",
                    (store_id, f"{day}%"),
                )
                row = await cursor.fetchone()
                visitors = row[0] if row else 0

                # the day's latest billing-queue reading by instant, not string order (was the all-time max)
                cursor2 = await conn.execute(
                    """SELECT queue_depth FROM events
                       WHERE store_id=? AND zone_id='BILLING' AND queue_depth IS NOT NULL
                         AND timestamp LIKE ?
                       ORDER BY julianday(timestamp) DESC LIMIT 1""",
                    (store_id, f"{day}%"),
                )
                row2 = await cursor2.fetchone()
                queue = row2[0] if row2 and row2[0] is not None else 0

                payload = json.dumps({
                    "store_id": store_id,
                    "date": day,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "unique_visitors": visitors,
                    "current_queue_depth": queue,
                })
                yield {"data": payload}
                break  # exit the inner async for loop
        except Exception as exc:
            logger.warning("SSE stream error: %s", exc)

        await asyncio.sleep(5)


@app.get("/stores/{store_id}/stream")
async def stream_metrics(
    store_id: str,
    date: Optional[date_type] = Query(default=None, description="YYYY-MM-DD (default: today)"),
):
    """
    SSE endpoint that emits the date's metrics every 5 seconds.

    Connect from the dashboard to receive live updates.
    """
    return EventSourceResponse(_metrics_stream(store_id, date))
