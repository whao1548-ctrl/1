"""SQLite persistence for the workout coach and its local web dashboard."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_SETTINGS: dict[str, Any] = {
    "exercise": "squat",
    "camera": 0,
    "width": 640,
    "height": 480,
    "infer_every": 8,
    "infer_width": 320,
    "max_poses": 2,
    "voice": False,
    "capture_fps": 30,
    "feedback_level": "normal",
    "pixel_format": "auto",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class WorkoutStore:
    """Small connection-per-operation SQLite store shared by both processes."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    exercise TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    duration_seconds REAL NOT NULL DEFAULT 0,
                    reps INTEGER NOT NULL DEFAULT 0,
                    good_seconds REAL NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'running'
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_started_at
                    ON sessions(started_at DESC);

                CREATE TABLE IF NOT EXISTS runtime_status (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    updated_at TEXT NOT NULL,
                    running INTEGER NOT NULL DEFAULT 0,
                    exercise TEXT NOT NULL DEFAULT '',
                    camera_device TEXT NOT NULL DEFAULT '',
                    live_fps REAL NOT NULL DEFAULT 0,
                    pose_fps REAL NOT NULL DEFAULT 0,
                    reps INTEGER NOT NULL DEFAULT 0,
                    good_seconds REAL NOT NULL DEFAULT 0,
                    cue TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT ''
                );

                INSERT OR IGNORE INTO runtime_status (id, updated_at)
                    VALUES (1, CURRENT_TIMESTAMP);
                """
            )
            for key, value in DEFAULT_SETTINGS.items():
                db.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, json.dumps(value), utc_now()),
                )

    def get_settings(self) -> dict[str, Any]:
        with self._connect() as db:
            rows = db.execute("SELECT key, value FROM settings").fetchall()
        settings = dict(DEFAULT_SETTINGS)
        for row in rows:
            try:
                settings[row["key"]] = json.loads(row["value"])
            except (TypeError, json.JSONDecodeError):
                continue
        return settings

    def save_settings(self, values: dict[str, Any]) -> None:
        now = utc_now()
        with self._connect() as db:
            for key in DEFAULT_SETTINGS:
                if key not in values:
                    continue
                db.execute(
                    "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (key, json.dumps(values[key]), now),
                )

    def interrupt_old_sessions(self) -> None:
        """Mark sessions left open by a crash or power loss as interrupted."""
        with self._connect() as db:
            db.execute(
                "UPDATE sessions SET ended_at=?, status='interrupted' "
                "WHERE status='running'",
                (utc_now(),),
            )

    def start_session(self, exercise: str) -> int:
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO sessions (exercise, started_at, status) VALUES (?, ?, 'running')",
                (exercise, utc_now()),
            )
            return int(cursor.lastrowid)

    def update_session(
        self,
        session_id: int,
        duration_seconds: float,
        reps: int,
        good_seconds: float,
    ) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE sessions SET duration_seconds=?, reps=?, good_seconds=? "
                "WHERE id=? AND status='running'",
                (max(0.0, duration_seconds), max(0, reps), max(0.0, good_seconds), session_id),
            )

    def finish_session(
        self,
        session_id: int,
        duration_seconds: float,
        reps: int,
        good_seconds: float,
        status: str = "completed",
    ) -> None:
        if status not in {"completed", "interrupted"}:
            status = "completed"
        with self._connect() as db:
            db.execute(
                "UPDATE sessions SET ended_at=?, duration_seconds=?, reps=?, good_seconds=?, status=? "
                "WHERE id=? AND status='running'",
                (utc_now(), max(0.0, duration_seconds), max(0, reps),
                 max(0.0, good_seconds), status, session_id),
            )

    def set_runtime(self, **values: Any) -> None:
        allowed = {
            "running", "exercise", "camera_device", "live_fps", "pose_fps",
            "reps", "good_seconds", "cue", "last_error",
        }
        updates = {key: value for key, value in values.items() if key in allowed}
        updates["updated_at"] = utc_now()
        if not updates:
            return
        columns = ", ".join(f"{key}=?" for key in updates)
        with self._connect() as db:
            db.execute(
                f"UPDATE runtime_status SET {columns} WHERE id=1",
                tuple(updates.values()),
            )

    def get_runtime(self) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM runtime_status WHERE id=1").fetchone()
        result = dict(row) if row else {}
        if result:
            result["running"] = bool(result["running"])
        return result

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, exercise, started_at, ended_at, duration_seconds, reps, good_seconds, status "
                "FROM sessions ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 10000)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_stats(self) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS sessions, COALESCE(SUM(reps), 0) AS reps, "
                "COALESCE(SUM(good_seconds), 0) AS good_seconds, "
                "COALESCE(SUM(duration_seconds), 0) AS duration_seconds "
                "FROM sessions WHERE status='completed'"
            ).fetchone()
        return dict(row)
