"""Data quality validation checks and dq_report.csv generator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from utils.config import resolve_path
from utils.logging_config import get_logger


def run_dq_checks(
    df_clean: pd.DataFrame,
    df_raw: pd.DataFrame,
    settings: dict[str, Any],
    project_root: Path,
    dq_csv_path: Path | None = None,
) -> pd.DataFrame:
    """Compute completeness, validity, uniqueness, consistency, brand coverage, and coverage matrix."""
    logger = get_logger("etl.validate")
    val_cfg = settings.get("validation", {})
    min_price = float(val_cfg.get("min_price", 0.01))
    min_disc = float(val_cfg.get("min_discount_pct", 0.0))
    max_disc = float(val_cfg.get("max_discount_pct", 90.0))
    uniq_keys = list(val_cfg.get("uniqueness_keys", ["platform", "pincode", "keyword", "product_id", "scrape_ts"]))

    total = len(df_clean)
    if total == 0:
        raise ValueError("Cleaned dataset is empty; DQ validation failed.")

    records: list[dict[str, Any]] = []

    def add_check(
        category: str,
        check_name: str,
        passed_count: int,
        total_count: int,
        status: str,
        details: str = "",
    ) -> None:
        failed = total_count - passed_count
        pass_pct = round((passed_count / total_count) * 100.0, 2) if total_count else 0.0
        records.append(
            {
                "check_category": category,
                "check_name": check_name,
                "total_count": int(total_count),
                "passed_count": int(passed_count),
                "failed_count": int(failed),
                "pass_pct": pass_pct,
                "status": status,
                "details": details,
            }
        )

    # 1. Completeness (null % on key columns)
    completeness_cols = [
        "product_id",
        "product_name",
        "brand",
        "price",
        "mrp",
        "pack_size_raw",
        "volume_ml",
        "pack_count",
        "price_per_litre",
        "in_stock",
        "is_sponsored",
        "rank",
        "raw_json_file",
    ]
    for col in completeness_cols:
        if col not in df_clean.columns:
            add_check("completeness", f"not_null:{col}", 0, total, "FAIL", "Column missing")
            continue
        # Weight and unparsed packs should not be penalised for missing volume
        # values or ₹/L; those measures are structurally inapplicable.
        relevant = df_clean[df_clean["standard_unit"].eq("L")] if col in {"volume_ml", "price_per_litre"} and "standard_unit" in df_clean else df_clean
        applicable_total = len(relevant)
        non_null = relevant[col].notna()
        if relevant[col].dtype == object or pd.api.types.is_string_dtype(relevant[col]):
            non_null = non_null & (relevant[col].astype(str).str.strip() != "")
        passed = int(non_null.sum())
        status = "INFO" if not applicable_total else ("PASS" if passed == applicable_total else ("WARN" if passed / applicable_total >= 0.9 else "FAIL"))
        null_pct = round((1 - passed / applicable_total) * 100, 2) if applicable_total else None
        add_check("completeness", f"not_null:{col}", passed, applicable_total, status, f"null_pct={null_pct}%; applicable records only")

    # 2. Validity checks
    valid_price = int((df_clean["price"] >= min_price).sum())
    add_check("validity", f"price >= {min_price}", valid_price, total, "PASS" if valid_price == total else "FAIL")

    price_le_mrp = int((df_clean["price"] <= df_clean["mrp"]).sum())
    add_check("validity", "price <= mrp", price_le_mrp, total, "PASS" if price_le_mrp == total else "WARN")

    disc_ok = int(((df_clean["discount_pct"] >= min_disc) & (df_clean["discount_pct"] <= max_disc)).sum())
    add_check(
        "validity",
        f"discount_pct in [{min_disc}, {max_disc}]",
        disc_ok,
        total,
        "PASS" if disc_ok == total else "WARN",
    )

    # Explicit evidence-quality warnings: missing is never converted to a value.
    for name, mask, detail in [
        ("missing_product_name", df_clean["product_name"].fillna("").astype(str).str.strip().ne(""), "Rows without a display product name"),
        ("missing_mrp", df_clean["mrp"].notna(), "MRP may be unavailable in a source response"),
        ("unparsed_or_ambiguous_quantity", df_clean["pack_size_parsed"].fillna(False) & ~df_clean.get("pack_size_ambiguous", False), "Unit pricing is excluded for these rows"),
        ("missing_capture_timestamp", df_clean["scrape_ts"].fillna("").astype(str).str.strip().ne(""), "Source-observed timestamp missing"),
        ("unknown_sponsored_status", ~df_clean.get("sponsored_status", pd.Series("unknown", index=df_clean.index)).eq("unknown"), "Unknown is not counted as organic"),
        ("verified_ranking", df_clean.get("ranking_verified", pd.Series(False, index=df_clean.index)).fillna(False), "Partial sessions cannot support confirmed visibility metrics"),
    ]:
        passed = int(mask.sum())
        add_check("evidence_quality", name, passed, total, "PASS" if passed == total else "WARN", detail)

    # Raw JSON traceability on disk (raw JSON payloads may be omitted in a clean clone)
    paths_cfg = settings.get("paths", {})
    raw_json_root = resolve_path(paths_cfg.get("raw_json_dir", "data/raw_json"), project_root)
    has_raw_json_dir_files = raw_json_root.exists() and any(raw_json_root.rglob("*.json"))
    recorded_raw_files = df_clean["raw_json_file"].fillna("").astype(str).str.strip()
    all_paths_recorded = bool(recorded_raw_files.ne("").all())
    unique_raw_files = [f for f in recorded_raw_files.unique().tolist() if f]
    missing_files = [f for f in unique_raw_files if not (project_root / f).exists()]
    trace_ok = int(recorded_raw_files.isin([f for f in unique_raw_files if f not in missing_files]).sum())
    if trace_ok == total and not missing_files and all_paths_recorded:
        trace_status = "PASS"
        trace_details = f"unique_raw_files={len(unique_raw_files)}, missing=0"
    elif all_paths_recorded and unique_raw_files and (not has_raw_json_dir_files or trace_ok > 0):
        trace_status = "WARN"
        trace_details = (
            f"unique_raw_files={len(unique_raw_files)}, missing={len(missing_files)}; "
            "raw JSON payloads excluded from repository clone; source path metadata retained"
        )
    else:
        trace_status = "FAIL"
        trace_details = f"unique_raw_files={len(unique_raw_files)}, missing={len(missing_files)}"
    add_check(
        "traceability",
        "raw_json_file_exists_on_disk",
        trace_ok,
        total,
        trace_status,
        trace_details,
    )

    # 3. Uniqueness on composite key
    dup_rows = int(df_clean.duplicated(subset=uniq_keys).sum())
    add_check(
        "uniqueness",
        f"unique_on({','.join(uniq_keys)})",
        total - dup_rows,
        total,
        "PASS" if dup_rows == 0 else "FAIL",
        f"duplicate_rows={dup_rows}",
    )

    # 4. Consistency: pack size per product_id across locations within platform
    parsed_sub = df_clean[df_clean["pack_size_parsed"]]
    prod_pack_counts = parsed_sub.groupby(["platform", "product_id"])["total_volume_ml"].nunique()
    inconsistent_prods = int((prod_pack_counts > 1).sum())
    total_prods = len(prod_pack_counts)
    add_check(
        "consistency",
        "pack_size_consistent_per_product_across_locations",
        total_prods - inconsistent_prods,
        total_prods,
        "PASS" if inconsistent_prods == 0 else "WARN",
        f"inconsistent_products={inconsistent_prods}",
    )

    # 5. Brand-map coverage
    mapped_cnt = int(df_clean["brand_mapped"].sum())
    add_check(
        "brand_coverage",
        "brand_map_yaml_coverage",
        mapped_cnt,
        total,
        "PASS" if mapped_cnt == total else "WARN",
        f"unmapped_brands={df_clean.loc[~df_clean['brand_mapped'], 'brand_raw'].nunique()}",
    )

    # 6. Coverage matrix per platform x city
    cov = (
        df_clean.groupby(["platform", "city"])
        .agg(
            pincodes=("pincode", "nunique"),
            listings=("product_id", "count"),
            unique_skus=("product_id", "nunique"),
            in_stock_pct=("in_stock", lambda s: round(float(s.dropna().mean()) * 100.0, 1) if s.notna().any() else None),
            sponsored_pct=("is_sponsored", lambda s: round(float(s.mean()) * 100.0, 1)),
            pack_parsed_pct=("pack_size_parsed", lambda s: round(float(s.mean()) * 100.0, 1)),
        )
        .reset_index()
    )
    for _, row in cov.iterrows():
        add_check(
            "coverage_matrix",
            f"{row['platform']}:{row['city']}",
            int(row["listings"]),
            int(row["listings"]),
            "INFO",
            (
                f"pincodes={row['pincodes']}, skus={row['unique_skus']}, "
                f"in_stock={row['in_stock_pct']}%, sponsored={row['sponsored_pct']}%, "
                f"pack_parsed={row['pack_parsed_pct']}%"
            ),
        )

    dq_df = pd.DataFrame(records)
    if dq_csv_path is not None:
        dq_csv_path.parent.mkdir(parents=True, exist_ok=True)
        dq_df.to_csv(dq_csv_path, index=False)

    logger.info(
        "DQ validation completed: %d checks (raw=%d -> clean=%d, PASS=%d, WARN=%d, FAIL=%d)",
        len(dq_df),
        len(df_raw),
        total,
        int((dq_df["status"] == "PASS").sum()),
        int((dq_df["status"] == "WARN").sum()),
        int((dq_df["status"] == "FAIL").sum()),
    )
    return dq_df
