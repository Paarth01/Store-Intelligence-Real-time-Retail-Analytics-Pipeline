"""
Ingest pipeline events into the Store Intelligence API.

Reads a JSONL file and POSTs events in batches to the /events/ingest endpoint.
Handles 429 and 503 responses with exponential backoff. A batch the API
rejects (e.g. 422 because one event is invalid) is logged, counted as
rejected, and skipped; ingestion continues with the next batch.

Usage:
    python3 pipeline/ingest_to_api.py --events data/events/all_events.jsonl

The API base URL is read from the API_BASE env var (default http://localhost:8000).
"""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import List

import httpx

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

API_BASE = os.environ.get("API_BASE", "http://localhost:8000").rstrip("/")
INGEST_URL = f"{API_BASE}/events/ingest"
BATCH_SIZE = 100
MAX_RETRIES = 5
INITIAL_BACKOFF = 1.0   # seconds
BACKOFF_MULTIPLIER = 2.0
MAX_BACKOFF = 30.0


def _post_batch(client: httpx.Client, batch: List[dict], attempt: int = 0) -> dict:
    """
    POST a batch of events to the ingest endpoint.

    Retries on 429 or 503 with exponential backoff.

    Args:
        client: httpx synchronous client.
        batch: List of event dicts to send.
        attempt: Current retry attempt (0-indexed).

    Returns:
        Parsed JSON response dict.

    Raises:
        RuntimeError: If the request fails, retries are exhausted, or the API
            returns any other error status (e.g. 422 for an invalid event).
    """
    payload = {"events": batch}
    try:
        response = client.post(INGEST_URL, json=payload, timeout=30.0)
    except httpx.RequestError as exc:
        logger.error("Request error: %s", exc)
        raise RuntimeError(f"Request failed: {exc}") from exc

    if response.status_code in (429, 503):
        if attempt >= MAX_RETRIES:
            raise RuntimeError(
                f"Max retries exceeded. Last status: {response.status_code}"
            )
        backoff = min(INITIAL_BACKOFF * (BACKOFF_MULTIPLIER ** attempt), MAX_BACKOFF)
        logger.warning(
            "Received %d — backing off %.1fs (attempt %d/%d)",
            response.status_code, backoff, attempt + 1, MAX_RETRIES,
        )
        time.sleep(backoff)
        return _post_batch(client, batch, attempt + 1)

    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text}") from exc
    return response.json()


def ingest_events(events_path: Path) -> None:
    """
    Read events from JSONL and POST them to the API in batches.

    Args:
        events_path: Path to the JSONL file containing events.
    """
    if not events_path.exists():
        logger.error("Events file not found: %s", events_path)
        sys.exit(1)

    total_events = 0
    total_accepted = 0
    total_rejected = 0
    batch: List[dict] = []

    with httpx.Client() as client, open(events_path, encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                logger.warning("Skipping malformed line %d: %s", line_num, exc)
                continue

            batch.append(event)
            total_events += 1

            if len(batch) >= BATCH_SIZE:
                try:
                    result = _post_batch(client, batch)
                    total_accepted += result.get("accepted", 0)
                    total_rejected += result.get("rejected", 0)
                except RuntimeError as exc:
                    logger.error("Batch failed: %s", exc)
                    total_rejected += len(batch)

                if total_events % 100 == 0:
                    logger.info(
                        "Progress: %d events sent | accepted=%d rejected=%d",
                        total_events, total_accepted, total_rejected,
                    )
                batch = []

        # Send remaining events
        if batch:
            try:
                result = _post_batch(client, batch)
                total_accepted += result.get("accepted", 0)
                total_rejected += result.get("rejected", 0)
            except RuntimeError as exc:
                logger.error("Final batch failed: %s", exc)
                total_rejected += len(batch)

    logger.info(
        "Ingestion complete: total=%d accepted=%d rejected=%d",
        total_events, total_accepted, total_rejected,
    )


def main() -> None:
    """Parse CLI arguments and run the ingestion."""
    parser = argparse.ArgumentParser(
        description="Ingest pipeline events into the Store Intelligence API"
    )
    parser.add_argument(
        "--events", required=True, type=Path,
        help="Path to the JSONL events file",
    )
    args = parser.parse_args()
    ingest_events(args.events)


if __name__ == "__main__":
    main()
