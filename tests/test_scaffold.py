"""Smoke tests for Phase 0 scaffold (CLI, logging, config loader)."""

from __future__ import annotations

import logging
from pathlib import Path

from run_pipeline import VALID_STAGES, build_parser
from utils.logging_config import get_logger, setup_logging


def test_cli_parser_accepts_valid_stages() -> None:
    parser = build_parser()
    for stage in VALID_STAGES:
        args = parser.parse_args(["--stage", stage])
        assert args.stage == stage


def test_setup_logging_creates_file_and_is_idempotent(tmp_path: Path) -> None:
    log_path = tmp_path / "test_pipeline.log"
    logger1 = setup_logging(log_file=log_path, level="INFO")
    logger2 = setup_logging(log_file=log_path, level="DEBUG")
    assert logger1 is logger2
    assert len(logger2.handlers) == 2

    child = get_logger("scaffold_test")
    child.info("Phase 0 logging check")
    for handler in logger2.handlers:
        handler.flush()

    assert log_path.exists()
    assert "Phase 0 logging check" in log_path.read_text(encoding="utf-8")

    # Clean up file handlers so tmp_path releases cleanly
    for handler in list(logger2.handlers):
        logger2.removeHandler(handler)
        handler.close()
    assert logging.getLogger("qcdi").handlers == []
