"""Workout form coach for Raspberry Pi 4 + MediaPipe Tasks (1.4+).

Place pose_landmarker_lite.task beside this file. Run:
  python3 main.py --exercise squat
Keys: 1=squat, 2=push-up, 3=plank, q=quit.
"""
from __future__ import annotations

import argparse
import math
import multiprocessing
import queue
import shutil
import subprocess
import time
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python
from mediapipe.tasks.python import vision

from workout_db import WorkoutStore


def angle(a, b, c):
    va = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    vc = np.asarray(c, dtype=float) - np.asarray(b, dtype=float)
    den = np.linalg.norm(va) * np.linalg.norm(vc)
    if den < 1e-8:
        return 0.0
    return math.degrees(math.acos(float(np.clip(np.dot(va, vc) / den, -1, 1))))


def mid(p, q):
    return ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)


class Camera:
    def __init__(self, width, height, index):
        # This setup uses a USB UVC webcam. Open its V4L2 device node directly:
        # /dev/video0 is the image stream; /dev/video1 on this webcam is metadata.
        self.picam = None
        device = f"/dev/video{index}"
        self.cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
        # This UVC webcam exposes both 5 FPS and 30 FPS at 640x480 YUYV.
        # Request the faster advertised mode explicitly; otherwise V4L2 may
        # leave the stream at its 5 FPS default.
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"YUYV"))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_FPS, 30)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not self.cap.isOpened():
            self.cap.release()
            raise RuntimeError(f"Could not open {device}. For this USB webcam, use --camera 0")

    def read(self):
        ok, frame = self.cap.read()
        return frame if ok else None

    def close(self):
        if hasattr(self, "cap"):
            self.cap.release()


class Workout:
    def __init__(self, exercise):
        self.exercise = exercise
        self.reps = 0
        self.phase = "up"
        self.good_seconds = 0.0
        self.last_time = None
        self.last_speak = 0.0

    def update(self, p, now):
        dt = min(now - self.last_time, 0.2) if self.last_time else 0.0
        self.last_time = now
        good = False
        if self.exercise == "squat":
            hip, knee, ankle = mid(p[23], p[24]), mid(p[25], p[26]), mid(p[27], p[28])
            a = angle(hip, knee, ankle)
            good = 75 <= a <= 115
            cue = "Squat deeper" if a > 115 else "Keep knees stable"
            if a < 75:
                cue = "Good depth; stand up with control"
            if a < 115 and self.phase == "up":
                self.phase = "down"
            elif a > 155 and self.phase == "down":
                self.reps += 1
                self.phase = "up"
                cue = "Rep complete"
        elif self.exercise == "pushup":
            shoulder, elbow, wrist = mid(p[11], p[12]), mid(p[13], p[14]), mid(p[15], p[16])
            hip, knee = mid(p[23], p[24]), mid(p[25], p[26])
            elbow_a = angle(shoulder, elbow, wrist)
            body_a = angle(shoulder, hip, knee)
            good = body_a > 155
            cue = "Keep a straight body" if not good else ("Lower your body" if elbow_a > 100 else "Push up")
            if elbow_a < 100 and self.phase == "up":
                self.phase = "down"
            elif elbow_a > 155 and self.phase == "down":
                self.reps += 1
                self.phase = "up"
                cue = "Rep complete"
        else:
            shoulder, hip, ankle = mid(p[11], p[12]), mid(p[23], p[24]), mid(p[27], p[28])
            good = angle(shoulder, hip, ankle) > 160
            cue = "Plank form is good" if good else "Brace core; keep body straight"
            if good:
                self.good_seconds += dt
        return cue, good


def draw_pose(frame, points):
    # COCO/BlazePose landmark indices for the visible body skeleton.
    links = [(11, 12), (11, 13), (13, 15), (12, 14), (14, 16),
             (11, 23), (12, 24), (23, 24), (23, 25), (25, 27),
             (24, 26), (26, 28), (27, 31), (28, 32)]
    h, w = frame.shape[:2]
    for i, pt in points.items():
        cv2.circle(frame, (int(pt[0] * w), int(pt[1] * h)), 4, (0, 230, 80), -1)
    for a, b in links:
        if a in points and b in points:
            cv2.line(frame, (int(points[a][0] * w), int(points[a][1] * h)),
                     (int(points[b][0] * w), int(points[b][1] * h)), (255, 190, 40), 2, cv2.LINE_AA)


