"""
Health check endpoint.

GET /health

Returns API status, database connectivity, and per-store feed status.
"""

import logging
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from typing import Dict

import aiosqlite
from fastapi import APIRouter, Depends

from app.database import get_db
from app.models import HealthResponse, StoreHealth

logger = logging.getLogger(__name__)

router = APIRouter()

KNOWN_STORES = ["ST1008", "STORE_BLR_002", "STORE_BLR_001"]
STALE_THRESHOLD_MINUTES = 10


async def _store_health(
    conn: aiosqlite.Connection, store_id: str
) -> StoreHealth:
    """
    Compute health status for a single store.

    Feed status:
    - NO_DATA: no events ever ingested
    - STALE: last event > 10 minutes ago
    - LIVE: last event within 10 minutes
    """
    today = date_type.today().isoformat()

    # Last event timestamp across all cameras for this store
    cursor = await conn.execute(
        "SELECT MAX(timestamp) FROM events WHERE store_id = ?",
        (store_id,),
    )
    row = await cursor.fetchone()
    last_ts = row[0] if row else None

    # Event count today
    count_cursor = await conn.execute(
        """SELECT COUNT(*) FROM events
           WHERE store_id = ? AND timestamp LIKE ?""",
        (store_id, f"{today}%"),
    )
    count_row = await count_cursor.fetchone()
    event_count = count_row[0] if count_row else 0

    if last_ts is None:
        feed_status = "NO_DATA"
    else:
        stale_cutoff = (
            datetime.now(timezone.utc) - timedelta(minutes=STALE_THRESHOLD_MINUTES)
        ).isoformat()
        feed_status = "LIVE" if last_ts >= stale_cutoff else "STALE"

    return StoreHealth(
        last_event_timestamp=last_ts,
        event_count_today=event_count,
        feed_status=feed_status,
    )


@router.get("/health", response_model=HealthResponse)
async def health_check(
    conn: aiosqlite.Connection = Depends(get_db),
) -> HealthResponse:
    """
    Return API health status.

    Checks database connectivity and per-store feed freshness.
    Returns 'degraded' status if database is unreachable.
    """
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        # Discover all store_ids from ingested events dynamically
        cursor = await conn.execute("SELECT DISTINCT store_id FROM events")
        rows = await cursor.fetchall()
        dynamic_stores = [row[0] for row in rows] if rows else []
        all_stores = list(set(KNOWN_STORES + dynamic_stores))

        stores: Dict[str, StoreHealth] = {}
        for store_id in all_stores:
            stores[store_id] = await _store_health(conn, store_id)

        return HealthResponse(
            status="ok",
            timestamp=now_iso,
            database="connected",
            stores=stores,
        )
    except Exception as exc:
        logger.error("Health check DB error: %s", exc)
        return HealthResponse(
            status="degraded",
            timestamp=now_iso,
            database="unavailable",
            stores={},
        )