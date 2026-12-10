"""Offline rotating file logger for Independent Asset Manager."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logging(logs_dir: Path, level: int = logging.INFO) -> logging.Logger:
    """Configure local rotating file logging with zero external transmission."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "app.log"
    logger = logging.getLogger("iam")
    logger.setLevel(level)

    # Prevent duplicate handlers on repeated init in tests
    if not any(isinstance(h, RotatingFileHandler) and Path(h.baseFilename) == log_file for h in logger.handlers):
        handler = RotatingFileHandler(log_file, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8")
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger
