"""
Staff classifier for the Store Intelligence pipeline.

Uses heuristic rules to classify whether a tracked person is a staff member.
All rules are combined with majority vote.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def _centroid(bbox: Tuple[float, float, float, float]) -> Tuple[float, float]:
    """Return the (cx, cy) centroid of a normalized bounding box (x1,y1,x2,y2)."""
    x1, y1, x2, y2 = bbox
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def _euclidean(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """Return Euclidean distance between two 2D points."""
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


class StaffClassifier:
    """
    Heuristic staff classifier.

    Applies four rules with majority vote:
    1. Zone frequency — 3+ distinct zones in 10 minutes → staff signal
    2. Duration — continuous presence > 45 minutes → staff signal
    3. Entry pattern — appeared before 12:30 → staff signal
    4. Movement speed — average centroid speed > 0.4 norm units/sec → staff signal
    """

    ZONE_FREQ_THRESHOLD = 3
    ZONE_FREQ_WINDOW_MINUTES = 10
    DURATION_THRESHOLD_MINUTES = 45
    STAFF_ENTRY_HOUR = 12
    STAFF_ENTRY_MINUTE = 30
    SPEED_THRESHOLD = 0.4  # normalized units per second

    def classify(
        self,
        track_id: int,
        bbox_history: List[Tuple[float, float, float, float]],
        camera_id: str,
        timestamps: List[datetime],
        zone_history: Optional[List[Tuple[str, datetime]]] = None,
        first_seen: Optional[datetime] = None,
    ) -> Dict:
        """
        Classify whether a tracked person is staff.

        Args:
            track_id: ByteTrack track identifier.
            bbox_history: List of normalized (x1,y1,x2,y2) bounding boxes.
            camera_id: Camera this track was observed on.
            timestamps: Corresponding datetime for each bbox in bbox_history.
            zone_history: Optional list of (zone_id, timestamp) tuples.
            first_seen: Datetime when this track was first detected.

        Returns:
            Dict with keys 'is_staff' (bool) and 'confidence' (float 0-1).
        """
        # Rule 1: Zone frequency (decisive — 3+ zones in 10 min is very strong)
        zone_freq = self._rule_zone_frequency(zone_history or [])

        # Rules 2-4: supporting evidence
        duration  = self._rule_duration(first_seen, timestamps)
        early     = self._rule_early_entry(first_seen)
        speed     = self._rule_movement_speed(bbox_history, timestamps)

        votes = [zone_freq, duration, early, speed]
        staff_votes = sum(1 for v in votes if v)
        total_votes = len(votes)

        # Zone frequency alone is sufficient; otherwise require majority
        is_staff = zone_freq or (staff_votes > total_votes / 2)
        confidence = staff_votes / total_votes if total_votes > 0 else 0.0

        logger.debug(
            "Staff classification track=%d votes=%s is_staff=%s confidence=%.2f",
            track_id, votes, is_staff, confidence,
        )
        return {"is_staff": is_staff, "confidence": round(confidence, 3)}

    def _rule_zone_frequency(
        self, zone_history: List[Tuple[str, datetime]]
    ) -> bool:
        """Rule 1: 3+ distinct zones within 10 minutes → staff."""
        if len(zone_history) < self.ZONE_FREQ_THRESHOLD:
            return False
        # Check any 10-minute window in the history
        for i, (_, start_ts) in enumerate(zone_history):
            window_end = start_ts + timedelta(minutes=self.ZONE_FREQ_WINDOW_MINUTES)
            zones_in_window = {
                zone for zone, ts in zone_history[i:]
                if ts <= window_end and zone is not None
            }
            if len(zones_in_window) >= self.ZONE_FREQ_THRESHOLD:
                return True
        return False

    def _rule_duration(
        self,
        first_seen: Optional[datetime],
        timestamps: List[datetime],
    ) -> bool:
        """Rule 2: Continuously present > 45 minutes → staff."""
        if first_seen is None or not timestamps:
            return False
        last_seen = max(timestamps)
        duration_minutes = (last_seen - first_seen).total_seconds() / 60.0
        return duration_minutes > self.DURATION_THRESHOLD_MINUTES

    def _rule_early_entry(self, first_seen: Optional[datetime]) -> bool:
        """Rule 3: First seen before 12:30 (before store gets busy) → staff."""
        if first_seen is None:
            return False
        return (
            first_seen.hour < self.STAFF_ENTRY_HOUR
            or (
                first_seen.hour == self.STAFF_ENTRY_HOUR
                and first_seen.minute < self.STAFF_ENTRY_MINUTE
            )
        )

    def _rule_movement_speed(
        self,
        bbox_history: List[Tuple[float, float, float, float]],
        timestamps: List[datetime],
    ) -> bool:
        """Rule 4: Average centroid speed > 0.4 norm units/sec → staff."""
        if len(bbox_history) < 2 or len(timestamps) < 2:
            return False

        total_dist = 0.0
        total_time = 0.0

        for i in range(1, min(len(bbox_history), len(timestamps))):
            c1 = _centroid(bbox_history[i - 1])
            c2 = _centroid(bbox_history[i])
            dist = _euclidean(c1, c2)
            dt = (timestamps[i] - timestamps[i - 1]).total_seconds()
            if dt > 0:
                total_dist += dist
                total_time += dt

        if total_time == 0:
            return False

        avg_speed = total_dist / total_time
        return avg_speed > self.SPEED_THRESHOLD
