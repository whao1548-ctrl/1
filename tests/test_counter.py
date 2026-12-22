"""Tests for complete repetitions and interruption handling."""
import unittest

from app.exercise_rules import COUNTER_RULES
from app.services.exercise_counter import ExerciseCounter


class CounterTests(unittest.TestCase):
    def feed(self, counter, exercise, angles, start=0.0, side="left"):
        results = []
        for i, angle in enumerate(angles):
            results.append(counter.update(exercise, angle, start + i * 0.1, side))
        return results

    def test_all_four_cycles(self):
        for exercise, rule in COUNTER_RULES.items():
            with self.subTest(exercise=exercise):
                c = ExerciseCounter()
                sequence = [170, rule.start - 2, rule.peak, rule.peak - 1,
                            rule.peak, rule.peak_release, 165, 170]
                results = self.feed(c, exercise, sequence)
                self.assertEqual(sum(r.completed for r in results), 1)
                self.assertEqual(c.totals[exercise], 1)
                self.assertEqual(results[1].phase, "START")
                self.assertEqual(results[4].phase, "PEAK")
                self.assertEqual(results[5].phase, "RETURN")

    def test_partial_and_jitter_do_not_count(self):
        c = ExerciseCounter()
        self.feed(c, "squat", [170, 140, 120, 130, 160, 170])
        self.assertEqual(c.totals["squat"], 0)
        self.feed(c, "squat", [140, 104, 110, 104, 110, 160], start=1)
        self.assertEqual(c.totals["squat"], 0)

    def test_requires_initial_extension(self):
        c = ExerciseCounter()
        self.feed(c, "curl", [60, 60, 60, 80, 160, 170])
        self.assertEqual(c.totals["curl"], 0)

    def test_missing_and_side_change_discard_cycle(self):
        c = ExerciseCounter()
        self.feed(c, "squat", [170, 140, 100, 100, 100])
        c.update(None, None, 0.5)
        self.feed(c, "squat", [120, 160, 170], start=0.6)
        self.assertEqual(c.totals["squat"], 0)
        self.feed(c, "squat", [140, 100, 100, 100], start=1)
        self.feed(c, "squat", [120, 160], start=1.4, side="right")
        self.assertEqual(c.totals["squat"], 0)

    def test_gap_timeout_and_exercise_switch(self):
        c = ExerciseCounter()
        self.feed(c, "pushup", [170, 130, 90, 90, 90])
        c.update("pushup", 160, 3, "left")
        self.assertEqual(c.totals["pushup"], 0)
        self.feed(c, "curl", [170, 140, 60, 60, 60], start=4)
        self.feed(c, "squat", [120, 160], start=4.5)
        self.assertEqual(c.totals["curl"], 0)

    def test_cycle_timeout(self):
        c = ExerciseCounter()
        self.feed(c, "squat", [170, 140, 100, 100, 100])
        for i in range(1, 30):
            c.update("squat", 100, 0.4 + i * 0.5, "left")
        c.update("squat", 160, 15.0, "left")
        self.assertEqual(c.totals["squat"], 0)

    def test_multiple_reps_and_session_reset(self):
        c = ExerciseCounter()
        seq = [170, 140, 100, 100, 100, 120, 160]
        self.feed(c, "squat", seq + seq)
        self.assertEqual(c.totals["squat"], 2)
        c.reset_session()
        self.assertEqual(c.totals["squat"], 0)


if __name__ == "__main__":
    unittest.main()
