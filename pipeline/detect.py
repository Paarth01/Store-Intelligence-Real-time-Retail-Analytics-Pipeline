"""
Detection pipeline for the Store Intelligence system.

Processes a video file through YOLOv8n + ByteTrack, emits structured events
for each tracked visitor, and writes them to a JSONL file.

Usage:
    python3 pipeline/detect.py --video data/videos/clip.mp4 --camera CAM_ENTRY_01
"""

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Ensure project root is on the path
sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.emit import EventEmitter
from pipeline.tracker import VisitorTracker

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

DEFAULT_CLIP_START = "2026-04-10T12:00:00Z"
FRAME_SKIP = 3        # Process every Nth frame
TARGET_WIDTH = 640    # Resize width for YOLO inference
PERSON_CLASS = 0      # YOLO class index for 'person'
CONF_THRESHOLD = 0.4  # Minimum detection confidence


def _load_clip_start_time(video_path: Path) -> datetime:
    """
    Read the clip start time from a sidecar .time file.

    Falls back to DEFAULT_CLIP_START if the sidecar does not exist.

    Args:
        video_path: Path to the video file.

    Returns:
        UTC datetime representing the real-world start of the clip.
    """
    sidecar = video_path.with_suffix(".time")
    if sidecar.exists():
        try:
            ts_str = sidecar.read_text(encoding="utf-8").strip()
            return datetime.fromisoformat(ts_str.replace("Z", "+00:00")).astimezone(
                timezone.utc
            )
        except (ValueError, OSError) as exc:
            logger.warning(
                "Could not parse sidecar %s: %s. Using default.", sidecar, exc
            )
    return datetime.fromisoformat(DEFAULT_CLIP_START.replace("Z", "+00:00"))


def _normalize_bbox(x1, y1, x2, y2, frame_w, frame_h):
    """
    Normalise a pixel bounding box to 0-1 range.

    Args:
        x1, y1, x2, y2: Pixel coordinates.
        frame_w: Frame width in pixels.
        frame_h: Frame height in pixels.

    Returns:
        Tuple of normalised (x1, y1, x2, y2) floats.
    """
    return (
        max(0.0, min(1.0, x1 / frame_w)),
        max(0.0, min(1.0, y1 / frame_h)),
        max(0.0, min(1.0, x2 / frame_w)),
        max(0.0, min(1.0, y2 / frame_h)),
    )


