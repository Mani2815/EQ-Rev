"""Single CLI entrypoint for the quickcommerce-detergent-intel pipeline."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from utils.logging_config import get_logger, setup_logging_from_settings


VALID_STAGES = ("collect", "parse", "process", "analyse", "report", "all")


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        prog="run_pipeline.py",
        description=(
            "End-to-end real-data intelligence pipeline for liquid laundry detergent "
            "listings on Blinkit and Zepto."
        ),
    )
    parser.add_argument(
        "--stage",
        required=True,
        choices=VALID_STAGES,
        help="Pipeline stage to execute.",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Optional path to settings.yaml (defaults to config/settings.yaml).",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        help="Override logging level from settings.yaml.",
    )
    parser.add_argument(
        "--platform",
        nargs="*",
        choices=("blinkit", "zepto"),
        default=None,
        help="Optional platform filter for collection stage.",
    )
    parser.add_argument(
        "--pincode",
        default=None,
        help="Optional single pincode filter for collection stage.",
    )
    parser.add_argument(
        "--keyword",
        default=None,
        help="Optional single keyword filter for collection stage.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-collect even if already logged as success in collection_log.csv.",
    )
    return parser


def run_stage(
    stage: str,
    settings: dict,
    project_root: Path,
    platform_filter: list[str] | None = None,
    pincode_filter: str | None = None,
    keyword_filter: str | None = None,
    force: bool = False,
) -> None:
    """Dispatch execution to the requested pipeline stage."""
    logger = get_logger("cli")
    logger.info("Requested pipeline stage=%s (project_root=%s)", stage, project_root)

    if stage == "collect":
        raise PermissionError("Live collection is disabled; obtain platform authorisation and configure an approved collection workflow.")
    elif stage == "parse":
        from etl.parse_raw import run_parse

        run_parse(settings=settings, project_root=project_root)
    elif stage == "process":
        from etl.process import run_process

        run_process(settings=settings, project_root=project_root)
    elif stage == "analyse":
        from analytics.run_analyse import run_analyse

        run_analyse(settings=settings, project_root=project_root)
    elif stage == "report":
        from reports.run_report import run_report

        run_report(settings=settings, project_root=project_root)
    elif stage == "all":
        for substage in ("parse", "process", "analyse", "report"):
            run_stage(
                stage=substage,
                settings=settings,
                project_root=project_root,
                platform_filter=platform_filter,
                pincode_filter=pincode_filter,
                keyword_filter=keyword_filter,
                force=force,
            )
    else:
        raise ValueError(f"Unsupported stage: {stage!r}")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    from utils.config import get_project_root, load_settings

    project_root = get_project_root()
    settings = load_settings(args.config)
    setup_logging_from_settings(
        settings=settings,
        project_root=project_root,
        level_override=args.log_level,
    )
    logger = get_logger("cli")

    try:
        run_stage(
            stage=args.stage,
            settings=settings,
            project_root=project_root,
            platform_filter=args.platform,
            pincode_filter=args.pincode,
            keyword_filter=args.keyword,
            force=args.force,
        )
    except NotImplementedError as exc:
        logger.error("Stage not yet implemented: %s", exc)
        return 2
    except Exception:
        logger.exception("Pipeline failed during stage=%s", args.stage)
        return 1

    logger.info("Completed stage=%s successfully.", args.stage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
