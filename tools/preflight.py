"""Exercise the model and the web application without opening the camera."""
import os
import platform
import tempfile
from pathlib import Path

import numpy as np

from app import create_app
from app.services.pose_service import PoseService
from config import ROOT


def main():
    print(f"系统 {platform.system()} {platform.machine()} · Python {platform.python_version()}")
    pose = PoseService(ROOT / "pose_landmarker_lite.task")
    try:
        pose.open()
        state, _ = pose.detect(np.zeros((240, 320, 3), dtype=np.uint8), 100)
        if state != "no_pose":
            raise RuntimeError("模型自检未通过")
    finally:
        pose.close()
    with tempfile.TemporaryDirectory() as tmp:
        db = os.environ.get("WORKOUT_CHECK_COPY") or str(Path(tmp) / "test.db")
        app = create_app(dict(TESTING=True, DATABASE=db))
        client = app.test_client()
        if (any(client.get(url).status_code != 200 for url in ("/login","/register","/admin/login"))
                or client.get("/api/training/status").status_code != 401
                or client.get("/admin/status").status_code != 401):
            raise RuntimeError("登录页自检未通过")
        with app.extensions["training_repository"].connect() as conn:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("数据库自检未通过")
    print("模型、数据库和登录页通过自检。未启用摄像头。")


if __name__ == "__main__":
    main()
