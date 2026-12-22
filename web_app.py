"""Single process desktop and command-line entry point."""
import argparse
import fcntl
import json
import os
import signal
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from app import create_app
from config import ROOT


def healthy(url):
    try:
        with urllib.request.urlopen(url + "health", timeout=1) as response:
            return json.load(response).get("service") == "workout-coach"
    except (OSError, ValueError):
        return False


def open_when_ready(url, cancel):
    for _ in range(60):
        if cancel.wait(0.25):
            return
        if healthy(url):
            webbrowser.open(url)
            return
    print(f"请手动打开 {url}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Workout Coach")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("WORKOUT_PORT", "5001")))
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    url = f"http://127.0.0.1:{args.port}/"
    if args.browser and healthy(url):
        print(f"训练网页已运行，正在打开 {url}")
        webbrowser.open(url)
        return
    lock_path = Path(os.environ.get("WORKOUT_LOCK", ROOT / "data" / "server.lock"))
    lock_path.parent.mkdir(exist_ok=True, parents=True)
    with lock_path.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("训练程序已打开或正在更新。请使用已有页面，或等更新完成。")
        app = create_app()
        app.extensions["training_repository"].recover()
        cancel = threading.Event()

        def shutdown(*_):
            raise SystemExit(0)

        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, shutdown)
        try:
            if args.browser:
                threading.Thread(target=open_when_ready, args=(url, cancel), daemon=True).start()
            app.run(host=args.host, port=args.port, debug=False, threaded=True, use_reloader=False)
        finally:
            cancel.set()
            app.extensions["training_service"].stop(timeout=None)


if __name__ == "__main__":
    main()
