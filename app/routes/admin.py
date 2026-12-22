"""Administrative pages, records, exports, local backup and audit trail."""
import csv
import io
import json
import sqlite3
import tempfile
from pathlib import Path

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify, redirect,
                   render_template, request)

from app.exercise_rules import COUNTER_RULES
from app.models.reports import all_runs, analysis
from app.routes.auth import admin_only, audit, repo
from app.routes.training import LABELS, localtime, service

admin = Blueprint("admin", __name__, url_prefix="/admin")


@admin.before_request
@admin_only
def require_manager():
    pass


def device():
    state = service().status()
    info = {k:state.get(k) for k in ("state","owner","run_id","fps","capture_fps","valid_fps","exercise","reps")}
    if state["owner"]:
        with repo().connect() as db:
            user = db.execute("SELECT username FROM users WHERE id=?", (state["owner"],)).fetchone()
            info["username"] = user["username"] if user else "未知"
    return info


@admin.get("")
@admin.get("/")
def overview():
    with repo().connect() as db:
        stats = db.execute("""SELECT (SELECT count(*) FROM users WHERE enabled>=0 AND NOT admin) users,
            (SELECT count(*) FROM users WHERE enabled=0 AND NOT admin) disabled,
            (SELECT count(*) FROM training_runs) runs,
            (SELECT count(*) FROM repetitions WHERE valid) reps,
            (SELECT count(*) FROM repetitions WHERE NOT valid) missed""").fetchone()
        exercises = db.execute("""SELECT exercise,sum(valid) reps,count(*) attempts,
            avg(CASE WHEN valid THEN score END) score FROM repetitions GROUP BY exercise ORDER BY reps DESC""").fetchall()
        errors = db.execute("""SELECT text,count(*) n FROM feedback_events GROUP BY text
                             ORDER BY n DESC,text LIMIT 8""").fetchall()
        runs = all_runs(db, limit=6)
    return render_template("admin_home.html", stats=stats, exercises=exercises,
                           errors=errors, runs=runs, labels=LABELS, live=device())


@admin.get("/status")
def status():
    return jsonify(device())


@admin.post("/stop")
def force_stop():
    rid = request.form.get("run_id", type=int)
    if not rid or not service().request_stop(testing=False, run_id=rid):
        return jsonify(error="这次训练已经结束，设备状态已更新"), 409
    with repo().connect() as db:
        audit(db, "管理员结束训练", rid)
    return jsonify(stopping=True), 202


@admin.get("/users")
def users():
    with repo().connect() as db:
        users = db.execute("""SELECT u.id,username,nickname,gender,age,height,weight,admin,enabled,
            created_at,count(t.id) runs FROM users u LEFT JOIN training_runs t ON t.user_id=u.id
            WHERE enabled>=0 GROUP BY u.id ORDER BY u.id DESC""").fetchall()
    return render_template("users.html", users=users)


@admin.get("/users/<int:uid>")
def member(uid):
    with repo().connect() as db:
        user = db.execute("""SELECT id,username,nickname,gender,age,height,weight,admin,enabled,created_at
                           FROM users WHERE id=?""", (uid,)).fetchone()
    if not user:
        abort(404)
    return render_template("member.html", member=user, labels=LABELS, data=analysis(repo(),uid,"day"))


@admin.get("/device")
def settings():
    return render_template("dashboard.html", settings=current_app.extensions["workout_store"].get_settings(),
                           live=service().status(), labels=LABELS, standards=repo().standards(),
                           defaults=COUNTER_RULES)


@admin.post("/standards")
def save_standards():
    updates = []
    try:
        for name, default in COUNTER_RULES.items():
            peak = int(request.form.get("peak_" + name, ""))
            target = int(request.form.get("range_" + name, ""))
            if not 1 <= peak < default.start or not 1 <= target <= 180:
                raise ValueError
            updates.append((peak, target, name))
    except ValueError:
        flash("角度无效。请核对每个动作的数值范围。")
        return redirect("/admin/device")
    with repo().connect() as db:
        db.executemany("UPDATE exercise_standards SET peak=?,range_target=? WHERE exercise=?", updates)
        audit(db, "修改动作标准")
    flash("动作标准已保存，下次开始训练时生效。")
    return redirect("/admin/device")


@admin.get("/runs")
def records():
    uid = request.args.get("user", type=int)
    before = request.args.get("before", 0, type=int)
    with repo().connect() as db:
        runs = all_runs(db, uid, before)
        users = db.execute("SELECT id,username FROM users ORDER BY id DESC").fetchall()
        old = db.execute("""SELECT * FROM sessions WHERE (?=0 OR id<?) ORDER BY id DESC LIMIT 50""",
                         (before, before)).fetchall() if uid is None else []
        goals = db.execute("SELECT * FROM daily_goals ORDER BY day DESC").fetchall() if uid is None else []
    return render_template("admin_runs.html", runs=runs, users=users, uid=uid, old=old,
                           goals=goals, labels=LABELS, legacy=request.args.get("legacy")=="1")


