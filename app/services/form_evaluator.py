"""Explainable, provisional form scores from observable cycle samples."""
from __future__ import annotations

from dataclasses import dataclass, replace
from app.exercise_rules import COUNTER_RULES, RANGE_TARGETS

from app.services.exercise_recognition import Features


@dataclass(frozen=True)
class Dimension:
    name: str
    score: float
    weight: float
    suggestion: str
    observed: float
    rule: str
    code: str | None


@dataclass(frozen=True)
class FormScore:
    score: float | None
    dimensions: tuple[Dimension, ...]
    unavailable: tuple[str, ...]
    feedback: tuple[str, ...]
    minimum: float | None = None
    limit: float | None = None
    failure: str | None = None
    angles: dict | None = None


def clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def range_score(value: float, target: float, tolerance: float) -> float:
    """Score a minimum target with a linear penalty below it."""
    return clamp(100 - max(0.0, target - value) * 100 / tolerance)


def ceiling_score(value: float, target: float, tolerance: float) -> float:
    return clamp(100 - max(0.0, value - target) * 100 / tolerance)


# Each dimension has its own weight and feedback text.
DIMENSIONS = {
    "squat": {
        "knee_alignment": (0.15, "膝部有向内偏移，请检查膝盖与脚尖方向"),
        "depth": (0.25, "在舒适范围内再下蹲一些"),
        "torso": (0.20, "放慢下蹲，保持躯干稳定"),
        "stability": (0.15, "减少躯干来回摆动"),
        "range": (0.25, "完成下蹲和站起的过程"),
        "return": (0.15, "站起还原后再开始下一次"),
    },
    "pushup": {
        "head": (0.15, "调整头部位置，让头颈与躯干保持一线"),
        "depth": (0.25, "在舒适范围内充分下放"),
        "body": (0.30, "保持肩、髋和踝连线稳定"),
        "stability": (0.15, "放慢动作，减少身体晃动"),
        "range": (0.20, "完成下放和撑起"),
        "return": (0.10, "撑起还原后再开始下一次"),
    },
    "lunge": {
        "depth": (0.25, "在舒适范围内增加下蹲幅度"),
        "torso": (0.20, "保持躯干稳定，减少过度前倾"),
        "stability": (0.15, "放慢动作，保持平衡"),
        "range": (0.25, "完成下蹲和回位"),
        "return": (0.15, "回到起始位置再开始下一次"),
    },
    "curl": {
        "depth": (0.20, "充分屈肘，保持动作可控"),
        "arm": (0.25, "保持上臂靠近身体"),
        "stability": (0.20, "减少躯干借力和摆动"),
        "range": (0.20, "完成屈肘和伸肘"),
        "return": (0.15, "充分还原后再开始下一次"),
    },
}


# Observable values, scoring targets, tolerance and direction of improvement.
POSTURE_RULES = {
    "squat": (("knee_alignment", "knee_inward", 0.08, 0.25, False),
              ("torso", "torso", 30, 40, False)),
    "lunge": (("torso", "torso", 30, 40, False),),
    "pushup": (("head", "neck_angle", 155, 45, True),
               ("body", "body", 165, 40, True)),
    "curl": (("arm", "arm", 25, 45, False),),
}


