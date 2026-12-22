"""Installer invoked from a temporary directory extracted by the update file."""
import fcntl
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request

SOURCE = Path(__file__).resolve().parents[1]
DESKTOP = Path.home() / "Desktop"
TARGET = DESKTOP / "1"


def copy_atomic(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        shutil.copy2(source, tmp_path)
        os.replace(tmp_path, dest)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def check(db=None):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if db:
        env["WORKOUT_CHECK_COPY"] = str(db)
    subprocess.run(["bash", "run.sh", "--check"], cwd=SOURCE, env=env, check=True)


def install():
    if "--verify-only" in sys.argv:
        check()
        return
    port = int(os.environ.get("WORKOUT_PORT", "5001"))
    for current in {port, 5000}:
        with socket.socket() as sock:
            sock.settimeout(1)
            if sock.connect_ex(("127.0.0.1", current)) == 0:
                if current != port:
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{current}/api/training/status", timeout=1) as r:
                            if b'"phase"' not in r.read(4096):
                                continue
                    except OSError:
                        continue
                raise RuntimeError(f"端口 {current} 正在使用。请结束训练，关闭原来的启动窗口后再双击更新。")
    (TARGET / "data").mkdir(parents=True, exist_ok=True)
    with (TARGET / "data" / "server.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        backup = Path(tempfile.mkdtemp(prefix="fitness-backup-", dir=Path.home()))
        print(f"本次备份保存在 {backup}", flush=True)
        db = TARGET / "data/workout.sqlite3"
        test_db = SOURCE / "migration-test.db"
        files = [item.relative_to(SOURCE) for item in SOURCE.rglob("*") if item.is_file()]
        if db.is_file():
            with sqlite3.connect(db.as_uri() + "?mode=rw", uri=True) as live:
                with sqlite3.connect(backup / "workout.sqlite3") as saved:
                    live.backup(saved)
            shutil.copy2(backup / "workout.sqlite3", test_db)
        check(test_db)
        shortcut = DESKTOP / "Fitness-Start.desktop"
        pairs = [(SOURCE / f, TARGET / f) for f in files]
        if not shortcut.exists() or "start_fitness.sh" in shortcut.read_text(errors="replace"):
            pairs.append((SOURCE / "Fitness-Start.desktop", shortcut))
        previous = []
        try:
            for src, dst in pairs:
                if dst.is_symlink() or DESKTOP.resolve() not in dst.resolve().parents:
                    raise RuntimeError(f"无法安全替换 {dst}")
                old = backup / dst.relative_to(DESKTOP)
                if dst.exists():
                    copy_atomic(dst, old)
                previous.append((dst, old))
                copy_atomic(src, dst)
        except BaseException:
            for dst, old in reversed(previous):
                if old.exists():
                    copy_atomic(old, dst)
                elif dst.is_file():
                    dst.unlink()
            raise
    print("更新成功，正在打开健身训练系统。", flush=True)
    if "--no-launch" not in sys.argv:
        os.chdir(TARGET)
        os.execl("/bin/bash", "bash", "start_fitness.sh")


if __name__ == "__main__":
    try:
        install()
    except Exception as exc:
        print(f"更新未完成。{exc}", file=sys.stderr)
        sys.exit(1)
