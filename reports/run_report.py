"""Phase 7 report generation orchestrator (Excel + Word)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from analytics.run_analyse import compute_all_analytics
from reports.excel_builder import build_excel_report
from reports.word_builder import build_word_report
from utils.config import resolve_path
from utils.logging_config import get_logger


def run_report(settings: dict[str, Any], project_root: Path) -> tuple[Path, Path]:
    """Generate Excel and Word reports from processed listings and DQ outputs."""
    logger = get_logger("reports.run_report")
    paths_cfg = settings.get("paths", {})

    clean_csv = resolve_path(paths_cfg.get("clean_listings_csv", "data/processed/listings_clean.csv"), project_root)
    dq_csv = resolve_path(paths_cfg.get("dq_report_csv", "data/processed/dq_report.csv"), project_root)
    log_csv = resolve_path(paths_cfg.get("collection_log_csv", "data/processed/collection_log.csv"), project_root)
    reports_dir = resolve_path(paths_cfg.get("reports_dir", "data/processed/reports"), project_root)

    if not clean_csv.exists():
        raise FileNotFoundError(f"Processed listings CSV missing: {clean_csv}. Run '--stage process' first.")

    df_clean = pd.read_csv(clean_csv, dtype={"pincode": str, "confirmed_pincode": str, "product_id": str})
    if df_clean.empty:
        raise ValueError(f"Processed listings CSV is empty: {clean_csv}")

    dq_df = pd.read_csv(dq_csv) if dq_csv.exists() else None
    log_df = pd.read_csv(log_csv, dtype={"pincode": str}) if log_csv.exists() else None
    analytics_tables = compute_all_analytics(df=df_clean, settings=settings)

    excel_path = build_excel_report(
        df_clean=df_clean,
        dq_df=dq_df,
        analytics_tables=analytics_tables,
        output_path=reports_dir / "quickcommerce_detergent_intel.xlsx",
        collection_log_df=log_df,
    )
    word_path = build_word_report(
        df_clean=df_clean,
        dq_df=dq_df,
        analytics_tables=analytics_tables,
        output_path=reports_dir / "quickcommerce_detergent_intel.docx",
        collection_log_df=log_df,
        chart_dir=reports_dir / "charts",
    )

    logger.info("Generated Excel report -> %s", excel_path)
    logger.info("Generated Word report -> %s", word_path)
    return excel_path, word_path