def process_video(video_path: Path, camera_id: str) -> None:
    """
    Run the full detection pipeline on a single video.

    Steps:
    1. Load YOLOv8n with ByteTrack on CPU.
    2. Iterate frames (every FRAME_SKIP-th frame).
    3. Detect persons, track with ByteTrack.
    4. For each active track: resolve zone, update session state, emit events.
    5. After video ends, emit EXIT events for any still-active sessions.

    Args:
        video_path: Path to the .mp4 video file.
        camera_id: Camera identifier string.
    """
    try:
        import cv2
    except ImportError as exc:
        logger.error("opencv not available: %s", exc)
        sys.exit(1)

    try:
        from ultralytics import YOLO
    except ImportError as exc:
        logger.error("ultralytics not available: %s", exc)
        sys.exit(1)

    clip_start = _load_clip_start_time(video_path)
    logger.info("Processing %s | camera=%s | clip_start=%s", video_path, camera_id, clip_start)

    # Output path
    output_dir = Path("data/events")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{camera_id}.jsonl"

    # Load model — CPU only
    model = YOLO("yolov8n.pt")
    model.to("cpu")

    tracker = VisitorTracker(camera_id=camera_id)
    emitter = EventEmitter(camera_id=camera_id, output_path=output_path)

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        logger.error("Cannot open video: %s", video_path)
        emitter.close()
        return

    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    frame_number = 0
    processed_frames = 0
    active_track_ids_this_frame = set()

    logger.info("Video FPS=%.1f, FRAME_SKIP=%d", fps, FRAME_SKIP)

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            frame_number += 1
            if frame_number % FRAME_SKIP != 0:
                continue

            processed_frames += 1
            frame_offset_sec = frame_number / fps
            frame_ts = clip_start + timedelta(seconds=frame_offset_sec)

            # Resize frame for faster inference
            orig_h, orig_w = frame.shape[:2]
            scale = TARGET_WIDTH / orig_w
            new_w = TARGET_WIDTH
            new_h = int(orig_h * scale)
            resized = cv2.resize(frame, (new_w, new_h))

            # Run YOLOv8 with ByteTrack
            try:
                results = model.track(
                    resized,
                    persist=True,
                    classes=[PERSON_CLASS],
                    conf=CONF_THRESHOLD,
                    tracker="bytetrack.yaml",
                    device="cpu",
                    verbose=False,
                )
            except Exception as exc:
                logger.warning("YOLO inference error frame %d: %s", frame_number, exc)
                continue

            active_track_ids_this_frame = set()

            if results and results[0].boxes is not None:
                boxes = results[0].boxes
                if boxes.id is not None:
                    for i, track_id_tensor in enumerate(boxes.id):
                        track_id = int(track_id_tensor.item())
                        conf = float(boxes.conf[i].item())
                        xyxy = boxes.xyxy[i].cpu().numpy()
                        px1, py1, px2, py2 = xyxy

                        norm_bbox = _normalize_bbox(
                            float(px1), float(py1), float(px2), float(py2),
                            new_w, new_h,
                        )

                        active_track_ids_this_frame.add(track_id)
                        session, is_new, is_reentry = tracker.get_or_create_session(
                            track_id, norm_bbox, frame_ts
                        )

                        staff_result = tracker.classify_staff(track_id)
                        is_staff = staff_result["is_staff"]
                        staff_conf = staff_result["confidence"]
                        effective_conf = conf * (1 - staff_conf * 0.5)

                        # Entry/Exit camera direction detection
                        if tracker.camera_type == "entry_exit":
                            direction = session.detect_direction()
                            if is_new and direction != "EXIT":
                                # New track on entry cam = ENTRY
                                seq = session.next_seq()
                                emitter.emit_entry(
                                    session.visitor_id, frame_ts,
                                    is_staff, effective_conf, seq,
                                )
                            elif is_reentry:
                                seq = session.next_seq()
                                emitter.emit_reentry(
                                    session.visitor_id, frame_ts,
                                    is_staff, effective_conf, seq,
                                )
                        else:
                            # Floor / billing cameras
                            if is_new:
                                pass  # No ENTRY event for floor cameras

                            # Zone tracking
                            new_zone = tracker.resolve_zone(norm_bbox)
                            old_zone = session.last_zone

                            if new_zone != old_zone:
                                now = frame_ts
                                if old_zone is not None and session.zone_enter_time:
                                    dwell_ms = tracker.get_dwell_ms(session, now)
                                    seq = session.next_seq()
                                    emitter.emit_zone_exit(
                                        session.visitor_id, now, old_zone,
                                        dwell_ms, is_staff, effective_conf, seq,
                                    )

                                if new_zone is not None:
                                    session.zone_enter_time = now
                                    session.last_dwell_emit_time = None
                                    seq = session.next_seq()
                                    emitter.emit_zone_enter(
                                        session.visitor_id, now, new_zone,
                                        is_staff, effective_conf, seq,
                                    )
                                    session.zone_history.append((new_zone, now))

                                session.last_zone = new_zone

                            # Dwell tracking
                            if (
                                session.last_zone is not None
                                and tracker.should_emit_dwell(session, frame_ts)
                            ):
                                dwell_ms = tracker.get_dwell_ms(session, frame_ts)
                                seq = session.next_seq()
                                emitter.emit_zone_dwell(
                                    session.visitor_id, frame_ts, session.last_zone,
                                    dwell_ms, is_staff, effective_conf, seq,
                                )
                                session.last_dwell_emit_time = frame_ts

            # Detect lost tracks (not seen this frame) → potential EXIT
            all_active = set(tracker.get_active_track_ids())
            lost_tracks = all_active - active_track_ids_this_frame
            for lost_tid in lost_tracks:
                lost_session = tracker._sessions.get(lost_tid)
                if lost_session is None:
                    continue
                # Only emit EXIT from entry cameras
                if tracker.camera_type == "entry_exit":
                    dwell_ms = int(
                        (frame_ts - lost_session.first_seen).total_seconds() * 1000
                    )
                    seq = lost_session.next_seq()
                    staff_result = tracker.classify_staff(lost_tid)
                    emitter.emit_exit(
                        lost_session.visitor_id, frame_ts, dwell_ms,
                        staff_result["is_staff"], staff_result["confidence"], seq,
                    )
                tracker.mark_exited(lost_tid, frame_ts)

    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
    finally:
        cap.release()
        emitter.close()

    logger.info(
        "Done. Processed %d frames from %s → %s",
        processed_frames, video_path, output_path,
    )


def main() -> None:
    """Parse CLI arguments and run the detection pipeline."""
    parser = argparse.ArgumentParser(
        description="Store Intelligence — video detection pipeline"
    )
    parser.add_argument(
        "--video", required=True, type=Path,
        help="Path to the input .mp4 video file",
    )
    parser.add_argument(
        "--camera", required=True, type=str,
        help="Camera ID (e.g. CAM_ENTRY_01)",
    )
    args = parser.parse_args()

    if not args.video.exists():
        logger.error("Video file not found: %s", args.video)
        sys.exit(1)

    process_video(args.video, args.camera)


if __name__ == "__main__":
    main()
