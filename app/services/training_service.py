"""One camera owner per process, asynchronous saving and orderly shutdown."""
import logging
import sqlite3
import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from statistics import median

from app.exercise_rules import COUNTER_RULES
from app.models.training_repository import utc_now
from app.services.motion import MotionAnalyzer
from app.services.speech_service import SpeechService

log = logging.getLogger("workout.training")


class TrainingService:
    def __init__(self, repository, vision_factory):
        self.repository = repository
        self.vision_factory = vision_factory
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = self.vision = None
        self._status = {"state": "stopped", "owner": None}

    def status(self):
        with self._lock:
            return dict(self._status)

    def forget(self, run_id):
        with self._lock:
            if self._status.get("run_id") == run_id and self._status["state"] in ("stopped", "error"):
                self._status = {"state": "stopped", "owner": None}

    def preview(self, owner, run_id):
        with self._lock:
            if (self._status["owner"] == owner and self._status.get("run_id") == run_id
                    and self._status["state"] == "running"):
                return self.vision, dict(self._status)
            return None, {}

    def _publish(self, **values):
        with self._lock:
            if self._stop.is_set() and values.get("state") in ("running", "starting"):
                values["state"] = "stopping"
            self._status.update(values)

    def start(self, settings, owner, exercise):
        if exercise not in COUNTER_RULES:
            raise ValueError("请选择一个训练动作")
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            if self.vision is not None:
                if not self.vision.stop(timeout=0):
                    return False
                self.vision = None
            run_id = self.repository.start(owner, exercise)
            self._stop.clear()
            self._status = dict(state="starting", owner=owner, run_id=run_id, exercise=exercise,
                                phase="IDLE", reps={exercise: 0}, feedback=[], saving=False)
            self._thread = threading.Thread(target=self._run, args=(run_id, dict(settings), exercise),
                                            name="training", daemon=True)
            self._thread.start()
            return True

    def request_stop(self, owner=None, testing=None, run_id=None):
        with self._lock:
            if run_id is not None and self._status.get("run_id") != run_id:
                return False
            if testing is not None and testing != ("results" in self._status):
                return False
            if owner is not None and self._status["owner"] != owner:
                return False
            if not self._thread or not self._thread.is_alive():
                return False
            self._stop.set()
            if self._status["state"] not in ("stopped", "error"):
                self._status["state"] = "stopping"
            return True

    def stop(self, timeout=10):
        self.request_stop()
        thread = self._thread
        if thread:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def _write(self, *batch):
        for attempt in range(3):
            try:
                self.repository.save_batch(*batch)
                return
            except sqlite3.OperationalError:
                if attempt == 2:
                    raise
                time.sleep(0.15 * (attempt + 1))

    def _run(self, run_id, settings, exercise):
        vision = speech = None
        samples, pending = [], deque()
        times = deque(maxlen=1800)
        reasons = Counter()
        writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="training-save")
        error = ""
        window = started = time.monotonic()
        last_key = None
        last_sample = float("-inf")
        ordinal = valid_frames = total_valid = total_frames = 0
        valid_fps = 0.0

        def submit(rep=None, feedback=()):
            nonlocal samples, ordinal
            ordinal += 1
            pending.append(writer.submit(self._write, run_id, ordinal, samples, rep, feedback))
            samples = []

        try:
            analyzer = MotionAnalyzer(settings.get("standards"), settings.get("feedback_level", "normal"),
                                      target=exercise)
            vision = self.vision_factory(settings)
            with self._lock:
                self.vision = vision
            speech = SpeechService(enabled=bool(settings.get("voice", False)))
            speech.start()
            speech.speak("训练开始", 1)
            vision.start()
            while not self._stop.wait(0.008):
                while pending and (pending[0].done() or len(pending) >= 8):
                    pending.popleft().result()
                snap = vision.snapshot()
                if snap.state == "error":
                    raise RuntimeError(snap.error)
                key = snap.timestamp, snap.state
                if key == last_key:
                    continue
                last_key = key
                r, count, form = analyzer.update(snap)
                if not snap.timestamp or snap.state == "waiting":
                    self._publish(state="starting", tracking=snap.state, reason="",
                                  phase="IDLE", fps=0, valid_fps=0, capture_fps=0, angles={}, live_cue="")
                    reasons[snap.state] += 1
                    continue
                total_frames += 1
                times.append(snap.processing_ms)
                if r.exercise:
                    valid_frames += 1
                    total_valid += 1
                if not r.exercise or r.reason in ("采样间隔过长", "检测侧发生变化"):
                    reasons[r.reason] += 1
                now = time.monotonic()
                if now - window >= 1:
                    valid_fps = valid_frames / (now - window)
                    window, valid_frames = now, 0
                if snap.timestamp - last_sample >= 0.25:
                    metrics = asdict(r.features) if r.features else {}
                    metrics.update(reason=r.reason, fps=snap.fps, capture_fps=snap.capture_fps,
                                   valid_fps=valid_fps, processing_ms=snap.processing_ms,
                                   read_ms=snap.read_ms, dropped=snap.dropped)
                    samples.append((snap.timestamp - started, r.exercise, count.phase, metrics))
                    last_sample = snap.timestamp
                values = dict(state="running", tracking=snap.state, reason=r.reason,
                              phase=count.phase, reps=dict(analyzer.counter.totals),
                              mode=snap.mode, fps=snap.fps, capture_fps=snap.capture_fps,
                              valid_fps=valid_fps, processing_ms=snap.processing_ms,
                              read_ms=snap.read_ms, dropped=snap.dropped)
                features = r.features
                values["angles"] = ({key: round(getattr(features, key)) for key in ("knee", "elbow", "hip", "neck_angle")
                                     if getattr(features, key) is not None} if features else {})
                cue = analyzer.live_cue(r, count.phase)
                values["live_cue"] = cue
                if cue:
                    speech.speak(cue, 2)
                if form:
                    details = asdict(form)
                    details.update(side=r.features.side, outcome=form.failure or "valid")
                    submit((r.exercise, form.score, details, count.completed, utc_now()),
                           [(r.exercise, text) for text in form.feedback])
                    if form.feedback:
                        speech.speak(form.feedback[0], 2)
                    values.update(score=form.score, score_exercise=r.exercise, last_valid=count.completed,
                                  feedback=list(form.feedback), event=ordinal)
                elif len(samples) >= 20:
                    submit()
                self._publish(saving=bool(pending or samples), **values)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            log.exception("Training session failed")
        finally:
            self._publish(state="stopping", saving=True)
            if samples:
                submit()
            try:
                if speech:
                    speech.stop()
                if vision and not vision.stop():
                    error = error or "摄像头仍在关闭，请稍后重试"
                else:
                    with self._lock:
                        self.vision = None
            except Exception as exc:
                log.exception("Cleanup failed")
                error = error or str(exc)
            writer.shutdown(wait=True)
            try:
                for task in pending:
                    task.result()
            except Exception:
                log.exception("Saving failed")
                error = "部分训练数据保存失败，请检查剩余空间和日志"
            summary = dict(exercise=exercise, frames=total_frames, valid_frames=total_valid, reasons=dict(reasons),
                           elapsed=round(time.monotonic() - started, 1),
                           infer_width=settings.get("infer_width", 320), mode=self.status().get("mode", ""))
            if times:
                summary.update(median_ms=round(median(times), 1),
                               p95_ms=round(sorted(times)[int(0.95 * (len(times)-1))], 1))
            try:
                self.repository.finish(run_id, "interrupted" if error else "completed", summary)
            except Exception:
                log.exception("Could not finalize training data")
                error = "保存失败，请检查剩余空间和日志"
            self._publish(state="error" if error else "stopped", phase="IDLE",
                          error=error, saving=False)

    def benchmark(self, settings, owner):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            if self.vision is not None and not self.vision.stop(timeout=0):
                return False
            self._stop.clear()
            self._status = dict(state="testing", owner=owner, results=[], width=320)
            self._thread = threading.Thread(target=self._compare, args=(dict(settings),),
                                            name="camera-comparison", daemon=True)
            self._thread.start()
            return True

    def _compare(self, settings):
        from app.services.benchmark import measure
        error, results = "", []
        try:
            for width in (320, 480, 640):
                if self._stop.is_set():
                    break
                self._publish(width=width)
                settings.update(infer_width=width, width=640, height=480)
                vision = self.vision_factory(settings)
                self.vision = vision
                try:
                    row = measure(vision, self._stop)
                finally:
                    if not vision.stop():
                        raise RuntimeError("摄像头仍在关闭")
                    self.vision = None
                if row:
                    results.append(dict(row, width=width))
                    self._publish(results=list(results))
        except Exception as exc:
            log.exception("Camera comparison failed")
            error = str(exc)
        finally:
            self._publish(state="error" if error else "stopped", error=error,
                          cancelled=self._stop.is_set())
