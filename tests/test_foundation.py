"""Tests for the application foundation using isolated databases."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.models.database import initialize_database
from workout_db import WorkoutStore
from test_training import post


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.sqlite3"

    def test_existing_sessions_survive_initialization(self):
        store = WorkoutStore(self.path)
        session = store.start_session("squat")
        store.finish_session(session, 12, 3, 0)
        initialize_database(self.path)
        initialize_database(self.path)
        self.assertEqual(WorkoutStore(self.path).list_sessions()[0]["reps"], 3)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], 6)

    def test_dashboard_and_status(self):
        app = create_app({"TESTING": True, "DATABASE": str(self.path)})
        client = app.test_client()
        self.assertEqual(client.get("/", follow_redirects=True).status_code, 200)
        post(client, "/admin/login", username="admin", password="testpass")
        response = client.get("/api/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["stats"]["sessions"], 0)

    def test_settings_round_trip(self):
        app = create_app({"TESTING": True, "DATABASE": str(self.path)})
        client = app.test_client()
        post(client, "/admin/login", username="admin", password="testpass")
        response = post(client, "/settings", **{
            "exercise": "pushup", "camera": "0", "resolution": "640x480",
            "infer_every": "8", "infer_width": "320",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.get("/api/status").get_json()["settings"]["exercise"], "pushup")


if __name__ == "__main__":
    unittest.main()
