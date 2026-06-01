# PROMPT: Write pytest tests for the /stores/{store_id}/metrics API endpoint
#   covering empty store, conversion rate calculation, staff exclusion,
#   dwell aggregation, and zero-purchase edge case.
# CHANGES MADE: Each test uses a unique DB path to avoid cross-test contamination.
#   Fixed POS insert to use the correct table (created by create_tables).
#   Aligned event timestamps with BASE_DATE.

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiosqlite
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

STORE_ID = "ST1008"
BASE_DATE = "2026-04-10"


def _ts(hour: int = 14, minute: int = 0, second: int = 0) -> str:
    return f"{BASE_DATE}T{hour:02d}:{minute:02d}:{second:02d}Z"


def _make_event(event_type="ENTRY", visitor_id=None, zone_id=None,
                is_staff=False, dwell_ms=0, timestamp=None, queue_depth=None):
    return {
        "event_id": str(uuid.uuid4()),
        "store_id": STORE_ID,
        "camera_id": "CAM_ENTRY_01",
        "visitor_id": visitor_id or f"VIS_{uuid.uuid4().hex[:6].upper()}",
        "event_type": event_type,
        "timestamp": timestamp or _ts(),
        "zone_id": zone_id,
        "dwell_ms": dwell_ms,
        "is_staff": is_staff,
        "confidence": 0.9,
        "metadata": {"queue_depth": queue_depth, "sku_zone": None, "session_seq": 1},
    }


def _fresh_client(db_path: str):
    """Set DB env var and return a fresh TestClient."""
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    # Re-import to pick up new DB path
    from app.database import create_tables
    asyncio.get_event_loop().run_until_complete(create_tables())
    from app.main import app
    return TestClient(app, raise_server_exceptions=False)


def _ingest(client, events):
    r = client.post("/events/ingest", json={"events": events})
    assert r.status_code == 200, r.text
    return r.json()


# ── Tests ──────────────────────────────────────────────────────────────────

def test_metrics_empty_store(tmp_path):
    """No events → visitors=0, conversion_rate=0.0, no crash."""
    db = str(tmp_path / "test.db")
    client = _fresh_client(db)
    resp = client.get(f"/stores/{STORE_ID}/metrics?date={BASE_DATE}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["unique_visitors"] == 0
    assert data["conversion_rate"] == 0.0
    assert data["converted_visitors"] == 0


def test_conversion_rate_calculation(tmp_path):
    """10 ENTRY + 3 visitors in BILLING + 3 POS transactions → conversion_rate=0.3."""
    db = str(tmp_path / "test.db")
    client = _fresh_client(db)

    visitors = [f"VIS_{i:06X}" for i in range(10)]
    entry_events = [
        _make_event("ENTRY", vid, "ENTRY_EXIT", timestamp=_ts(13, i))
        for i, vid in enumerate(visitors)
    ]
    _ingest(client, entry_events)

    billing_events = [
        _make_event("ZONE_ENTER", vid, "BILLING", timestamp=_ts(14, 0, 0))
        for vid in visitors[:3]
    ]
    _ingest(client, billing_events)

    async def _insert_pos():
        async with aiosqlite.connect(db) as conn:
            for i in range(3):
                await conn.execute(
                    """INSERT INTO pos_transactions
                       (transaction_id, store_id, order_time, order_date,
                        basket_value_inr, invoice_number)
                       VALUES (?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), STORE_ID, "14:02:00", "10-04-2026", 999.0, f"INV{i}")
                )
            await conn.commit()
    asyncio.get_event_loop().run_until_complete(_insert_pos())

    resp = client.get(f"/stores/{STORE_ID}/metrics?date={BASE_DATE}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["unique_visitors"] == 10
    assert data["converted_visitors"] == 3
    assert abs(data["conversion_rate"] - 0.3) < 0.01


def test_staff_excluded_from_metrics(tmp_path):
    """5 ENTRY events (2 staff) → unique_visitors=3."""
    db = str(tmp_path / "test.db")
    client = _fresh_client(db)
    events = (
        [_make_event("ENTRY", f"VIS_STAFF{i}", is_staff=True) for i in range(2)]
        + [_make_event("ENTRY", f"VIS_CUST{i}", is_staff=False) for i in range(3)]
    )
    _ingest(client, events)
    resp = client.get(f"/stores/{STORE_ID}/metrics?date={BASE_DATE}")
    assert resp.status_code == 200
    assert resp.json()["unique_visitors"] == 3


def test_dwell_aggregation(tmp_path):
    """ZONE_DWELL events for SKIN → avg_dwell_per_zone['SKIN'] populated."""
    db = str(tmp_path / "test.db")
    client = _fresh_client(db)
    events = [
        _make_event("ZONE_DWELL", f"VIS_{i:06X}", "SKIN", dwell_ms=30_000 + i * 1000)
        for i in range(5)
    ]
    _ingest(client, events)
    resp = client.get(f"/stores/{STORE_ID}/metrics?date={BASE_DATE}")
    assert resp.status_code == 200
    data = resp.json()
    assert "SKIN" in data["avg_dwell_per_zone"]
    assert data["avg_dwell_per_zone"]["SKIN"] > 0


def test_zero_purchases(tmp_path):
    """Visitors enter but no POS transactions → conversion_rate=0.0, no crash."""
    db = str(tmp_path / "test.db")
    client = _fresh_client(db)
    events = [_make_event("ENTRY", f"VIS_{i:06X}") for i in range(5)]
    _ingest(client, events)
    resp = client.get(f"/stores/{STORE_ID}/metrics?date={BASE_DATE}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["conversion_rate"] == 0.0
    assert data["converted_visitors"] == 0
