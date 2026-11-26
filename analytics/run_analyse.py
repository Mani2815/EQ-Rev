"""Phase 5 analytics stage runner generating analytical CSV summaries and insights."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from analytics.assortment import assortment_gaps, pack_size_mix, skus_per_brand, variant_coverage
from analytics.crossplatform import (
    crossplatform_brand_summary,
    matched_price_comparison,
    platform_assortment_overlap,
)
from analytics.insights import generate_insights, recommendations_from_insights
from analytics.decision_support import decision_tables
from analytics.locations import city_summary, location_price_variance, pincode_summary
from analytics.pricing import price_ladders, pricing_by_brand, pricing_by_pack_size
from analytics.sponsored import ad_density_per_search, sponsored_by_brand_platform, sponsored_platform_summary
from analytics.visibility import brand_visibility, organic_vs_sponsored_rank, rank_distribution, top3_dominance
from analytics.ranking import compute_ranking_tables
from utils.config import resolve_path
from utils.logging_config import get_logger


def compute_all_analytics(df: pd.DataFrame, settings: dict[str, Any]) -> dict[str, pd.DataFrame]:
    """Compute all analytical DataFrames from a processed listings DataFrame."""
    output = {
        "visibility_brands": brand_visibility(df),
        "rank_distribution": rank_distribution(df),
        "organic_vs_sponsored": organic_vs_sponsored_rank(df),
        "top3_dominance": top3_dominance(df),
        "sponsored_brands": sponsored_by_brand_platform(df),
        "sponsored_ad_density": ad_density_per_search(df),
        "sponsored_platform_summary": sponsored_platform_summary(df),
        "pricing_brands": pricing_by_brand(df),
        "pricing_pack_sizes": pricing_by_pack_size(df),
        "pricing_ladders": price_ladders(df),
        "assortment_brands": skus_per_brand(df),
        "assortment_pack_mix": pack_size_mix(df),
        "assortment_variants": variant_coverage(df),
        "assortment_gaps": assortment_gaps(df),
        "locations_city": city_summary(df),
        "locations_pincode": pincode_summary(df),
        "locations_price_variance": location_price_variance(df),
        "crossplatform_matched_all": matched_price_comparison(df, include_variant=True, by_city=False),
        "crossplatform_matched_city": matched_price_comparison(df, include_variant=True, by_city=True),
        "crossplatform_brands": crossplatform_brand_summary(df),
        "crossplatform_overlap": platform_assortment_overlap(df),
    }
    decision = decision_tables(df)
    output.update({f"decision_{name}": table for name, table in decision.items()})
    output["insights"] = generate_insights(df, settings=settings, tables=decision, matches=output["crossplatform_matched_city"])
    output["commercial_opportunities"] = recommendations_from_insights(output["insights"])
    output.update(compute_ranking_tables(df))
    return output


def run_analyse(settings: dict[str, Any], project_root: Path) -> dict[str, pd.DataFrame]:
    """Load processed listings, compute all analytics DataFrames, and save CSV outputs."""
    logger = get_logger("analytics.run_analyse")
    paths_cfg = settings.get("paths", {})
    clean_csv = resolve_path(paths_cfg.get("clean_listings_csv", "data/processed/listings_clean.csv"), project_root)
    if not clean_csv.exists():
        raise FileNotFoundError(f"Processed listings CSV not found: {clean_csv}. Run '--stage process' first.")

    df = pd.read_csv(clean_csv, dtype={"pincode": str, "confirmed_pincode": str, "product_id": str})
    if df.empty:
        raise ValueError(f"Processed listings CSV is empty: {clean_csv}")

    results = compute_all_analytics(df=df, settings=settings)
    out_dir = clean_csv.parent / "analytics"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, table in results.items():
        table.to_csv(out_dir / f"{name}.csv", index=False)

    logger.info("Computed and exported %d analytics tables -> %s", len(results), out_dir)
    return results
