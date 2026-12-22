"""Count complete extension, flexion and return cycles."""
from __future__ import annotations

import math
from dataclasses import dataclass

from app.exercise_rules import COUNTER_RULES


@dataclass(frozen=True)
class CountResult:
    exercise: str | None
    phase: str
    reps: int
    completed: bool = False
    incomplete: bool = False


class ExerciseCounter:
    """Track one active cycle while retaining totals for each exercise."""

    def __init__(self, rules=None):
        self.rules = rules if rules is not None else COUNTER_RULES
        self.totals = {name: 0 for name in self.rules}
        self.reset_cycle()

    def reset_cycle(self):
        """Discard an incomplete cycle without changing completed totals."""
        self.exercise = None
        self.side = None
        self.phase = "IDLE"
        self.armed = False
        self.last_time = None
        self.started = None
        self.peak_since = None

    def reset_session(self):
        self.reset_cycle()
        self.totals = {name: 0 for name in self.rules}

    def update(self, exercise: str | None, angle: float | None, timestamp: float,
               side: str | None = None) -> CountResult:
        if (exercise not in self.rules or angle is None or
                not math.isfinite(angle) or not 0 <= angle <= 180 or
                not math.isfinite(timestamp)):
            self.reset_cycle()
            return CountResult(None, "IDLE", 0)
        rule = self.rules[exercise]
        if (exercise != self.exercise or side != self.side or
                (self.last_time is not None and
                 (timestamp <= self.last_time or timestamp - self.last_time > rule.max_gap))):
            self.reset_cycle()
            self.exercise = exercise
            self.side = side
        self.last_time = timestamp

        def result(completed=False):
            return CountResult(exercise, self.phase, self.totals[exercise], completed)

        if self.phase == "COMPLETED":
            self.phase = "IDLE"
            self.armed = True
        if self.started is not None and timestamp - self.started > rule.max_duration:
            self.phase = "IDLE"
            self.armed = False
            self.started = self.peak_since = None

        if self.phase == "IDLE":
            if angle >= rule.returned:
                self.armed = True
            elif self.armed and angle <= rule.start:
                self.phase = "START"
                self.started = timestamp
                self.peak_since = timestamp if angle <= rule.peak else None
        elif self.phase == "START":
            if angle >= rule.returned:
                attempted = timestamp - self.started >= rule.min_duration - 1e-8
                self.phase = "IDLE"
                self.armed = True
                self.started = self.peak_since = None
                return CountResult(exercise, self.phase, self.totals[exercise], incomplete=attempted)
            elif angle <= rule.peak:
                if self.peak_since is None:
                    self.peak_since = timestamp
                if timestamp - self.peak_since + 1e-8 >= rule.peak_seconds:
                    self.phase = "PEAK"
            else:
                self.peak_since = None
        elif self.phase == "PEAK":
            if angle >= rule.peak_release:
                self.phase = "RETURN"
        if self.phase == "RETURN":
            if angle <= rule.peak:
                self.phase = "PEAK"
            elif angle >= rule.returned:
                if self.started is not None and timestamp - self.started + 1e-8 >= rule.min_duration:
                    self.totals[exercise] += 1
                    self.phase = "COMPLETED"
                    self.started = self.peak_since = None
                    return result(True)
                self.phase = "IDLE"
                self.armed = True
                self.started = self.peak_since = None
        return result()


    def update_recognition(self, recognition, timestamp: float) -> CountResult:
        """Use the selected side's knee or elbow angle from the recognizer."""
        if recognition is None or not recognition.exercise or recognition.features is None:
            return self.update(None, None, timestamp)
        features = recognition.features
        angle = features.elbow if recognition.exercise in ("pushup", "curl") else features.knee
        return self.update(recognition.exercise, angle, timestamp, features.side)
