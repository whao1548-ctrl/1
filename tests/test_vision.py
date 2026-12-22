"""Hardware-independent tests for vision lifecycle and smoothing."""
import time
import unittest

from app.services.pose_service import Landmark, LandmarkSmoother
from app.services.vision_service import VisionService


class FakeCamera:
    def __init__(self, fail=False):
        self.fail = fail
        self.closed = False

    def open(self):
        if self.fail:
            raise RuntimeError("camera unavailable")

    def read(self):
        time.sleep(0.01)
        return object()

    def close(self):
        self.closed = True


class FakePose:
    def __init__(self):
        self.closed = False

    def open(self):
        pass

    def detect(self, frame, timestamp_ms):
        return "tracking", {11: Landmark(0.2, 0.3, 0, 0.9)}

    def close(self):
        self.closed = True


def wait_for_state(service, state, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snap = service.snapshot()
        if snap.state == state:
            return snap
        time.sleep(0.01)
    raise AssertionError(f"Expected {state}, got {service.snapshot().state}")


class VisionTests(unittest.TestCase):
    def test_smoothing_and_missing_point_reset(self):
        smoother = LandmarkSmoother(alpha=0.5)
        smoother.update({1: Landmark(0, 0, 0, 0.9)})
        result = smoother.update({1: Landmark(1, 1, 0, 0.9)})
        self.assertEqual(result[1].x, 0.5)
        self.assertEqual(smoother.update({1: Landmark(1, 1, 0, 0.1)}), {})
        result = smoother.update({1: Landmark(1, 1, 0, 0.9)})
        self.assertEqual(result[1].x, 1)

    def test_lifecycle_and_no_duplicate_start(self):
        camera, pose = FakeCamera(), FakePose()
        service = VisionService(lambda: camera, lambda: pose)
        self.assertTrue(service.start())
        try:
            self.assertFalse(service.start())
            snap = wait_for_state(service, "tracking")
            self.assertIn(11, snap.points)
            snap.points.clear()
            self.assertIn(11, service.snapshot().points)
        finally:
            self.assertTrue(service.stop())
        self.assertTrue(camera.closed)
        self.assertTrue(pose.closed)
        self.assertEqual(service.snapshot().state, "stopped")

    def test_camera_failure_cleans_up(self):
        camera, pose = FakeCamera(fail=True), FakePose()
        service = VisionService(lambda: camera, lambda: pose, reconnect_attempts=0)
        service.start()
        try:
            self.assertIn("Camera recovery exhausted", wait_for_state(service, "error").error)
        finally:
            self.assertTrue(service.stop())
        self.assertTrue(camera.closed)
        self.assertTrue(pose.closed)


if __name__ == "__main__":
    unittest.main()
