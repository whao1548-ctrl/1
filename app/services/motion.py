"""Shared per-frame analysis for training, recording and offline evaluation."""
from collections import deque
from dataclasses import replace

from app.exercise_rules import training_rules
from app.services.exercise_recognition import ExerciseRecognizer, Recognition, compatible, extract_features
from app.services.exercise_counter import ExerciseCounter, CountResult
from app.services.form_evaluator import CycleEvaluator


class MotionAnalyzer:
    def __init__(self, standards=None, feedback_level="normal", target=None):
        rules, targets = training_rules(standards or {})
        self.target = target
        if target is not None:
            rules = {target: rules[target]}
            targets = {target: targets[target]}
        self.recognizer = ExerciseRecognizer()
        self.counter = ExerciseCounter(rules)
        self.evaluator = CycleEvaluator(rules, targets, feedback_level)
        self.pending = deque(maxlen=180)
        self.reset()

    def live_cue(self, recognition, phase):
        if recognition.features and phase in ("START", "PEAK", "RETURN"):
            return self.evaluator.evaluator.live_cue(recognition.exercise, recognition.features)
        return ""

    def reset(self):
        self.recognizer.reset()
        self.counter.reset_cycle()
        self.evaluator.reset()
        self.pending.clear()
        self.side = self.last = None
        self.paused = False

    def update(self, snap):
        f = None
        if snap.state == "tracking":
            f = extract_features(snap.points, snap.width, snap.height,
                                 self.recognizer.config, self.side, self.target)
        return self.feed(f, snap.timestamp, snap.state)

    def feed(self, f, t, state="tracking"):
        cfg = self.recognizer.config
        reason = None
        if self.last is not None:
            if not 0 < t - self.last <= (0.35 if self.paused else cfg.max_frame_gap):
                reason = "采样间隔过长"
            elif f and self.side != f.side:
                reason = "检测侧发生变化"
        if state != "tracking" or reason:
            self.reset()
        if state != "tracking":
            return Recognition(None, 0, state), CountResult(None, "IDLE", 0), None

        active = self.counter.exercise
        required = self.target or active
        missing = (not f or (required in ("squat", "lunge") and
                             (f.knee is None or f.foot_separation is None)) or
                   (required in ("pushup", "curl") and f.elbow is None)
                   or (required == "pushup" and f.hip is None))
        if missing:
            if self.last is not None and 0 < t - self.last <= 0.35:
                self.paused = True
                self.counter.peak_since = None
                return Recognition(None, 0, "关节遮挡，暂停判断", f), CountResult(None, "PAUSED", 0), None
            self.reset()
            return Recognition(None, 0, "关键点不足", f), CountResult(None, "IDLE", 0), None
        self.paused = False
        self.last, self.side = t, f.side
        # A selected exercise goes straight to its own posture and cycle checks.
        # Only offline diagnostics use automatic classification and replay.
        if self.target is not None:
            if not compatible(self.target, f, cfg):
                self.reset()
                return (Recognition(None, 0, "请调整到所选动作的起始姿势", f),
                        CountResult(None, "PAUSED", 0), None)
            r = Recognition(self.target, f.visibility, reason or "姿势匹配", f)
            count = self.counter.update_recognition(r, t)
            if count.phase == "IDLE" and not self.counter.armed:
                r = replace(r, reason="请先回到起始姿势")
            return r, count, self.evaluator.update(r, count)

        r = self.recognizer.update_features(f, t)
        if reason:
            r = replace(r, reason=reason)
        if not r.exercise:
            if active:
                self.counter.reset_cycle()
                self.evaluator.reset()
                self.pending.clear()
            self.pending.append((t, f))
            return r, CountResult(None, "IDLE", 0), None

        if r.exercise != active:
            self.counter.reset_cycle()
            self.evaluator.reset()
            # Replay once, only back to the nearest compatible extension.
            segment = []
            for at, old in reversed(self.pending):
                if t - at > 4 or not compatible(r.exercise, old, cfg):
                    break
                segment.append((at, old))
                angle = old.elbow if r.exercise in ("pushup", "curl") else old.knee
                if angle >= self.counter.rules[r.exercise].returned:
                    for ts, sample in reversed(segment):
                        previous = replace(r, features=sample)
                        count = self.counter.update_recognition(previous, ts)
                        self.evaluator.update(previous, count)
                    break
        self.pending.clear()
        count = self.counter.update_recognition(r, t)
        return r, count, self.evaluator.update(r, count)
