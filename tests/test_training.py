"""Exercise the real analyzer and persistence using deterministic features."""
import sqlite3
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from app import create_app
from app.services.exercise_recognition import Features
from app.services.vision_service import VisionSnapshot


class FakeVision:
    def __init__(self):
        self.index = 0
        self.stopped = False

    def start(self):
        return True

    def snapshot(self):
        angles = [170, 140, 100, 100, 100, 120, 160, 140, 125, 118, 125, 140, 165]
        i = min(self.index, len(angles) - 1)
        self.index += 1
        return VisionSnapshot(state="tracking", timestamp=100 + i * 0.1,
                              points={1: angles[i]}, width=640, height=480)

    def stop(self, timeout=5):
        self.stopped = True
        return True

    def jpeg(self, *args):
        return b"test"


MEMBER = dict(nickname="阿明", gender="男", age="26",height="176",weight="70.5")


def token(c):
    c.get("/login")
    with c.session_transaction() as s:
        return s["csrf"]


def post(c, url, **data):
    res = c.post(url, data=dict(data, csrf=token(c)), headers={"Accept":"application/json"})
    if res.is_json and res.json.get("token"):
        c.environ_base["HTTP_X_TAB_TOKEN"] = res.json["token"]
    return res


class TrainingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = create_app({"TESTING": True, "DATABASE": str(Path(tmp.name) / "db.sqlite")})
        self.trainer = self.app.extensions["training_service"]
        self.addCleanup(self.trainer.stop)
        self.repo = self.app.extensions["training_repository"]
        self.admin = self.app.test_client()
        post(self.admin, "/admin/login", username="admin", password="testpass")

    def test_run_persists_and_goal_updates(self):
        vision = FakeVision()
        self.trainer.vision_factory = lambda settings: vision
        today = date.today().isoformat()
        post(self.admin, "/goals", day=today, exercise="squat", target=10)
        save = self.repo.save_batch
        calls = []

        def flaky(*args):
            save(*args)
            calls.append(args[1])
            if len(calls) == 1:
                raise sqlite3.OperationalError("simulate lost commit acknowledgement")

        self.repo.save_batch = flaky

        def features(points, *_):
            return Features("left", points[1], None, 10, 0.1, 0.9, hip_knee_height=0.1)

        with patch("app.services.motion.extract_features", features):
            self.assertTrue(self.trainer.start({"voice": False}, 1, "squat"))
            self.assertFalse(self.trainer.start({}, 1, "curl"))
            deadline = time.monotonic() + 3
            while vision.index < 14 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(self.trainer.stop())
        self.assertEqual(self.trainer.status()["state"], "stopped")
        self.assertEqual(self.repo.runs(1)[0]["reps"], 1)
        self.assertEqual(self.repo.progress(1, today)["done"]["squat"], 1)
        self.assertTrue(vision.stopped)
        detail = self.repo.detail(1, 1)
        self.assertEqual([r["valid"] for r in detail["reps"]], [1, 0])
        self.assertEqual(detail["run"]["score"], detail["reps"][0]["score"])
        self.assertEqual(calls[:2], [1, 1])
        self.assertIsInstance(detail["samples"], int)
        for path in ("/training", "/training/history/1", "/training/history", "/admin"):
            self.assertEqual(self.admin.get(path).status_code, 200)
        self.assertIn("未计数", self.admin.get("/training/export.csv").get_data(as_text=True))

    def test_standard_changes_apply_to_next_training(self):
        standards = self.repo.standards()
        fields = {}
        for name, rule in standards.items():
            fields["peak_" + name] = rule["peak"]
            fields["range_" + name] = rule["range_target"]
        fields.update(peak_squat=90, range_squat=100)
        post(self.admin, "/admin/standards", **dict(fields, range_curl=181))
        self.assertEqual(self.repo.standards(), standards)
        post(self.admin, "/admin/standards", **fields)
        self.assertEqual(self.repo.standards()["squat"]["peak"], 90)
        post(self.admin, "/settings", capture_fps=20, feedback_level="high")
        vision = FakeVision()
        def factory(settings):
            self.assertEqual(settings["capture_fps"], 20)
            self.assertEqual(settings["feedback_level"], "high")
            return vision
        self.trainer.vision_factory = factory
        def features(points, *_):
            return Features("left", points[1], None, 40, 0.1, 0.9)
        with patch("app.services.motion.extract_features", features):
            self.assertTrue(post(self.admin, "/api/training/start", exercise="squat").json["started"])
            deadline = time.monotonic() + 2
            while vision.index < 14 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(self.trainer.stop())
        detail = self.repo.detail(1, 1)
        self.assertEqual([r["valid"] for r in detail["reps"]], [0, 0])
        self.assertEqual(detail["reps"][0]["details"]["limit"], 90)
        ranges = [d for d in detail["reps"][0]["details"]["dimensions"] if d["name"] == "range"]
        self.assertEqual(ranges[0]["rule"], ">= 100")
        self.assertTrue(any(e["n"] == 2 for e in detail["errors"]))

    def test_training_requires_one_exercise_and_locks_it_until_stop(self):
        url = "/api/training/start"
        for fields in ({}, {"exercise": "auto"}, {"exercise": ["squat", "curl"]}):
            self.assertEqual(post(self.admin, url, **fields).status_code, 400)
        self.assertFalse(self.repo.runs(1))

        self.trainer.vision_factory = lambda settings: FakeVision()
        with patch("app.services.motion.extract_features", return_value=None):
            for name in ("curl", "lunge"):
                self.assertEqual(post(self.admin, url, exercise=name).status_code, 200)
                self.assertEqual(post(self.admin, url, exercise="squat").status_code, 409)
                state = self.admin.get("/api/training/status").json
                self.assertEqual(state["exercise"], name)
                self.assertEqual(state["reps"], {name: 0})
                self.assertTrue(self.trainer.stop())
                saved = self.repo.detail(state["run_id"], 1)
                self.assertEqual(saved["diagnostics"]["exercise"], name)
                self.assertFalse(saved["reps"])

    def test_access_and_isolation(self):
        user = self.app.test_client()
        self.assertEqual(user.get("/api/training/status").status_code, 401)
        self.assertEqual(user.get("/training/video").status_code, 401)
        self.assertEqual(self.admin.post("/settings").status_code, 403)
        post(user, "/register", username="test", password="testpass", **MEMBER)
        self.assertEqual(user.get("/api/training/status").status_code, 401)
        post(user, "/login", username="test", password="testpass")
        self.assertEqual(user.get("/prototype").status_code, 403)
        self.assertEqual(post(user, "/settings").status_code, 403)
        self.assertEqual(post(user, "/admin/standards").status_code, 403)
        self.assertEqual(user.get("/export.csv").status_code, 403)
        self.trainer.vision_factory = lambda settings: FakeVision()
        with patch("app.services.motion.extract_features", return_value=None):
            self.assertTrue(post(self.admin, "/api/training/start", exercise="squat").json["started"])
            deadline = time.monotonic() + 2
            while self.trainer.status()["state"] == "starting" and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(user.get("/api/training/status").json, {"state": "busy"})
            self.assertEqual(user.get("/training/video").status_code, 403)
            self.assertEqual(post(user, "/api/training/stop").status_code, 409)
            self.assertEqual(user.get("/training/history/1").status_code, 404)
            self.assertEqual(user.get("/training/history/1?archive=1").status_code, 404)
            self.assertEqual(len(user.get("/training/export.csv").get_data().splitlines()), 1)
            self.assertEqual(post(self.admin, "/api/training/stop").status_code, 202)
            self.assertTrue(self.trainer.stop())
        post(self.admin, "/admin/users", action="disable", id=2)
        self.assertEqual(user.get("/api/training/status").status_code, 401)

    def test_benchmark_is_exclusive_and_creates_no_training(self):
        widths = []
        def vision(settings):
            widths.append(settings["infer_width"])
            return FakeVision()
        def measure(source, stop):
            time.sleep(0.05)
            return {"fps": 5}
        self.trainer.vision_factory = vision
        with patch("app.services.benchmark.measure", measure):
            self.assertEqual(post(self.admin, "/api/benchmark").status_code, 200)
            self.assertFalse(self.trainer.start({}, 1, "curl"))
            self.assertEqual(post(self.admin, "/api/training/stop").status_code, 409)
            self.trainer._thread.join(timeout=2)
            self.assertEqual(widths, [320, 480, 640])
            self.assertEqual(len(self.admin.get("/api/benchmark").json["results"]), 3)
            self.assertEqual(self.repo.runs(1), [])

    def test_recovery_and_unassigned_history(self):
        self.repo.start(None)
        self.repo.recover()
        self.assertFalse(self.repo.runs(1))
        self.assertEqual(self.repo.runs(None)[0]["status"], "interrupted")
        self.assertEqual(self.admin.get("/training/history/1?archive=1").status_code, 200)
