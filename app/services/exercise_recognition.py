"""Explainable side-view exercise recognition using recent joint motion."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from app.exercise_rules import RecognitionConfig
from app.services.pose_service import Landmark
from app.utils.geometry import image_point, joint_angle, torso_inclination


@dataclass(frozen=True)
class Features:
    side: str
    knee: float | None
    elbow: float | None
    torso: float
    foot_separation: float | None
    visibility: float
    hip: float | None = 180.0
    body: float | None = None
    arm: float | None = None
    hip_knee_height: float | None = None
    neck_angle: float | None = None
    knee_inward: float | None = None


@dataclass(frozen=True)
class Recognition:
    exercise: str | None
    confidence: float
    reason: str
    features: Features | None = None


SIDES = {
    "left": (11, 13, 15, 23, 25, 27),
    "right": (12, 14, 16, 24, 26, 28),
}


def extract_features(points: dict[int, Landmark], width: int, height: int,
                     config: RecognitionConfig, previous_side: str | None = None,
                     target: str | None = None) -> Features | None:
    """Use one visible side for angles and both legs only for foot separation."""
    def usable(index):
        p = points.get(index)
        return p is not None and p.visibility >= config.min_visibility

    candidates = []
    for side, indices in SIDES.items():
        sh, el, wr, hp, kn, an = indices
        legs = usable(kn) and usable(an)
        arms = usable(el) and usable(wr)
        if not (usable(sh) and usable(hp) and (arms or legs)):
            continue
        # Prefer a side with the joints needed for the selected movement.
        if target in ("squat", "lunge") and not legs:
            continue
        if target in ("curl", "pushup") and not arms:
            continue
        if target == "pushup" and not usable(kn):
            continue
        visible = [i for i in indices if usable(i)]
        quality = sum(points[i].visibility for i in visible) / len(visible)
        candidates.append((side == previous_side, len(visible), quality, side))
    if not candidates:
        return None
    _, _, visibility, side = max(candidates)
    shoulder, elbow, wrist, hip, knee, ankle = (
        image_point(points[i], width, height) if usable(i) else None for i in SIDES[side]
    )

    def angle(a, b, c):
        if a is None or b is None or c is None:
            return None
        try:
            return joint_angle(a, b, c)
        except ValueError:
            return None

    try:
        torso = torso_inclination(shoulder, hip)
    except ValueError:
        return None
    knee_angle = angle(hip, knee, ankle)
    elbow_angle = angle(shoulder, elbow, wrist)
    if knee_angle is None and elbow_angle is None:
        return None
    separation = height_ratio = None
    if knee_angle is not None:
        length = float(np.linalg.norm(hip - knee) + np.linalg.norm(knee - ankle))
        height_ratio = float((knee[1] - hip[1]) / length)
        if usable(27) and usable(28):
            separation = abs(points[27].x - points[28].x) * width / length
    ear_id = 7 if side == "left" else 8
    ear = image_point(points[ear_id], width, height) if usable(ear_id) else None
    neck_angle = angle(ear, shoulder, hip)
    # Inward knee displacement is observable only when the two sides are separated.
    # Compare to the same-side toe in the image, normalized by projected leg length.
    knee_inward = None
    toe_id = 31 if side == "left" else 32
    other_hip = 24 if side == "left" else 23
    if knee_angle is not None and usable(toe_id) and usable(other_hip):
        across = points[other_hip].x * width - hip[0]
        if abs(across) > 0.22 * length:
            knee_inward = float(np.sign(across) * (knee[0] - points[toe_id].x * width) / length)
    return Features(side, knee_angle, elbow_angle, torso, separation, visibility,
                    angle(shoulder, hip, knee), angle(shoulder, hip, ankle),
                    angle(hip, shoulder, elbow), height_ratio, neck_angle, knee_inward)


def compatible(name, f, cfg):
    if name == "pushup":
        return (cfg.horizontal_min <= f.torso <= cfg.horizontal_max and f.elbow is not None
                and f.hip is not None and f.hip >= cfg.pushup_hip_min)
    if name == "curl":
        return (f.elbow is not None and f.torso <= cfg.upright_degrees
                and (f.knee is None or f.knee >= cfg.standing_knee_degrees)
                and (f.foot_separation is None or f.foot_separation <= cfg.squat_foot_separation))
    if f.knee is None or f.foot_separation is None or f.torso >= cfg.horizontal_min:
        return False
    if name == "squat":
        return f.foot_separation <= cfg.squat_foot_separation
    return name == "lunge" and f.foot_separation >= cfg.lunge_foot_separation


class ExerciseRecognizer:
    """Identify a motion only after its posture and temporal evidence agree."""

    def __init__(self, config: RecognitionConfig | None = None):
        self.config = config or RecognitionConfig()
        self.reset()

    def reset(self):
        self._history = deque()
        self._side = None
        self._last_time = None
        self._candidate = None
        self._candidate_since = 0.0
        self._candidate_frames = 0
        self._active = None
        self._last_evidence = 0.0

    def update(self, points: dict[int, Landmark], width: int, height: int,
               timestamp: float) -> Recognition:
        features = extract_features(points, width, height, self.config, self._side)
        return self.update_features(features, timestamp)

    def update_features(self, features: Features | None, timestamp: float) -> Recognition:
        cfg = self.config
        if not math.isfinite(timestamp):
            self.reset()
            return Recognition(None, 0, "Invalid timestamp")
        if features is None:
            self.reset()
            return Recognition(None, 0, "Insufficient visible landmarks")
        if self._last_time is not None and (
            timestamp <= self._last_time or timestamp - self._last_time > cfg.max_frame_gap
        ):
            self.reset()
        if self._side is not None and self._side != features.side:
            self.reset()
        self._side = features.side
        self._last_time = timestamp
        self._history.append((timestamp, features))
        while self._history and timestamp - self._history[0][0] > cfg.window_seconds:
            self._history.popleft()

        posture = self._posture(features)
        motion = False
        if posture and len(self._history) >= 2:
            if timestamp - self._history[0][0] >= cfg.min_motion_seconds:
                values = [f.elbow if posture in ("pushup", "curl") else f.knee
                          for _, f in self._history]
                values = [x for x in values if x is not None]
                motion = len(values) >= 2 and max(values) - min(values) >= cfg.motion_degrees
                if posture == "curl":
                    knees = [f.knee for _, f in self._history if f.knee is not None]
                    motion = motion and (not knees or max(knees) - min(knees) < cfg.motion_degrees)

        if posture and motion:
            if self._candidate != posture:
                self._candidate = posture
                self._candidate_since = timestamp
                self._candidate_frames = 0
            self._candidate_frames += 1
            if (len(values) >= cfg.min_samples and self._candidate_frames >= cfg.stable_frames and
                    timestamp - self._candidate_since + 1e-8 >= cfg.stable_seconds):
                self._active = posture
            if self._active == posture:
                self._last_evidence = timestamp
                return Recognition(posture, features.visibility, "动作已确认", features)
            return Recognition(None, 0, "正在确认动作", features)

        self._candidate = None
        self._candidate_frames = 0
        if self._active and posture == self._active and timestamp - self._last_evidence <= cfg.hold_seconds:
            return Recognition(self._active, features.visibility * 0.8, "保持当前动作", features)
        self._active = None
        return Recognition(None, 0, "请侧身入镜，从起始姿势开始", features)

    def _posture(self, f: Features) -> str | None:
        cfg = self.config
        if compatible("pushup", f, cfg):
            return "pushup"
        for name in ("squat", "lunge"):
            # At low frame rates confirmation can coincide with the final extension.
            returning = self._candidate == name and self._candidate_frames >= 2
            if compatible(name, f, cfg) and (f.knee < cfg.knee_bent_degrees or self._active == name or returning):
                if self._active == name and f.knee >= cfg.knee_bent_degrees:
                    recent = [x for _, x in self._history]
                    if all(x.knee is not None and x.knee >= cfg.knee_bent_degrees for x in recent):
                        break
                return name
        if compatible("curl", f, cfg):
            return "curl"
        return None
