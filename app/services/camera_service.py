"""USB camera capture owned by the vision worker."""
from __future__ import annotations

import sys
import fcntl
from pathlib import Path


class CameraService:
    """Open and release one OpenCV capture device."""

    def __init__(self, index: int = 0, width: int = 640, height: int = 480,
                 fps: int = 30, pixel_format="auto"):
        self.pixel_format = pixel_format
        self.mode = ""
        self._lock_file = None
        self.index = index
        self.width = width
        self.height = height
        self.fps = fps
        self._capture = None

    def open(self) -> None:
        import cv2

        if self._capture is not None:
            raise RuntimeError("Camera is already open")
        if sys.platform.startswith("linux"):
            backend = cv2.CAP_V4L2
        elif sys.platform == "darwin":
            backend = cv2.CAP_AVFOUNDATION
        else:
            backend = cv2.CAP_ANY
        directory = Path.home() / ".cache" / "workout-coach"
        directory.mkdir(parents=True, exist_ok=True)
        lock = (directory / f"camera-{self.index}.lock").open("a+")
        capture = None
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("摄像头正被另一个训练或诊断进程使用") from exc
            capture = cv2.VideoCapture(self.index, backend)
            if not capture.isOpened():
                raise RuntimeError(f"Cannot open camera {self.index}")
            if self.pixel_format in ("YUYV", "MJPG"):
                capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self.pixel_format))
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            capture.set(cv2.CAP_PROP_FPS, self.fps)
            # Retry the known Pi USB mode only if automatic negotiation selected 5 FPS.
            if (self.pixel_format == "auto" and sys.platform.startswith("linux")
                    and 0 < capture.get(cv2.CAP_PROP_FPS) <= 5):
                capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"YUYV"))
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                capture.set(cv2.CAP_PROP_FPS, self.fps)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            codec = int(capture.get(cv2.CAP_PROP_FOURCC))
            fourcc = "".join(chr((codec >> shift) & 255) for shift in (0, 8, 16, 24))
            self.mode = (f"{capture.get(cv2.CAP_PROP_FRAME_WIDTH):.0f}×"
                         f"{capture.get(cv2.CAP_PROP_FRAME_HEIGHT):.0f} · "
                         f"{capture.get(cv2.CAP_PROP_FPS):g} FPS · "
                         f"{fourcc if fourcc.isprintable() else '自动'}")
            self._capture = capture
            self._lock_file = lock
        except Exception:
            lock.close()
            if capture is not None:
                capture.release()
            raise

    def read(self):
        if self._capture is None:
            raise RuntimeError("Camera is closed")
        ok, frame = self._capture.read()
        return frame if ok else None

    def close(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None
        if self._lock_file:
            self._lock_file.close()
            self._lock_file = None
