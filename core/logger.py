import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


def setup_logger(log_config: dict[str, Any]) -> logging.Logger:
    """Configure root application logger with both console and rotating file output."""
    project_root = Path(__file__).resolve().parent.parent
    log_dir = project_root / log_config.get("log_dir", "logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / log_config.get("log_file", "gcs.log")

    level_name = log_config.get("level", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    logger = logging.getLogger("ROV_GCS")
    logger.setLevel(level)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(threadName)s | %(name)s | %(message)s"
    )

    # 1. Console Handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)

    # 2. Rotating File Handler
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=log_config.get("max_bytes", 5_000_000),
        backupCount=log_config.get("backup_count", 3),
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)

    return logger
