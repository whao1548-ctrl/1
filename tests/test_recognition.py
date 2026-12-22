"""Tests using synthetic geometric inputs for rule boundaries."""
import unittest

from app.exercise_rules import RecognitionConfig
from app.services.exercise_recognition import ExerciseRecognizer, Features, extract_features
from app.services.pose_service import Landmark
from app.utils.geometry import image_point, joint_angle, torso_inclination


def feature(knee=175, elbow=170, torso=0, separation=0.1):
    return Features("left", knee, elbow, torso, separation, 0.9)


class GeometryTests(unittest.TestCase):
    def test_angles_and_aspect_ratio(self):
        self.assertAlmostEqual(joint_angle((1, 0), (0, 0), (0, 1)), 90)
        self.assertAlmostEqual(torso_inclination((0, -2), (0, 0)), 0)
        self.assertAlmostEqual(torso_inclination((2, 0), (0, 0)), 90)
        p = image_point(Landmark(0.5, 0.5, 0, 1), 640, 480)
        self.assertEqual(tuple(p), (320, 240))

    def test_invalid_vectors(self):
        with self.assertRaises(ValueError):
            joint_angle((0, 0), (0, 0), (1, 1))
        with self.assertRaises(ValueError):
            joint_angle((float("nan"), 0), (0, 0), (1, 1))

    def test_missing_landmarks(self):
        self.assertIsNone(extract_features({11: Landmark(0, 0, 0, 1)}, 640, 480,
                                           RecognitionConfig()))


class RecognitionTests(unittest.TestCase):
    def recognize(self, sequence):
        recognizer = ExerciseRecognizer()
        result = None
        for i, f in enumerate(sequence):
            result = recognizer.update_features(f, i * 0.1)
        return recognizer, result

    def test_squat_and_return(self):
        seq = [feature(knee=k) for k in (150, 130, 110, 100, 110, 130, 150, 170)]
        _, result = self.recognize(seq)
        self.assertEqual(result.exercise, "squat")

    def test_lunge(self):
        seq = [feature(knee=k, separation=0.7) for k in (150, 130, 110, 100, 110, 120)]
        _, result = self.recognize(seq)
        self.assertEqual(result.exercise, "lunge")

    def test_pushup(self):
        seq = [feature(elbow=e, torso=90) for e in (160, 140, 120, 100, 110, 130)]
        _, result = self.recognize(seq)
        self.assertEqual(result.exercise, "pushup")

    def test_curl(self):
        seq = [feature(elbow=e) for e in (170, 150, 130, 110, 90, 100)]
        _, result = self.recognize(seq)
        self.assertEqual(result.exercise, "curl")

    def test_static_missing_and_gap(self):
        recognizer, result = self.recognize([feature()] * 20)
        self.assertIsNone(result.exercise)
        self.assertIsNone(recognizer.update_features(None, 3).exercise)
        self.assertIsNone(recognizer.update_features(feature(elbow=90), 10).exercise)

    def test_missing_bilateral_data_does_not_guess_squat(self):
        _, result = self.recognize([feature(knee=k, separation=None)
                                    for k in (150, 130, 110, 100, 110, 120)])
        self.assertIsNone(result.exercise)


if __name__ == "__main__":
    unittest.main()
