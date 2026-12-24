"""Nonblocking offline speech feedback."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import sys
import tempfile
import queue
import subprocess
import threading
import time

log = logging.getLogger("workout.speech")


class SpeechService:
    """Queue short Mandarin cues with per-message cooldown."""

    def __init__(self, enabled=False, volume=75, cooldown=5.0):
        self.enabled = enabled
        self.volume = max(0, min(200, int(volume)))
        self.cooldown = cooldown
        self._queue = queue.PriorityQueue(maxsize=8)
        self._last = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._sequence = 0
        self._process = None
        voice_dir = Path.home() / ".local/share/workout-voice"
        self._piper_model = Path(os.environ.get("WORKOUT_PIPER_MODEL") or
                                 voice_dir / "zh_CN-huayan-medium.onnx")
        installed = voice_dir / "venv/bin/piper"
        self._piper = [str(installed)] if installed.is_file() else [sys.executable, "-m", "piper"]

    def start(self):
        if not self.enabled or self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="speech", daemon=True)
        self._thread.start()

    def speak(self, text: str, priority: int = 5) -> bool:
        if not self.enabled or not text or self._stop.is_set():
            return False
        with self._lock:
            now = time.monotonic()
            if now - self._last.get(text, float("-inf")) < self.cooldown:
                return False
            self._sequence += 1
            try:
                self._queue.put_nowait((priority, self._sequence, now, text))
            except queue.Full:
                return False
            self._last[text] = now
            return True

    def _command(self, args, *, timeout, input=None, **kwargs):
        kwargs.pop("check", None)
        with self._lock:
            if self._stop.is_set():
                return
            proc = subprocess.Popen(args, stdin=subprocess.PIPE if input else None, **kwargs)
            self._process = proc
        try:
            proc.communicate(input, timeout=timeout)
            if proc.returncode and not self._stop.is_set():
                raise subprocess.CalledProcessError(proc.returncode, args)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
        finally:
            with self._lock:
                self._process = None

    def _play(self, text, cache_dir):
        if not self._piper_model.is_file():
            raise FileNotFoundError("请先运行项目文件夹里的 Install-Voice.sh")
        wav = Path(cache_dir) / (hashlib.sha256(text.encode()).hexdigest() + ".wav")
        if not wav.is_file():
            staging = wav.with_suffix(".tmp")
            self._command(
                [*self._piper, "-m", str(self._piper_model), "-f", str(staging),
                 "--volume", str(self.volume / 100)],
                input=text + "\n", text=True, encoding="utf-8", timeout=30)
            if self._stop.is_set():
                return
            staging.replace(wav)
        self._command(["aplay", "-q", str(wav)], timeout=20)

    def _run(self):
        with tempfile.TemporaryDirectory(prefix="workout-speech-") as cache_dir:
            while not self._stop.is_set():
                try:
                    _, _, queued, text = self._queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    if time.monotonic() - queued < 3:
                        self._play(text, cache_dir)
                except (OSError, subprocess.SubprocessError):
                    log.exception("Speech playback failed")
                finally:
                    self._queue.task_done()

    def stop(self, drain_seconds=0):
        deadline = time.monotonic() + max(0, drain_seconds)
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.05)
        self._stop.set()
        with self._lock:
            if self._process and self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=0.3)
                except subprocess.TimeoutExpired:
                    self._process.kill()
        if self._thread:
            self._thread.join(timeout=1)
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
