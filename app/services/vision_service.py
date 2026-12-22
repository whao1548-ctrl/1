"""Background camera and pose processing with a latest-result snapshot."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace

from app.services.camera_service import CameraService
from app.services.pose_service import Landmark, PoseService

log = logging.getLogger("workout.vision")


@dataclass(frozen=True)
class VisionSnapshot:
    state: str = "stopped"
    timestamp: float = 0.0
    points: dict[int, Landmark] = field(default_factory=dict)
    frame: object = None
    fps: float = 0.0
    processing_ms: float = 0.0
    error: str = ""
    width: int = 0
    height: int = 0
    capture_fps: float = 0.0
    read_ms: float = 0.0
    mode: str = ""
    dropped: int = 0


class VisionService:
    """One camera producer, one inference consumer and one pending frame."""

    def __init__(self, camera_factory, pose_factory, reconnect_attempts: int = 3):
        if reconnect_attempts < 0:
            raise ValueError("reconnect_attempts must be nonnegative")
        self._camera_factory = camera_factory
        self._pose_factory = pose_factory
        self._attempts = reconnect_attempts
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._snapshot = VisionSnapshot()
        self._jpeg_lock = threading.Lock()
        self._jpeg_cache = {}

    @classmethod
    def from_config(cls, model_path, camera=0, width=640, height=480,
                    inference_width=320, max_poses=2, pixel_format="auto", fps=30):
        return cls(lambda: CameraService(camera, width, height, fps=fps, pixel_format=pixel_format),
                   lambda: PoseService(model_path, inference_width=inference_width,
                                       max_poses=max_poses))

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop.clear()
            self._snapshot = VisionSnapshot(state="starting")
            self._thread = threading.Thread(target=self._run, name="vision", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        with self._lock:
            thread = self._thread
            self._stop.set()
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def snapshot(self, include_frame: bool = False) -> VisionSnapshot:
        with self._lock:
            snap = self._snapshot
        frame = snap.frame.copy() if include_frame and snap.frame is not None else None
        if snap.timestamp and time.monotonic() - snap.timestamp > 1.0:
            return replace(snap, state="waiting", points={}, frame=None)
        return replace(snap, points=dict(snap.points), frame=frame)

    def jpeg(self, mirror=False, exercise="waiting", reps=0, phase="IDLE"):
        """Share encoded previews among viewers of this vision session."""
        import cv2

        with self._jpeg_lock:
            with self._lock:
                snap = self._snapshot
            if snap.frame is None or time.monotonic() - snap.timestamp > 1:
                return None
            key = (snap.timestamp, exercise, reps, phase)
            cached = self._jpeg_cache.get(mirror)
            if cached and cached[0] == key:
                return cached[1]
            display = render_pose_frame(snap.frame, snap.points, mirror)
            cv2.putText(display, f"{exercise}  Reps: {reps}  {phase}",
                        (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 230, 80), 2)
            ok, jpeg = cv2.imencode(".jpg", display, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if not ok:
                return None
            data = jpeg.tobytes()
            self._jpeg_cache[mirror] = (key, data)
            return data

    def _publish(self, snapshot: VisionSnapshot):
        with self._lock:
            self._snapshot = snapshot

    def _capture(self, frames):
        import queue
        camera = None
        retries = count = dropped = 0
        rate = 0.0
        window = time.monotonic()

        def latest(item):
            nonlocal dropped
            try:
                frames.put_nowait(item)
            except queue.Full:
                try:
                    frames.get_nowait()
                    dropped += 1
                except queue.Empty:
                    pass
                frames.put_nowait(item)

        try:
            while not self._stop.is_set():
                try:
                    if camera is None:
                        camera = self._camera_factory()
                        camera.open()
                    before = time.monotonic()
                    frame = camera.read()
                    captured = time.monotonic()
                    if frame is None:
                        raise RuntimeError("Camera frame unavailable")
                except Exception as exc:
                    if camera is not None:
                        camera.close()
                        camera = None
                    if retries >= self._attempts:
                        raise RuntimeError(f"Camera recovery exhausted: {exc}") from exc
                    retries += 1
                    latest(VisionSnapshot(state="reconnecting", error=str(exc)))
                    self._stop.wait(min(retries, 3))
                    continue
                retries = 0
                count += 1
                if captured - window >= 1:
                    rate = count / (captured - window)
                    window, count = captured, 0
                h, w = getattr(frame, "shape", (0, 0))[:2]
                latest(VisionSnapshot(timestamp=captured, frame=frame, width=w, height=h,
                                      mode=getattr(camera, "mode", ""), dropped=dropped,
                                      capture_fps=rate, read_ms=(captured - before) * 1000))
        except Exception as exc:
            latest(VisionSnapshot(state="error", error=str(exc)))
        finally:
            if camera is not None:
                camera.close()

    def _run(self):
        import queue
        pose = producer = None
        frames = queue.Queue(maxsize=1)
        try:
            pose = self._pose_factory()
            pose.open()
            producer = threading.Thread(target=self._capture, args=(frames,), daemon=True,
                                        name="camera")
            producer.start()
            window = last = time.monotonic()
            fps = count = 0
            while not self._stop.is_set():
                try:
                    item = frames.get(timeout=0.2)
                except queue.Empty:
                    if time.monotonic() - last > 10:
                        raise RuntimeError("摄像头连续 10 秒没有返回画面")
                    continue
                last = time.monotonic()
                if item.frame is None:
                    self._publish(item)
                    if item.state == "error":
                        break
                    continue
                state, points = pose.detect(item.frame, int(item.timestamp * 1000))
                now = time.monotonic()
                count += 1
                if now - window >= 1:
                    fps = count / (now - window)
                    window, count = now, 0
                self._publish(replace(item, state=state, points=points, fps=fps,
                                      processing_ms=(now - last) * 1000))
        except Exception as exc:
            log.exception("Vision processing stopped")
            self._publish(VisionSnapshot(state="error", error=str(exc)))
        finally:
            self._stop.set()
            if pose is not None:
                try:
                    pose.close()
                except Exception:
                    log.exception("Detector cleanup failed")
            if producer is not None and producer.is_alive():
                producer.join()
            with self._lock:
                if self._snapshot.state != "error":
                    self._snapshot = VisionSnapshot(state="stopped")


def draw_skeleton(frame, points: dict[int, Landmark]):
    """Draw visible pose connections on a BGR frame."""
    import cv2

    height, width = frame.shape[:2]
    links = ((11, 12), (11, 13), (13, 15), (12, 14), (14, 16),
             (11, 23), (12, 24), (23, 24), (23, 25), (25, 27),
             (24, 26), (26, 28), (27, 31), (28, 32))

    def pixel(point):
        return int(point.x * width), int(point.y * height)

    for a, b in links:
        if a in points and b in points:
            cv2.line(frame, pixel(points[a]), pixel(points[b]), (255, 190, 40), 2)
    for point in points.values():
        cv2.circle(frame, pixel(point), 3, (0, 230, 80), -1)



def render_pose_frame(frame, points: dict[int, Landmark], mirror: bool = False):
    """Render a display copy without changing recognition coordinates."""
    import cv2

    if mirror:
        height, width = frame.shape[:2]
        display = cv2.flip(frame, 1)
        offset = (width - 1) / width
        display_points = {
            index: replace(point, x=offset - point.x)
            for index, point in points.items()
        }
    else:
        display = frame.copy()
        display_points = points
    draw_skeleton(display, display_points)
    return display

def main():
    import argparse
    import cv2
    from app.services.motion import MotionAnalyzer
    from dataclasses import asdict
    import json

    parser = argparse.ArgumentParser(description="Preview camera and pose tracking")
    parser.add_argument("--model", default="pose_landmarker_lite.task")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--features-file", help="Write features without images for offline annotation")
    parser.add_argument("--pixel-format", choices=("auto", "MJPG", "YUYV"), default="auto")
    parser.add_argument("--metrics-file", help="Append periodic diagnostics as CSV")
    parser.add_argument("--infer-width", type=int, default=320,
                        help="Pose input width, 0 uses the full frame")
    parser.add_argument("--max-poses", type=int, choices=(1, 2), default=2,
                        help="Maximum people detected, 1 cannot flag multiple people")
    parser.add_argument("--mirror", action="store_true", help="Mirror the preview only")
    parser.add_argument("--headless", action="store_true", help="Run without a preview window")
    parser.add_argument("--seconds", type=float, default=0, help="Stop after this many seconds; 0 runs until interrupted")
    args = parser.parse_args()
    if args.seconds < 0 or args.width <= 0 or args.height <= 0 or args.camera < 0 or args.infer_width < 0:
        parser.error("Invalid camera, size or duration")
    service = VisionService.from_config(args.model, args.camera, args.width, args.height,
                                        args.infer_width, args.max_poses, args.pixel_format)
    analyzer = MotionAnalyzer()
    features = open(args.features_file, "x", encoding="utf-8") if args.features_file else None
    count_result = None
    recognition = None
    last_timestamp = None
    received_frame = False
    started = time.monotonic()
    last_report = started
    metrics = None
    if args.metrics_file:
        import csv
        from pathlib import Path
        exists = Path(args.metrics_file).is_file() and Path(args.metrics_file).stat().st_size > 0
        metrics = open(args.metrics_file, "a", newline="", encoding="utf-8")
        writer = csv.writer(metrics)
        if not exists:
            writer.writerow(["elapsed_seconds", "state", "exercise", "fps", "processing_ms", "capture_fps", "read_ms", "mode", "dropped"])
    service.start()
    try:
        while True:
            snap = service.snapshot(include_frame=not args.headless)
            if snap.state == "error":
                raise RuntimeError(snap.error)
            if (snap.timestamp, snap.state) != last_timestamp:
                last_timestamp = (snap.timestamp, snap.state)
                if snap.timestamp:
                    received_frame = True
                recognition, count_result, _ = analyzer.update(snap)
                if features:
                    features.write(json.dumps(dict(timestamp=snap.timestamp, state=snap.state,
                        features=asdict(recognition.features) if recognition.features else None,
                        label=None, predicted=recognition.exercise)) + "\n")
            if snap.frame is not None and not args.headless:
                display = render_pose_frame(snap.frame, snap.points, args.mirror)
                cv2.putText(display, f"{snap.state}  {snap.fps:.1f} FPS  {snap.processing_ms:.0f} ms",
                            (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 230, 80), 2)
                label = recognition.exercise if recognition and recognition.exercise else "waiting"
                cv2.putText(display, f"Exercise: {label}", (12, 54),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 230, 80), 2)
                phase = count_result.phase if count_result else "IDLE"
                reps = count_result.reps if count_result else 0
                cv2.putText(display, f"Reps: {reps}  Phase: {phase}", (12, 80),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 230, 80), 2)
                cv2.imshow("Pose preview", display)
            now = time.monotonic()
            if now - last_report >= 1:
                label = recognition.exercise if recognition and recognition.exercise else "waiting"
                phase = count_result.phase if count_result else "IDLE"
                reps = count_result.reps if count_result else 0
                if args.headless:
                    print(f"state={snap.state} exercise={label} reps={reps} phase={phase} fps={snap.fps:.1f} processing_ms={snap.processing_ms:.1f}", flush=True)
                if metrics:
                    writer.writerow([round(now - started, 2), snap.state, label,
                                     round(snap.fps, 2), round(snap.processing_ms, 2),
                                     round(snap.capture_fps, 2), round(snap.read_ms, 2), snap.mode, snap.dropped])
                    metrics.flush()
                last_report = now
            if args.seconds and now - started >= args.seconds:
                break
            if not args.headless and cv2.waitKey(20) & 0xFF in (ord("q"), 27):
                break
            time.sleep(0.01)
    finally:
        if features:
            features.close()
        if metrics:
            metrics.close()
        if not service.stop():
            log.warning("Camera worker is still stopping")
        if not args.headless:
            cv2.destroyAllWindows()
    if not received_frame:
        raise RuntimeError("No camera frames received. Check camera availability and OS permissions.")


if __name__ == "__main__":
    main()
