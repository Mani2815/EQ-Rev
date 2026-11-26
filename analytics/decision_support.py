"""Evidence-aware decision tables shared by the dashboard and reports.

Counts describe captured listings, not demand, sales or a complete catalogue.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

SESSION = ["platform", "city", "pincode", "keyword", "scrape_ts"]


def _session_id(df: pd.DataFrame) -> pd.Series:
    return df[SESSION].fillna("").astype(str).agg(" | ".join, axis=1)


def placement_leaderboard(df: pd.DataFrame) -> pd.DataFrame:
    columns = ["platform", "brand", "placements", "placement_share_pct", "sessions", "session_coverage_pct", "rank_status"]
    if df.empty: return pd.DataFrame(columns=columns)
    d = df.copy(); d["session"] = _session_id(d)
    result = d.groupby(["platform", "brand"], as_index=False).agg(placements=("product_id", "size"), sessions=("session", "nunique"))
    totals = d.groupby("platform").agg(total=("product_id", "size"), all_sessions=("session", "nunique"))
    result = result.join(totals, on="platform")
    result["placement_share_pct"] = (100 * result.placements / result.total).round(1)
    result["session_coverage_pct"] = (100 * result.sessions / result.all_sessions).round(1)
    result["rank_status"] = "Provisional"
    return result[columns].sort_values(["platform", "placements", "brand"], ascending=[True, False, True]).reset_index(drop=True)


def verified_session_visibility(df: pd.DataFrame) -> pd.DataFrame:
    """Percent of fully evidenced sessions where a brand appears in the top K.

    Every source position 1..K must be independently UI-verified in a complete
    session. A filtered or incomplete set cannot establish that denominator.
    """
    cols = ["platform", "brand", "top_k", "sessions_with_brand", "eligible_sessions", "visibility_pct", "status"]
    required = set(SESSION) | {"capture_status", "ranking_verified", "ui_verified_rank", "brand"}
    if df.empty or not required.issubset(df.columns): return pd.DataFrame(columns=cols)
    data = df.copy(); data["ui_verified_rank"] = pd.to_numeric(data.ui_verified_rank, errors="coerce")
    records = []
    for platform, platform_df in data.groupby("platform"):
        brands = platform_df.brand.dropna().unique()
        for k in (3, 10):
            sessions = []
            for _, group in platform_df.groupby(SESSION, dropna=False):
                valid = group[group.ranking_verified.fillna(False) & group.ui_verified_rank.between(1, k)]
                if group.capture_status.eq("complete").all() and valid.ui_verified_rank.mod(1).eq(0).all() and set(valid.ui_verified_rank.astype(int)) == set(range(1, k + 1)) and len(valid) == k:
                    sessions.append(set(valid.brand.dropna()))
            if not sessions: continue
            for brand in brands:
                n = sum(brand in session for session in sessions)
                records.append(dict(platform=platform, brand=brand, top_k=k, sessions_with_brand=n, eligible_sessions=len(sessions), visibility_pct=round(100*n/len(sessions), 1), status="Verified"))
    return pd.DataFrame(records, columns=cols)


def comparable_assortment(df: pd.DataFrame) -> pd.DataFrame:
    """Observed exact identities in complete, same-location and same-date searches."""
    required = set(SESSION) | {"location_verification_status", "confirmed_pincode", "capture_status", "pack_size_parsed", "standard_unit", "total_quantity", "brand", "product_name", "variant"}
    if df.empty or not required.issubset(df.columns):
        return pd.DataFrame()
    from analytics.crossplatform import _identity
    session_complete = df.groupby(SESSION, dropna=False).capture_status.transform(lambda statuses: statuses.eq("complete").all())
    d = df[session_complete & df.location_verification_status.eq("verified") & df.confirmed_pincode.notna() & df.confirmed_pincode.astype(str).str.strip().ne("") & df.pack_size_parsed.fillna(False)].copy()
    if d.empty: return pd.DataFrame()
    d = _identity(d)
    d = d[d.capture_date.ne("NaT") & d.product_identity.ne("") & d.platform.isin(["blinkit", "zepto"])]
    scope = ["city", "confirmed_pincode", "capture_date", "keyword"]
    d = d[d.groupby(scope).platform.transform("nunique").eq(2)]
    if d.empty: return pd.DataFrame()
    identity = scope + ["brand", "product_identity", "variant", "standard_unit", "total_quantity"]
    overlap = d.groupby(identity + ["platform"], as_index=False).size().pivot(index=identity, columns="platform", values="size").fillna(0).reset_index()
    for platform in ("blinkit", "zepto"):
        if platform not in overlap: overlap[platform] = 0
    overlap["presence_status"] = np.select([(overlap.blinkit > 0) & (overlap.zepto > 0), overlap.blinkit > 0], ["Both observed", "Blinkit only observed"], default="Zepto only observed")
    return overlap


def decision_tables(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Compute traceable descriptive tables; no inferred zeros for missing cities."""
    names = ("placements", "verified_visibility", "candidate_ranks", "price_observations", "discounts", "unit_prices", "sponsored", "assortment_breadth", "city_brand", "city_brand_verified", "city_prices", "position_matrix", "comparable_assortment")
    if df.empty: return {name: pd.DataFrame() for name in names}
    d = df.copy()
    d["session"] = _session_id(d)
    d["price"] = pd.to_numeric(d.price, errors="coerce")
    d["mrp"] = pd.to_numeric(d.mrp, errors="coerce")
    d["rank"] = pd.to_numeric(d.get("source_reported_rank", d["rank"]), errors="coerce")
    d["sponsored_status"] = d.get("sponsored_status", pd.Series("unknown", index=d.index)).fillna("unknown").str.lower()
    d.loc[~d.sponsored_status.isin(["sponsored", "organic", "unknown"]), "sponsored_status"] = "unknown"
    ranks = d[d['rank'].gt(0)].copy()
    ranks["rank_band"] = pd.cut(ranks['rank'], [0, 3, 10, 20, float("inf")], labels=["1–3", "4–10", "11–20", "21+"])
    ranks = ranks.groupby(["platform", "brand", "rank_band"], observed=True, as_index=False).size().rename(columns={"size": "placements"})
    ranks["status"] = "Provisional"
    prices = d[d.price.gt(0)].copy()
    discounts = prices[prices.mrp.gt(0) & prices.price.le(prices.mrp)].copy()
    discounts["discount_amount"] = (discounts.mrp - discounts.price).round(2)
    discounts["discount_pct"] = (100 * discounts.discount_amount / discounts.mrp).round(2)
    discounts = discounts.sort_values("discount_pct", ascending=False)
    units = prices[prices.standard_unit.isin(["L", "kg"]) & pd.to_numeric(prices.total_quantity, errors="coerce").gt(0)].copy()
    units["unit_price"] = (units.price / units.total_quantity).round(2)
    units = units.sort_values(["standard_unit", "unit_price"])
    sponsored = d.groupby(["platform", "brand", "sponsored_status"], dropna=False, as_index=False).size().rename(columns={"size": "placements"})
    # Platform-specific identifiers prevent accidental cross-platform SKU equivalence.
    unique = d.dropna(subset=["product_id"]).drop_duplicates(["platform", "brand", "product_id"])
    breadth = unique.groupby(["platform", "brand"], as_index=False).size().rename(columns={"size": "observed_products"})
    city_brand = d.groupby(["platform", "city", "brand"], as_index=False).size().rename(columns={"size": "placements"})
    city_brand_verified = pd.DataFrame(columns=["platform", "city", "brand", "placements"])
    if {"location_verification_status", "confirmed_pincode"}.issubset(d.columns):
        city_data = d[d.location_verification_status.eq("verified") & d.confirmed_pincode.notna() & d.confirmed_pincode.astype(str).str.strip().ne("")]
        city_brand_verified = city_data.groupby(["platform", "city", "brand"], as_index=False).size().rename(columns={"size": "placements"})
    city_prices = pd.DataFrame()
    if {"location_verification_status", "confirmed_pincode"}.issubset(prices.columns):
        verified = prices[prices.location_verification_status.eq("verified") & prices.confirmed_pincode.notna()].copy()
        verified["capture_date"] = pd.to_datetime(verified.scrape_ts, errors="coerce", utc=True).dt.date
        verified = verified[verified.capture_date.notna() & verified.confirmed_pincode.astype(str).str.strip().ne("")]
        keys = ["platform", "product_id", "product_name", "brand", "pack_size_label", "capture_date"]
        if not verified.empty:
            grouped = verified.groupby(keys + ["city"], as_index=False).agg(median_price=("price", "median"), observations=("price", "size"))
            grouped["comparable_city_count"] = grouped.groupby(keys).city.transform("nunique")
            city_prices = grouped[grouped.comparable_city_count.ge(2)].copy()
    matrix_rows = []
    if {"location_verification_status", "confirmed_pincode", "ui_verified_rank", "ranking_verified", "capture_status"}.issubset(d.columns):
        for _, session in d.groupby(SESSION, dropna=False):
            ranks_verified = pd.to_numeric(session.ui_verified_rank, errors="coerce")
            verified_top = session[session.ranking_verified.fillna(False) & ranks_verified.between(1, 10)]
            top_ranks = pd.to_numeric(verified_top.ui_verified_rank, errors="coerce")
            if not session.capture_status.eq("complete").all() or not session.location_verification_status.eq("verified").all() or session.confirmed_pincode.isna().any() or len(verified_top) != 10 or not top_ranks.mod(1).eq(0).all() or set(top_ranks.astype(int)) != set(range(1, 11)):
                continue
            eligible = units.loc[units.index.intersection(verified_top.index)].copy()
            for unit, sub in eligible.groupby("standard_unit"):
                if sub.brand.nunique() < 2: continue
                grouped = sub.groupby("brand", as_index=False).agg(median_verified_rank=("ui_verified_rank", "median"), median_unit_price=("unit_price", "median"), observed_products=("product_id", "nunique"))
                grouped["standard_unit"] = unit; grouped["session"] = session.session.iloc[0]
                matrix_rows.append(grouped)
    position_matrix = pd.concat(matrix_rows, ignore_index=True) if matrix_rows else pd.DataFrame()
    return dict(placements=placement_leaderboard(d), verified_visibility=verified_session_visibility(d), candidate_ranks=ranks,
                price_observations=prices, discounts=discounts, unit_prices=units, sponsored=sponsored,
                assortment_breadth=breadth, city_brand=city_brand, city_brand_verified=city_brand_verified, city_prices=city_prices, position_matrix=position_matrix, comparable_assortment=comparable_assortment(d))


