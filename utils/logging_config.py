"""Centralized Python logging configuration for the pipeline."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


DEFAULT_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(
    log_file: str | Path | None = None,
    level: str = "INFO",
    log_format: str = DEFAULT_FORMAT,
    date_format: str = DEFAULT_DATE_FORMAT,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 3,
) -> logging.Logger:
    """Configure root pipeline logging idempotently for console and optional file output."""
    numeric_level = getattr(logging, level.upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Invalid log level: {level!r}")

    root_logger = logging.getLogger("qcdi")
    root_logger.setLevel(numeric_level)
    root_logger.propagate = False

    # Clear existing handlers so repeated CLI/test invocations stay idempotent.
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(fmt=log_format, datefmt=date_format)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(numeric_level)
    stream_handler.setFormatter(formatter)
    root_logger.addHandler(stream_handler)

    if log_file is not None:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    return root_logger


def setup_logging_from_settings(
    settings: dict[str, Any],
    project_root: Path,
    level_override: str | None = None,
) -> logging.Logger:
    """Initialize pipeline logging from loaded settings.yaml configuration."""
    logging_cfg = settings.get("logging", {})
    paths_cfg = settings.get("paths", {})

    level = level_override or logging_cfg.get("level", "INFO")
    log_rel_path = paths_cfg.get("log_file")
    log_file = (project_root / log_rel_path) if log_rel_path else None

    return setup_logging(
        log_file=log_file,
        level=level,
        log_format=logging_cfg.get("format", DEFAULT_FORMAT),
        date_format=logging_cfg.get("date_format", DEFAULT_DATE_FORMAT),
        max_bytes=int(logging_cfg.get("max_bytes", 5 * 1024 * 1024)),
        backup_count=int(logging_cfg.get("backup_count", 3)),
    )


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the 'qcdi' namespace."""
    if name.startswith("qcdi.") or name == "qcdi":
        return logging.getLogger(name)
    return logging.getLogger(f"qcdi.{name}")