@admin.get("/runs/<int:rid>")
def detail(rid):
    with repo().connect() as db:
        row = db.execute("""SELECT t.user_id,u.username FROM training_runs t
                            LEFT JOIN users u ON t.user_id=u.id WHERE t.id=?""", (rid,)).fetchone()
    if not row:
        abort(404)
    result = repo().detail(rid, row["user_id"])
    if not result:
        abort(404)
    return render_template("training_detail.html", result=result, labels=LABELS, account=row["username"])


@admin.post("/runs/<int:rid>/delete")
def delete(rid):
    if request.form.get("confirm") != str(rid):
        abort(400)
    legacy = request.form.get("legacy") == "1"
    with repo().connect() as db:
        db.execute("BEGIN IMMEDIATE")
        parent = "sessions" if legacy else "training_runs"
        run = db.execute(f"SELECT status FROM {parent} WHERE id=?", (rid,)).fetchone()
        if not run:
            abort(404)
        if run["status"] == "running":
            abort(409, "请先结束训练")
        if not legacy:
            for table in ("feedback_events","motion_samples","repetitions","saved_batches"):
                db.execute(f"DELETE FROM {table} WHERE run_id=?", (rid,))
        db.execute(f"DELETE FROM {parent} WHERE id=?", (rid,))
        audit(db, "删除旧版记录" if legacy else "删除训练记录", rid)
    if not legacy:
        service().forget(rid)
    flash("记录已删除，统计已更新")
    return redirect("/admin/runs?legacy=1" if legacy else "/admin/runs")


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@admin.post("/export")
def export():
    uid = request.form.get("user", type=int)
    repository = repo()
    with repository.connect() as db:
        audit(db, "导出训练数据", "全部" if uid is None else uid)

    def rows():
        yield "\ufeff"
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        def record(values):
            output.seek(0)
            output.truncate()
            writer.writerow([safe_cell(v) for v in values])
            return output.getvalue()
        yield record(["训练编号","用户编号","账号","开始时间","结束时间","状态","动作","记录时间",
                      "有效","分数","错误类型","建议","关节角度及评分明细"])
        with repository.connect() as db:
            for row in db.execute("""SELECT t.id,t.user_id,u.username,t.started_at,t.ended_at,t.status,
                    r.exercise,r.completed_at,r.valid,r.score,r.details FROM training_runs t
                    LEFT JOIN users u ON u.id=t.user_id LEFT JOIN repetitions r ON r.run_id=t.id
                    WHERE (? IS NULL OR t.user_id=? OR (?=0 AND t.user_id IS NULL))
                    ORDER BY t.id,r.id""", (uid,uid,uid)):
                data = json.loads(row["details"] or "{}")
                errors = [dim["code"] for dim in data.get("dimensions", []) if dim.get("code")]
                if data.get("failure"):
                    errors.append(data["failure"])
                yield record([row["id"], row["user_id"], row["username"] or "未分配",
                              localtime(row["started_at"]), localtime(row["ended_at"]), row["status"],
                              LABELS.get(row["exercise"], ""),localtime(row["completed_at"]),
                              row["valid"],row["score"]," / ".join(errors),
                              " / ".join(data.get("feedback", [])), row["details"]])
    return Response(rows(), mimetype="text/csv",
                    headers={"Content-Disposition":"attachment; filename=workout-report.csv"})


@admin.get("/logs")
def logs():
    before = request.args.get("before", 0, type=int)
    with repo().connect() as db:
        events = db.execute("""SELECT e.*,u.username FROM audit_events e LEFT JOIN users u ON e.actor=u.id
                        WHERE (?=0 OR e.id<?) ORDER BY e.id DESC LIMIT 80""", (before, before)).fetchall()
    lines = []
    path = Path(current_app.config["LOG_DIRECTORY"]) / "application.log"
    if path.is_file():
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 32768))
            lines = stream.read().decode("utf-8", "replace").splitlines()[-80:]
    return render_template("logs.html", events=events, lines=lines)


@admin.post("/backup")
def backup():
    """Create an offline snapshot on the Pi, keeping credential hashes off HTTP."""
    base = Path(repo().path).resolve().parent / "backups"
    base.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=base, prefix="workout-", suffix=".sqlite3", delete=False) as f:
        path = Path(f.name)
    try:
        with repo().connect() as db, sqlite3.connect(path) as snapshot:
            db.backup(snapshot)
            snapshot.execute("DELETE FROM logins")
            snapshot.commit()
            if snapshot.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("备份自检失败")
            audit(db, "备份数据库", path.name)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    flash(f"备份已保存在树莓派 {path}")
    return redirect("/admin/logs")
