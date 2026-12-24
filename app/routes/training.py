"""Authenticated live training, goals, history and exports."""
import csv
import io
import json
import time
import secrets
import threading
from datetime import date, datetime, timezone

from flask import (Blueprint, Response, abort, current_app, g, jsonify, redirect, render_template,
                   request, url_for)
from app.routes.auth import lookup, repo

training = Blueprint("training", __name__)
LABELS = {"squat": "深蹲", "pushup": "俯卧撑", "lunge": "弓步蹲", "curl": "哑铃弯举"}


class StreamTickets:
    """Short-lived, single-use handoff for native MJPEG images."""
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = {}

    def issue(self, token):
        now = time.monotonic()
        key = secrets.token_urlsafe(24)
        with self.lock:
            self.pending = {k:v for k,v in self.pending.items() if v[1] > now}
            if len(self.pending) >= 128:
                abort(429)
            self.pending[key] = (token, now + 12)
        return key

    def take(self, key):
        with self.lock:
            token, expiry = self.pending.pop(key, ("", 0))
        return token if time.monotonic() < expiry else ""


@training.post("/api/training/preview")
def preview_ticket():
    if not service().preview(g.user["id"], request.form.get("run", type=int))[0]:
        abort(403)
    return jsonify(ticket=current_app.extensions["stream_tickets"].issue(g.token))


def service():
    return current_app.extensions["training_service"]


@training.app_template_filter("localtime")
def localtime(value):
    if not value:
        return "—"
    dt = datetime.fromisoformat(value)
    if not dt.tzinfo:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


@training.get("/training")
def home():
    data = repo().dashboard(g.user["id"], date.today().isoformat())
    single = current_app.extensions["workout_store"].get_settings().get("max_poses") == 1
    return render_template("training.html", data=data, labels=LABELS, single=single)


@training.get("/training/history")
def history():
    runs = repo().runs(g.user["id"], request.args.get("before", 0, type=int))
    return render_template("history.html", runs=runs, archive=False)


@training.get("/api/training/status")
def status():
    info = service().status()
    if info.pop("owner") != g.user["id"] or "results" in info:
        info = {"state": "busy" if info["state"] in ("starting", "running", "stopping", "testing") else "stopped"}
    if request.args.get("progress") == "1":
        info["progress"] = repo().progress(g.user["id"], date.today().isoformat())
    return jsonify(info)


@training.post("/api/training/start")
def start():
    choices = request.form.getlist("exercise")
    if len(choices) != 1 or choices[0] not in LABELS:
        return jsonify(error="请选择一个训练动作"), 400
    settings = current_app.extensions["workout_store"].get_settings()
    settings["standards"] = repo().standards()
    ok = service().start(settings, g.user["id"], choices[0])
    return jsonify(started=ok), 200 if ok else 409


@training.post("/api/training/stop")
def stop():
    ok = service().request_stop(g.user["id"], testing=False)
    return jsonify(stopping=ok), 202 if ok else 409


@training.post("/goals")
def goals():
    try:
        day = date.fromisoformat(request.form["day"]).isoformat()
        repo().set_goal(g.user["id"], day, request.form["exercise"], int(request.form["target"]))
    except (KeyError, ValueError):
        abort(400)
    return redirect(url_for("training.home", _anchor="goals"))


@training.get("/training/history/<int:run_id>")
def detail(run_id):
    archive = request.args.get("archive") == "1" and g.user["admin"]
    result = repo().detail(run_id, None if archive else g.user["id"])
    if result is None:
        abort(404)
    return render_template("training_detail.html", result=result, labels=LABELS, archive=archive)


@training.route("/training/export.csv", methods=["GET","POST"])
def export():
    uid, repository = g.user["id"], repo()

    def rows():
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        yield "\ufeff训练编号,开始时间,结束时间,状态,动作,结果,得分,详情\r\n"
        with repository.connect() as db:
            for row in db.execute("""SELECT t.id,t.started_at,t.ended_at,t.status,r.exercise,
                r.valid,r.score,r.details FROM training_runs t LEFT JOIN repetitions r ON t.id=r.run_id
                WHERE t.user_id=? ORDER BY t.id,r.id""", (uid,)):
                outcome = ("有效" if row["valid"] else "未计数") if row["exercise"] else ""
                writer.writerow([row["id"], localtime(row["started_at"]), localtime(row["ended_at"]),
                                 row["status"], LABELS.get(row["exercise"], ""), outcome,
                                 row["score"], row["details"]])
                yield output.getvalue()
                output.seek(0)
                output.truncate()
    return Response(rows(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=training.csv"})


@training.get("/training/video")
def video():
    trainer, repository = service(), repo()
    owner, token = g.user["id"], g.token
    run_id = request.args.get("run", type=int) or trainer.status().get("run_id")
    mirror = request.args.get("mirror") == "1"
    if not trainer.preview(owner, run_id)[0]:
        abort(403)

    def frames():
        last, checked = None, 0
        while True:
            now = time.monotonic()
            if now - checked >= 1:
                if not lookup(repository, token):
                    return
                checked = now
            vision, state = trainer.preview(owner, run_id)
            if not vision:
                return
            stamp = vision.snapshot().timestamp
            if stamp != last:
                last = stamp
                name = state.get("exercise") or "waiting"
                data = vision.jpeg(mirror, name, state["reps"].get(name, 0), state["phase"])
                if data:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + data + b"\r\n"
            time.sleep(max(0.005, 1 / 18 - (time.monotonic() - now)))
    return Response(frames(), mimetype="multipart/x-mixed-replace; boundary=frame")


@training.get("/insights")
def insights():
    from app.models.reports import analysis
    period = request.args.get("period", "day")
    if period not in ("day", "week", "month"):
        abort(400)
    return render_template("insights.html", labels=LABELS, data=analysis(repo(), g.user["id"], period))


@training.post("/training/history/<int:rid>/samples")
def samples(rid):
    repository = repo()
    with repository.connect() as db:
        row = db.execute("SELECT user_id FROM training_runs WHERE id=?", (rid,)).fetchone()
        if not row or (not g.user["admin"] and row["user_id"] != g.user["id"]):
            abort(404)
    return samples_response(repository, rid)


def samples_response(repository, rid):
    def rows():
        yield "\ufeff"
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        fields = ("side","knee","elbow","hip","torso","arm","body","visibility",
                  "reason","capture_fps","fps","valid_fps","processing_ms")
        writer.writerow(["经过秒数","动作","阶段","侧别","膝角","肘角","髋角","躯干倾角","上臂角",
                         "身体角度","可见度","识别状态","采集FPS","推理FPS","有效FPS","推理毫秒"])
        yield output.getvalue()
        with repository.connect() as db:
            for item in db.execute("SELECT * FROM motion_samples WHERE run_id=? ORDER BY id", (rid,)):
                output.seek(0)
                output.truncate()
                data = json.loads(item["metrics"])
                writer.writerow([round(item["elapsed"],3),LABELS.get(item["exercise"],""),
                                 item["phase"], *(data.get(key) for key in fields)])
                yield output.getvalue()
    return Response(rows(),mimetype="text/csv",
                    headers={"Content-Disposition":f"attachment; filename=angles-{rid}.csv"})
