"""Cleaning, deduplication, variant tagging, and derived metrics for raw listings."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from utils.logging_config import get_logger

CURRENCY_CLEAN_RE = re.compile(r"[^\d.]")


def _parse_numeric_price(val: Any) -> float:
    if pd.isna(val):
        return float("nan")
    if isinstance(val, (int, float)):
        return float(val)
    cleaned = CURRENCY_CLEAN_RE.sub("", str(val).strip())
    if not cleaned:
        return float("nan")
    try:
        return float(cleaned)
    except ValueError:
        return float("nan")


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if pd.isna(val):
        return False
    return str(val).strip().lower() in {"true", "1", "yes", "y"}


def _parse_sponsored_status(val: Any) -> str:
    """Do not mislabel missing advertising metadata as organic."""
    if pd.isna(val) or str(val).strip() == "":
        return "unknown"
    return "sponsored" if _parse_bool(val) else "organic"


def _parse_optional_bool(val: Any) -> Any:
    if pd.isna(val) or str(val).strip().lower() not in {"true", "false", "1", "0", "yes", "no", "y", "n"}:
        return pd.NA
    return _parse_bool(val)


def extract_variant(product_name: Any) -> str:
    """Classify machine variant from product name keywords: top_load, front_load, or general."""
    if pd.isna(product_name):
        return "general"
    text = str(product_name).lower()
    has_load = bool(re.search(r"\bload\b", text))
    has_front = bool(re.search(r"\bfront[\s\-]*load\b", text)) or (
        has_load and bool(re.search(r"\bfront\b", text))
    )
    has_top = bool(re.search(r"\btop[\s\-]*load\b", text)) or (
        has_load and bool(re.search(r"\btop\b", text))
    )
    if has_front and not has_top:
        return "front_load"
    if has_top and not has_front:
        return "top_load"
    return "general"


def clean_listings(df_raw: pd.DataFrame, project_root: Path | None = None) -> pd.DataFrame:
    """Clean raw listings, preserve out-of-stock rows, deduplicate, and compute base derived fields."""
    logger = get_logger("etl.clean")
    if df_raw.empty:
        raise ValueError("Input raw_listings DataFrame is empty; cannot clean.")

    df = df_raw.copy()

    string_cols = [
        "platform",
        "city",
        "pincode",
        "keyword",
        "scrape_ts",
        "product_id",
        "product_name",
        "brand_raw",
        "pack_size_raw",
        "raw_json_file",
    ]
    for col in string_cols:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str).str.strip()

    df["platform"] = df["platform"].str.lower()
    df["price"] = df["price"].apply(_parse_numeric_price)
    df["mrp"] = df["mrp"].apply(_parse_numeric_price)
    df["rank"] = pd.to_numeric(df["rank"], errors="coerce")
    df["source_reported_rank"] = df["rank"]
    # A raw assertion alone is not evidence. Preserve explicitly reviewed UI
    # ranks only when their referenced evidence file exists inside the project.
    asserted_ui = pd.to_numeric(df.get("ui_verified_rank", pd.Series(np.nan, index=df.index)), errors="coerce")
    asserted_flag = df.get("ranking_verified", pd.Series(False, index=df.index)).apply(_parse_bool)
    evidence = df.get("ui_rank_evidence", pd.Series("", index=df.index)).fillna("").astype(str).str.strip()
    def evidence_exists(value: str) -> bool:
        if project_root is None or not value:
            return False
        root = project_root.resolve()
        path = (root / value).resolve()
        return path.is_relative_to(root) and path.is_file() and path.stat().st_size > 0
    eligible_ui = asserted_flag & asserted_ui.gt(0) & asserted_ui.mod(1).eq(0) & evidence.map(evidence_exists)
    df["ui_rank_evidence"] = evidence
    df["ui_verified_rank"] = asserted_ui.where(eligible_ui)
    df["rank_verification_status"] = np.where(eligible_ui, "verified", "pending")
    df["ranking_verified"] = eligible_ui
    df["requested_city"] = df["city"]
    df["requested_pincode"] = df["pincode"]
    resolved_loc = df.get("resolved_location", pd.Series("", index=df.index)).fillna("").astype(str).str.strip()
    loc_evidence = df.get("location_evidence", pd.Series("", index=df.index)).fillna("").astype(str).str.strip()
    asserted_loc_status = df.get("location_verification_status", pd.Series("unverified", index=df.index)).fillna("unverified").astype(str).str.strip().str.lower()
    asserted_confirmed_pin = df.get("confirmed_pincode", pd.Series(pd.NA, index=df.index)).astype("string").str.strip()

    def _resolved_matches_requested(resolved: str, city_val: str, pin_val: str) -> bool:
        if not resolved:
            return True
        norm_res = " ".join(re.findall(r"\w+", resolved.casefold()))
        norm_city = " ".join(re.findall(r"\w+", str(city_val).casefold()))
        if norm_city and f" {norm_city} " not in f" {norm_res} ":
            if not (norm_city == "bengaluru" and " bangalore " in f" {norm_res} "):
                return False
        pins_in_res = re.findall(r"(?<!\d)\d{6}(?!\d)", resolved)
        if pins_in_res and any(p != str(pin_val) for p in pins_in_res):
            return False
        return True

    loc_matches = pd.Series(
        [
            _resolved_matches_requested(res, c, p)
            for res, c, p in zip(resolved_loc, df["city"], df["pincode"])
        ],
        index=df.index,
    )
    eligible_loc = (
        asserted_loc_status.eq("verified")
        & asserted_confirmed_pin.eq(df["pincode"].astype("string"))
        & loc_evidence.map(evidence_exists)
        & loc_matches
    )
    df["resolved_location"] = resolved_loc
    df["location_evidence"] = loc_evidence.where(eligible_loc, "")
    df["confirmed_pincode"] = asserted_confirmed_pin.where(eligible_loc, pd.NA)
    df["location_verification_status"] = np.where(eligible_loc, "verified", "unverified")
    df["inventory"] = pd.to_numeric(df.get("inventory", pd.Series(pd.NA, index=df.index)), errors="coerce").astype("Int64")
    df["in_stock"] = df["in_stock"].apply(_parse_optional_bool).astype("boolean")
    df["sponsored_status"] = df["is_sponsored"].apply(_parse_sponsored_status)
    df["is_sponsored"] = df["sponsored_status"].eq("sponsored")

    before_exact = len(df)
    df = df.drop_duplicates().reset_index(drop=True)
    exact_dropped = before_exact - len(df)

    # Deduplicate same product appearing twice within one search snapshot (keep lowest rank)
    key_cols = ["platform", "pincode", "keyword", "product_id", "scrape_ts"]
    before_key = len(df)
    df = (
        df.sort_values(by=["rank", "raw_json_file"], ascending=[True, True], na_position="last")
        .drop_duplicates(subset=key_cols, keep="first")
        .reset_index(drop=True)
    )
    key_dropped = before_key - len(df)

    df["variant"] = df["product_name"].apply(extract_variant)
    df["is_top10"] = df["rank"] <= 10
    df["is_top20"] = df["rank"] <= 20
    df["is_organic"] = df["sponsored_status"].eq("organic")
    # Ranking claims require an explicitly complete session, never inferred pagination.
    if "capture_status" not in df:
        df["capture_status"] = "partial"
    df["capture_status"] = df["capture_status"].fillna("partial").astype(str).str.lower()
    df.loc[~df["capture_status"].isin(["complete", "partial", "blocked", "failed", "not_collected"]), "capture_status"] = "partial"

    # Discount percentage: (mrp - price) / mrp * 100 when mrp > 0 and price is valid
    df["discount_pct"] = np.where(
        (df["mrp"] > 0) & df["price"].notna(),
        ((df["mrp"] - df["price"]) / df["mrp"]) * 100.0,
        np.nan,
    )
    df["discount_pct"] = df["discount_pct"].round(2)

    oos_count = int((~df["in_stock"]).sum())
    logger.info(
        "Cleaned %d -> %d rows (exact_dups=%d, key_dups=%d, out_of_stock_kept=%d)",
        before_exact,
        len(df),
        exact_dropped,
        key_dropped,
        oos_count,
    )
    return df
