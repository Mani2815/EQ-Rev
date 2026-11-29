"""Single CLI entrypoint for the quickcommerce-detergent-intel pipeline."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any, Sequence

from utils.config import evaluate_platform_authorisation, load_locations, resolve_path
from utils.logging_config import get_logger, setup_logging_from_settings


VALID_STAGES = ("collect", "parse", "process", "analyse", "report", "all", "live")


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
        "--platform", "--platforms",
        nargs="+",
        type=str.lower,
        choices=("blinkit", "zepto"),
        default=None,
        help="One or both platforms (blinkit, zepto); defaults to all enabled platforms.",
    )
    parser.add_argument(
        "--city", "--cities",
        nargs="+",
        default=None,
        help="One or more configured cities (Bengaluru, Chennai, Hyderabad, Mumbai, Delhi); case-insensitive.",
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
    parser.add_argument(
        "--collect-if-authorized",
        action="store_true",
        help=(
            "Explicit opt-in for '--stage all': run live Playwright collection only when "
            "written authorisation or --research-use is provided; otherwise report "
            "the restriction and run the offline pipeline."
        ),
    )
    parser.add_argument(
        "--research-use", action="store_true",
        help="Accept responsibility for low-volume research-use collection; does not assert platform permission or bypass blocks.",
    )
    parser.add_argument(
        "--preflight",
        action="store_true",
        help=(
            "Run collection preflight diagnostic (Playwright/Chromium about:blank check, "
            "collection basis, pending locations, and historical block status) "
            "without initiating external marketplace requests."
        ),
    )
    parser.add_argument(
        "--resume-after-access-renewal",
        action="store_true",
        help=(
            "Explicit acknowledgment to resume collection on uncollected cities after a historical "
            "HTTP 429 block; requires valid written authorisation, renewed_access_confirmed=true + "
            "renewed_access_ref, and >=24h cooldown while preserving the historical log row."
        ),
    )
    return parser


def has_platform_authorisation(settings: dict[str, Any], project_root: Path | None = None) -> bool:
    """Return True when a collection basis has been explicitly configured."""
    ok, _ = evaluate_platform_authorisation(settings, project_root=project_root)
    return ok


def _count_dq_statuses(dq_csv_path: Path) -> tuple[int, dict[str, int]]:
    if not dq_csv_path.is_file():
        return 0, {}
    counts: dict[str, int] = {}
    total = 0
    with dq_csv_path.open("r", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            total += 1
            st = str(row.get("status", "")).strip().upper()
            if st:
                counts[st] = counts.get(st, 0) + 1
    return total, counts


def _compute_collection_gaps(
    settings: dict[str, Any],
    project_root: Path,
    clean_csv_path: Path,
    log_csv_path: Path,
) -> list[str]:
    """Compute exact uncollected targets and blocked/partial status dynamically from data on disk."""
    gaps: list[str] = []
    config_dir = project_root / "config"
    enabled_locations: list[dict[str, Any]] = []
    if (config_dir / "locations.yaml").is_file():
        enabled_locations = [loc for loc in load_locations(config_dir) if loc.get("enabled")]

    platforms_cfg = settings.get("platforms", {})
    enabled_platforms = [p for p in ("blinkit", "zepto") if platforms_cfg.get(p, {}).get("enabled", True)]

    present_cells: set[tuple[str, str]] = set()
    unverified_loc_count = 0
    unverified_rank_count = 0
    clean_total = 0
    if clean_csv_path.is_file():
        with clean_csv_path.open("r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                clean_total += 1
                present_cells.add((str(row.get("platform", "")).strip().lower(), str(row.get("pincode", "")).strip()))
                if str(row.get("location_verification_status", "")).strip().lower() != "verified":
                    unverified_loc_count += 1
                if str(row.get("ranking_verified", "")).strip().lower() != "true":
                    unverified_rank_count += 1

    for platform in enabled_platforms:
        missing_by_city: dict[str, list[str]] = {}
        for loc in enabled_locations:
            pin = str(loc.get("pincode", "")).strip()
            city = str(loc.get("city", "")).strip()
            if (platform, pin) not in present_cells:
                missing_by_city.setdefault(city, []).append(pin)
        if missing_by_city:
            city_desc = ", ".join(f"{city} ({', '.join(pins)})" for city, pins in sorted(missing_by_city.items()))
            gaps.append(f"{platform.title()} uncollected: {city_desc}")

    if log_csv_path.is_file():
        with log_csv_path.open("r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                status = str(row.get("status", "")).strip().lower()
                if status in {"blocked", "partial", "failed"}:
                    reason = str(row.get("error_message", "")).strip()
                    reason_text = f": {reason}" if reason else ""
                    gaps.append(
                        f"{str(row.get('platform', '')).title()} {row.get('city', '')} {row.get('pincode', '')} logged '{status}'{reason_text}"
                    )

    if clean_total > 0:
        if unverified_loc_count == clean_total:
            gaps.append(f"Delivery locations unverified in {unverified_loc_count}/{clean_total} clean rows")
        if unverified_rank_count == clean_total:
            gaps.append(f"Customer-visible UI ranks pending verification in {unverified_rank_count}/{clean_total} clean rows")
    return gaps


def build_pipeline_summary(
    settings: dict[str, Any],
    project_root: Path,
    collection_mode: str,
    source_label: str,
    execution_status: str,
    restriction_note: str = "",
) -> dict[str, Any]:
    """Assemble pipeline summary metrics dynamically from generated artifacts."""
    paths_cfg = settings.get("paths", {})
    raw_csv_path = resolve_path(paths_cfg.get("raw_listings_csv", "data/raw/raw_listings.csv"), project_root)
    clean_csv_path = resolve_path(paths_cfg.get("clean_listings_csv", "data/processed/listings_clean.csv"), project_root)
    dq_csv_path = resolve_path(paths_cfg.get("dq_report_csv", "data/processed/dq_report.csv"), project_root)
    log_csv_path = resolve_path(paths_cfg.get("collection_log_csv", "data/processed/collection_log.csv"), project_root)
    reports_dir = resolve_path(paths_cfg.get("reports_dir", "data/processed/reports"), project_root)
    analytics_dir = clean_csv_path.parent / "analytics"

    raw_count = _has_non_empty_raw_csv(raw_csv_path)
    clean_count = _has_non_empty_raw_csv(clean_csv_path)
    dq_total, dq_counts = _count_dq_statuses(dq_csv_path)
    analytics_count = len(list(analytics_dir.glob("*.csv"))) if analytics_dir.exists() else 0

    excel_path = reports_dir / "quickcommerce_detergent_intel.xlsx"
    word_path = reports_dir / "quickcommerce_detergent_intel.docx"
    gaps = _compute_collection_gaps(settings, project_root, clean_csv_path, log_csv_path)
    if restriction_note:
        gaps.insert(0, f"Live collection restriction: {restriction_note}")

    return {
        "collection_mode": collection_mode,
        "source": source_label,
        "raw_observations": raw_count,
        "clean_observations": clean_count,
        "dq_total": dq_total,
        "dq_counts": dq_counts,
        "analytics_tables": analytics_count,
        "excel_report": f"Generated ({excel_path.relative_to(project_root)})" if excel_path.is_file() else "Not generated",
        "word_report": f"Generated ({word_path.relative_to(project_root)})" if word_path.is_file() else "Not generated",
        "collection_gaps": gaps,
        "execution_status": execution_status,
    }


def format_pipeline_summary(summary: dict[str, Any]) -> str:
    """Format the pipeline summary block for CLI output and logs."""
    dq_counts = summary.get("dq_counts") or {}
    dq_detail = ", ".join(
        f"{dq_counts.get(k, 0)} {k}" for k in ("PASS", "WARN", "FAIL", "INFO")
    )
    dq_str = f"{summary['dq_total']} ({dq_detail})" if summary["dq_total"] else "0"
    gaps = summary.get("collection_gaps") or []
    gaps_block = "; ".join(gaps) if gaps else "None"
    return "\n".join(
        [
            "",
            "EQ-REV PIPELINE SUMMARY",
            "",
            f"Collection mode: {summary['collection_mode']}",
            f"Source: {summary['source']}",
            "",
            f"Raw observations: {summary['raw_observations']}",
            f"Clean observations: {summary['clean_observations']}",
            f"Data-quality checks: {dq_str}",
            f"Analytics tables: {summary['analytics_tables']}",
            "",
            f"Excel report: {summary['excel_report']}",
            f"Word report: {summary['word_report']}",
            "",
            f"Collection gaps: {gaps_block}",
            f"Execution status: {summary['execution_status']}",
            "",
        ]
    )


def args_research_use(settings: dict[str, Any], project_root: Path) -> bool:
    """Identify a self-attested basis without calling it platform permission."""
    from utils.config import effective_collection_config
    return effective_collection_config(settings, project_root).get("research_use_accepted") is True


def run_stage(
    stage: str,
    settings: dict[str, Any],
    project_root: Path,
    platform_filter: list[str] | None = None,
    pincode_filter: str | None = None,
    keyword_filter: str | None = None,
    force: bool = False,
    city_filter: list[str] | None = None,
    collect_if_authorized: bool = False,
    resume_after_access_renewal: bool = False,
    preflight_only: bool = False,
) -> dict[str, Any] | None:
    """Dispatch execution to the requested pipeline stage and return summary metadata for 'all'."""
    logger = get_logger("cli")
    logger.info("Requested pipeline stage=%s (project_root=%s)", stage, project_root)

    if preflight_only:
        from collectors.run_collect import format_collection_preflight, inspect_collection_preflight

        diag = inspect_collection_preflight(
            settings=settings,
            project_root=project_root,
            platforms_filter=platform_filter,
            pincode_filter=pincode_filter,
            keyword_filter=keyword_filter,
            city_filter=city_filter,
            force=force,
            check_browser=True,
            resume_after_access_renewal=resume_after_access_renewal,
        )
        print(format_collection_preflight(diag), flush=True)
        return None

    if stage == "live":
        authorized, reason = evaluate_platform_authorisation(settings, project_root=project_root)
        if not authorized:
            raise PermissionError(f"Live extraction requires written platform authorisation or --research-use ({reason}).")
        summary = run_stage(
            "all", settings, project_root, platform_filter=platform_filter,
            pincode_filter=pincode_filter, keyword_filter=keyword_filter,
            force=True, city_filter=city_filter, collect_if_authorized=True,
            resume_after_access_renewal=resume_after_access_renewal,
        )
        if summary is not None and not summary.get("new_capture_files"):
            summary["execution_status"] = "PARTIAL"
            summary.setdefault("collection_gaps", []).insert(0, "No new capture files were collected.")
        return summary
    elif stage == "collect":
        authorized, auth_reason = evaluate_platform_authorisation(settings, project_root=project_root)
        if not authorized:
            raise PermissionError(
                f"Live collection is disabled; configure written platform authorisation or use --research-use, then configure "
                f"an approved collection workflow ({auth_reason}; or use offline saved-response imports via etl.import_saved)."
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
            resume_after_access_renewal=resume_after_access_renewal,
        )
        return None
    elif stage == "parse":
        from etl.parse_raw import run_parse

        run_parse(settings=settings, project_root=project_root)
        return None
    elif stage == "process":
        from etl.process import run_process

        run_process(settings=settings, project_root=project_root)
        return None
    elif stage == "analyse":
        from analytics.run_analyse import run_analyse

        run_analyse(settings=settings, project_root=project_root)
        return None
    elif stage == "report":
        from reports.run_report import run_report

        run_report(settings=settings, project_root=project_root)
        return None
    elif stage == "all":
        paths_cfg = settings.get("paths", {})
        raw_json_root = resolve_path(paths_cfg.get("raw_json_dir", "data/raw_json"), project_root)
        raw_csv_path = resolve_path(paths_cfg.get("raw_listings_csv", "data/raw/raw_listings.csv"), project_root)
        dq_csv_path = resolve_path(paths_cfg.get("dq_report_csv", "data/processed/dq_report.csv"), project_root)

        collection_mode = "Offline"
        source_label = "Raw CSV"
        restriction_note = ""
        new_capture_files = 0
        had_non_success_collection = False
        blocked_reasons: list[str] = []

        if collect_if_authorized:
            authorized, auth_reason = evaluate_platform_authorisation(settings, project_root=project_root)
            if not authorized:
                restriction_note = auth_reason
                collection_mode = "Offline (collection restricted)"
                logger.warning(
                    "Authorised live collection requested (--collect-if-authorized), but collection is restricted (%s). "
                    "Skipping live requests and continuing in offline mode.",
                    restriction_note,
                )
            else:
                from collectors.run_collect import evaluate_active_platform_blocks, run_collection

                logger.info(
                    "Collection basis: %s; running live collection.",
                    auth_reason,
                )
                log_csv_path = resolve_path(paths_cfg.get("collection_log_csv", "data/processed/collection_log.csv"), project_root)
                active_platforms = list(platform_filter or [p for p in ("blinkit", "zepto") if settings.get("platforms", {}).get(p, {}).get("enabled", True)])
                block_status = evaluate_active_platform_blocks(
                    settings=settings, project_root=project_root, active_platforms=active_platforms,
                    log_csv_path=log_csv_path, force=force,
                    resume_after_access_renewal=resume_after_access_renewal,
                )
                blocked_reasons = [f"{p}: {block_status[p]['reason']}" for p in active_platforms if block_status[p]["blocked"]]
                collect_results = run_collection(
                    settings=settings,
                    project_root=project_root,
                    platforms_filter=platform_filter,
                    pincode_filter=pincode_filter,
                    keyword_filter=keyword_filter,
                    force=force,
                    city_filter=city_filter,
                    resume_after_access_renewal=resume_after_access_renewal,
                )
                if collect_results:
                    collection_mode = "Research-use Live (self-attested)" if args_research_use(settings, project_root) else "Authorised Live"
                    new_capture_files = sum(r.raw_json_files_count for r in collect_results)
                    had_non_success_collection = bool(blocked_reasons) or any(r.status in {"blocked", "partial", "failed"} for r in collect_results)
                    if blocked_reasons:
                        restriction_note = "; ".join(blocked_reasons)
                else:
                    log_csv_path = resolve_path(
                        paths_cfg.get("collection_log_csv", "data/processed/collection_log.csv"),
                        project_root,
                    )
                    active_platforms = list(
                        platform_filter
                        or [p for p in ("blinkit", "zepto") if settings.get("platforms", {}).get(p, {}).get("enabled", True)]
                    )
                    block_status = evaluate_active_platform_blocks(
                        settings=settings,
                        project_root=project_root,
                        active_platforms=active_platforms,
                        log_csv_path=log_csv_path,
                        force=force,
                        resume_after_access_renewal=resume_after_access_renewal,
                    )
                    blocked_reasons = [block_status[p]["reason"] for p in active_platforms if block_status[p]["blocked"]]
                    if blocked_reasons and len(blocked_reasons) == len(active_platforms):
                        restriction_note = "; ".join(blocked_reasons)
                        collection_mode = "Offline (historical block active)"
                        logger.warning(
                            "Live collection skipped due to historical platform block (%s); continuing offline.",
                            restriction_note,
                        )
                    else:
                        collection_mode = "Research-use Live (self-attested)" if args_research_use(settings, project_root) else "Authorised Live"

        json_files = sorted(raw_json_root.rglob("*.json")) if raw_json_root.exists() else []

        if json_files:
            source_label = "New authorised capture + Saved JSON" if new_capture_files > 0 else "Saved JSON"
            logger.info(
                "Workflow A (from saved JSON): detected %d raw JSON files under %s; running parse -> process -> analyse -> report.",
                len(json_files),
                raw_json_root,
            )
            substages = ("parse", "process", "analyse", "report")
        else:
            raw_count = _has_non_empty_raw_csv(raw_csv_path)
            if raw_count > 0:
                source_label = "Raw CSV"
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
                city_filter=city_filter,
            )

        _, dq_counts = _count_dq_statuses(dq_csv_path)
        has_dq_fail = dq_counts.get("FAIL", 0) > 0
        execution_status = "PARTIAL" if (has_dq_fail or had_non_success_collection or bool(restriction_note)) else "SUCCESS"
        summary = build_pipeline_summary(
            settings=settings,
            project_root=project_root,
            collection_mode=collection_mode,
            source_label=source_label,
            execution_status=execution_status,
            restriction_note=restriction_note,
        )
        summary["new_capture_files"] = new_capture_files
        return summary
    else:
        raise ValueError(f"Unsupported stage: {stage!r}")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    from utils.config import get_project_root, load_settings

    project_root = get_project_root()
    settings = load_settings(args.config)
    if args.research_use:
        settings.setdefault("collection", {})["research_use_accepted"] = True
    setup_logging_from_settings(
        settings=settings,
        project_root=project_root,
        level_override=args.log_level,
    )
    logger = get_logger("cli")
    if args.research_use:
        logger.info("Research-use responsibility accepted by operator; platform permission is not verified. Historical blocks remain active.")

    try:
        summary = run_stage(
            stage=args.stage,
            settings=settings,
            project_root=project_root,
            platform_filter=args.platform,
            pincode_filter=args.pincode,
            keyword_filter=args.keyword,
            force=args.force,
            city_filter=args.city,
            collect_if_authorized=args.collect_if_authorized,
            resume_after_access_renewal=args.resume_after_access_renewal,
            preflight_only=args.preflight,
        )
    except NotImplementedError as exc:
        logger.error("Stage not yet implemented: %s", exc)
        return 2
    except Exception:
        logger.exception("Pipeline failed during stage=%s", args.stage)
        if args.stage in {"all", "live"}:
            print(
                "\nEQ-REV PIPELINE SUMMARY\n\nExecution status: FAILED\n",
                flush=True,
            )
        return 1

    if summary is not None:
        formatted = format_pipeline_summary(summary)
        logger.info("Pipeline summary generated (status=%s).", summary["execution_status"])
        print(formatted, flush=True)

    if args.stage == "live" and summary and summary["execution_status"] != "SUCCESS":
        logger.warning("Live extraction did not fully complete; see the summary.")
        return 2
    logger.info("Completed stage=%s successfully.", args.stage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
