#!/bin/bash
# Process all videos in data/videos/ through the detection pipeline.
# Output events to data/events/, then ingest into the API.

set -e

API_BASE="${API_BASE:-http://localhost:8000}"

echo "=== Store Intelligence Pipeline ==="
echo "Starting at $(date -u +%Y-%m-%dT%H:%M:%SZ)"

mkdir -p data/events

CAMERAS=("CAM_ENTRY_01" "CAM_FLOOR_01" "CAM_FLOOR_02" "CAM_BILLING_01" "CAM_BILLING_02")
VIDEOS=($(ls data/videos/*.mp4 2>/dev/null | sort))

if [ ${#VIDEOS[@]} -eq 0 ]; then
  echo "WARNING: No .mp4 files found in data/videos/"
  echo "Please copy your video files to data/videos/ before running this script."
  exit 1
fi

echo "Found ${#VIDEOS[@]} video(s) to process."

for i in "${!VIDEOS[@]}"; do
  VIDEO="${VIDEOS[$i]}"
  # Assign camera in order; if more videos than cameras, cycle through cameras
  CAM_IDX=$((i % ${#CAMERAS[@]}))
  CAMERA="${CAMERAS[$CAM_IDX]}"
  echo ""
  echo "--- Processing video $((i+1))/${#VIDEOS[@]} ---"
  echo "  Video:  $VIDEO"
  echo "  Camera: $CAMERA"
  python3 pipeline/detect.py --video "$VIDEO" --camera "$CAMERA"
done

echo ""
echo "--- Merging event files ---"
# Merge all per-camera JSONL files
cat data/events/CAM_*.jsonl 2>/dev/null > data/events/all_events.jsonl || true

TOTAL_LINES=$(wc -l < data/events/all_events.jsonl 2>/dev/null || echo 0)
echo "Total events generated: $TOTAL_LINES"

echo ""
echo "--- Ingesting events into API ---"
echo "Waiting for API to be ready..."

# Wait up to 30s for the API to be healthy
MAX_WAIT=30
WAITED=0
until curl -sf "$API_BASE/health" > /dev/null 2>&1; do
  if [ $WAITED -ge $MAX_WAIT ]; then
    echo "ERROR: API not ready at $API_BASE after ${MAX_WAIT}s. Is docker compose up?"
    exit 1
  fi
  sleep 2
  WAITED=$((WAITED + 2))
done

echo "API is ready. Ingesting..."
python3 pipeline/ingest_to_api.py --events data/events/all_events.jsonl

echo ""
echo "=== Pipeline complete ==="
echo "Dashboard available at: http://localhost:8000/dashboard"
echo "Health check:           curl http://localhost:8000/health"
echo "Metrics:                curl http://localhost:8000/stores/ST1008/metrics"
