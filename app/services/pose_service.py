"""MediaPipe Tasks pose detection and visibility-aware smoothing."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Landmark:
    x: float
    y: float
    z: float
    visibility: float


class LandmarkSmoother:
    """Apply an exponential moving average to continuously visible points."""

    def __init__(self, alpha: float = 0.5, min_visibility: float = 0.4):
        if not 0 < alpha <= 1 or not 0 <= min_visibility <= 1:
            raise ValueError("Invalid smoothing parameters")
        self.alpha = alpha
        self.min_visibility = min_visibility
        self._previous: dict[int, Landmark] = {}

    def reset(self) -> None:
        self._previous.clear()

    def update(self, points: dict[int, Landmark]) -> dict[int, Landmark]:
        result = {}
        for index, point in points.items():
            if point.visibility < self.min_visibility:
                continue
            old = self._previous.get(index)
            if old:
                a = self.alpha
                point = Landmark(a * point.x + (1 - a) * old.x,
                                 a * point.y + (1 - a) * old.y,
                                 a * point.z + (1 - a) * old.z,
                                 point.visibility)
            result[index] = point
        self._previous = result
        return result


class PoseService:
    """Detect one person in a video frame and reject ambiguous results."""

    def __init__(self, model_path: str | Path, min_visibility: float = 0.4,
                 smoothing_alpha: float = 0.5, inference_width: int = 320,
                 max_poses: int = 2):
        if inference_width < 0 or max_poses not in (1, 2):
            raise ValueError("Invalid inference settings")
        self.inference_width = inference_width
        self.max_poses = max_poses
        self.model_path = Path(model_path)
        self.smoother = LandmarkSmoother(smoothing_alpha, min_visibility)
        self._detector = None
        self._last_timestamp = -1

    def open(self) -> None:
        import mediapipe as mp
        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision

        if self._detector is not None:
            raise RuntimeError("Pose detector is already open")
        if not self.model_path.is_file():
            raise FileNotFoundError(self.model_path)
        options = vision.PoseLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=str(self.model_path)),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=self.max_poses,
            min_pose_detection_confidence=0.5,
            min_pose_presence_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        self._detector = vision.PoseLandmarker.create_from_options(options)
        self._mp = mp
        self._last_timestamp = -1
        self.smoother.reset()

    def detect(self, frame, timestamp_ms: int) -> tuple[str, dict[int, Landmark]]:
        import cv2

        if self._detector is None:
            raise RuntimeError("Pose detector is closed")
        if timestamp_ms - self._last_timestamp > 800:
            self.smoother.reset()
        timestamp_ms = max(timestamp_ms, self._last_timestamp + 1)
        self._last_timestamp = timestamp_ms
        height, width = frame.shape[:2]
        if self.inference_width and width > self.inference_width:
            scaled_height = max(1, round(height * self.inference_width / width))
            frame = cv2.resize(frame, (self.inference_width, scaled_height),
                               interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        poses = self._detector.detect_for_video(image, timestamp_ms).pose_landmarks
        if len(poses) != 1:
            self.smoother.reset()
            return ("no_pose" if not poses else "multiple_people"), {}
        points = {
            i: Landmark(p.x, p.y, p.z, p.visibility if p.visibility is not None else 0.0)
            for i, p in enumerate(poses[0])
        }
        return "tracking", self.smoother.update(points)

    def close(self) -> None:
        if self._detector is not None:
            self._detector.close()
            self._detector = None
        self.smoother.reset()
