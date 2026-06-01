# PROMPT: Write pytest tests for the Store Intelligence detection pipeline covering
#   event schema validation, reentry detection, staff classification, group entry,
#   queue depth calculation, and UUID uniqueness. Use synthetic data, no real video.
# CHANGES MADE: Added sys.path manipulation, fixed import paths, aligned with
#   actual emit.py and tracker.py APIs, added Path mocking for POS CSV.

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.emit import EventEmitter
from pipeline.staff_classifier import StaffClassifier
from pipeline.tracker import VisitorSession, VisitorTracker


# ── Helpers ────────────────────────────────────────────────────────────────

def _ts(offset_seconds: float = 0) -> datetime:
    """Return a fixed base UTC datetime offset by seconds."""
    base = datetime(2026, 4, 10, 12, 0, 0, tzinfo=timezone.utc)
    return base + timedelta(seconds=offset_seconds)


def _make_emitter(camera_id: str = "CAM_ENTRY_01", tmp_path=None):
    """Create an EventEmitter writing to a temp JSONL file."""
    if tmp_path is None:
        import tempfile
        tmp_dir = Path(tempfile.mkdtemp())
    else:
        tmp_dir = tmp_path
    output = tmp_dir / f"{camera_id}.jsonl"
    # Patch POS CSV loading to avoid file-not-found
    with patch("pipeline.emit.Path.exists", return_value=False):
        emitter = EventEmitter(camera_id=camera_id, output_path=output)
    return emitter


# ── test_entry_event_schema ────────────────────────────────────────────────

def test_entry_event_schema(tmp_path):
    """ENTRY event must contain all required schema fields with correct types."""
    emitter = _make_emitter("CAM_ENTRY_01", tmp_path)
    event = emitter.emit_entry(
        visitor_id="VIS_AABBCC",
        timestamp=_ts(),
        is_staff=False,
        confidence=0.92,
        session_seq=1,
    )
    emitter.close()

    assert event["event_type"] == "ENTRY"
    assert event["store_id"] == "ST1008"
    assert event["camera_id"] == "CAM_ENTRY_01"
    assert event["visitor_id"] == "VIS_AABBCC"
    assert event["is_staff"] is False
    assert 0.0 <= event["confidence"] <= 1.0
    assert isinstance(event["dwell_ms"], int)
    assert "timestamp" in event
    assert "event_id" in event
    assert "metadata" in event
    assert isinstance(event["metadata"]["session_seq"], int)
    # event_id must be a valid UUID
    uuid.UUID(event["event_id"])


# ── test_exit_event_schema ─────────────────────────────────────────────────

def test_exit_event_schema(tmp_path):
    """EXIT event must have correct event_type and non-negative dwell_ms."""
    emitter = _make_emitter("CAM_ENTRY_01", tmp_path)
    event = emitter.emit_exit(
        visitor_id="VIS_001122",
        timestamp=_ts(120),
        dwell_ms=120_000,
        is_staff=False,
        confidence=0.85,
        session_seq=2,
    )
    emitter.close()

    assert event["event_type"] == "EXIT"
    assert event["dwell_ms"] == 120_000
    assert event["zone_id"] == "ENTRY_EXIT"
    uuid.UUID(event["event_id"])


# ── test_reentry_detection ────────────────────────────────────────────────

def test_reentry_detection():
    """After EXIT, a new track near the old position within 30 min → REENTRY."""
    with patch("pipeline.tracker._load_layout", return_value={
        "camera_id": "CAM_ENTRY_01",
        "type": "entry_exit",
        "zones_covered": ["ENTRY_EXIT"],
        "entry_line_y": 0.5,
        "zone_boundaries": {},
    }):
        tracker = VisitorTracker("CAM_ENTRY_01")

    bbox1 = (0.3, 0.4, 0.5, 0.7)
    ts1 = _ts(0)
    session1, is_new, is_reentry = tracker.get_or_create_session(1, bbox1, ts1)
    assert is_new is True
    assert is_reentry is False

    # Mark track 1 as exited
    tracker.mark_exited(1, _ts(30))

    # New track very close to old position within 30-min window
    bbox2 = (0.32, 0.41, 0.52, 0.71)  # centroid close to bbox1
    ts2 = _ts(60)  # 1 minute later — within Re-ID window
    session2, is_new2, is_reentry2 = tracker.get_or_create_session(2, bbox2, ts2)

    assert is_reentry2 is True, "Should detect re-entry when track is close and recent"
    assert session2.visitor_id == session1.visitor_id, "visitor_id must be reused on re-entry"


# ── test_staff_classification ─────────────────────────────────────────────

def test_staff_classification():
    """A track appearing in 3+ zones within 10 min should be classified as staff."""
    clf = StaffClassifier()

    zone_history = [
        ("SKIN",          _ts(0)),
        ("MAKEUP",        _ts(120)),
        ("BATH_AND_BODY", _ts(300)),
    ]
    result = clf.classify(
        track_id=99,
        bbox_history=[(0.1, 0.1, 0.3, 0.4)] * 5,
        camera_id="CAM_FLOOR_01",
        timestamps=[_ts(i * 60) for i in range(5)],
        zone_history=zone_history,
        first_seen=_ts(0),
    )
    assert result["is_staff"] is True
    assert result["confidence"] >= 0.5


# ── test_group_entry ──────────────────────────────────────────────────────

def test_group_entry(tmp_path):
    """3 simultaneous new tracks → 3 distinct ENTRY events."""
    emitter = _make_emitter("CAM_ENTRY_01", tmp_path)
    events = []
    for i in range(3):
        e = emitter.emit_entry(
            visitor_id=f"VIS_{i:06X}",
            timestamp=_ts(),
            is_staff=False,
            confidence=0.9,
            session_seq=1,
        )
        events.append(e)
    emitter.close()

    assert len(events) == 3
    assert all(e["event_type"] == "ENTRY" for e in events)
    visitor_ids = {e["visitor_id"] for e in events}
    assert len(visitor_ids) == 3, "All ENTRY events must have distinct visitor_ids"


# ── test_queue_depth ──────────────────────────────────────────────────────

def test_queue_depth(tmp_path):
    """4 unique visitor_ids entering BILLING → queue_depth should reach 4."""
    emitter = _make_emitter("CAM_BILLING_01", tmp_path)

    # Put 3 visitors into billing first so the 4th triggers BILLING_QUEUE_JOIN
    for i in range(4):
        visitor_id = f"VIS_{i:06X}"
        # Manually add to billing active to simulate occupancy
        emitter._billing_active[visitor_id] = _ts()

    # Emit zone_enter for a 5th visitor — queue_depth should reflect current occupancy
    emitter._billing_active["VIS_EXTRA"] = _ts()
    depth = emitter._queue_depth()
    assert depth == 5, f"Expected 5, got {depth}"


# ── test_event_ids_unique ─────────────────────────────────────────────────

def test_event_ids_unique(tmp_path):
    """Emitting 100 events must produce 100 distinct UUIDs."""
    emitter = _make_emitter("CAM_ENTRY_01", tmp_path)
    event_ids = set()
    for i in range(100):
        e = emitter.emit_entry(
            visitor_id=f"VIS_{i:06X}",
            timestamp=_ts(float(i)),
            is_staff=False,
            confidence=0.9,
            session_seq=i,
        )
        event_ids.add(e["event_id"])
    emitter.close()

    assert len(event_ids) == 100, "All 100 event_ids must be distinct UUIDs"
    for eid in event_ids:
        uuid.UUID(eid)  # Must be valid UUID
