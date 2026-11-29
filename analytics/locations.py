"""City and pincode price, availability, and stock-out variance analytics."""

from __future__ import annotations

import numpy as np
import pandas as pd


def city_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Summarize availability, sponsored density, and pricing by platform and city."""
    if df.empty:
        return pd.DataFrame()

    out = (
        df.groupby(["platform", "city"], as_index=False)
        .agg(
            pincodes_covered=("pincode", "nunique"),
            listings=("product_id", "count"),
            unique_skus=("product_id", "nunique"),
            in_stock_listings=("in_stock", lambda s: int(s.eq(True).sum())),
            oos_listings=("in_stock", lambda s: int(s.eq(False).sum())),
            in_stock_pct=("in_stock", lambda s: round(float(s.mean()) * 100.0, 1)),
            stockout_pct=("in_stock", lambda s: round((1.0 - float(s.mean())) * 100.0, 1)),
            sponsored_pct=("is_sponsored", lambda s: round(float(s.mean()) * 100.0, 1)),
            avg_price=("price", "mean"),
            avg_price_per_litre=("price_per_litre", "mean"),
            avg_discount_pct=("discount_pct", "mean"),
        )
    )
    for col in ("avg_price", "avg_price_per_litre"):
        out[col] = out[col].round(2)
    out["avg_discount_pct"] = out["avg_discount_pct"].round(1)
    return out.sort_values(["platform", "city"]).reset_index(drop=True)


def pincode_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Summarize availability, sponsored density, and pricing by platform, city, and pincode."""
    if df.empty:
        return pd.DataFrame()

    out = (
        df.groupby(["platform", "city", "pincode"], as_index=False)
        .agg(
            listings=("product_id", "count"),
            unique_skus=("product_id", "nunique"),
            in_stock_listings=("in_stock", lambda s: int(s.eq(True).sum())),
            oos_listings=("in_stock", lambda s: int(s.eq(False).sum())),
            in_stock_pct=("in_stock", lambda s: round(float(s.mean()) * 100.0, 1)),
            stockout_pct=("in_stock", lambda s: round((1.0 - float(s.mean())) * 100.0, 1)),
            sponsored_pct=("is_sponsored", lambda s: round(float(s.mean()) * 100.0, 1)),
            avg_price=("price", "mean"),
            avg_price_per_litre=("price_per_litre", "mean"),
            avg_discount_pct=("discount_pct", "mean"),
        )
    )
    for col in ("avg_price", "avg_price_per_litre"):
        out[col] = out[col].round(2)
    out["avg_discount_pct"] = out["avg_discount_pct"].round(1)
    return out.sort_values(["platform", "city", "pincode"]).reset_index(drop=True)


def location_price_variance(df: pd.DataFrame) -> pd.DataFrame:
    """Measure intra-platform SKU price and stock-out dispersion across locations."""
    if df.empty:
        return pd.DataFrame()

    if not {"location_verification_status", "confirmed_pincode", "scrape_ts"}.issubset(df.columns):
        return pd.DataFrame()
    df = df[df.location_verification_status.eq("verified") & df.confirmed_pincode.notna()].copy()
    if df.empty:
        return pd.DataFrame()
    df["capture_date"] = pd.to_datetime(df.scrape_ts, errors="coerce", utc=True).dt.date
    df = df[df.capture_date.notna() & pd.to_numeric(df.price, errors="coerce").gt(0)]
    if df.empty:
        return pd.DataFrame()

    out = (
        df.groupby(["platform", "product_id", "product_name", "brand", "pack_size_label", "capture_date"], as_index=False)
        .agg(
            locations_count=("confirmed_pincode", "nunique"),
            cities_count=("city", "nunique"),
            min_price=("price", "min"),
            max_price=("price", "max"),
            avg_price=("price", "mean"),
            price_std=("price", "std"),
            in_stock_locations=("in_stock", lambda s: int(s.eq(True).sum())),
            stockout_locations=("in_stock", lambda s: int(s.eq(False).sum())),
        )
    )
    out = out[out["locations_count"] >= 2].copy()
    if out.empty:
        return out

    out["price_std"] = out["price_std"].fillna(0.0).round(2)
    out["avg_price"] = out["avg_price"].round(2)
    out["price_range"] = (out["max_price"] - out["min_price"]).round(2)
    out["price_cv_pct"] = np.where(
        out["avg_price"] > 0,
        (out["price_std"] / out["avg_price"]) * 100.0,
        0.0,
    ).round(2)
    return out.sort_values(["price_range", "stockout_locations", "locations_count"], ascending=[False, False, False]).reset_index(drop=True)
