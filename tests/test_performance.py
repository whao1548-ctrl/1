"""Tests for inference sizing and shared video encoding."""
import tempfile
import time
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from app.services.pose_service import PoseService
from app.services.camera_service import CameraService
from app.services.vision_service import VisionService, VisionSnapshot


class PerformanceTests(unittest.TestCase):
    def test_auto_mode_retry_and_exclusive_device(self):
        capture = Mock()
        capture.get.return_value = 5
        first, second = CameraService(), CameraService()
        with tempfile.TemporaryDirectory() as tmp, patch("pathlib.Path.home", return_value=Path(tmp)), \
                patch("sys.platform", "linux"), patch("cv2.VideoCapture", return_value=capture):
            first.open()
            capture.set.assert_any_call(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"YUYV"))
            with self.assertRaises(RuntimeError):
                second.open()
            first.close()
            second.open()
            second.close()

    def test_latest_frame_replaces_backlog(self):
        frames, detected = [], []
        camera, pose = Mock(), Mock()
        def read():
            time.sleep(.004)
            frames.append(len(frames))
            return frames[-1]
        def detect(frame, timestamp):
            detected.append(frame)
            time.sleep(.035)
            return "tracking", {}
        camera.read.side_effect = read
        pose.detect.side_effect = detect
        service = VisionService(lambda: camera, lambda: pose)
        service.start()
        try:
            deadline = time.monotonic() + 2
            while len(detected) < 4 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertGreater(service.snapshot().dropped, 0)
            self.assertGreater(detected[-1] - detected[0], len(detected))
        finally:
            self.assertTrue(service.stop())

    def test_pose_input_is_resized(self):
        pose = PoseService("unused.task", inference_width=320)
        pose._mp = SimpleNamespace(
            ImageFormat=SimpleNamespace(SRGB="rgb"),
            Image=Mock(return_value=object()),
        )
        pose._detector = Mock()
        pose._detector.detect_for_video.return_value = SimpleNamespace(pose_landmarks=[])
        state, points = pose.detect(np.zeros((480, 640, 3), dtype=np.uint8), 100)
        self.assertEqual(state, "no_pose")
        self.assertEqual(points, {})
        self.assertEqual(pose._mp.Image.call_args.kwargs["data"].shape[:2], (240, 320))

    def test_jpeg_is_shared_for_same_frame(self):
        service = VisionService(lambda: None, lambda: None)
        service._publish(VisionSnapshot(state="tracking", timestamp=time.monotonic(),
                                        frame=np.zeros((120, 160, 3), dtype=np.uint8)))
        with patch("cv2.imencode", wraps=cv2.imencode) as encode:
            first = service.jpeg()
            second = service.jpeg()
            mirrored = service.jpeg(mirror=True)
            self.assertIsNotNone(first)
            self.assertEqual(first, second)
            self.assertIsNotNone(mirrored)
            self.assertEqual(encode.call_count, 2)


if __name__ == "__main__":
    unittest.main()
