"""
Event ingestion endpoint for the Store Intelligence API.

POST /events/ingest — accepts batches of up to 500 events,
validates them, deduplicates by event_id, and persists to SQLite.
"""

import logging
from datetime import datetime, timezone
from typing import List

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from app.database import get_db
from app.models import EventIn, IngestError, IngestRequest, IngestResponse

logger = logging.getLogger(__name__)

router = APIRouter()


async def _event_exists(conn: aiosqlite.Connection, event_id: str) -> bool:
    """Return True if an event with this event_id is already in the database."""
    cursor = await conn.execute(
        "SELECT 1 FROM events WHERE event_id = ?", (event_id,)
    )
    return await cursor.fetchone() is not None


async def _insert_event(conn: aiosqlite.Connection, event: EventIn) -> None:
    """Insert a validated event into the events table."""
    now_utc = datetime.now(timezone.utc).isoformat()
    await conn.execute(
        """INSERT INTO events
           (event_id, store_id, camera_id, visitor_id, event_type,
            timestamp, zone_id, dwell_ms, is_staff, confidence,
            queue_depth, sku_zone, session_seq, ingested_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            event.event_id,
            event.store_id,
            event.camera_id,
            event.visitor_id,
            event.event_type,
            event.timestamp,
            event.zone_id,
            event.dwell_ms,
            1 if event.is_staff else 0,
            event.confidence,
            event.metadata.queue_depth,
            event.metadata.sku_zone,
            event.metadata.session_seq,
            now_utc,
        ),
    )


@router.post("/events/ingest", response_model=IngestResponse)
async def ingest_events(
    request: IngestRequest,
    conn: aiosqlite.Connection = Depends(get_db),
) -> IngestResponse:
    """
    Ingest a batch of visitor events.

    - Validation is all-or-nothing: if any event fails the EventIn schema,
      FastAPI returns 422 for the whole batch and nothing is stored.
    - Deduplicates by event_id (idempotent).
    - Returns counts of accepted and rejected events; `rejected`/`errors`
      only cover per-event database insert failures after validation.
    """
    accepted = 0
    rejected = 0
    errors: List[IngestError] = []

    for idx, raw_event in enumerate(request.events):
        # Already validated by Pydantic — just check deduplication and insert
        try:
            if await _event_exists(conn, raw_event.event_id):
                # Idempotent: duplicate event_id is silently accepted
                accepted += 1
                continue
            await _insert_event(conn, raw_event)
            accepted += 1
        except Exception as exc:
            logger.warning(
                "Failed to insert event index=%d event_id=%s: %s",
                idx, getattr(raw_event, "event_id", None), exc,
            )
            rejected += 1
            errors.append(
                IngestError(
                    index=idx,
                    event_id=getattr(raw_event, "event_id", None),
                    reason=str(exc),
                )
            )

    try:
        await conn.commit()
    except Exception as exc:
        logger.error("DB commit failed: %s", exc)
        raise HTTPException(status_code=503, detail="database_unavailable")

    logger.info(
        "Ingest complete: accepted=%d rejected=%d", accepted, rejected
    )
    return IngestResponse(accepted=accepted, rejected=rejected, errors=errors)
