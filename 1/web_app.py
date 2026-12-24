"""Local Flask dashboard for configuring and reviewing workout sessions."""
from __future__ import annotations

import argparse
import csv
import io
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Response, flash, jsonify, redirect, render_template, request, url_for

from workout_db import WorkoutStore


ROOT = Path(__file__).resolve().parent
store = WorkoutStore(ROOT / "data" / "workout.sqlite3")
app = Flask(__name__)
app.secret_key = "workout-coach-local-dashboard"

EXERCISES = {
    "squat": "深蹲",
    "pushup": "俯卧撑",
    "plank": "平板支撑",
}


def get_dashboard_data():
    runtime = store.get_runtime()
    if runtime.get("updated_at"):
        try:
            updated = datetime.fromisoformat(runtime["updated_at"])
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - updated).total_seconds()
            if age > 8:
                runtime["running"] = False
                runtime["stale"] = True
        except ValueError:
            runtime["running"] = False
            runtime["stale"] = True
    runtime["exercise_label"] = EXERCISES.get(runtime.get("exercise"), "未选择")
    sessions = store.list_sessions(50)
    for session in sessions:
        session["exercise_label"] = EXERCISES.get(session["exercise"], session["exercise"])
    return {
        "runtime": runtime,
        "stats": store.get_stats(),
        "sessions": sessions,
        "settings": store.get_settings(),
    }


@app.get("/")
def index():
    return render_template("dashboard.html", **get_dashboard_data())


@app.get("/api/status")
def api_status():
    return jsonify(get_dashboard_data())


@app.get("/export.csv")
def export_sessions():
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["ID", "动作", "开始时间(UTC)", "结束时间(UTC)",
                     "训练时长(秒)", "次数", "姿势合格秒数", "状态"])
    status_labels = {"completed": "完成", "interrupted": "中断", "running": "进行中"}
    for item in store.list_sessions(10000):
        writer.writerow([
            item["id"], EXERCISES.get(item["exercise"], item["exercise"]),
            item["started_at"], item["ended_at"] or "",
            round(item["duration_seconds"], 1), item["reps"],
            round(item["good_seconds"], 1), status_labels.get(item["status"], item["status"]),
        ])
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=workout_sessions.csv"},
    )


@app.post("/settings")
def save_settings():
    try:
        exercise = request.form.get("exercise", "squat")
        if exercise not in EXERCISES:
            raise ValueError("动作类型无效")

        def read_int(name: str, minimum: int, maximum: int) -> int:
            value = int(request.form.get(name, ""))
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
            "voice": request.form.get("voice") == "on",
        }
        store.save_settings(values)
        flash("设置已保存。重启动作程序后生效。", "success")
    except (TypeError, ValueError) as exc:
        # Keep the submitted values on screen when validation fails.
        flash(f"保存失败：{exc}", "error")
        return render_template("dashboard.html", **get_dashboard_data(),
                               form_values=request.form), 400
    return redirect(url_for("index"))


def main():
    parser = argparse.ArgumentParser(description="Workout Coach web dashboard")
    parser.add_argument("--host", default="127.0.0.1", help="Use 0.0.0.0 to open it from another LAN device")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
