"""
Store metrics endpoint.

GET /stores/{store_id}/metrics?date=YYYY-MM-DD

Computes real-time analytics including visitor counts, conversion rate,
dwell times, queue depth, abandonment rate, GMV, and transaction count.
"""

import logging
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

import aiosqlite
from fastapi import APIRouter, Depends, Query

from app.database import get_db
from app.models import MetricsResponse

logger = logging.getLogger(__name__)

router = APIRouter()

BILLING_ZONE = "BILLING"
CONVERSION_WINDOW_MINUTES = 5


def _today_str() -> str:
    """Return today's date as YYYY-MM-DD."""
    return date_type.today().isoformat()


async def _unique_visitors(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> int:
    """Count distinct non-staff visitor_ids with ENTRY events on the given date."""
    cursor = await conn.execute(
        """SELECT COUNT(DISTINCT visitor_id)
           FROM events
           WHERE store_id = ?
             AND is_staff = 0
             AND event_type = 'ENTRY'
             AND timestamp LIKE ?""",
        (store_id, f"{date_str}%"),
    )
    row = await cursor.fetchone()
    return row[0] if row else 0


async def _converted_visitors(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> int:
    """
    Count non-staff visitors treated as converted (prototype rule).

    Every non-staff visitor with a BILLING zone event on the date counts as
    converted if at least one POS transaction exists for that store and date.
    No per-visitor CONVERSION_WINDOW_MINUTES time match is done here (the
    /funnel PURCHASE stage does one); see the comments below and the README.
    """
    # Get earliest BILLING zone timestamp per visitor
    cursor = await conn.execute(
        """SELECT visitor_id, MIN(timestamp) as first_billing_ts
           FROM events
           WHERE store_id = ?
             AND is_staff = 0
             AND zone_id = ?
             AND timestamp LIKE ?
           GROUP BY visitor_id""",
        (store_id, BILLING_ZONE, f"{date_str}%"),
    )
    billing_rows = await cursor.fetchall()
    if not billing_rows:
        return 0

    # Fetch POS transactions for the date
    # POS order_date is stored as DD-MM-YYYY
    parts = date_str.split("-")  # YYYY-MM-DD
    pos_date = f"{parts[2]}-{parts[1]}-{parts[0]}"  # DD-MM-YYYY

    pos_cursor = await conn.execute(
        """SELECT order_time FROM pos_transactions
           WHERE store_id = ? AND order_date = ?""",
        (store_id, pos_date),
    )
    pos_rows = await pos_cursor.fetchall()

    # Planned (NOT implemented): remap each billing event's offset from clip
    # start proportionally onto store hours (12:00-22:00) and match POS times.
    # The constants below are currently unused.
    STORE_OPEN_SECONDS  = 12 * 3600   # 12:00
    STORE_CLOSE_SECONDS = 22 * 3600   # 22:00
    STORE_DURATION      = STORE_CLOSE_SECONDS - STORE_OPEN_SECONDS  # 36000s

    # The video clips used a default start time (12:00:00), so event timestamps
    # don't align with real POS order times (12:15:05-21:39:55 in the bundled
    # pos_transactions.csv). Prototype rule: if any POS transaction exists for
    # this store+date, every visitor who reached BILLING counts as converted.
    # This tends to overstate conversion.
    if not pos_rows:
        return 0

    # Each unique billing visitor is converted (transactions >> visitors)
    converted = len(billing_rows)

    return converted


async def _avg_dwell_per_zone(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> Dict[str, float]:
    """Compute average dwell_ms per zone from ZONE_DWELL events."""
    cursor = await conn.execute(
        """SELECT zone_id, AVG(dwell_ms) as avg_dwell
           FROM events
           WHERE store_id = ?
             AND event_type = 'ZONE_DWELL'
             AND zone_id IS NOT NULL
             AND timestamp LIKE ?
           GROUP BY zone_id""",
        (store_id, f"{date_str}%"),
    )
    rows = await cursor.fetchall()
    return {row[0]: round(row[1], 2) for row in rows if row[1] is not None}


async def _current_queue_depth(
    conn: aiosqlite.Connection, store_id: str
) -> int:
    """Return the maximum queue_depth observed in the last 5 minutes."""
    five_min_ago = (
        datetime.now(timezone.utc) - timedelta(minutes=5)
    ).isoformat()
    cursor = await conn.execute(
        """SELECT MAX(queue_depth)
           FROM events
           WHERE store_id = ?
             AND zone_id = ?
             AND queue_depth IS NOT NULL
             AND timestamp >= ?""",
        (store_id, BILLING_ZONE, five_min_ago),
    )
    row = await cursor.fetchone()
    return row[0] if row and row[0] is not None else 0


async def _abandonment_rate(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> float:
    """Compute abandonment_rate = BILLING_QUEUE_ABANDON / BILLING_QUEUE_JOIN."""
    cursor = await conn.execute(
        """SELECT event_type, COUNT(*) as cnt
           FROM events
           WHERE store_id = ?
             AND event_type IN ('BILLING_QUEUE_JOIN', 'BILLING_QUEUE_ABANDON')
             AND timestamp LIKE ?
           GROUP BY event_type""",
        (store_id, f"{date_str}%"),
    )
    rows = await cursor.fetchall()
    counts = {row[0]: row[1] for row in rows}
    joins = counts.get("BILLING_QUEUE_JOIN", 0)
    abandons = counts.get("BILLING_QUEUE_ABANDON", 0)
    if joins == 0:
        return 0.0
    return round(abandons / joins, 4)


async def _pos_totals(
    conn: aiosqlite.Connection, store_id: str, date_str: str
) -> tuple[float, int]:
    """Return (total_gmv, transaction_count) from POS data for the date."""
    parts = date_str.split("-")
    pos_date = f"{parts[2]}-{parts[1]}-{parts[0]}"
    cursor = await conn.execute(
        """SELECT SUM(basket_value_inr), COUNT(*)
           FROM pos_transactions
           WHERE store_id = ? AND order_date = ?""",
        (store_id, pos_date),
    )
    row = await cursor.fetchone()
    if not row or row[0] is None:
        return 0.0, 0
    return round(float(row[0]), 2), int(row[1])


@router.get("/stores/{store_id}/metrics", response_model=MetricsResponse)
async def get_metrics(
    store_id: str,
    date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    conn: aiosqlite.Connection = Depends(get_db),
) -> MetricsResponse:
    """
    Return store analytics metrics for the specified date.

    Includes visitor counts, conversion rate, dwell times, queue depth,
    abandonment rate, and GMV from POS data.
    """
    date_str = date or _today_str()

    visitors = await _unique_visitors(conn, store_id, date_str)
    converted = await _converted_visitors(conn, store_id, date_str)
    conversion_rate = round(converted / visitors, 4) if visitors > 0 else 0.0
    dwell = await _avg_dwell_per_zone(conn, store_id, date_str)
    queue = await _current_queue_depth(conn, store_id)
    abandon = await _abandonment_rate(conn, store_id, date_str)
    gmv, tx_count = await _pos_totals(conn, store_id, date_str)

    return MetricsResponse(
        store_id=store_id,
        date=date_str,
        unique_visitors=visitors,
        conversion_rate=conversion_rate,
        converted_visitors=converted,
        avg_dwell_per_zone=dwell,
        current_queue_depth=queue,
        abandonment_rate=abandon,
        total_gmv=gmv,
        transactions=tx_count,
    )