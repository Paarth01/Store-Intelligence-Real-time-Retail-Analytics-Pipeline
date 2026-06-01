"""
Conversion funnel endpoint.

GET /stores/{store_id}/funnel?date=YYYY-MM-DD

Computes a visitor-session-based funnel:
ENTRY → ZONE_VISIT → BILLING_ZONE → PURCHASE
"""

import logging
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import aiosqlite
from fastapi import APIRouter, Depends, Query

from app.database import get_db
from app.models import FunnelResponse, FunnelStage

logger = logging.getLogger(__name__)

router = APIRouter()

CONVERSION_WINDOW_MINUTES = 5


def _today_str() -> str:
    """Return today's date as YYYY-MM-DD."""
    return date_type.today().isoformat()


async def _stage_entry(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> int:
    """Count distinct non-staff visitor_ids with ENTRY events."""
    cursor = await conn.execute(
        """SELECT COUNT(DISTINCT visitor_id)
           FROM events
           WHERE store_id = ? AND is_staff = 0
             AND event_type = 'ENTRY'
             AND timestamp LIKE ?""",
        (store_id, f"{date_str}%"),
    )
    row = await cursor.fetchone()
    return row[0] if row else 0


async def _stage_zone_visit(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> int:
    """Count distinct non-staff visitor_ids with any non-billing ZONE_ENTER event."""
    cursor = await conn.execute(
        """SELECT COUNT(DISTINCT visitor_id)
           FROM events
           WHERE store_id = ? AND is_staff = 0
             AND event_type = 'ZONE_ENTER'
             AND (zone_id IS NULL OR zone_id != 'BILLING')
             AND timestamp LIKE ?""",
        (store_id, f"{date_str}%"),
    )
    row = await cursor.fetchone()
    return row[0] if row else 0


async def _stage_billing_zone(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> int:
    """Count distinct non-staff visitor_ids with any event in BILLING zone."""
    cursor = await conn.execute(
        """SELECT COUNT(DISTINCT visitor_id)
           FROM events
           WHERE store_id = ? AND is_staff = 0
             AND zone_id = 'BILLING'
             AND timestamp LIKE ?""",
        (store_id, f"{date_str}%"),
    )
    row = await cursor.fetchone()
    return row[0] if row else 0


async def _stage_purchase(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> int:
    """
    Count distinct non-staff visitors who converted.

    A visitor converts if they were in BILLING zone within
    CONVERSION_WINDOW_MINUTES of a POS transaction.
    """
    cursor = await conn.execute(
        """SELECT visitor_id, MIN(timestamp) as first_billing_ts
           FROM events
           WHERE store_id = ? AND is_staff = 0
             AND zone_id = 'BILLING'
             AND timestamp LIKE ?
           GROUP BY visitor_id""",
        (store_id, f"{date_str}%"),
    )
    billing_rows = await cursor.fetchall()
    if not billing_rows:
        return 0

    parts = date_str.split("-")
    pos_date = f"{parts[2]}-{parts[1]}-{parts[0]}"

    pos_cursor = await conn.execute(
        """SELECT order_time FROM pos_transactions
           WHERE store_id = ? AND order_date = ?""",
        (store_id, pos_date),
    )
    pos_rows = await pos_cursor.fetchall()

    pos_tod_list = []
    for row in pos_rows:
        try:
            t = datetime.strptime(row[0].strip(), "%H:%M:%S")
            pos_tod_list.append(t.hour * 3600 + t.minute * 60 + t.second)
        except (ValueError, TypeError):
            pass

    converted = 0
    window_seconds = CONVERSION_WINDOW_MINUTES * 60

    for v_row in billing_rows:
        try:
            billing_dt = datetime.fromisoformat(v_row[1].replace("Z", "+00:00"))
            billing_tod = billing_dt.hour * 3600 + billing_dt.minute * 60 + billing_dt.second
        except (ValueError, TypeError):
            continue
        for pos_tod in pos_tod_list:
            diff = pos_tod - billing_tod
            if 0 <= diff <= window_seconds:
                converted += 1
                break

    return converted


def _drop_off(prev: int, curr: int) -> float:
    """Compute drop-off percentage from previous stage to current stage."""
    if prev == 0:
        return 0.0
    return round((prev - curr) / prev * 100, 2)


@router.get("/stores/{store_id}/funnel", response_model=FunnelResponse)
async def get_funnel(
    store_id: str,
    date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    conn: aiosqlite.Connection = Depends(get_db),
) -> FunnelResponse:
    """
    Return the visitor conversion funnel for the specified date.

    Each visitor_id is counted at most once per day (re-entries not double-counted).
    Stages: ENTRY → ZONE_VISIT → BILLING_ZONE → PURCHASE.
    """
    date_str = date or _today_str()

    entry_count = await _stage_entry(conn, store_id, date_str)
    zone_count = await _stage_zone_visit(conn, store_id, date_str)
    billing_count = await _stage_billing_zone(conn, store_id, date_str)
    purchase_count = await _stage_purchase(conn, store_id, date_str)

    stages: List[FunnelStage] = [
        FunnelStage(stage="ENTRY",        visitors=entry_count,    drop_off_pct=0.0),
        FunnelStage(stage="ZONE_VISIT",   visitors=zone_count,     drop_off_pct=_drop_off(entry_count, zone_count)),
        FunnelStage(stage="BILLING_ZONE", visitors=billing_count,  drop_off_pct=_drop_off(zone_count, billing_count)),
        FunnelStage(stage="PURCHASE",     visitors=purchase_count, drop_off_pct=_drop_off(billing_count, purchase_count)),
    ]

    return FunnelResponse(
        store_id=store_id,
        date=date_str,
        stages=stages,
        session_unit=True,
    )