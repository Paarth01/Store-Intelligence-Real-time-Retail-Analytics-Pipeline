# PROMPT: Write pytest tests for the /stores/{store_id}/anomalies endpoint
#   covering queue spike WARN/CRITICAL, dead zone, stale feed, and clean state.
# CHANGES MADE: Each test uses a unique DB path for isolation.
#   Used _ts_offset relative to real now() so time comparisons work correctly.

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

STORE_ID = "ST1008"


def _now_str():
    return datetime.now(timezone.utc).isoformat()


def _ts_offset(minutes: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _ev(event_type, visitor_id, zone_id=None, queue_depth=None, timestamp=None,
        camera_id="CAM_ENTRY_01"):
    return {
        "event_id": str(uuid.uuid4()),
        "store_id": STORE_ID,
        "camera_id": camera_id,
        "visitor_id": visitor_id,
        "event_type": event_type,
        "timestamp": timestamp or _now_str(),
        "zone_id": zone_id,
        "dwell_ms": 0,
        "is_staff": False,
        "confidence": 0.9,
        "metadata": {"queue_depth": queue_depth, "sku_zone": None, "session_seq": 1},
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

def test_queue_spike_warn(tmp_path):
    """queue_depth=6 in last 10 min → BILLING_QUEUE_SPIKE WARN."""
    client = _fresh_client(str(tmp_path / "test.db"))
    _ingest(client, [_ev("ZONE_ENTER", "VIS_Q1", "BILLING", queue_depth=6)])
    resp = client.get(f"/stores/{STORE_ID}/anomalies")
    assert resp.status_code == 200
    spikes = [a for a in resp.json()["anomalies"] if a["type"] == "BILLING_QUEUE_SPIKE"]
    assert len(spikes) >= 1
    assert spikes[0]["severity"] == "WARN"


def test_queue_spike_critical(tmp_path):
    """queue_depth=11 → BILLING_QUEUE_SPIKE CRITICAL."""
    client = _fresh_client(str(tmp_path / "test.db"))
    _ingest(client, [_ev("ZONE_ENTER", "VIS_Q2", "BILLING", queue_depth=11)])
    resp = client.get(f"/stores/{STORE_ID}/anomalies")
    assert resp.status_code == 200
    spikes = [a for a in resp.json()["anomalies"] if a["type"] == "BILLING_QUEUE_SPIKE"]
    assert len(spikes) >= 1
    assert spikes[0]["severity"] == "CRITICAL"


def test_dead_zone_detection(tmp_path):
    """No events in SKIN for > 30 min → DEAD_ZONE anomaly for SKIN."""
    client = _fresh_client(str(tmp_path / "test.db"))
    old_ts = _ts_offset(-35)
    _ingest(client, [_ev("ZONE_ENTER", "VIS_DEAD1", "SKIN", timestamp=old_ts)])
    resp = client.get(f"/stores/{STORE_ID}/anomalies")
    assert resp.status_code == 200
    dead = [a for a in resp.json()["anomalies"]
            if a["type"] == "DEAD_ZONE" and a["zone_id"] == "SKIN"]
    assert len(dead) >= 1
    assert dead[0]["severity"] == "INFO"


def test_stale_feed(tmp_path):
    """Last event > 10 min ago → STALE_FEED anomaly."""
    client = _fresh_client(str(tmp_path / "test.db"))
    old_ts = _ts_offset(-15)
    _ingest(client, [_ev("ENTRY", "VIS_STALE1", timestamp=old_ts)])
    resp = client.get(f"/stores/{STORE_ID}/anomalies")
    assert resp.status_code == 200
    stale = [a for a in resp.json()["anomalies"] if a["type"] == "STALE_FEED"]
    assert len(stale) >= 1
    assert stale[0]["severity"] == "WARN"


def test_no_anomalies_clean(tmp_path):
    """Fresh events + safe queue depth → no queue spike or stale feed anomalies."""
    client = _fresh_client(str(tmp_path / "test.db"))
    cameras = ["CAM_ENTRY_01", "CAM_FLOOR_01", "CAM_FLOOR_02",
               "CAM_BILLING_01", "CAM_BILLING_02"]
    zones = ["ENTRY_EXIT", "SKIN", "MAKEUP", "BILLING", "BILLING"]
    events = []
    for cam, zone in zip(cameras, zones):
        ev = _ev("ZONE_ENTER", f"VIS_{cam[-2:]}", zone, queue_depth=1,
                 camera_id=cam, timestamp=_now_str())
        events.append(ev)
    _ingest(client, events)

    resp = client.get(f"/stores/{STORE_ID}/anomalies")
    assert resp.status_code == 200
    anomalies = resp.json()["anomalies"]
    spikes = [a for a in anomalies if a["type"] == "BILLING_QUEUE_SPIKE"]
    stale  = [a for a in anomalies if a["type"] == "STALE_FEED"]
    assert len(spikes) == 0, f"Unexpected: {spikes}"
    assert len(stale)  == 0, f"Unexpected: {stale}"
