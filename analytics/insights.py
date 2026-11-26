"""Deterministic commercial findings derived from the active observation set."""
from __future__ import annotations

from typing import Any
import pandas as pd

from analytics.crossplatform import matched_price_comparison
from analytics.decision_support import SESSION, commercial_opportunities, decision_tables

INSIGHT_COLUMNS = ["category", "title", "finding", "supporting_metric", "scope", "implication", "recommendation", "confidence", "limitation", "insight", "metric", "business_implication", "recommended_action", "engine_version"]
OPPORTUNITY_COLUMNS = ["priority", "opportunity", "platform_city", "product_brand", "supporting_evidence", "potential_impact", "recommended_action", "confidence", "data_limitation"]


def generate_insights(df: pd.DataFrame, settings: dict[str, Any], tables: dict[str, pd.DataFrame] | None = None, matches: pd.DataFrame | None = None) -> pd.DataFrame:
    """Select up to five distinct evidence-backed findings, with explicit scope.

    Verified comparisons rank before partial source-position and displayed-price
    observations. No rank, location or unit conversions are inferred.
    """
    if df.empty:
        return pd.DataFrame(columns=INSIGHT_COLUMNS)
    tables = tables if tables is not None else decision_tables(df)
    matches = matches if matches is not None else matched_price_comparison(df, by_city=True)
    candidates: list[dict[str, Any]] = []

    def add(order: int, category: str, title: str, finding: str, evidence: str, scope: str, implication: str, recommendation: str, confidence: str, limitation: str) -> None:
        candidates.append(dict(_order=order, category=category, title=title, finding=finding, supporting_metric=evidence, scope=scope, implication=implication, recommendation=recommendation, confidence=confidence, limitation=limitation, insight=finding, metric=evidence, business_implication=implication, recommended_action=recommendation, engine_version="2026-11-insights-3"))

    # Reuse the existing conservative matching and pack-comparison rules.
    opportunities = commercial_opportunities(df, tables, matches)
    if not opportunities.empty:
        for _, row in opportunities.iterrows():
            if row.opportunity == "Matched product price difference":
                add(0, "Competitive pricing", f"Price difference: {row.product_brand}", f"A matched product has different observed Blinkit and Zepto prices in {row.platform_city}.", row.supporting_evidence, str(row.platform_city), "An observed price difference can justify checking account-level pricing and commercial terms.", f"Check the current price and terms for {row.product_brand} in {row.platform_city}.", row.confidence, row.data_limitation)
                break
        for _, row in opportunities.iterrows():
            if row.opportunity == "Larger pack has higher unit price":
                add(1, "Pack economics", f"Pack-size pricing: {row.product_brand}", f"The larger observed pack of {row.product_brand} has a higher unit price.", row.supporting_evidence, str(row.platform_city), "The larger pack may not offer the unit-price advantage a shopper expects.", f"Review the two {row.product_brand} pack prices and confirm their packaging and commercial terms.", row.confidence, row.data_limitation)
                break

    overlap = tables.get("comparable_assortment", pd.DataFrame())
    if not overlap.empty:
        one_side = overlap[overlap.presence_status.isin(["Blinkit only observed", "Zepto only observed"])]
        if not one_side.empty:
            row = one_side.iloc[0]
            add(3, "Observed assortment", f"Investigate {row.product_identity} listing", f"{row.product_identity} appeared in {row.presence_status.lower()} results for the comparable captured search in {row.city}.", f"Blinkit {int(row.blinkit)} observations; Zepto {int(row.zepto)} observations; {row.capture_date}", f"{row.city} · confirmed PIN {row.confirmed_pincode}", "A one-sided observed result can identify a potential listing or search-result gap for investigation.", f"Check whether {row.product_identity} is listed and searchable on both platforms at the confirmed location.", "Observed comparable captures", "Absence from a captured search does not establish catalogue-wide unavailability.")

    city_prices = tables.get("city_prices", pd.DataFrame())
    if not city_prices.empty:
        keys = ["platform", "product_id", "product_name", "brand", "pack_size_label", "capture_date"]
        grouped = city_prices.groupby(keys, dropna=False)
        ranges = grouped.median_price.agg(["min", "max"]).reset_index()
        ranges["spread"] = ranges["max"] - ranges["min"]
        row = ranges.sort_values("spread", ascending=False).iloc[0]
        if row.spread > 0:
            mask = pd.Series(True, index=city_prices.index)
            for key in keys:
                mask &= city_prices[key].eq(row[key])
            selected = city_prices[mask]
            evidence = "; ".join(f"{r.city}: ₹{r.median_price:.2f}" for _, r in selected.iterrows())
            add(4, "Geographic pricing", f"City pricing: {row.product_name}", f"{row.product_name} shows a ₹{row.spread:.2f} observed price range across confirmed cities on {row.platform.title()}.", evidence, f"{row.platform.title()} · {row.capture_date}", "A location-specific price difference can prompt an account-level pricing check.", f"Review the current {row.product_name} price in the listed confirmed cities.", "Observed verified locations", "Point-in-time observations do not establish demand, sales or cause.")

    visibility = tables["verified_visibility"]
    if not visibility.empty:
        top = visibility.sort_values(["top_k", "visibility_pct", "eligible_sessions"], ascending=[True, False, False]).iloc[0]
        add(2, "Verified visibility", f"{top.brand} appears in verified top-{int(top.top_k)}", f"{top.brand} appeared in the verified top {int(top.top_k)} in {int(top.sessions_with_brand)} of {int(top.eligible_sessions)} eligible {top.platform.title()} sessions.", f"{int(top.sessions_with_brand)}/{int(top.eligible_sessions)} sessions ({top.visibility_pct:.1f}%)", top.platform.title(), "Repeated visibility in eligible sessions can help prioritise a listing review.", f"Review {top.brand} listings and attributes in the eligible {top.platform.title()} sessions.", "Verified within the selected sessions", "A small or filtered session sample does not establish marketplace-wide visibility.")

    # Positive sponsored evidence only; include distinct observed products and
    # source positions rather than assuming the remaining observations organic.
    sponsored = df[df.get("sponsored_status", pd.Series("unknown", index=df.index)).fillna("unknown").eq("sponsored")].copy()
    if not sponsored.empty:
        top = sponsored.groupby(["platform", "brand"]).size().sort_values(ascending=False)
        platform, brand = top.index[0]; group = sponsored[(sponsored.platform == platform) & (sponsored.brand == brand)]
        ranks = pd.to_numeric(group.get("source_reported_rank", group["rank"]), errors="coerce").dropna()
        positions = ", ".join(str(int(x)) for x in sorted(ranks.unique()) if x > 0 and float(x).is_integer()) or "not reported"
        product = str(group.product_name.dropna().iloc[0]) if group.product_name.notna().any() else str(brand)
        add(3, "Sponsored search", f"{brand} sponsored placements on {platform.title()}", f"{brand} has {len(group)} sponsored-marked {platform.title()} observations, including {product}.", f"{len(group)} markers; source positions {positions}; {group.product_id.nunique()} observed product IDs", platform.title(), "The marked products identify specific placements for a retail-media review.", f"Review the {product} placement and campaign settings alongside actual spend and performance data.", "Observed markers; provisional positions", "Positions are source-reported; missing ad metadata is unknown and ROI or causality cannot be inferred.")

    # Source-reported positions offer descriptive clues even without complete
    # searches, but do not use incomplete sessions as a top-K denominator.
    positions = df.copy()
    positions["candidate_rank"] = pd.to_numeric(positions.get("source_reported_rank", positions.get("rank")), errors="coerce")
    positions = positions[positions.candidate_rank.between(1, 10)]
    if not positions.empty:
        counts = positions.groupby(["platform", "brand"]).size().sort_values(ascending=False)
        platform, brand = counts.index[0]; group = positions[(positions.platform == platform) & (positions.brand == brand)]
        sessions = group[SESSION].drop_duplicates().shape[0]
        add(4, "Provisional search placement", f"{brand} in observed source positions 1–10", f"{brand} appears {len(group)} times at source-reported positions 1–10 on {platform.title()} across {sessions} captured sessions.", f"{len(group)} observed placements; {sessions} sessions", platform.title(), "The observed product positions can identify listings worth checking in the customer interface.", f"Inspect {brand}'s captured {platform.title()} listings and verify their customer-visible positions.", "Provisional", "Incomplete sessions and unverified UI order mean this is not a confirmed top-ten visibility rate or market share.")

    discounts = tables["discounts"]
    if not discounts.empty:
        row = discounts.iloc[0]
        add(5, "Displayed discounts", f"Largest displayed discount: {row.product_name}", f"{row.product_name} is listed at ₹{row.price:.2f} against MRP ₹{row.mrp:.2f} in the captured {row.platform.title()} results.", f"₹{row.discount_amount:.2f} off; {row.discount_pct:.1f}% displayed discount", f"{row.platform.title()} · requested {row.city}", "A large displayed discount can flag a particular listing for a pricing and MRP check.", f"Check the current MRP and selling price for {row.product_name} on {row.platform.title()}.", "Observed price and MRP", "The requested location is not independently confirmed; discount depth does not establish promotional effectiveness.")

    # When only limited categories are available, use a specific, measurable
    # placement finding as a fallback rather than inventing a comparison.
    placements = tables["placements"]
    if not placements.empty:
        top = placements.sort_values("placements", ascending=False).iloc[0]
        add(6, "Observed assortment", f"{top.brand} leads captured placements on {top.platform.title()}", f"{top.brand} appears in {int(top.placements)} retained {top.platform.title()} observations across {int(top.sessions)} captured sessions.", f"{top.placement_share_pct:.1f}% of selected {top.platform.title()} observations", top.platform.title(), "A frequently observed brand is a useful reference set for reviewing captured assortment.", f"Inspect {top.brand}'s product mix in the selected {top.platform.title()} search sessions.", "Observed; limited coverage", "Placement counts are not sales, marketplace coverage, or verified ranking visibility.")

    return pd.DataFrame(sorted(candidates, key=lambda item: item["_order"])[:5]).reindex(columns=INSIGHT_COLUMNS)


def recommendations_from_insights(insights: pd.DataFrame) -> pd.DataFrame:
    """Project the exact findings used in the dashboard into report actions."""
    if insights.empty:
        return pd.DataFrame(columns=OPPORTUNITY_COLUMNS)
    rows = []
    for index, row in insights.iterrows():
        rows.append(dict(priority=f"{index + 1}", opportunity=row.title, platform_city=row.scope, product_brand=row.title,
                         supporting_evidence=row.supporting_metric, potential_impact=row.implication,
                         recommended_action=row.recommendation, confidence=row.confidence, data_limitation=row.limitation))
    return pd.DataFrame(rows, columns=OPPORTUNITY_COLUMNS)
