"""Application configuration."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class Config:
    DATABASE = os.environ.get("WORKOUT_DATABASE", str(ROOT / "data" / "workout.sqlite3"))
    LOG_DIRECTORY = os.environ.get("WORKOUT_LOG_DIRECTORY", str(ROOT / "logs"))
    SECRET_KEY = os.environ.get("WORKOUT_SECRET_KEY") or os.urandom(32)
