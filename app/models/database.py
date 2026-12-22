"""Initialize the existing store and track additive schema migrations."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from workout_db import WorkoutStore, utc_now

SCHEMA_VERSION = 6


def initialize_database(path: str | Path) -> WorkoutStore:
    """Initialize the prototype schema without replacing existing records."""
    store = WorkoutStore(path)
    with sqlite3.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        versions = [row[0] for row in db.execute("SELECT version FROM schema_migrations")]
        if versions and max(versions) > SCHEMA_VERSION:
            raise RuntimeError("Database schema is newer than this application")
        if 1 not in versions:
            db.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (1, utc_now()),
            )
    from app.models.training_repository import initialize_training_schema
    initialize_training_schema(path)
    with sqlite3.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM schema_migrations WHERE version=4").fetchone():
            for column in ("nickname TEXT", "gender TEXT", "age INTEGER", "height REAL", "weight REAL",
                           "pending INTEGER NOT NULL DEFAULT 0"):
                db.execute("ALTER TABLE users ADD COLUMN " + column)
            db.execute("UPDATE users SET nickname=username WHERE enabled>=0")
            db.execute("DELETE FROM logins")
            db.execute("ALTER TABLE logins ADD COLUMN management INTEGER NOT NULL DEFAULT 0")
            db.execute('''CREATE TABLE audit_events(
                id INTEGER PRIMARY KEY, created_at TEXT NOT NULL,
                actor INTEGER, action TEXT NOT NULL, subject TEXT NOT NULL)''')
            # Never reuse a deleted training ID, including IDs used by live stop controls.
            db.execute("CREATE TABLE training_sequence (last_id INTEGER NOT NULL)")
            db.execute("INSERT INTO training_sequence SELECT coalesce(max(id),0) FROM training_runs")
            db.execute("CREATE INDEX idx_login_owner ON logins(user_id)")
            db.execute("INSERT INTO schema_migrations VALUES (4,?)", (utc_now(),))
        if not db.execute("SELECT 1 FROM schema_migrations WHERE version=5").fetchone():
            db.execute("UPDATE users SET pending=0, enabled=1 WHERE admin=0 AND pending=1 AND enabled=0")
            db.execute("INSERT INTO schema_migrations VALUES (5,?)", (utc_now(),))
        if not db.execute("SELECT 1 FROM schema_migrations WHERE version=6").fetchone():
            from app.exercise_rules import COUNTER_RULES, RANGE_TARGETS
            db.execute("""CREATE TABLE exercise_standards (
                exercise TEXT PRIMARY KEY, peak INTEGER NOT NULL, range_target INTEGER NOT NULL)""")
            db.executemany("INSERT INTO exercise_standards VALUES (?,?,?)",
                           [(name, rule.peak, RANGE_TARGETS[name]) for name, rule in COUNTER_RULES.items()])
            db.execute("INSERT INTO schema_migrations VALUES (6,?)", (utc_now(),))
    return store