def rounded_panel(image, x, y, width, height, radius, color):
    x2, y2 = x + width - 1, y + height - 1
    cv2.rectangle(image, (x + radius, y), (x2 - radius, y2), color, -1)
    cv2.rectangle(image, (x, y + radius), (x2, y2 - radius), color, -1)
    for cx, cy in ((x + radius, y + radius), (x2 - radius, y + radius),
                   (x + radius, y2 - radius), (x2 - radius, y2 - radius)):
        cv2.circle(image, (cx, cy), radius, color, -1, cv2.LINE_AA)


def draw_hud(frame, exercise, workout, cue, display_fps, inference_fps, form_good):
    h, w = frame.shape[:2]
    panel = frame.copy()
    dark = (18, 24, 34)
    rounded_panel(panel, 14, 12, w - 28, 98, 14, dark)
    rounded_panel(panel, 14, h - 68, w - 28, 56, 14, dark)
    cv2.addWeighted(panel, 0.84, frame, 0.16, 0, frame)

    # Header: workout, current count/time, and separate camera/pose rates.
    cv2.rectangle(frame, (25, 25), (30, 96), (70, 205, 255), -1)
    cv2.line(frame, (232, 27), (232, 95), (72, 82, 96), 1, cv2.LINE_AA)
    cv2.line(frame, (402, 27), (402, 95), (72, 82, 96), 1, cv2.LINE_AA)
    cv2.putText(frame, "WORKOUT", (43, 43), cv2.FONT_HERSHEY_SIMPLEX,
                0.42, (166, 182, 199), 1, cv2.LINE_AA)
    cv2.putText(frame, exercise.upper(), (42, 81), cv2.FONT_HERSHEY_SIMPLEX,
                0.92, (245, 248, 252), 2, cv2.LINE_AA)

    metric_label = "TIME" if workout.exercise == "plank" else "REPS"
    metric_value = f"{int(workout.good_seconds):02d}s" if workout.exercise == "plank" else f"{workout.reps:02d}"
    cv2.putText(frame, metric_label, (252, 43), cv2.FONT_HERSHEY_SIMPLEX,
                0.42, (166, 182, 199), 1, cv2.LINE_AA)
    cv2.putText(frame, metric_value, (250, 83), cv2.FONT_HERSHEY_SIMPLEX,
                1.0, (90, 225, 190), 2, cv2.LINE_AA)

    cv2.putText(frame, f"LIVE  {display_fps:4.1f} FPS", (421, 49),
                cv2.FONT_HERSHEY_SIMPLEX, 0.49, (235, 240, 246), 1, cv2.LINE_AA)
    cv2.putText(frame, f"POSE  {inference_fps:4.1f} FPS", (421, 79),
                cv2.FONT_HERSHEY_SIMPLEX, 0.49, (90, 205, 255), 1, cv2.LINE_AA)

    # Coaching tip and keyboard shortcuts.
    status_color = (85, 220, 145) if form_good else (80, 185, 255)
    cv2.circle(frame, (33, h - 43), 5, status_color, -1, cv2.LINE_AA)
    cv2.putText(frame, cue[:72], (47, h - 39), cv2.FONT_HERSHEY_SIMPLEX,
                0.48, (245, 248, 252), 1, cv2.LINE_AA)
    cv2.putText(frame, "1 SQUAT   2 PUSH-UP   3 PLANK   Q QUIT", (29, h - 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.34, (166, 182, 199), 1, cv2.LINE_AA)


def publish_latest(target_queue, item):
    """Keep only the newest item so slow inference never builds a frame backlog."""
    try:
        target_queue.put_nowait(item)
        return
    except queue.Full:
        pass
    try:
        target_queue.get_nowait()
    except queue.Empty:
        pass
    try:
        target_queue.put_nowait(item)
    except queue.Full:
        pass


def pose_worker(model_path, frame_queue, result_queue):
    """Run MediaPipe in its own process so inference cannot stall the preview loop."""
    try:
        options = vision.PoseLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=model_path),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
            min_pose_detection_confidence=0.5,
            min_pose_presence_confidence=0.5,
            min_tracking_confidence=0.5)
        with vision.PoseLandmarker.create_from_options(options) as landmarker:
            while True:
                item = frame_queue.get()
                if item is None:
                    break
                rgb, timestamp_ms = item
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                result = landmarker.detect_for_video(image, timestamp_ms)
                if result.pose_landmarks:
                    lms = result.pose_landmarks[0]
                    points = {i: (lms[i].x, lms[i].y) for i in range(len(lms))
                              if lms[i].visibility is None or lms[i].visibility > 0.4}
                else:
                    points = None
                publish_latest(result_queue, ("result", points))
    except Exception as exc:
        publish_latest(result_queue, ("error", f"{type(exc).__name__}: {exc}"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exercise", choices=["squat", "pushup", "plank"])
    parser.add_argument("--camera", type=int, help="V4L2 camera number, e.g. 0 for /dev/video0")
    parser.add_argument("--width", type=int)
    parser.add_argument("--height", type=int)
    voice = parser.add_mutually_exclusive_group()
    voice.add_argument("--voice", dest="voice", action="store_true")
    voice.add_argument("--no-voice", dest="voice", action="store_false")
    parser.set_defaults(voice=None)
    parser.add_argument("--infer-every", type=int, help="Submit a pose frame every N camera frames")
    parser.add_argument("--infer-width", type=int, help="Lower value can improve inference speed")
    parser.add_argument("--model", default=str(Path(__file__).with_name("pose_landmarker_lite.task")))
    args = parser.parse_args()

    store = WorkoutStore(Path(__file__).with_name("data") / "workout.sqlite3")
    store.interrupt_old_sessions()
    saved = store.get_settings()
    args.exercise = args.exercise or saved["exercise"]
    args.camera = saved["camera"] if args.camera is None else args.camera
    args.width = saved["width"] if args.width is None else args.width
    args.height = saved["height"] if args.height is None else args.height
    args.infer_every = saved["infer_every"] if args.infer_every is None else args.infer_every
    args.infer_width = saved["infer_width"] if args.infer_width is None else args.infer_width
    args.voice = saved["voice"] if args.voice is None else args.voice

    if args.width <= 0 or args.height <= 0 or args.infer_every <= 0 or args.infer_width <= 0:
        parser.error("width, height, infer-every and infer-width must be positive")
    model = Path(args.model)
    if not model.is_file():
        raise FileNotFoundError(f"Pose model not found: {model}. Put pose_landmarker_lite.task beside main.py.")

    labels = {"squat": "Squat", "pushup": "Push-up", "plank": "Plank"}
    camera = None
    workout = Workout(args.exercise)
    cue = "Move back so your full body is visible"
    required = [11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28]
    last_ms = 0
    cached_points = None
    frame_count = inference_count = frame_index = 0
    fps_start = time.monotonic()
    display_fps = inference_fps = 0.0
    form_good = False
    frame_queue = result_queue = worker = None
    worker_started = False
    session_id = None
    session_started = time.monotonic()
    last_db_update = 0.0
    last_error = ""
    clean_exit = False
    infer_every = max(1, args.infer_every)
    store.set_runtime(running=False, exercise=args.exercise,
                      camera_device=f"/dev/video{args.camera}", live_fps=0,
                      pose_fps=0, reps=0, good_seconds=0,
                      cue="正在启动", last_error="")
    try:
        camera = Camera(args.width, args.height, args.camera)
        session_id = store.start_session(workout.exercise)
        context = multiprocessing.get_context("spawn")
        frame_queue = context.Queue(maxsize=1)
        result_queue = context.Queue(maxsize=1)
        worker = context.Process(target=pose_worker,
                                 args=(str(model), frame_queue, result_queue),
                                 name="pose-inference")
        worker.start()
        worker_started = True
        store.set_runtime(running=True, exercise=workout.exercise,
                          camera_device=f"/dev/video{args.camera}",
                          cue=cue, last_error="")
        while True:
            frame = camera.read()
            if frame is None:
                time.sleep(0.005)
                continue
            # Mirror before inference so the preview and landmark overlay stay aligned.
            frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            now = time.monotonic()
            frame_count += 1
            frame_index += 1

            while True:
                try:
                    message_type, payload = result_queue.get_nowait()
                except queue.Empty:
                    break
                if message_type == "error":
                    cue = "Pose model error; check terminal"
                    form_good = False
                    last_error = str(payload)
                    print(f"Pose worker error: {payload}")
                    continue
                last_error = ""
                inference_count += 1
                if payload:
                    cached_points = payload
                    if all(i in cached_points for i in required):
                        cue, form_good = workout.update(cached_points, now)
                        if args.voice and now - workout.last_speak > 4 and shutil.which("espeak-ng"):
                            subprocess.Popen(["espeak-ng", "-v", "cmn", cue],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                            workout.last_speak = now
                    else:
                        form_good = False
                        cue = "Move back; keep your full body in view"
                else:
                    cached_points = {}
                    form_good = False
                    cue = "No pose found; improve lighting"

            if frame_index == 1 or frame_index % infer_every == 0:
                infer_w = min(args.infer_width, w)
                infer_h = max(1, int(h * infer_w / w))
                small = cv2.resize(frame, (infer_w, infer_h), interpolation=cv2.INTER_AREA)
                rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
                timestamp_ms = max(int(now * 1000), last_ms + 1)
                last_ms = timestamp_ms
                publish_latest(frame_queue, (rgb, timestamp_ms))

            if cached_points:
                draw_pose(frame, cached_points)
            elapsed = now - fps_start
            if elapsed >= 1.0:
                display_fps = frame_count / elapsed
                inference_fps = inference_count / elapsed
                frame_count = inference_count = 0
                fps_start = now
            if now - last_db_update >= 1.0:
                store.update_session(session_id, now - session_started,
                                     workout.reps, workout.good_seconds)
                store.set_runtime(running=True, exercise=workout.exercise,
                                  camera_device=f"/dev/video{args.camera}",
                                  live_fps=display_fps, pose_fps=inference_fps,
                                  reps=workout.reps, good_seconds=workout.good_seconds,
                                  cue=cue, last_error=last_error)
                last_db_update = now
            draw_hud(frame, labels[workout.exercise], workout, cue,
                     display_fps, inference_fps, form_good)
            cv2.imshow("Workout Coach", frame)
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                clean_exit = True
                break
            if key in (ord("1"), ord("2"), ord("3")):
                next_exercise = {ord("1"): "squat", ord("2"): "pushup", ord("3"): "plank"}[key]
                if next_exercise != workout.exercise:
                    now = time.monotonic()
                    store.finish_session(session_id, now - session_started,
                                         workout.reps, workout.good_seconds)
                    workout = Workout(next_exercise)
                    session_id = store.start_session(workout.exercise)
                    session_started = now
                    cue = "Move back so your full body is visible"
                    cached_points = None
                    form_good = False
    except Exception as exc:
        last_error = f"{type(exc).__name__}: {exc}"
        store.set_runtime(running=False, exercise=workout.exercise,
                          camera_device=f"/dev/video{args.camera}",
                          cue="程序启动或运行失败", last_error=last_error)
        raise
    finally:
        if frame_queue is not None:
            publish_latest(frame_queue, None)
        if worker_started and worker is not None:
            worker.join(timeout=5)
            if worker.is_alive():
                worker.terminate()
                worker.join()
        if frame_queue is not None:
            frame_queue.close()
        if result_queue is not None:
            result_queue.close()
        if camera is not None:
            camera.close()
        cv2.destroyAllWindows()
        if session_id is not None:
            duration = time.monotonic() - session_started
            store.finish_session(session_id, duration, workout.reps,
                                 workout.good_seconds,
                                 status="completed" if clean_exit else "interrupted")
        store.set_runtime(running=False, exercise=workout.exercise,
                          camera_device=f"/dev/video{args.camera}",
                          live_fps=display_fps, pose_fps=inference_fps,
                          reps=workout.reps, good_seconds=workout.good_seconds,
                          cue=("程序已停止" if clean_exit else
                               ("程序异常退出" if last_error else "程序已停止")),
                          last_error=last_error)


if __name__ == "__main__":
    main()
