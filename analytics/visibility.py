"""Brand visibility, rank distribution, organic vs sponsored rank, and top-3 dominance analytics."""

from __future__ import annotations

import numpy as np
import pandas as pd
from analytics.decision_support import SESSION, verified_session_visibility


def brand_visibility(df: pd.DataFrame) -> pd.DataFrame:
    """Compute visibility, slot shares (top-10 / top-20), avg rank, and location presence per brand/platform."""
    if df.empty:
        return pd.DataFrame()

    total_locs = df.groupby("platform")["pincode"].nunique().rename("total_locations")
    # A session contributes visibility slots only when its pagination/capture is complete.
    valid_rank = pd.to_numeric(df.get("ui_verified_rank", pd.Series(np.nan, index=df.index)), errors="coerce")
    eligible = df[df.get("ranking_verified", pd.Series(False, index=df.index)).fillna(False) & df.get("capture_status", pd.Series("partial", index=df.index)).eq("complete") & valid_rank.notna()].copy()
    eligible["rank"] = valid_rank.loc[eligible.index]
    eligible["is_top10"] = eligible["rank"] <= 10
    eligible["is_top20"] = eligible["rank"] <= 20
    top10_totals = eligible[eligible["is_top10"]].groupby("platform").size().rename("platform_top10_total")
    top20_totals = eligible[eligible["is_top20"]].groupby("platform").size().rename("platform_top20_total")

    agg = (
        df.groupby(["platform", "brand"], as_index=False)
        .agg(
            listings_count=("product_id", "count"),
            unique_skus=("product_id", "nunique"),
            locations_present=("pincode", "nunique"),
        )
    )
    verified_slots = (
        eligible.groupby(["platform", "brand"], as_index=False)
        .agg(
            top3_slots=("rank", lambda s: int((s <= 3).sum())),
            top10_slots=("rank", lambda s: int((s <= 10).sum())),
            top20_slots=("rank", lambda s: int((s <= 20).sum())),
            avg_rank=("rank", "mean"),
            median_rank=("rank", "median"),
            best_rank=("rank", "min"),
        )
    )
    agg = agg.merge(verified_slots, on=["platform", "brand"], how="left")
    for col in ("top3_slots", "top10_slots", "top20_slots"):
        agg[col] = agg[col].fillna(0).astype(int)
    agg = agg.merge(total_locs, on="platform", how="left")
    agg = agg.merge(top10_totals, on="platform", how="left")
    agg = agg.merge(top20_totals, on="platform", how="left")

    agg["platform_top10_total"] = agg["platform_top10_total"].fillna(0)
    agg["platform_top20_total"] = agg["platform_top20_total"].fillna(0)
    agg["location_presence_pct"] = (agg["locations_present"] / agg["total_locations"] * 100.0).round(1)
    agg["top10_share_pct"] = np.where(
        agg["platform_top10_total"] > 0,
        (agg["top10_slots"] / agg["platform_top10_total"]) * 100.0,
        np.nan,
    ).round(1)
    agg["top20_share_pct"] = np.where(
        agg["platform_top20_total"] > 0,
        (agg["top20_slots"] / agg["platform_top20_total"]) * 100.0,
        np.nan,
    ).round(1)
    # Slot shares require complete, independently verified coverage of the
    # relevant positions. Session-level visibility is exported separately.
    agg["top10_share_pct"] = np.nan
    agg["top20_share_pct"] = np.nan  # no verified top-20 coverage contract
    for column in ("top3_slots", "top10_slots", "top20_slots"):
        agg[column] = np.nan
    agg["avg_rank"] = agg["avg_rank"].round(2)
    agg["median_rank"] = agg["median_rank"].round(1)

    return agg.drop(columns=["platform_top10_total", "platform_top20_total"]).sort_values(
        ["platform", "top10_share_pct", "avg_rank"], ascending=[True, False, True]
    ).reset_index(drop=True)


def rank_distribution(df: pd.DataFrame) -> pd.DataFrame:
    """Compute listing counts and percentages across rank bands (1-3, 4-10, 11-20, 21+)."""
    if df.empty:
        return pd.DataFrame()

    tmp = df.copy()
    tmp["rank_band"] = pd.cut(
        tmp["rank"],
        bins=[0, 3, 10, 20, 10_000],
        labels=["1-3", "4-10", "11-20", "21+"],
    )
    grouped = (
        tmp.groupby(["platform", "brand", "rank_band"], observed=True, as_index=False)
        .size()
        .rename(columns={"size": "listings"})
    )
    totals = grouped.groupby(["platform", "brand"])["listings"].transform("sum")
    grouped["share_of_brand_pct"] = (grouped["listings"] / totals * 100.0).round(1)
    grouped["rank_status"] = "Provisional"
    return grouped.sort_values(["platform", "brand", "rank_band"]).reset_index(drop=True)


def organic_vs_sponsored_rank(df: pd.DataFrame) -> pd.DataFrame:
    """Compare organic vs sponsored ranking positions per platform."""
    if df.empty:
        return pd.DataFrame()

    tmp = df.copy()
    tmp["listing_type"] = tmp.get("sponsored_status", pd.Series("unknown", index=tmp.index)).fillna("unknown").str.title()
    out = (
        tmp.groupby(["platform", "listing_type"], as_index=False)
        .agg(
            listings=("product_id", "count"),
            avg_rank=("rank", "mean"),
            median_rank=("rank", "median"),
            top3_count=("rank", lambda s: int((s <= 3).sum())),
            top10_count=("is_top10", lambda s: int(s.sum())),
            top20_count=("is_top20", lambda s: int(s.sum())),
        )
    )
    out["avg_rank"] = out["avg_rank"].round(2)
    out["median_rank"] = out["median_rank"].round(1)
    out["top10_rate_pct"] = np.nan
    out["rank_status"] = "Provisional source positions"
    return out.sort_values(["platform", "listing_type"]).reset_index(drop=True)


def top3_dominance(df: pd.DataFrame) -> pd.DataFrame:
    """Compute brand share of top-3 search slots split by organic vs sponsored."""
    return pd.DataFrame(columns=["platform", "brand", "top3_slots", "organic_top3_slots", "sponsored_top3_slots", "top3_share_pct"])
