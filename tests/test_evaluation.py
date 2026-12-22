"""Tests for provisional scoring and unavailable dimensions."""
import unittest

from app.services.exercise_recognition import Features
from app.services.form_evaluator import FormEvaluator


def sample(knee=100, elbow=60, torso=10, **kwargs):
    return Features("left", knee, elbow, torso, 0.1, 0.9, **kwargs)


class EvaluationTests(unittest.TestCase):
    def test_all_exercises_are_bounded(self):
        for exercise in ("squat", "pushup", "lunge", "curl"):
            result = FormEvaluator().evaluate(exercise, [
                sample(170, 170, 10, body=170, arm=10, hip_knee_height=0.4),
                sample(100, 60, 30, body=160, arm=20, hip_knee_height=0.1),
                sample(100, 60, 30, body=160, arm=20, hip_knee_height=0.1),
                sample(100, 60, 30, body=160, arm=20, hip_knee_height=0.1),

                sample(170, 170, 10, body=170, arm=10, hip_knee_height=0.4),
            ])
            self.assertTrue(0 <= result.score <= 100)
            self.assertEqual(len(result.dimensions), 5)

    def test_missing_dimensions_are_excluded(self):
        result = FormEvaluator().evaluate("curl", [sample(), sample(), sample()])
        self.assertIn("arm", result.unavailable)
        self.assertNotIn("arm", [d.name for d in result.dimensions])

    def test_return_depth_and_sway_are_not_constant(self):
        scores = FormEvaluator().evaluate("curl", [
            sample(elbow=e, torso=t) for e,t in zip([170,120,65,90,155], [0,28,0,28,0])])
        dims = {d.name: d for d in scores.dimensions}
        for key in ("return","depth","stability"):
            self.assertLess(dims[key].score, 100)
            self.assertEqual(dims[key].code, "curl."+key)
        stable = FormEvaluator().evaluate("squat", [
            sample(torso=t) for t in (0,15,45,15,0)])
        dims = {d.name: d for d in stable.dimensions}
        self.assertEqual(dims["stability"].score, 100)
        self.assertLess(dims["torso"].score, 75)

    def test_projected_alignment_and_neck_require_visible_landmarks(self):
        evaluator = FormEvaluator()
        for exercise, field, value, name in (("squat", "knee_inward", 0.3, "knee_alignment"),
                                             ("pushup", "neck_angle", 120, "head")):
            observed = sample(**{field: value})
            result = evaluator.evaluate(exercise, [observed] * 3)
            self.assertTrue(evaluator.live_cue(exercise, observed))
            self.assertIn(exercise + "." + name, [d.code for d in result.dimensions])
            self.assertIn(name, evaluator.evaluate(exercise, [sample()] * 3).unavailable)
        borderline = sample(neck_angle=145)
        self.assertFalse(evaluator.live_cue("pushup", borderline))
        self.assertTrue(FormEvaluator(feedback_level="high").live_cue("pushup", borderline))

    def test_insufficient_data(self):
        self.assertIsNone(FormEvaluator().evaluate("squat", []).score)


if __name__ == "__main__":
    unittest.main()
