"""Single CLI entrypoint for the quickcommerce-detergent-intel pipeline."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Sequence

from utils.config import resolve_path
from utils.logging_config import get_logger, setup_logging_from_settings


VALID_STAGES = ("collect", "parse", "process", "analyse", "report", "all")


def _has_non_empty_raw_csv(raw_csv_path: Path) -> int:
    """Return raw observation count if raw_listings.csv exists and contains valid rows, else 0."""
    if not raw_csv_path.is_file() or raw_csv_path.stat().st_size == 0:
        return 0
    with raw_csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            return 0
        return sum(1 for _ in reader)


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
        "--city",
        nargs="*",
        default=None,
        help="Optional city filter(s) for collection stage (e.g. Chennai Delhi Hyderabad Mumbai).",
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
        help="Re-collect completed combinations; does not clear a Blinkit block.",
    )
    return parser


def has_platform_authorisation(settings: dict) -> bool:
    """Return True only when explicit written platform authorisation is configured."""
    coll_cfg = settings.get("collection", {})
    return (
        coll_cfg.get("written_authorisation_confirmed") is True
        and bool(str(coll_cfg.get("written_authorisation_ref", "")).strip())
    )


def run_stage(
    stage: str,
    settings: dict,
    project_root: Path,
    platform_filter: list[str] | None = None,
    pincode_filter: str | None = None,
    keyword_filter: str | None = None,
    force: bool = False,
    city_filter: list[str] | None = None,
) -> None:
    """Dispatch execution to the requested pipeline stage."""
    logger = get_logger("cli")
    logger.info("Requested pipeline stage=%s (project_root=%s)", stage, project_root)

    if stage == "collect":
        if not has_platform_authorisation(settings):
            raise PermissionError(
                "Live collection is disabled; obtain written platform authorisation and configure "
                "an approved collection workflow (or use offline saved-response imports via etl.import_saved)."
            )
        from collectors.run_collect import run_collection

        run_collection(
            settings=settings,
            project_root=project_root,
            platforms_filter=platform_filter,
            pincode_filter=pincode_filter,
            keyword_filter=keyword_filter,
            force=force,
            city_filter=city_filter,
        )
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
        paths_cfg = settings.get("paths", {})
        raw_json_root = resolve_path(paths_cfg.get("raw_json_dir", "data/raw_json"), project_root)
        raw_csv_path = resolve_path(paths_cfg.get("raw_listings_csv", "data/raw/raw_listings.csv"), project_root)
        json_files = sorted(raw_json_root.rglob("*.json")) if raw_json_root.exists() else []

        if json_files:
            logger.info(
                "Workflow A (from saved JSON): detected %d raw JSON files under %s; running parse -> process -> analyse -> report.",
                len(json_files),
                raw_json_root,
            )
            substages = ("parse", "process", "analyse", "report")
        else:
            raw_count = _has_non_empty_raw_csv(raw_csv_path)
            if raw_count > 0:
                logger.info(
                    "Workflow B (from existing raw CSV): no saved JSON files under %s; preserving %s (%d rows) and running process -> analyse -> report.",
                    raw_json_root,
                    raw_csv_path,
                    raw_count,
                )
                substages = ("process", "analyse", "report")
            else:
                raise FileNotFoundError(
                    f"Cannot run '--stage all': no saved JSON files found under {raw_json_root} "
                    f"and no non-empty raw listings CSV found at {raw_csv_path}."
                )

        for substage in substages:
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
            city_filter=args.city,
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
