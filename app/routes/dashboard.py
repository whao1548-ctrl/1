"""Dashboard routes for the existing workout prototype."""
import csv
import io
from app.routes.auth import admin_only, repo, audit
from app.routes.training import localtime

from flask import Blueprint, Response, g, current_app, flash, jsonify, redirect, render_template, request
from werkzeug.local import LocalProxy

dashboard = Blueprint("dashboard", __name__)
store = LocalProxy(lambda: current_app.extensions["workout_store"])

EXERCISES = {
    "squat": "深蹲",
    "pushup": "俯卧撑",
}


@dashboard.get("/")
def index():
    return redirect("/login")


@dashboard.get("/prototype")
@admin_only
def prototype():
    return redirect("/admin")


@dashboard.get("/api/status")
@admin_only
def api_status():
    return jsonify(settings=store.get_settings(), stats=store.get_stats(),
                   state=current_app.extensions["training_service"].status()["state"])


@dashboard.route("/export.csv", methods=["GET","POST"])
@admin_only
def export_sessions():
    repository = repo()
    def records():
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["ID", "动作", "开始时间(设备当地)", "结束时间(设备当地)",
                         "训练时长(秒)", "次数", "姿势合格秒数", "状态"])
        yield "\ufeff" + output.getvalue()
        status_labels = {"completed": "完成", "interrupted": "中断", "running": "进行中"}
        with repository.connect() as db:
            for item in db.execute("SELECT * FROM sessions ORDER BY id DESC"):
                output.seek(0)
                output.truncate()
                writer.writerow([
                    item["id"], EXERCISES.get(item["exercise"], item["exercise"]),
                    localtime(item["started_at"]), localtime(item["ended_at"]),
                    round(item["duration_seconds"], 1), item["reps"],
                    round(item["good_seconds"], 1), status_labels.get(item["status"], item["status"]),
                ])
                yield output.getvalue()
    return Response(records(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=workout_sessions.csv"})


@dashboard.post("/settings")
@admin_only
def save_settings():
    try:
        existing = store.get_settings()
        exercise = request.form.get("exercise", existing["exercise"])
        if exercise not in EXERCISES:
            raise ValueError("动作类型无效")

        def read_int(name: str, minimum: int, maximum: int) -> int:
            value = int(request.form.get(name, existing.get(name, "")))
            if not minimum <= value <= maximum:
                raise ValueError(f"{name} 超出允许范围")
            return value

        resolutions = {"640x480": (640, 480), "320x240": (320, 240)}
        resolution = request.form.get("resolution", "640x480")
        if resolution not in resolutions:
            raise ValueError("画面尺寸无效")
        width, height = resolutions[resolution]
        values = {
            "exercise": exercise,
            "camera": read_int("camera", 0, 32),
            "width": width,
            "height": height,
            "infer_every": read_int("infer_every", 1, 120),
            "infer_width": read_int("infer_width", 160, 1280),
            "max_poses": int(request.form.get("max_poses", 2)),
            "capture_fps": read_int("capture_fps", 1, 60),
            "feedback_level": request.form.get("feedback_level", existing["feedback_level"]),
            "voice": request.form.get("voice") == "on",
            "pixel_format": request.form.get("pixel_format", "auto"),
        }
        if values["pixel_format"] not in ("auto", "YUYV", "MJPG"):
            raise ValueError("视频格式无效")
        if values["max_poses"] not in (1, 2):
            raise ValueError("人数设置无效")
        if values["feedback_level"] not in ("low", "normal", "high"):
            raise ValueError("请选择有效的反馈灵敏度")
        store.save_settings(values)
        with repo().connect() as db:
            audit(db, "更新设备设置")
        flash("设置已保存，下次开始训练时生效。", "success")
    except (TypeError, ValueError) as exc:
        flash(f"保存失败：{exc}", "error")
        return redirect("/admin/device")
    return redirect("/admin/device")


@dashboard.route("/api/benchmark", methods=["GET", "POST"])
@admin_only
def benchmark():
    trainer = current_app.extensions["training_service"]
    if request.method == "POST":
        if not trainer.benchmark(store.get_settings(), g.user["id"]):
            return jsonify(error="设备正忙，请先结束当前训练"), 409
    status = trainer.status()
    if status.get("owner") != g.user["id"] or "results" not in status:
        return jsonify(state="idle")
    return jsonify({k:status[k] for k in ("state","results","width","error","cancelled") if k in status})


@dashboard.post("/api/benchmark/stop")
@admin_only
def cancel_benchmark():
    trainer = current_app.extensions["training_service"]
    return jsonify(stopping=trainer.request_stop(g.user["id"], testing=True))
