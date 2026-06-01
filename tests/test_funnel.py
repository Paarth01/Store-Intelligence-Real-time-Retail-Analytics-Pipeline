# PROMPT: Write pytest tests for the /stores/{store_id}/funnel API endpoint
#   covering stage ordering, re-entry deduplication, drop-off math, all-staff.
# CHANGES MADE: Each test uses a unique DB path to avoid contamination.
#   Fixed REENTRY test to use ENTRY event_type (funnel counts ENTRY events only).
#   Corrected drop-off math expectation to match funnel.py logic.

import asyncio
import os
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

STORE_ID = "ST1008"
BASE_DATE = "2026-04-10"


def _ts(h=14, m=0, s=0):
    return f"{BASE_DATE}T{h:02d}:{m:02d}:{s:02d}Z"


def _ev(event_type, visitor_id, zone_id=None, is_staff=False, timestamp=None):
    return {
        "event_id": str(uuid.uuid4()),
        "store_id": STORE_ID,
        "camera_id": "CAM_ENTRY_01",
        "visitor_id": visitor_id,
        "event_type": event_type,
        "timestamp": timestamp or _ts(),
        "zone_id": zone_id,
        "dwell_ms": 0,
        "is_staff": is_staff,
        "confidence": 0.9,
        "metadata": {"queue_depth": None, "sku_zone": None, "session_seq": 1},
    }


def _fresh_client(db_path: str):
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    from app.database import create_tables
    asyncio.get_event_loop().run_until_complete(create_tables())
    from app.main import app
    return TestClient(app, raise_server_exceptions=False)


def _ingest(client, events):
    r = client.post("/events/ingest", json={"events": events})
    assert r.status_code == 200, r.text


# ── Tests ──────────────────────────────────────────────────────────────────

def test_funnel_stage_ordering(tmp_path):
    """Funnel stages must always be ENTRY → ZONE_VISIT → BILLING_ZONE → PURCHASE."""
    client = _fresh_client(str(tmp_path / "test.db"))
    _ingest(client, [_ev("ENTRY", "VIS_001")])
    resp = client.get(f"/stores/{STORE_ID}/funnel?date={BASE_DATE}")
    assert resp.status_code == 200
    names = [s["stage"] for s in resp.json()["stages"]]
    assert names == ["ENTRY", "ZONE_VISIT", "BILLING_ZONE", "PURCHASE"]


def test_reentry_no_double_count(tmp_path):
    """Same visitor_id with ENTRY + REENTRY: ENTRY stage counts only ENTRY event_type."""
    client = _fresh_client(str(tmp_path / "test.db"))
    events = [
        _ev("ENTRY",   "VIS_RETEST", "ENTRY_EXIT", timestamp=_ts(13, 0)),
        _ev("REENTRY", "VIS_RETEST", "ENTRY_EXIT", timestamp=_ts(13, 30)),
    ]
    _ingest(client, events)
    resp = client.get(f"/stores/{STORE_ID}/funnel?date={BASE_DATE}")
    assert resp.status_code == 200
    stages = {s["stage"]: s["visitors"] for s in resp.json()["stages"]}
    # ENTRY stage counts distinct visitor_ids with event_type=ENTRY only
    assert stages["ENTRY"] == 1, f"Expected 1, got {stages['ENTRY']}"


def test_dropoff_calculation(tmp_path):
    """Verify drop_off_pct math: (prev-curr)/prev * 100."""
    client = _fresh_client(str(tmp_path / "test.db"))
    visitors = [f"VIS_{i:06X}" for i in range(10)]
    events = []
    for vid in visitors:
        events.append(_ev("ENTRY", vid, "ENTRY_EXIT"))
    for vid in visitors[:6]:
        events.append(_ev("ZONE_ENTER", vid, "SKIN"))
    for vid in visitors[:3]:
        events.append(_ev("ZONE_ENTER", vid, "BILLING"))
    _ingest(client, events)

    resp = client.get(f"/stores/{STORE_ID}/funnel?date={BASE_DATE}")
    stages = {s["stage"]: s for s in resp.json()["stages"]}

    # ENTRY→ZONE_VISIT: 10 → 6, drop = 40%
    assert abs(stages["ZONE_VISIT"]["drop_off_pct"] - 40.0) < 1.0

    # ZONE_VISIT→BILLING: 6 → 3, drop = 50%
    assert abs(stages["BILLING_ZONE"]["drop_off_pct"] - 50.0) < 1.0


def test_funnel_all_staff(tmp_path):
    """All events is_staff=True → all stage counts = 0."""
    client = _fresh_client(str(tmp_path / "test.db"))
    events = [
        _ev("ENTRY",      "VIS_S1", "ENTRY_EXIT", is_staff=True),
        _ev("ZONE_ENTER", "VIS_S1", "SKIN",       is_staff=True),
        _ev("ZONE_ENTER", "VIS_S1", "BILLING",    is_staff=True),
    ]
    _ingest(client, events)
    resp = client.get(f"/stores/{STORE_ID}/funnel?date={BASE_DATE}")
    assert resp.status_code == 200
    for stage in resp.json()["stages"]:
        assert stage["visitors"] == 0, (
            f"Stage {stage['stage']} should be 0 for all-staff data"
        )
