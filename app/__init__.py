"""Flask application factory."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask

from config import Config, ROOT
from app.models.database import initialize_database


def create_app(config: dict | None = None) -> Flask:
    """Create the web application without opening the camera."""
    app = Flask(__name__, template_folder=str(ROOT / "templates"),
                static_folder=str(ROOT / "static"))
    app.config.from_object(Config)
    if config:
        app.config.update(config)
    if not app.config.get("TESTING"):
        log_dir = Path(app.config["LOG_DIRECTORY"])
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = str((log_dir / "application.log").resolve())
        logger = logging.getLogger("workout")
        logger.setLevel(logging.INFO)
        if not any(isinstance(h, RotatingFileHandler) and h.baseFilename == log_path
                   for h in logger.handlers):
            handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3,
                                          encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(handler)
    app.extensions["workout_store"] = initialize_database(app.config["DATABASE"])
    from app.models.training_repository import TrainingRepository
    from app.services.training_service import TrainingService
    from app.services.vision_service import VisionService
    repository = TrainingRepository(app.config["DATABASE"])
    def vision_factory(settings):
        return VisionService.from_config(ROOT / "pose_landmarker_lite.task",
                                         settings.get("camera", 0), settings.get("width", 640),
                                         settings.get("height", 480),
                                         settings.get("infer_width", 320),
                                         settings.get("max_poses", 2),
                                         settings.get("pixel_format", "auto"),
                                         settings.get("capture_fps", 30))
    app.extensions["training_repository"] = repository
    app.extensions["training_service"] = TrainingService(repository, vision_factory)
    from app.routes.auth import auth, csrf
    app.register_blueprint(auth)
    app.jinja_env.globals["csrf"] = csrf
    app.config.update(MAX_CONTENT_LENGTH=16384, SESSION_COOKIE_SAMESITE="Lax")
    from app.routes.training import training, StreamTickets
    app.extensions["stream_tickets"] = StreamTickets()
    app.register_blueprint(training)
    from app.routes.dashboard import dashboard
    app.register_blueprint(dashboard)
    from app.routes.admin import admin
    app.register_blueprint(admin)
    logging.getLogger("workout").info("Application initialized")
    return app
