"""
Visitor tracker for the Store Intelligence pipeline.

Stateful tracker that maintains visitor sessions, resolves zone assignments,
detects entry/exit direction, and delegates staff classification.
"""

import json
import logging
import secrets
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple

from pipeline.staff_classifier import StaffClassifier

logger = logging.getLogger(__name__)

LAYOUT_PATH = Path("data/store_layout.json")

# Re-ID thresholds
REID_DISTANCE_THRESHOLD = 0.15   # normalized centroid distance
REID_TIME_WINDOW_MINUTES = 30    # minutes since exit

# Dwell event interval
DWELL_INTERVAL_SECONDS = 30

# Direction smoothing window
DIRECTION_WINDOW = 5


def _centroid(bbox: Tuple[float, float, float, float]) -> Tuple[float, float]:
    """Return the normalized (cx, cy) centroid of a bounding box."""
    x1, y1, x2, y2 = bbox
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def _euclidean(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """Return Euclidean distance between two 2D points."""
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _load_layout(camera_id: str) -> Dict:
    """
    Load the store layout JSON and extract the camera config for camera_id.

    Returns the camera config dict, or an empty dict if not found.
    """
    if not LAYOUT_PATH.exists():
        logger.warning("Layout file not found at %s", LAYOUT_PATH)
        return {}
    with open(LAYOUT_PATH, encoding="utf-8") as f:
        layout = json.load(f)
    for cam in layout.get("cameras", []):
        if cam["camera_id"] == camera_id:
            return cam
    return {}


class VisitorSession:
    """State container for a single visitor's tracking session."""

    def __init__(self, visitor_id: str, first_seen: datetime):
        """
        Initialise a new visitor session.

        Args:
            visitor_id: Unique identifier string (VIS_<6hex>).
            first_seen: UTC datetime of first detection.
        """
        self.visitor_id = visitor_id
        self.first_seen: datetime = first_seen
        self.last_seen: datetime = first_seen
        self.last_zone: Optional[str] = None
        self.zone_enter_time: Optional[datetime] = None
        self.last_dwell_emit_time: Optional[datetime] = None
        self.session_seq: int = 0
        self.is_exited: bool = False
        self.exit_time: Optional[datetime] = None

        # For Re-ID: last 5 bboxes
        self.bbox_history: Deque[Tuple[float, float, float, float]] = deque(maxlen=5)

        # Full bbox + timestamp history for staff classification
        self.full_bbox_history: List[Tuple[float, float, float, float]] = []
        self.full_ts_history: List[datetime] = []

        # Zone history for staff classification
        self.zone_history: List[Tuple[str, datetime]] = []

        # Y-centroid history for direction detection
        self.y_centroids: Deque[float] = deque(maxlen=DIRECTION_WINDOW)

    def next_seq(self) -> int:
        """Increment and return the next session_seq value."""
        self.session_seq += 1
        return self.session_seq

    def record_bbox(
        self, bbox: Tuple[float, float, float, float], ts: datetime
    ) -> None:
        """Record a bounding box observation for Re-ID and staff classification."""
        self.bbox_history.append(bbox)
        self.full_bbox_history.append(bbox)
        self.full_ts_history.append(ts)
        self.last_seen = ts
        cx, cy = _centroid(bbox)
        self.y_centroids.append(cy)

    def detect_direction(self) -> Optional[str]:
        """
        Determine movement direction from Y-centroid history.

        Uses a simple moving average over the last DIRECTION_WINDOW frames.
        Returns 'ENTRY' (top→bottom), 'EXIT' (bottom→top), or None if unclear.
        """
        if len(self.y_centroids) < DIRECTION_WINDOW:
            return None
        ys = list(self.y_centroids)
        first_half = sum(ys[: DIRECTION_WINDOW // 2]) / (DIRECTION_WINDOW // 2)
        second_half = sum(ys[DIRECTION_WINDOW // 2 :]) / len(ys[DIRECTION_WINDOW // 2 :])
        delta = second_half - first_half
        if delta > 0.05:
            return "ENTRY"
        if delta < -0.05:
            return "EXIT"
        return None


class VisitorTracker:
    """
    Stateful tracker that manages visitor sessions across frames.

    Responsibilities:
    - Assign/reuse visitor_id per track_id
    - Detect entry/exit direction on the entry camera
    - Map bounding box to zone_id using layout boundaries
    - Track dwell time and emit interval events
    - Classify staff using StaffClassifier
    """

    def __init__(self, camera_id: str):
        """
        Initialise the tracker for a specific camera.

        Args:
            camera_id: Camera identifier string.
        """
        self.camera_id = camera_id
        self.camera_config = _load_layout(camera_id)
        self.camera_type = self.camera_config.get("type", "floor")
        self.zone_boundaries: Dict[str, Dict] = self.camera_config.get(
            "zone_boundaries", {}
        )
        self.zones_covered: List[str] = self.camera_config.get("zones_covered", [])
        self.entry_line_y: float = self.camera_config.get("entry_line_y", 0.5)

        # Active sessions keyed by ByteTrack track_id
        self._sessions: Dict[int, VisitorSession] = {}

        # Exited sessions for Re-ID (visitor_id → session)
        self._exited: Dict[str, VisitorSession] = {}

        self._staff_classifier = StaffClassifier()

    def _new_visitor_id(self) -> str:
        """Generate a unique visitor ID in the format VIS_<6hex>."""
        return f"VIS_{secrets.token_hex(3).upper()}"

    def _find_reentry(
        self, new_bbox: Tuple[float, float, float, float], now: datetime
    ) -> Optional[VisitorSession]:
        """
        Check exited sessions for a potential Re-ID match.

        Matches if:
        - Centroid distance < REID_DISTANCE_THRESHOLD
        - Gap since exit < REID_TIME_WINDOW_MINUTES

        Returns the matched session or None.
        """
        new_cx, new_cy = _centroid(new_bbox)
        cutoff = now - timedelta(minutes=REID_TIME_WINDOW_MINUTES)

        best_match: Optional[VisitorSession] = None
        best_dist = float("inf")

        for session in self._exited.values():
            if session.exit_time is None or session.exit_time < cutoff:
                continue
            if not session.bbox_history:
                continue
            last_bbox = session.bbox_history[-1]
            last_cx, last_cy = _centroid(last_bbox)
            dist = _euclidean((new_cx, new_cy), (last_cx, last_cy))
            if dist < REID_DISTANCE_THRESHOLD and dist < best_dist:
                best_dist = dist
                best_match = session

        return best_match

    def get_or_create_session(
        self,
        track_id: int,
        bbox: Tuple[float, float, float, float],
        timestamp: datetime,
    ) -> Tuple[VisitorSession, bool, bool]:
        """
        Return the session for track_id, creating or re-assigning as needed.

        Returns:
            (session, is_new, is_reentry)
            - is_new: True if this is a brand-new visitor_id
            - is_reentry: True if matched an exited visitor (Re-ID)
        """
        if track_id in self._sessions:
            session = self._sessions[track_id]
            session.record_bbox(bbox, timestamp)
            return session, False, False

        # New track_id: attempt Re-ID
        matched = self._find_reentry(bbox, timestamp)
        if matched:
            matched.is_exited = False
            matched.exit_time = None
            matched.record_bbox(bbox, timestamp)
            self._sessions[track_id] = matched
            if matched.visitor_id in self._exited:
                del self._exited[matched.visitor_id]
            logger.debug("Re-ID: track %d → %s", track_id, matched.visitor_id)
            return matched, False, True

        # Truly new visitor
        visitor_id = self._new_visitor_id()
        session = VisitorSession(visitor_id=visitor_id, first_seen=timestamp)
        session.record_bbox(bbox, timestamp)
        self._sessions[track_id] = session
        logger.debug("New visitor: track %d → %s", track_id, visitor_id)
        return session, True, False

    def mark_exited(self, track_id: int, exit_time: datetime) -> None:
        """
        Mark a track as exited and move its session to the exited pool.

        Args:
            track_id: The ByteTrack track ID to retire.
            exit_time: UTC datetime of the exit event.
        """
        session = self._sessions.pop(track_id, None)
        if session:
            session.is_exited = True
            session.exit_time = exit_time
            self._exited[session.visitor_id] = session

    def resolve_zone(
        self, bbox: Tuple[float, float, float, float]
    ) -> Optional[str]:
        """
        Map normalized bbox centroid to a zone_id using camera zone_boundaries.

        Returns the zone_id string or None if outside all defined boundaries.
        """
        if not self.zone_boundaries:
            # Billing and billing_queue cameras cover a single zone
            if self.zones_covered:
                return self.zones_covered[0]
            return None

        cx, cy = _centroid(bbox)
        for zone_id, bounds in self.zone_boundaries.items():
            if (
                bounds["x1"] <= cx <= bounds["x2"]
                and bounds["y1"] <= cy <= bounds["y2"]
            ):
                return zone_id
        return None

    def classify_staff(self, track_id: int) -> Dict:
        """
        Run staff classification for the given track.

        Args:
            track_id: ByteTrack track identifier.

        Returns:
            Dict with 'is_staff' and 'confidence' keys.
        """
        session = self._sessions.get(track_id)
        if not session:
            return {"is_staff": False, "confidence": 0.0}
        return self._staff_classifier.classify(
            track_id=track_id,
            bbox_history=list(session.full_bbox_history),
            camera_id=self.camera_id,
            timestamps=list(session.full_ts_history),
            zone_history=session.zone_history,
            first_seen=session.first_seen,
        )

    def should_emit_dwell(
        self, session: VisitorSession, now: datetime
    ) -> bool:
        """
        Determine whether a ZONE_DWELL event should be emitted now.

        Returns True every DWELL_INTERVAL_SECONDS of continuous same-zone presence.
        """
        if session.last_dwell_emit_time is None:
            if session.zone_enter_time is None:
                return False
            elapsed = (now - session.zone_enter_time).total_seconds()
            return elapsed >= DWELL_INTERVAL_SECONDS

        elapsed = (now - session.last_dwell_emit_time).total_seconds()
        return elapsed >= DWELL_INTERVAL_SECONDS

    def get_dwell_ms(self, session: VisitorSession, now: datetime) -> int:
        """Return total milliseconds the visitor has been in the current zone."""
        if session.zone_enter_time is None:
            return 0
        return int((now - session.zone_enter_time).total_seconds() * 1000)

    def get_active_track_ids(self) -> List[int]:
        """Return a list of all currently active track IDs."""
        return list(self._sessions.keys())
