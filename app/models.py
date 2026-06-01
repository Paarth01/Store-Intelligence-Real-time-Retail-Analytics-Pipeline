"""
Pydantic models for the Store Intelligence API.

Defines request/response schemas for all endpoints.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# Event ingestion
# ---------------------------------------------------------------------------

class EventMetadata(BaseModel):
    """Nested metadata block within an event."""

    queue_depth: Optional[int] = None
    sku_zone: Optional[str] = None
    session_seq: int = 0


VALID_EVENT_TYPES = {
    "ENTRY", "EXIT", "ZONE_ENTER", "ZONE_EXIT", "ZONE_DWELL",
    "BILLING_QUEUE_JOIN", "BILLING_QUEUE_ABANDON", "REENTRY",
}


class EventIn(BaseModel):
    """Inbound event schema — must match the pipeline emit schema exactly."""

    event_id: str = Field(..., description="UUID v4 string")
    store_id: str = Field(..., min_length=1)
    camera_id: str = Field(..., min_length=1)
    visitor_id: str = Field(..., min_length=1)
    event_type: str
    timestamp: str = Field(..., description="ISO-8601 UTC timestamp")
    zone_id: Optional[str] = None
    dwell_ms: int = Field(default=0, ge=0)
    is_staff: bool = False
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    metadata: EventMetadata = Field(default_factory=EventMetadata)

    @field_validator("event_type")
    @classmethod
    def validate_event_type(cls, v: str) -> str:
        """Ensure event_type is one of the known catalogue values."""
        if v not in VALID_EVENT_TYPES:
            raise ValueError(f"Unknown event_type '{v}'. Valid: {VALID_EVENT_TYPES}")
        return v

    @field_validator("event_id")
    @classmethod
    def validate_uuid(cls, v: str) -> str:
        """Ensure event_id is a valid UUID string."""
        try:
            UUID(v)
        except ValueError:
            raise ValueError(f"event_id '{v}' is not a valid UUID.")
        return v

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(cls, v: str) -> str:
        """Ensure timestamp is parseable ISO-8601."""
        try:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"timestamp '{v}' is not valid ISO-8601.")
        return v


class IngestRequest(BaseModel):
    """Batch ingest request — up to 500 events per call."""

    events: List[EventIn] = Field(..., max_length=500)


class IngestError(BaseModel):
    """Details about a single rejected event during ingestion."""

    index: int
    event_id: Optional[str] = None
    reason: str


class IngestResponse(BaseModel):
    """Response from the batch ingest endpoint."""

    accepted: int
    rejected: int
    errors: List[IngestError] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

class MetricsResponse(BaseModel):
    """Store-level analytics metrics for a given date."""

    store_id: str
    date: str
    unique_visitors: int
    conversion_rate: float
    converted_visitors: int
    avg_dwell_per_zone: Dict[str, float]
    current_queue_depth: int
    abandonment_rate: float
    total_gmv: float
    transactions: int


# ---------------------------------------------------------------------------
# Funnel
# ---------------------------------------------------------------------------

class FunnelStage(BaseModel):
    """Single stage in the conversion funnel."""

    stage: str
    visitors: int
    drop_off_pct: float


class FunnelResponse(BaseModel):
    """Full funnel breakdown for a given date."""

    store_id: str
    date: str
    stages: List[FunnelStage]
    session_unit: bool = True


# ---------------------------------------------------------------------------
# Heatmap
# ---------------------------------------------------------------------------

class ZoneHeatmapEntry(BaseModel):
    """Heatmap data for a single store zone."""

    zone_id: str
    visit_count: int
    avg_dwell_ms: float
    normalized_score: float = Field(..., ge=0.0, le=100.0)
    data_confidence: str  # "HIGH" or "LOW"


class HeatmapResponse(BaseModel):
    """Zone-level heatmap for the store."""

    store_id: str
    zones: List[ZoneHeatmapEntry]


# ---------------------------------------------------------------------------
# Anomalies
# ---------------------------------------------------------------------------

class AnomalyItem(BaseModel):
    """A single detected operational anomaly."""

    anomaly_id: str
    type: str
    severity: str
    description: str
    suggested_action: str
    detected_at: str
    zone_id: Optional[str] = None


class AnomalyResponse(BaseModel):
    """List of active anomalies for the store."""

    anomalies: List[AnomalyItem]


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

class StoreHealth(BaseModel):
    """Health status for a single store's data feed."""

    last_event_timestamp: Optional[str]
    event_count_today: int
    feed_status: str  # LIVE | STALE | NO_DATA


class HealthResponse(BaseModel):
    """API-wide health check response."""

    status: str  # ok | degraded
    timestamp: str
    database: str  # connected | unavailable
    stores: Dict[str, StoreHealth]
