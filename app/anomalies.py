"""
Anomaly detection endpoint.

GET /stores/{store_id}/anomalies

Detects and returns active operational anomalies:
- BILLING_QUEUE_SPIKE
- CONVERSION_DROP
- DEAD_ZONE
- STALE_FEED
"""

import logging
import uuid
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import aiosqlite
from fastapi import APIRouter, Depends

from app.database import get_db
from app.models import AnomalyItem, AnomalyResponse

logger = logging.getLogger(__name__)

router = APIRouter()

ALL_ZONES = ["SKIN", "MAKEUP", "BATH_AND_BODY", "PERSONAL_CARE", "BILLING"]
ALL_CAMERAS = ["CAM_ENTRY_01", "CAM_FLOOR_01", "CAM_FLOOR_02", "CAM_BILLING_01", "CAM_BILLING_02"]


def _now_iso() -> str:
    """Return the current UTC time as ISO-8601."""
    return datetime.now(timezone.utc).isoformat()


async def _billing_queue_spike(
    conn: aiosqlite.Connection, store_id: str
) -> Optional[AnomalyItem]:
    """
    Detect a billing queue spike.

    WARN if queue_depth > 5 in last 10 minutes.
    CRITICAL if queue_depth > 10.
    """
    ten_min_ago = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    cursor = await conn.execute(
        """SELECT MAX(queue_depth)
           FROM events
           WHERE store_id = ?
             AND zone_id = 'BILLING'
             AND queue_depth IS NOT NULL
             AND timestamp >= ?""",
        (store_id, ten_min_ago),
    )
    row = await cursor.fetchone()
    max_depth = row[0] if row and row[0] is not None else 0

    if max_depth > 10:
        return AnomalyItem(
            anomaly_id=str(uuid.uuid4()),
            type="BILLING_QUEUE_SPIKE",
            severity="CRITICAL",
            description=f"Billing queue depth reached {max_depth} in the last 10 minutes.",
            suggested_action="Open additional billing counter",
            detected_at=_now_iso(),
            zone_id="BILLING",
        )
    if max_depth > 5:
        return AnomalyItem(
            anomaly_id=str(uuid.uuid4()),
            type="BILLING_QUEUE_SPIKE",
            severity="WARN",
            description=f"Billing queue depth reached {max_depth} in the last 10 minutes.",
            suggested_action="Open additional billing counter",
            detected_at=_now_iso(),
            zone_id="BILLING",
        )
    return None


async def _conversion_drop(
    conn: aiosqlite.Connection, store_id: str
) -> Optional[AnomalyItem]:
    """
    Detect a conversion rate drop below 80% of the 7-day average.

    Uses POS data to estimate baseline conversion rate.
    """
    today = date_type.today().isoformat()
    today_date_str = today

    # Today's visitor count
    cursor = await conn.execute(
        """SELECT COUNT(DISTINCT visitor_id)
           FROM events
           WHERE store_id = ? AND is_staff = 0
             AND event_type = 'ENTRY'
             AND timestamp LIKE ?""",
        (store_id, f"{today_date_str}%"),
    )
    row = await cursor.fetchone()
    today_visitors = row[0] if row else 0

    # Today's transactions
    parts = today_date_str.split("-")
    pos_date = f"{parts[2]}-{parts[1]}-{parts[0]}"
    cursor = await conn.execute(
        """SELECT COUNT(*) FROM pos_transactions
           WHERE store_id = ? AND order_date = ?""",
        (store_id, pos_date),
    )
    row = await cursor.fetchone()
    today_tx = row[0] if row else 0

    today_cr = (today_tx / today_visitors) if today_visitors > 0 else None

    # 7-day average from POS data (use transaction count as proxy)
    cursor = await conn.execute(
        """SELECT COUNT(*) / 7.0 FROM pos_transactions WHERE store_id = ?""",
        (store_id,),
    )
    row = await cursor.fetchone()
    avg_daily_tx = row[0] if row and row[0] is not None else 0

    # If we have visitor data, compute a rough 7-day avg conversion rate
    cursor2 = await conn.execute(
        """SELECT COUNT(DISTINCT visitor_id)
           FROM events
           WHERE store_id = ? AND is_staff = 0 AND event_type = 'ENTRY'""",
        (store_id,),
    )
    row2 = await cursor2.fetchone()
    total_visitors = row2[0] if row2 else 0

    cursor3 = await conn.execute(
        "SELECT COUNT(*) FROM pos_transactions WHERE store_id = ?", (store_id,)
    )
    row3 = await cursor3.fetchone()
    total_tx = row3[0] if row3 else 0

    if total_visitors == 0 or today_cr is None:
        return None

    historical_cr = total_tx / total_visitors
    threshold = historical_cr * 0.8

    if today_cr < threshold and today_cr < 1.0:
        return AnomalyItem(
            anomaly_id=str(uuid.uuid4()),
            type="CONVERSION_DROP",
            severity="WARN",
            description=(
                f"Today's conversion rate ({today_cr:.1%}) is below "
                f"80% of the historical average ({historical_cr:.1%})."
            ),
            suggested_action="Review staff deployment and zone promotions",
            detected_at=_now_iso(),
            zone_id=None,
        )
    return None


