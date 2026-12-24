"""Persistence for local training runs and their observable results."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone, timedelta


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def initialize_training_schema(path):
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS training_runs (
                id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT,
                status TEXT NOT NULL, score REAL
            );
            CREATE TABLE IF NOT EXISTS repetitions (
                id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES training_runs(id),
                exercise TEXT NOT NULL, completed_at TEXT NOT NULL, score REAL, details TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS motion_samples (
                id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES training_runs(id),
                elapsed REAL NOT NULL, exercise TEXT, phase TEXT NOT NULL, metrics TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS feedback_events (
                id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES training_runs(id),
                exercise TEXT, text TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS daily_goals (
                day TEXT NOT NULL, exercise TEXT NOT NULL, target INTEGER NOT NULL,
                PRIMARY KEY(day, exercise)
            );
            CREATE INDEX IF NOT EXISTS idx_reps_run ON repetitions(run_id);
            CREATE INDEX IF NOT EXISTS idx_samples_run ON motion_samples(run_id);
            CREATE INDEX IF NOT EXISTS idx_reps_date ON repetitions(completed_at, exercise);
        """)
        db.execute("INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (2, ?)",
                   (utc_now(),))



        db.commit()
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM schema_migrations WHERE version=3").fetchone():
            return
        db.execute("""CREATE TABLE users (
            id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("""CREATE TABLE logins (
            token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
            expires INTEGER NOT NULL)""")
        db.execute("ALTER TABLE training_runs ADD COLUMN user_id INTEGER REFERENCES users(id)")
        db.execute("ALTER TABLE training_runs ADD COLUMN diagnostics TEXT")
        db.execute("ALTER TABLE repetitions ADD COLUMN valid INTEGER NOT NULL DEFAULT 1")
        db.execute("""CREATE TABLE saved_batches (
            run_id INTEGER REFERENCES training_runs(id), ordinal INTEGER,
            PRIMARY KEY(run_id, ordinal))""")
        db.execute("""CREATE TABLE personal_goals (
            user_id INTEGER NOT NULL REFERENCES users(id), day TEXT NOT NULL,
            exercise TEXT NOT NULL, target INTEGER NOT NULL, PRIMARY KEY(user_id,day,exercise))""")
        db.execute("CREATE INDEX idx_owner_runs ON training_runs(user_id,id)")
        db.execute("CREATE INDEX idx_feedback_run ON feedback_events(run_id)")
        db.execute("INSERT INTO schema_migrations VALUES (3,?)", (utc_now(),))


class TrainingRepository:
    def __init__(self, path):
        self.path = str(path)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def recover(self):
        with self.connect() as db:
            db.execute("""UPDATE training_runs SET status='interrupted',ended_at=?,
                score=(SELECT avg(score) FROM repetitions WHERE valid AND run_id=training_runs.id)
                WHERE status='running'""", (utc_now(),))

    def start(self, user_id, exercise=None):
        with self.connect() as db:
            db.execute("UPDATE training_sequence SET last_id=last_id+1")
            diagnostics = json.dumps({"exercise": exercise}) if exercise else None
            rid = db.execute("""INSERT INTO training_runs(id,started_at,status,user_id,diagnostics)
                              SELECT last_id,?,'running',?,? FROM training_sequence""",
                             (utc_now(), user_id, diagnostics)).lastrowid
            db.execute("INSERT INTO audit_events(created_at,actor,action,subject) VALUES (?,?,'开始训练',?)",
                       (utc_now(), user_id, rid))
            return rid

    def finish(self, run_id, status, diagnostics=None):
        with self.connect() as db:
            score = db.execute("SELECT AVG(score) FROM repetitions WHERE run_id=? AND valid", (run_id,)).fetchone()[0]
            db.execute("UPDATE training_runs SET ended_at=?,status=?,score=?,diagnostics=? WHERE id=?",
                       (utc_now(), status, score, json.dumps(diagnostics or {}, ensure_ascii=False), run_id))
            db.execute("""INSERT INTO audit_events(created_at,actor,action,subject)
                          SELECT ?,user_id,?,id FROM training_runs WHERE id=?""",
                       (utc_now(), "训练完成" if status == "completed" else "训练中断", run_id))

    def save_batch(self, run_id, ordinal, samples, rep=None, feedback=()):
        with self.connect() as db:
            if not db.execute("INSERT OR IGNORE INTO saved_batches VALUES (?, ?)", (run_id, ordinal)).rowcount:
                return
            db.executemany("INSERT INTO motion_samples(run_id,elapsed,exercise,phase,metrics) VALUES (?,?,?,?,?)",
                           [(run_id, elapsed, exercise, phase, json.dumps(metrics, ensure_ascii=False))
                            for elapsed, exercise, phase, metrics in samples])
            if rep:
                exercise, score, details, valid, completed_at = rep
                db.execute("""INSERT INTO repetitions(run_id,exercise,completed_at,score,details,valid)
                            VALUES (?,?,?,?,?,?)""",
                           (run_id, exercise, completed_at, score, json.dumps(details, ensure_ascii=False), valid))
            db.executemany("INSERT INTO feedback_events(run_id,exercise,text,created_at) VALUES (?,?,?,?)",
                           [(run_id, exercise, text, utc_now()) for exercise, text in feedback])

    def set_goal(self, user_id, day, exercise, target):
        if exercise not in ("squat", "pushup", "lunge", "curl") or not 1 <= target <= 10000:
            raise ValueError("Invalid goal")
        with self.connect() as db:
            db.execute("INSERT INTO personal_goals VALUES (?,?,?,?) "
                       "ON CONFLICT(user_id,day,exercise) DO UPDATE SET target=excluded.target",
                       (user_id, day, exercise, target))

    def progress(self, user_id, day):
        with self.connect() as db:
            targets = dict(db.execute("SELECT exercise,target FROM personal_goals WHERE user_id=? AND day=?",
                                      (user_id, day)))
            done = dict(db.execute("""SELECT exercise,count(*) FROM repetitions r
                JOIN training_runs t ON t.id=r.run_id WHERE t.user_id=? AND r.valid
                AND r.completed_at>=? AND r.completed_at<? GROUP BY exercise""",
                (user_id, *day_bounds(day))))
        return {"day": day, "targets": targets, "done": done}

    def runs(self, user_id, before=0):
        with self.connect() as db:
            return [dict(r) for r in db.execute("""
                SELECT t.id,t.started_at,t.ended_at,t.status,t.score,
                       count(r.id) attempts,coalesce(sum(r.valid),0) reps
                FROM training_runs t LEFT JOIN repetitions r ON r.run_id=t.id
                WHERE t.user_id IS ? AND (?=0 OR t.id<?)
                GROUP BY t.id ORDER BY t.id DESC LIMIT 50""", (user_id, before, before))]

    def dashboard(self, user_id, day):
        start = date.fromisoformat(day) - timedelta(days=6)
        with self.connect() as db:
            days = {r["day"]: dict(r) for r in db.execute("""
                SELECT date(completed_at,'localtime') AS day,COUNT(*) AS reps,AVG(r.score) AS score
                FROM repetitions r JOIN training_runs t ON t.id=r.run_id
                WHERE t.user_id=? AND valid AND completed_at>=? AND completed_at<?
                GROUP BY day ORDER BY day""", (user_id, day_bounds(start.isoformat())[0], day_bounds(day)[1]))}
            by_exercise = [dict(r) for r in db.execute("""
                SELECT exercise,COUNT(*) AS reps,AVG(r.score) AS score FROM repetitions r
                JOIN training_runs t ON t.id=r.run_id WHERE t.user_id=? AND valid GROUP BY exercise""", (user_id,))]
            errors = [dict(r) for r in db.execute("""
                SELECT text,COUNT(*) AS count FROM feedback_events f JOIN training_runs t ON t.id=f.run_id
                WHERE t.user_id=? GROUP BY text ORDER BY count DESC LIMIT 5""", (user_id,))]
        daily = []
        for i in range(7):
            key = (start + timedelta(days=i)).isoformat()
            daily.append(days.get(key, dict(day=key, reps=0, score=None)))
        return dict(daily=daily, by_exercise=by_exercise, errors=errors,
                    progress=self.progress(user_id, day))

    def standards(self):
        with self.connect() as db:
            return {row["exercise"]: dict(row) for row in db.execute("SELECT * FROM exercise_standards")}

    def detail(self, run_id, user_id):
        with self.connect() as db:
            run = db.execute("SELECT * FROM training_runs WHERE id=? AND user_id IS ?", (run_id, user_id)).fetchone()
            if not run:
                return None
            reps = [dict(r) for r in db.execute("SELECT * FROM repetitions WHERE run_id=? ORDER BY id", (run_id,))]
            samples = db.execute("SELECT COUNT(*) FROM motion_samples WHERE run_id=?", (run_id,)).fetchone()[0]
            errors = db.execute("""SELECT exercise, text, count(*) AS n FROM feedback_events
                                   WHERE run_id=? GROUP BY exercise,text ORDER BY n DESC,exercise,text""",
                                (run_id,)).fetchall()
        for rep in reps:
            rep["details"] = json.loads(rep["details"])
        return dict(run=dict(run), reps=reps, errors=errors, samples=samples, diagnostics=json.loads(run["diagnostics"] or "{}"))


def day_bounds(day):
    local = datetime.fromisoformat(day)
    return tuple((local + timedelta(days=n)).astimezone(timezone.utc).isoformat(timespec="seconds")
                 for n in (0, 1))
