"""Verify preview mirroring preserves input and aligns pose points."""
import unittest
from unittest.mock import patch

import numpy as np

from app.services.pose_service import Landmark
from app.services.vision_service import render_pose_frame


class MirrorTests(unittest.TestCase):
    def test_mirror_changes_display_only(self):
        frame = np.zeros((4, 10, 3), dtype=np.uint8)
        frame[1, 2] = [10, 20, 30]
        points = {11: Landmark(0.2, 0.25, 0, 1)}
        with patch("app.services.vision_service.draw_skeleton") as draw:
            display = render_pose_frame(frame, points, mirror=True)
        self.assertEqual(display[1, 7].tolist(), [10, 20, 30])
        self.assertAlmostEqual(draw.call_args.args[1][11].x, 0.7)
        self.assertEqual(points[11].x, 0.2)
        self.assertEqual(frame[1, 2].tolist(), [10, 20, 30])

    def test_normal_display(self):
        frame = np.zeros((4, 10, 3), dtype=np.uint8)
        with patch("app.services.vision_service.draw_skeleton"):
            display = render_pose_frame(frame, {}, mirror=False)
        self.assertTrue(np.array_equal(frame, display))
        self.assertIsNot(frame, display)


if __name__ == "__main__":
    unittest.main()
