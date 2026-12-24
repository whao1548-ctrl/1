"""Check first repetitions and interruptions through recognition, counting and scoring."""
import unittest
from dataclasses import replace

from app.exercise_rules import COUNTER_RULES, RecognitionConfig
from app.services.exercise_recognition import Features, extract_features
from app.services.motion import MotionAnalyzer
from app.services.pose_service import Landmark


def feature(name, a):
    leg = name in ("squat", "lunge")
    return Features("left", a if leg else 175, None if leg else a,
                    90 if name == "pushup" else 10, 0.7 if name == "lunge" else 0.1, 1.0)


class MotionTests(unittest.TestCase):
    def test_target_prefers_side_with_required_joints(self):
        points = {i: Landmark(x, y, 0, 1) for i, x, y in [
            (11,.4,.2), (23,.4,.4), (25,.45,.65), (27,.4,.9),
            (12,.5,.2), (24,.5,.4), (14,.55,.32), (16,.6,.29), (28,.5,.9)]}
        cfg = RecognitionConfig()
        self.assertEqual(extract_features(points, 640, 480, cfg, "right", "squat").side, "left")
        self.assertEqual(extract_features(points, 640, 480, cfg, "left", "curl").side, "right")
        self.assertIsNone(extract_features(points, 640, 480, cfg, target="pushup"))

    def test_target_ignores_other_exercises_and_counts_first_matching_rep(self):
        for target in COUNTER_RULES:
            for performed, rule in COUNTER_RULES.items():
                with self.subTest(target=target, performed=performed):
                    analyzer = MotionAnalyzer(target=target)
                    forms = []
                    for i, angle in enumerate([170, 130, rule.peak, rule.peak, 140, 170]):
                        result, count, form = analyzer.feed(feature(performed, angle), i * .2)
                        self.assertIn(result.exercise, (None, target))
                        if form:
                            forms.append(form)
                    expected = int(target == performed)
                    self.assertEqual(analyzer.counter.totals, {target: expected})
                    self.assertEqual(len(forms), expected)

    def test_target_discards_cycle_on_mismatch_then_recovers(self):
        analyzer = MotionAnalyzer(target="squat")
        sequence = [feature("squat", a) for a in (170, 130, 95, 95)]
        sequence.append(feature("lunge", 120))
        sequence.extend(feature("squat", a) for a in (170, 130, 90, 90, 130, 170))
        for i, sample in enumerate(sequence):
            _, count, form = analyzer.feed(sample, i * .15)
            if i < len(sequence) - 1:
                self.assertIsNone(form)
        self.assertTrue(count.completed)
        self.assertEqual(count.reps, 1)

    def test_first_reps_and_bottom_entry(self):
        for name, rule in COUNTER_RULES.items():
            for start in (True, False):
                with self.subTest(name=name, start=start):
                    analyzer = MotionAnalyzer()
                    seq = ([170, 135] if start else []) + [rule.peak]*3 + [120, 140, 165]
                    for i, a in enumerate(seq):
                        _, count, form = analyzer.feed(feature(name, a), i * 0.1)
                    self.assertEqual(count.completed, start)
                    self.assertEqual(analyzer.counter.totals[name], int(start))
                    self.assertEqual(form is not None, start)

    def test_loss_and_recovery(self):
        for interruption in ("no_pose", "multiple_people", "side", "gap", "occlusion"):
            analyzer = MotionAnalyzer()
            for i, a in enumerate([170, 140, 110, 100, 100, 100, 100]):
                analyzer.feed(feature("squat", a), i/10)
            if interruption in ("no_pose", "multiple_people"):
                analyzer.feed(None, 0.7, interruption)
            elif interruption == "occlusion":
                analyzer.feed(None, 0.7)
            for i, a in enumerate([120, 130, 150, 170]):
                f = feature("squat", a)
                if interruption == "side":
                    f = replace(f, side="right")
                analyzer.feed(f, (2 if interruption=="gap" else 0.8)+i/10)
            self.assertEqual(analyzer.counter.totals["squat"], int(interruption == "occlusion"))

    def test_optional_joints_and_foot_separation(self):
        points = {i: Landmark(x, y, 0, 1) for i, x, y in [
            (11,.4,.2),(23,.4,.4),(25,.45,.65),(27,.4,.9),(28,.5,.91)]}
        f = extract_features(points, 640, 480, RecognitionConfig())
        self.assertIsNone(f.elbow)
        self.assertIsNotNone(f.knee)
        self.assertIsNotNone(f.foot_separation)
        for i in (27, 28):
            del points[i]
        points.update({13:Landmark(.45,.34,0,1),15:Landmark(.56,.41,0,1)})
        f = extract_features(points, 640, 480, RecognitionConfig())
        self.assertIsNotNone(f.elbow)
        self.assertIsNone(f.knee)

    def test_shallow_attempt(self):
        m = MotionAnalyzer()
        for i,a in enumerate([170,140,130,120,125,140,160]):
            _, count, form = m.feed(feature("squat", a), i/10)
        self.assertTrue(count.incomplete)
        self.assertEqual(count.reps, 0)
        self.assertTrue(form.feedback)
        self.assertIn("depth", form.unavailable)

    def test_confirmation_on_last_frame_at_five_fps(self):
        for name, rule in COUNTER_RULES.items():
            for peak in (rule.peak, rule.peak + 15):
                analyzer = MotionAnalyzer()
                for i, a in enumerate([170, 135, peak, peak, 165]):
                    _, count, form = analyzer.feed(feature(name, a), i * .2)
                self.assertEqual(count.completed, peak == rule.peak)
                self.assertEqual(count.incomplete, peak != rule.peak)
                self.assertIsNotNone(form)

    def test_interruption_before_peak_confirmation(self):
        analyzer = MotionAnalyzer()
        for i, a in enumerate([170, 140, 120, 110, 100, None, 100, 135, 170]):
            analyzer.feed(feature("squat", a) if a else None, i*.1)
        self.assertEqual(analyzer.counter.totals["squat"], 0)

    def test_new_posture_features_follow_visibility_and_view(self):
        points = {i: Landmark(x / 100, y / 100, 0, 1) for i, x, y in [
            (7, 30, 10), (11, 30, 20), (23, 30, 50), (24, 60, 50),
            (25, 42, 65), (27, 30, 85), (31, 32, 89)]}
        def extract():
            return extract_features(points, 100, 100, RecognitionConfig())
        features = extract()
        self.assertAlmostEqual(features.neck_angle, 180)
        self.assertGreater(features.knee_inward, 0.2)
        points[24] = Landmark(.31, .50, 0, 1)
        points[7] = Landmark(.30, .10, 0, .1)
        self.assertIsNone(extract().knee_inward)
        self.assertIsNone(extract().neck_angle)
