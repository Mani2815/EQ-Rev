"""Pricing, price-per-litre, discount depth, and price ladder analytics."""

from __future__ import annotations

import pandas as pd


def pricing_by_brand(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate absolute price, MRP, price per litre, and discount depth by platform and brand."""
    if df.empty:
        return pd.DataFrame()

    out = (
        df.groupby(["platform", "brand"], as_index=False)
        .agg(
            listings=("product_id", "count"),
            unique_skus=("product_id", "nunique"),
            avg_price=("price", "mean"),
            median_price=("price", "median"),
            min_price=("price", "min"),
            max_price=("price", "max"),
            avg_mrp=("mrp", "mean"),
            avg_price_per_litre=("price_per_litre", "mean"),
            median_price_per_litre=("price_per_litre", "median"),
            avg_discount_pct=("discount_pct", "mean"),
            discounted_pct=("discount_pct", lambda s: float((s > 0).mean() * 100.0)),
        )
    )
    for col in ("avg_price", "median_price", "min_price", "max_price", "avg_mrp", "avg_price_per_litre", "median_price_per_litre"):
        out[col] = out[col].round(2)
    out["avg_discount_pct"] = out["avg_discount_pct"].round(1)
    out["discounted_pct"] = out["discounted_pct"].round(1)
    return out.sort_values(["platform", "avg_price_per_litre"], ascending=[True, True]).reset_index(drop=True)


def pricing_by_pack_size(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate pricing and discount depth across standardized pack sizes."""
    if df.empty:
        return pd.DataFrame()

    parsed = df[df["pack_size_parsed"]].copy()
    if parsed.empty:
        return pd.DataFrame()

    out = (
        parsed.groupby(["platform", "pack_size_label"], as_index=False)
        .agg(
            total_volume_ml=("total_volume_ml", "first"),
            listings=("product_id", "count"),
            unique_skus=("product_id", "nunique"),
            avg_price=("price", "mean"),
            avg_mrp=("mrp", "mean"),
            avg_price_per_litre=("price_per_litre", "mean"),
            median_price_per_litre=("price_per_litre", "median"),
            avg_discount_pct=("discount_pct", "mean"),
        )
    )
    for col in ("avg_price", "avg_mrp", "avg_price_per_litre", "median_price_per_litre"):
        out[col] = out[col].round(2)
    out["avg_discount_pct"] = out["avg_discount_pct"].round(1)
    return out.sort_values(["platform", "total_volume_ml"]).reset_index(drop=True)


def price_ladders(df: pd.DataFrame) -> pd.DataFrame:
    """Compute brand x pack size x variant price ladders per platform."""
    if df.empty:
        return pd.DataFrame()

    parsed = df[df["pack_size_parsed"]].copy()
    if parsed.empty:
        return pd.DataFrame()

    out = (
        parsed.groupby(["platform", "brand", "pack_size_label", "variant"], as_index=False)
        .agg(
            total_volume_ml=("total_volume_ml", "first"),
            listings=("product_id", "count"),
            avg_price=("price", "mean"),
            avg_mrp=("mrp", "mean"),
            avg_price_per_litre=("price_per_litre", "mean"),
            avg_discount_pct=("discount_pct", "mean"),
        )
    )
    for col in ("avg_price", "avg_mrp", "avg_price_per_litre"):
        out[col] = out[col].round(2)
    out["avg_discount_pct"] = out["avg_discount_pct"].round(1)
    return out.sort_values(["platform", "brand", "total_volume_ml", "variant"]).reset_index(drop=True)
