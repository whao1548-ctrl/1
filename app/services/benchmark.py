"""Short local camera comparison. Do not publish frames or write training history."""
from statistics import median
import time

from app.services.motion import MotionAnalyzer


def measure(vision, stop, duration=12, warmup=2):
    start = time.monotonic()
    window = None
    last = None
    times, reads, rates = [], [], []
    valid = people = 0
    analyzer = MotionAnalyzer()
    vision.start()
    while not stop.wait(.008):
        snap = vision.snapshot()
        if snap.state == "error":
            raise RuntimeError(snap.error)
        now = time.monotonic()
        if window is None and now - start > 15:
            raise RuntimeError("未收到摄像头画面")
        if window is not None and now - window >= duration:
            break
        if not snap.timestamp or snap.timestamp == last or snap.state == "waiting":
            continue
        last = snap.timestamp
        if window is None:
            window = now + warmup
        recognition, _, _ = analyzer.update(snap)
        if now >= window:
            times.append(snap.processing_ms)
            reads.append(snap.read_ms)
            rates.append(snap.capture_fps)
            valid += int(bool(recognition.exercise))
            people += int(snap.state == "tracking")
    if stop.is_set():
        return None
    if not times:
        raise RuntimeError("采样期间没有有效画面")
    return dict(mode=snap.mode, capture=round(median(rates), 1), fps=round(len(times)/duration, 1),
                valid=round(valid/duration, 1), tracking=round(100*people/len(times)),
                read=round(median(reads), 1), median=round(median(times), 1),
                p95=round(sorted(times)[int(.95*(len(times)-1))], 1))
