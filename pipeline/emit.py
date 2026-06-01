"""
Event emitter for the Store Intelligence pipeline.

Produces structured events from tracker state and writes them to JSONL.
"""

import csv
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

STORE_ID = "ST1008"
CONVERSION_WINDOW_MINUTES = 5

# Zone to sku_zone mapping from store_layout.json
ZONE_SKU_MAP = {
    "ENTRY_EXIT": None,
    "SKIN": "MOISTURISER",
    "MAKEUP": "FOUNDATION",
    "BATH_AND_BODY": "BODY_WASH",
    "PERSONAL_CARE": "HAIR_CARE",
    "BILLING": None,
}


def _load_pos_transactions(csv_path: Path) -> List[Dict]:
    """
    Load POS transactions from CSV for billing abandon detection.

    Returns list of dicts with 'order_date' and 'order_time' keys.
    """
    if not csv_path.exists():
        logger.warning("POS CSV not found at %s", csv_path)
        return []

    transactions = []
    try:
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                transactions.append({
                    "order_date": row.get("order_date", ""),
                    "order_time": row.get("order_time", ""),
                    "store_id": row.get("store_id", ""),
                })
    except Exception as exc:
        logger.error("Error loading POS CSV: %s", exc)
    return transactions


class EventEmitter:
    """
    Produces visitor event dicts matching the event schema.

    Handles queue depth tracking and POS correlation for billing abandon detection.
    """

    def __init__(self, camera_id: str, output_path: Path):
        """
        Initialize the emitter.

        Args:
            camera_id: The camera ID string (e.g. 'CAM_ENTRY_01').
            output_path: Path to the JSONL output file.
        """
        self.camera_id = camera_id
        self.output_path = output_path
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(str(self.output_path), "w", encoding="utf-8")

        # track_id → (join_timestamp) for billing abandon detection
        self._billing_join_times: Dict[str, datetime] = {}

        # Current active tracks in BILLING zone
        self._billing_active: Dict[str, datetime] = {}  # visitor_id → enter_time

        # Load POS transactions for abandon detection
        pos_path = Path("data/pos_transactions.csv")
        self._pos_transactions = _load_pos_transactions(pos_path)

    def _queue_depth(self) -> int:
        """Return the current count of unique tracks in the BILLING zone."""
        return len(self._billing_active)

    def _has_pos_within_window(
        self, billing_exit_ts: datetime, store_id: str
    ) -> bool:
        """
        Check whether any POS transaction exists within the conversion window.

        Returns True if a transaction is found within CONVERSION_WINDOW_MINUTES
        after billing_exit_ts, meaning the visitor is NOT abandoned.
        """
        window_end = billing_exit_ts + timedelta(minutes=CONVERSION_WINDOW_MINUTES)
        for tx in self._pos_transactions:
            if tx.get("store_id", "").strip() != store_id:
                continue
            try:
                order_date = tx["order_date"].strip()  # DD-MM-YYYY
                order_time = tx["order_time"].strip()   # HH:MM:SS
                day, month, year = order_date.split("-")
                tx_dt = datetime.strptime(
                    f"{year}-{month}-{day} {order_time}", "%Y-%m-%d %H:%M:%S"
                ).replace(tzinfo=timezone.utc)
                if billing_exit_ts <= tx_dt <= window_end:
                    return True
            except (ValueError, KeyError):
                continue
        return False

    def _make_event(
        self,
        visitor_id: str,
        event_type: str,
        timestamp: datetime,
        zone_id: Optional[str],
        dwell_ms: int,
        is_staff: bool,
        confidence: float,
        session_seq: int,
        queue_depth: Optional[int] = None,
    ) -> Dict:
        """
        Build a complete event dict matching the schema.

        Args:
            visitor_id: Unique visitor identifier string.
            event_type: One of the event catalogue types.
            timestamp: UTC datetime of the event.
            zone_id: Zone where the event occurred, or None.
            dwell_ms: Milliseconds spent in zone.
            is_staff: Whether this visitor is classified as staff.
            confidence: Detection confidence 0-1.
            session_seq: Sequential index within the visitor session.
            queue_depth: Current billing queue depth (only for billing events).

        Returns:
            Dict representing the full event.
        """
        sku_zone = ZONE_SKU_MAP.get(zone_id) if zone_id else None
        q = queue_depth if zone_id == "BILLING" else None
        return {
            "event_id": str(uuid.uuid4()),
            "store_id": STORE_ID,
            "camera_id": self.camera_id,
            "visitor_id": visitor_id,
            "event_type": event_type,
            "timestamp": timestamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "zone_id": zone_id,
            "dwell_ms": dwell_ms,
            "is_staff": is_staff,
            "confidence": round(confidence, 4),
            "metadata": {
                "queue_depth": q,
                "sku_zone": sku_zone,
                "session_seq": session_seq,
            },
        }

    def emit(self, event: Dict) -> None:
        """Write an event dict as a JSONL line to the output file."""
        self._file.write(json.dumps(event) + "\n")
        self._file.flush()

    def emit_entry(
        self,
        visitor_id: str,
        timestamp: datetime,
        is_staff: bool,
        confidence: float,
        session_seq: int,
    ) -> Dict:
        """Emit an ENTRY event for a visitor crossing the entry threshold inbound."""
        event = self._make_event(
            visitor_id, "ENTRY", timestamp, "ENTRY_EXIT",
            0, is_staff, confidence, session_seq,
        )
        self.emit(event)
        return event

    def emit_exit(
        self,
        visitor_id: str,
        timestamp: datetime,
        dwell_ms: int,
        is_staff: bool,
        confidence: float,
        session_seq: int,
    ) -> Dict:
        """Emit an EXIT event for a visitor crossing the entry threshold outbound."""
        event = self._make_event(
            visitor_id, "EXIT", timestamp, "ENTRY_EXIT",
            dwell_ms, is_staff, confidence, session_seq,
        )
        self.emit(event)
        return event

    def emit_reentry(
        self,
        visitor_id: str,
        timestamp: datetime,
        is_staff: bool,
        confidence: float,
        session_seq: int,
    ) -> Dict:
        """Emit a REENTRY event for a visitor re-entering after a prior EXIT."""
        event = self._make_event(
            visitor_id, "REENTRY", timestamp, "ENTRY_EXIT",
            0, is_staff, confidence, session_seq,
        )
        self.emit(event)
        return event

    def emit_zone_enter(
        self,
        visitor_id: str,
        timestamp: datetime,
        zone_id: str,
        is_staff: bool,
        confidence: float,
        session_seq: int,
    ) -> Dict:
        """Emit a ZONE_ENTER event when a visitor enters a named zone."""
        if zone_id == "BILLING":
            self._billing_active[visitor_id] = timestamp

        queue = self._queue_depth() if zone_id == "BILLING" else None

        if zone_id == "BILLING" and self._queue_depth() > 1:
            # Visitor joins an already-occupied billing queue
            event = self._make_event(
                visitor_id, "BILLING_QUEUE_JOIN", timestamp, zone_id,
                0, is_staff, confidence, session_seq, queue_depth=queue,
            )
            self._billing_join_times[visitor_id] = timestamp
            self.emit(event)
        else:
            event = self._make_event(
                visitor_id, "ZONE_ENTER", timestamp, zone_id,
                0, is_staff, confidence, session_seq, queue_depth=queue,
            )
            self.emit(event)
        return event

    def emit_zone_exit(
        self,
        visitor_id: str,
        timestamp: datetime,
        zone_id: str,
        dwell_ms: int,
        is_staff: bool,
        confidence: float,
        session_seq: int,
    ) -> Dict:
        """Emit a ZONE_EXIT event and, if billing, check for abandon."""
        if zone_id == "BILLING" and visitor_id in self._billing_active:
            del self._billing_active[visitor_id]
            # Check for abandon
            join_time = self._billing_join_times.pop(visitor_id, None)
            if join_time is not None:
                if not self._has_pos_within_window(timestamp, STORE_ID):
                    abandon_event = self._make_event(
                        visitor_id, "BILLING_QUEUE_ABANDON", timestamp,
                        zone_id, dwell_ms, is_staff, confidence, session_seq,
                    )
                    self.emit(abandon_event)

        event = self._make_event(
            visitor_id, "ZONE_EXIT", timestamp, zone_id,
            dwell_ms, is_staff, confidence, session_seq,
        )
        self.emit(event)
        return event

    def emit_zone_dwell(
        self,
        visitor_id: str,
        timestamp: datetime,
        zone_id: str,
        dwell_ms: int,
        is_staff: bool,
        confidence: float,
        session_seq: int,
    ) -> Dict:
        """Emit a ZONE_DWELL event every 30 seconds of continuous presence."""
        queue = self._queue_depth() if zone_id == "BILLING" else None
        event = self._make_event(
            visitor_id, "ZONE_DWELL", timestamp, zone_id,
            dwell_ms, is_staff, confidence, session_seq, queue_depth=queue,
        )
        self.emit(event)
        return event

    def close(self) -> None:
        """Close the JSONL output file."""
        try:
            self._file.close()
        except Exception as exc:
            logger.warning("Error closing emitter file: %s", exc)
