"""Assortment depth, pack-size mix, variant coverage, and portfolio gap analytics."""

from __future__ import annotations

import pandas as pd


def skus_per_brand(df: pd.DataFrame) -> pd.DataFrame:
    """Compute SKU counts, pack sizes, variant breadth, and availability per brand and platform."""
    if df.empty:
        return pd.DataFrame()

    out = (
        df.groupby(["platform", "brand"], as_index=False)
        .agg(
            unique_skus=("product_id", "nunique"),
            total_listings=("product_id", "count"),
            in_stock_listings=("in_stock", lambda s: int(s.eq(True).sum())),
            oos_listings=("in_stock", lambda s: int(s.eq(False).sum())),
            pack_sizes_count=("pack_size_label", "nunique"),
            variants_count=("variant", "nunique"),
            is_private_label=("is_private_label", "max"),
        )
    )
    out["in_stock_pct"] = (out["in_stock_listings"] / out["total_listings"] * 100.0).round(1)
    return out.sort_values(["platform", "unique_skus", "total_listings"], ascending=[True, False, False]).reset_index(drop=True)


def pack_size_mix(df: pd.DataFrame) -> pd.DataFrame:
    """Compute SKU and listing mix across pack sizes per platform."""
    if df.empty:
        return pd.DataFrame()

    plat_skus = df.groupby("platform")["product_id"].nunique().rename("platform_skus")
    out = (
        df.groupby(["platform", "pack_size_label"], as_index=False)
        .agg(
            total_volume_ml=("total_volume_ml", "first"),
            unique_skus=("product_id", "nunique"),
            listings=("product_id", "count"),
        )
        .merge(plat_skus, on="platform", how="left")
    )
    out["sku_share_pct"] = (out["unique_skus"] / out["platform_skus"] * 100.0).round(1)
    return out.drop(columns=["platform_skus"]).sort_values(
        ["platform", "total_volume_ml"], na_position="last"
    ).reset_index(drop=True)


def variant_coverage(df: pd.DataFrame) -> pd.DataFrame:
    """Compute machine-variant (top_load, front_load, general) coverage per brand and platform."""
    if df.empty:
        return pd.DataFrame()

    out = (
        df.groupby(["platform", "brand", "variant"], as_index=False)
        .agg(
            unique_skus=("product_id", "nunique"),
            listings=("product_id", "count"),
            avg_price_per_litre=("price_per_litre", "mean"),
        )
    )
    out["avg_price_per_litre"] = out["avg_price_per_litre"].round(2)
    return out.sort_values(["platform", "brand", "variant"]).reset_index(drop=True)


def assortment_gaps(df: pd.DataFrame) -> pd.DataFrame:
    """Identify brand x variant gaps across platforms and missing top_load/front_load coverage."""
    if df.empty:
        return pd.DataFrame()

    pivot = (
        df.pivot_table(
            index=["brand", "variant"],
            columns="platform",
            values="product_id",
            aggfunc="nunique",
            fill_value=0,
        )
        .reset_index()
    )
    pivot.columns.name = None
    for plat in ("blinkit", "zepto"):
        if plat not in pivot.columns:
            pivot[plat] = 0
    pivot = pivot.rename(columns={"blinkit": "blinkit_skus", "zepto": "zepto_skus"})
    pivot["gap_status"] = pivot.apply(
        lambda r: (
            "Present on Both"
            if r["blinkit_skus"] > 0 and r["zepto_skus"] > 0
            else ("Missing on Zepto" if r["blinkit_skus"] > 0 else "Missing on Blinkit")
        ),
        axis=1,
    )
    return pivot.sort_values(["brand", "variant"]).reset_index(drop=True)