def commercial_opportunities(df: pd.DataFrame, tables: dict[str, pd.DataFrame], matches: pd.DataFrame) -> pd.DataFrame:
    cols = ["priority", "opportunity", "platform_city", "product_brand", "supporting_evidence", "potential_impact", "recommended_action", "confidence", "data_limitation"]
    rows = []
    match_columns = {"city", "product_identity", "confirmed_pincode", "capture_date", "comparison_status", "avg_price_blinkit", "avg_price_zepto", "price_gap_inr"}
    if not matches.empty and match_columns.issubset(matches.columns):
        relevant_matches = matches[pd.to_numeric(matches.price_gap_inr, errors="coerce").abs().gt(.01)]
        for _, r in relevant_matches.head(3).iterrows():
            pct = f" ({r.price_gap_pct:+.1f}% vs Zepto)" if "price_gap_pct" in r and pd.notna(r.price_gap_pct) else ""
            rows.append(dict(priority="1 — Verified comparison", opportunity="Matched product price difference", platform_city=r.city, product_brand=r.product_identity,
                             supporting_evidence=f"Blinkit ₹{r.avg_price_blinkit:.2f}; Zepto ₹{r.avg_price_zepto:.2f}; gap ₹{r.price_gap_inr:.2f}{pct}",
                             potential_impact="A price gap may warrant a pricing review.", recommended_action="Check current prices and commercial terms for this exact product.", confidence="High for observed prices", data_limitation="Point-in-time observations; no sales or margin data."))
    # Pack-size comparisons need the same product line, verified delivery PIN,
    # platform, date and unit; avoid treating different variants as equivalent.
    packs = tables["unit_prices"].copy()
    if not packs.empty and {"location_verification_status", "confirmed_pincode", "variant"}.issubset(packs.columns):
        from analytics.crossplatform import _identity
        packs = packs[packs.location_verification_status.eq("verified") & packs.confirmed_pincode.notna() & packs.confirmed_pincode.astype(str).str.strip().ne("")]
        packs = _identity(packs)
        packs = packs[packs.capture_date.ne("NaT")]
        keys = ["platform", "city", "confirmed_pincode", "capture_date", "brand", "product_identity", "variant", "standard_unit"]
        for _, group in packs.groupby(keys, dropna=False):
            levels = group.groupby("total_quantity", as_index=False).unit_price.median().sort_values("total_quantity")
            if len(levels) < 2: continue
            small, large = levels.iloc[0], levels.iloc[-1]
            if large.unit_price <= small.unit_price: continue
            first = group.iloc[0]; unit = first.standard_unit
            rows.append(dict(priority="2 — Observed signal", opportunity="Larger pack has higher unit price", platform_city=f"{first.platform}, {first.city}", product_brand=first.product_identity,
                             supporting_evidence=f"{small.total_quantity:g} {unit}: ₹{small.unit_price:.2f}/{unit}; {large.total_quantity:g} {unit}: ₹{large.unit_price:.2f}/{unit}",
                             potential_impact="Pack-level pricing may merit investigation.", recommended_action="Check current pack prices, product identity and commercial terms.",
                             confidence="Medium", data_limitation="Selected point-in-time observations; package attributes and sales effects require review."))
            break
    ad = tables["sponsored"]
    if not ad.empty and ad.sponsored_status.eq("sponsored").any():
        grouped = ad[ad.sponsored_status.eq("sponsored")].groupby(["platform", "brand"], as_index=False).placements.sum().sort_values("placements", ascending=False)
        r = grouped.iloc[0]
        rows.append(dict(priority="2 — Observed signal", opportunity="Sponsored placement concentration", platform_city=r.platform, product_brand=r.brand,
                         supporting_evidence=f"{int(r.placements)} sponsored-marked placements", potential_impact="The brand has visible sponsored activity in captured results.",
                         recommended_action="Review the observed placements alongside campaign objectives and spend.", confidence="Medium", data_limitation="Unknown ad status remains unknown; spend, conversion and ROI are unavailable."))
    if not df.empty and not df.get("ranking_verified", pd.Series(False, index=df.index)).fillna(False).all():
        missing = int((~df.get("ranking_verified", pd.Series(False, index=df.index)).fillna(False)).sum())
        rows.append(dict(priority="3 — Evidence gap", opportunity="Verify search positions", platform_city="Selected observations", product_brand="All observed brands",
                         supporting_evidence=f"{missing} observations without verified UI ranks", potential_impact="Unverified rankings prevent reliable visibility comparisons.",
                         recommended_action="Obtain authorised, timestamped UI and session-coverage evidence.", confidence="High for evidence gap", data_limitation="Source-reported positions are provisional."))
    return pd.DataFrame(rows, columns=cols)
