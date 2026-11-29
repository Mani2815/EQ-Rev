"""End-to-end Phase 4 ETL processing stage orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from etl.blinkit_exports import export_blinkit_city_csvs, write_blinkit_manual_import_audit
from etl.brands import normalize_brands
from etl.clean import clean_listings
from etl.pack_size import apply_pack_size
from etl.relevance import filter_relevant_detergents
from etl.validate import run_dq_checks
from etl.verification import attach_reviewed_evidence
from utils.config import resolve_path
from utils.logging_config import get_logger


def run_process(settings: dict[str, Any], project_root: Path) -> pd.DataFrame:
    """Execute cleaning, pack parsing, brand normalization, relevance filtering, and DQ validation."""
    logger = get_logger("etl.process")
    paths_cfg = settings.get("paths", {})

    raw_csv = resolve_path(paths_cfg.get("raw_listings_csv", "data/raw/raw_listings.csv"), project_root)
    clean_csv = resolve_path(paths_cfg.get("clean_listings_csv", "data/processed/listings_clean.csv"), project_root)
    removed_csv = resolve_path(paths_cfg.get("relevance_removed_csv", "data/processed/relevance_removed.csv"), project_root)
    unmapped_csv = resolve_path(paths_cfg.get("unmapped_brands_csv", "data/processed/unmapped_brands.csv"), project_root)
    dq_csv = resolve_path(paths_cfg.get("dq_report_csv", "data/processed/dq_report.csv"), project_root)

    if not raw_csv.exists():
        raise FileNotFoundError(
            f"Raw listings CSV not found: {raw_csv}. Run '--stage parse' first."
        )

    df_raw = pd.read_csv(raw_csv, dtype={"pincode": str, "product_id": str})
    if df_raw.empty:
        raise ValueError(f"Raw listings CSV is empty: {raw_csv}")

    df = clean_listings(df_raw, project_root=project_root)
    import_audit = project_root / "data/manual_imports/blinkit/import_timestamps.csv"
    if import_audit.exists():
        imported = pd.read_csv(import_audit, dtype=str).drop_duplicates("raw_json_file")
        df = df.merge(imported[["raw_json_file", "import_timestamp_utc"]], on="raw_json_file", how="left")
    else:
        df["import_timestamp_utc"] = ""
    # Collection status comes from the execution log, not an assumption based on
    # how many rows happened to parse.  Blocked sessions with preserved rows stay
    # partial; only logged success is a complete ranking session.
    log_csv = resolve_path(paths_cfg.get("collection_log_csv", "data/processed/collection_log.csv"), project_root)
    log = pd.DataFrame()
    if log_csv.exists():
        log = pd.read_csv(log_csv, dtype={"pincode": str})
        log["scrape_ts"] = log["scrape_ts"].astype(str)
        status_map = {"success": "partial", "complete": "partial", "blocked": "partial", "failed": "failed", "partial": "partial", "not_collected": "not_collected"}
        log["capture_status_logged"] = log["status"].astype(str).str.lower().map(status_map).fillna("partial")
        keys = ["platform", "city", "pincode", "keyword", "scrape_ts"]
        df = df.merge(log[keys + ["capture_status_logged"]], on=keys, how="left")
        df["capture_status"] = df["capture_status_logged"].fillna(df["capture_status"])
        df = df.drop(columns="capture_status_logged")
    df = attach_reviewed_evidence(df, project_root, log)
    df = apply_pack_size(df)
    df = normalize_brands(df, config_dir=project_root / "config", unmapped_csv_path=unmapped_csv)
    df_clean, _ = filter_relevant_detergents(df, removed_csv_path=removed_csv)

    if df_clean.empty:
        raise RuntimeError("Zero rows remained after relevance filtering.")

    clean_csv.parent.mkdir(parents=True, exist_ok=True)
    df_clean.to_csv(clean_csv, index=False)
    logger.info("Saved processed clean listings (%d rows) -> %s", len(df_clean), clean_csv)

    run_dq_checks(
        df_clean=df_clean,
        df_raw=df_raw,
        settings=settings,
        project_root=project_root,
        dq_csv_path=dq_csv,
    )
    dq = pd.read_csv(dq_csv)
    statuses = dq["status"].value_counts()
    dq_doc = project_root / "docs/dq_report.md"
    dq_doc.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Data Quality Report", "", f"Raw observations: {len(df_raw)}. Clean observations: {len(df_clean)}.", "", f"**{len(dq)} checks total** — " + ", ".join(f"**{statuses.get(status, 0)} {status}**" for status in ("PASS", "WARN", "FAIL", "INFO")), "", "| Check | Status | Details |", "|---|---|---|"]
    for _, row in dq.iterrows():
        lines.append(f"| {row.check_name} | {row.status} | {str(row.details).replace(chr(124), chr(47))} |")
    lines.extend(["", "Manual locations and UI ranks remain unverified; captures with unknown source timestamps and partial pagination are not complete searches."])
    dq_doc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    export_blinkit_city_csvs(df_clean, project_root, output_dir=clean_csv.parent / "blinkit")
    write_blinkit_manual_import_audit(project_root)
    return df_clean
