"""Conservative cross-platform comparisons backed by city and capture-date evidence."""
from __future__ import annotations

import re
import numpy as np
import pandas as pd

def _identity(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    name = out.get("product_name", pd.Series("", index=out.index)).fillna("").astype(str).str.lower()
    # retain meaningful product-line / compatibility words; strip only punctuation and pack tokens
    out["product_identity"] = name.str.replace(r"\b\d+(?:\.\d+)?\s*(?:ml|l|ltr|g|kg|gm)\b", "", regex=True).str.replace(r"[^a-z0-9]+", " ", regex=True).str.strip()
    out["capture_date"] = pd.to_datetime(out.get("scrape_ts"), errors="coerce", utc=True).dt.date.astype(str)
    return out

def matched_price_comparison(df: pd.DataFrame, include_variant: bool = True, by_city: bool = True) -> pd.DataFrame:
    """Match only exact normalised product identity, dimension, city and capture date.

    Approximate brand-pack overlaps are deliberately excluded from this confirmed table.
    """
    required = {"platform", "brand", "pack_size_parsed", "standard_unit", "total_quantity", "price", "city", "scrape_ts"}
    if df.empty or not required.issubset(df.columns):
        return pd.DataFrame()
    # Requested cities are not proof of the delivery location.
    if "location_verification_status" not in df or "confirmed_pincode" not in df:
        return pd.DataFrame()
    work = _identity(df[df.pack_size_parsed & df.location_verification_status.eq("verified")].copy())
    work = work[work.platform.isin(["blinkit", "zepto"]) & work.product_identity.ne("") & work.capture_date.ne("NaT") & work.confirmed_pincode.notna() & work.confirmed_pincode.astype(str).str.strip().ne("") & pd.to_numeric(work.price, errors="coerce").gt(0)]
    keys = ["brand", "product_identity", "standard_unit", "total_quantity", "city", "confirmed_pincode", "capture_date"]
    if include_variant and "variant" in work:
        keys.append("variant")
    agg = work.groupby(keys + ["platform"], as_index=False).agg(avg_price=("price", "mean"), listings=("product_id", "count"), average_rank=("rank", "mean"))
    b, z = agg[agg.platform.eq("blinkit")].drop(columns="platform"), agg[agg.platform.eq("zepto")].drop(columns="platform")
    merged = b.merge(z, on=keys, suffixes=("_blinkit", "_zepto"), how="inner")
    if merged.empty:
        return merged
    merged["price_gap_inr"] = (merged.avg_price_blinkit - merged.avg_price_zepto).round(2)
    merged["price_gap_pct"] = np.where(merged.avg_price_zepto > 0, merged.price_gap_inr / merged.avg_price_zepto * 100, np.nan).round(1)
    merged["cheaper_platform"] = np.select([merged.price_gap_inr > .01, merged.price_gap_inr < -.01], ["Zepto", "Blinkit"], default="Parity")
    merged["comparison_status"] = "confirmed_same_city_same_date_exact_identity"
    return merged.sort_values("price_gap_inr", key=lambda s: s.abs(), ascending=False).reset_index(drop=True)

def crossplatform_brand_summary(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    group = df.groupby(["brand", "platform"], as_index=False).agg(unique_skus=("product_id", "nunique"), listings=("product_id", "count"), avg_price=("price", "mean"))
    result = group.pivot(index="brand", columns="platform", values=["unique_skus", "listings", "avg_price"]).fillna(0)
    result.columns = [f"{a}_{b}" for a, b in result.columns]
    return result.reset_index()

def platform_assortment_overlap(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    work = _identity(df[df.get("pack_size_parsed", False)].copy())
    keys = ["brand", "product_identity", "standard_unit", "total_quantity"]
    piv = work.pivot_table(index=keys, columns="platform", values="product_id", aggfunc="nunique", fill_value=0).reset_index()
    for platform in ("blinkit", "zepto"):
        if platform not in piv: piv[platform] = 0
    piv["presence_status"] = np.select([(piv.blinkit > 0) & (piv.zepto > 0), piv.blinkit > 0], ["Both observed", "Blinkit only observed"], default="Zepto only observed")
    return piv
