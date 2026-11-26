"""Sponsored listing share and ad density analytics."""

from __future__ import annotations

import numpy as np
import pandas as pd


def sponsored_by_brand_platform(df: pd.DataFrame) -> pd.DataFrame:
    """Compute sponsored ad count, share of brand listings, and share of platform ads."""
    if df.empty:
        return pd.DataFrame()

    plat_ads = df[df["is_sponsored"]].groupby("platform").size().rename("platform_total_ads")
    rows = []
    for (platform, brand), grp in df.groupby(["platform", "brand"]):
        spon = grp[grp["is_sponsored"]]
        org = grp[grp["is_organic"]]
        rows.append(
            {
                "platform": platform,
                "brand": brand,
                "total_listings": len(grp),
                "sponsored_listings": len(spon),
                "organic_listings": len(org),
                "ad_share_of_brand_pct": round(len(spon) / len(grp) * 100.0, 1),
                "avg_sponsored_rank": round(float(spon["rank"].mean()), 2) if not spon.empty else float("nan"),
                "avg_organic_rank": round(float(org["rank"].mean()), 2) if not org.empty else float("nan"),
            }
        )

    out = pd.DataFrame(rows).merge(plat_ads, on="platform", how="left")
    out["platform_total_ads"] = out["platform_total_ads"].fillna(0)
    out["share_of_platform_ads_pct"] = np.where(
        out["platform_total_ads"] > 0,
        (out["sponsored_listings"] / out["platform_total_ads"]) * 100.0,
        0.0,
    ).round(1)
    return out.drop(columns=["platform_total_ads"]).sort_values(
        ["platform", "sponsored_listings", "total_listings"], ascending=[True, False, False]
    ).reset_index(drop=True)


def ad_density_per_search(df: pd.DataFrame) -> pd.DataFrame:
    """Compute ad density per (platform, city, pincode, keyword) search session."""
    if df.empty:
        return pd.DataFrame()

    out = (
        df.groupby(["platform", "city", "pincode", "keyword", "scrape_ts"], as_index=False)
        .agg(
            total_results=("product_id", "count"),
            sponsored_count=("is_sponsored", lambda s: int(s.sum())),
            organic_count=("is_organic", lambda s: int(s.sum())),
            top10_ads=("is_sponsored", lambda s: int((s & df.loc[s.index, "is_top10"]).sum())),
        )
    )
    out["ad_density_pct"] = (out["sponsored_count"] / out["total_results"] * 100.0).round(1)
    # Filtered detergent rows are not a complete denominator for search slots.
    out["top10_ad_density_pct"] = np.nan
    return out.sort_values(["platform", "city", "pincode"]).reset_index(drop=True)


def sponsored_platform_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Summarize overall sponsored ad share and ad density by platform."""
    if df.empty:
        return pd.DataFrame()

    density = ad_density_per_search(df)
    search_stats = density.groupby("platform", as_index=False).agg(
        searches_count=("pincode", "count"),
        avg_ad_density_pct=("ad_density_pct", "mean"),
        avg_top10_ad_density_pct=("top10_ad_density_pct", "mean"),
    )

    plat_stats = (
        df.groupby("platform", as_index=False)
        .agg(
            total_listings=("product_id", "count"),
            sponsored_listings=("is_sponsored", lambda s: int(s.sum())),
            organic_listings=("is_organic", lambda s: int(s.sum())),
        )
        .merge(search_stats, on="platform", how="left")
    )
    plat_stats["sponsored_share_pct"] = (
        plat_stats["sponsored_listings"] / plat_stats["total_listings"] * 100.0
    ).round(1)
    plat_stats["avg_ad_density_pct"] = plat_stats["avg_ad_density_pct"].round(1)
    plat_stats["avg_top10_ad_density_pct"] = plat_stats["avg_top10_ad_density_pct"].round(1)
    return plat_stats.reset_index(drop=True)