class FormEvaluator:
    """Evaluate a completed cycle using available two-dimensional observations."""

    def __init__(self, rules=None, targets=None, feedback_level="normal"):
        self.rules = rules or COUNTER_RULES
        self.targets = targets or RANGE_TARGETS
        self.cue_threshold = {"low": 60, "normal": 75, "high": 85}[feedback_level]

    def live_cue(self, exercise, features):
        for name, field, target, tolerance, higher in POSTURE_RULES.get(exercise, ()):
            value = getattr(features, field)
            if value is None:
                continue
            score = (range_score if higher else ceiling_score)(value, target, tolerance)
            if score < self.cue_threshold:
                return DIMENSIONS[exercise][name][1]
        return ""

    def evaluate(self, exercise: str, samples: list[Features]) -> FormScore:
        if exercise not in DIMENSIONS:
            raise ValueError("Unknown exercise")
        rules = DIMENSIONS[exercise]
        if len(samples) < 3:
            return FormScore(None, (), tuple(rules), ())
        angles = [f.elbow if exercise in ("pushup", "curl") else f.knee for f in samples]
        if None in angles:
            return FormScore(None, (), tuple(rules), ())
        torsos = [f.torso for f in samples]
        # Ignore a single smooth lean and recovery, penalize repeated reversals.
        travel = sum(abs(a - b) for a, b in zip(torsos, torsos[1:]))
        excess = max(0, travel - 2 * (max(torsos) - min(torsos)) + abs(torsos[-1] - torsos[0]))
        dimensions = []

        def measure(name, observed, target, tolerance, higher=False):
            weight, suggestion = rules[name]
            score = (range_score if higher else ceiling_score)(observed, target, tolerance)
            rule = (">= " if higher else "<= ") + str(target)
            dimensions.append(Dimension(name, round(score, 1), weight, suggestion,
                                        round(observed, 3), rule,
                                        exercise + "." + name if score < self.cue_threshold else None))

        target = self.targets[exercise]
        measure("range", max(angles) - min(angles), target, 55, True)
        measure("return", angles[-1], 170, 40, True)
        if len(samples) >= 5:
            measure("stability", excess, 10, 45)
        if exercise in ("squat", "lunge"):
            bottom = samples[angles.index(min(angles))].hip_knee_height
            if bottom is not None:
                measure("depth", bottom, 0.10, 0.4)
        elif exercise == "pushup":
            measure("depth", min(angles), 82, 45)
        else:
            measure("depth", min(angles), 50, 45)
        for name, field, target, tolerance, higher in POSTURE_RULES[exercise]:
            observations = [getattr(f, field) for f in samples]
            if all(value is not None for value in observations):
                worst = min(observations) if higher else max(observations)
                measure(name, worst, target, tolerance, higher)
        dimensions = tuple(dimensions)
        values = {d.name for d in dimensions}
        total_weight = sum(d.weight for d in dimensions)
        score = round(sum(d.score * d.weight for d in dimensions) / total_weight, 1) if total_weight else None

        def angles_at(sample):
            return {key: round(getattr(sample, key), 1) if getattr(sample, key) is not None else None
                    for key in ("knee", "elbow", "hip", "torso", "arm", "body", "neck_angle", "knee_inward")}

        positions = {"start": angles_at(samples[0]), "peak": angles_at(samples[angles.index(min(angles))]),
                     "end": angles_at(samples[-1])}
        return FormScore(score, dimensions, tuple(name for name in rules if name not in values),
                         tuple(d.suggestion for d in dimensions if d.code),
                         round(min(angles), 1), self.rules[exercise].peak, angles=positions)


class CycleEvaluator:
    """Collect bounded samples for the active cycle and evaluate on completion."""

    def __init__(self, rules=None, targets=None, feedback_level='normal'):
        self.evaluator = FormEvaluator(rules, targets, feedback_level)
        self.reset()

    def reset(self):
        self.exercise = None
        self.samples = []

    def update(self, recognition, count_result):
        if not recognition or not recognition.exercise or recognition.features is None:
            self.reset()
            return None
        if self.exercise != recognition.exercise:
            self.reset()
            self.exercise = recognition.exercise
        if count_result.phase == "IDLE" and not count_result.incomplete:
            f = recognition.features
            angle = f.elbow if self.exercise in ("pushup", "curl") else f.knee
            if angle is not None and angle >= self.evaluator.rules[self.exercise].returned:
                self.samples = [f]
            elif len(self.samples) > 1:
                self.samples.clear()
        else:
            self.samples.append(recognition.features)
            if len(self.samples) > 1000:
                self.samples.pop(0)
        if count_result.completed or count_result.incomplete:
            result = self.evaluator.evaluate(self.exercise, self.samples)
            self.samples = [recognition.features]
            if count_result.incomplete:
                if result.minimum is None:
                    code, text = "insufficient_samples", "可用画面不足，本次未计数"
                elif result.minimum > result.limit:
                    code, text = "insufficient_depth", "动作幅度不足，本次未计数"
                else:
                    code, text = "peak_too_short", "关键位置停留太短，本次未计数"
                return replace(result, failure=code, feedback=(text,) + result.feedback)
            return result
        return None