async def _dead_zones(
    conn: aiosqlite.Connection, store_id: str
) -> List[AnomalyItem]:
    """
    Detect zones with no events for more than 30 minutes.

    Returns one anomaly per dead zone.
    """
    thirty_min_ago = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    anomalies = []
    for zone in ALL_ZONES:
        cursor = await conn.execute(
            """SELECT MAX(timestamp) FROM events
               WHERE store_id = ? AND zone_id = ?""",
            (store_id, zone),
        )
        row = await cursor.fetchone()
        last_ts = row[0] if row else None
        if last_ts is None or last_ts < thirty_min_ago:
            anomalies.append(
                AnomalyItem(
                    anomaly_id=str(uuid.uuid4()),
                    type="DEAD_ZONE",
                    severity="INFO",
                    description=f"No events detected in zone {zone} for over 30 minutes.",
                    suggested_action=f"Check camera feed for zone {zone}",
                    detected_at=_now_iso(),
                    zone_id=zone,
                )
            )
    return anomalies


async def _stale_feeds(
    conn: aiosqlite.Connection, store_id: str
) -> List[AnomalyItem]:
    """
    Detect cameras with no events ingested for more than 10 minutes.

    Returns one anomaly per stale camera.
    """
    ten_min_ago = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    anomalies = []
    for camera in ALL_CAMERAS:
        cursor = await conn.execute(
            """SELECT MAX(timestamp) FROM events
               WHERE store_id = ? AND camera_id = ?""",
            (store_id, camera),
        )
        row = await cursor.fetchone()
        last_ts = row[0] if row else None
        if last_ts is None or last_ts < ten_min_ago:
            anomalies.append(
                AnomalyItem(
                    anomaly_id=str(uuid.uuid4()),
                    type="STALE_FEED",
                    severity="WARN",
                    description=f"No events ingested from camera {camera} for over 10 minutes.",
                    suggested_action=f"Check pipeline for camera {camera}",
                    detected_at=_now_iso(),
                    zone_id=None,
                )
            )
    return anomalies


@router.get("/stores/{store_id}/anomalies", response_model=AnomalyResponse)
async def get_anomalies(
    store_id: str,
    conn: aiosqlite.Connection = Depends(get_db),
) -> AnomalyResponse:
    """
    Return active operational anomalies for the store.

    Checks for billing queue spikes, conversion drops, dead zones,
    and stale camera feeds.
    """
    anomalies: List[AnomalyItem] = []

    queue_anom = await _billing_queue_spike(conn, store_id)
    if queue_anom:
        anomalies.append(queue_anom)

    conv_anom = await _conversion_drop(conn, store_id)
    if conv_anom:
        anomalies.append(conv_anom)

    anomalies.extend(await _dead_zones(conn, store_id))
    anomalies.extend(await _stale_feeds(conn, store_id))

    return AnomalyResponse(anomalies=anomalies)
