"""Evidence-aware search ranking analytics shared by dashboard and reports.

Positions in processed results are not renumbered. Missing filtered-out source
positions prevent confirmed session-coverage claims rather than being imputed.
"""
from __future__ import annotations

import hashlib
import numpy as np
import pandas as pd

from analytics.crossplatform import _identity

SESSION = ["platform", "city", "pincode", "keyword", "scrape_ts"]
PRODUCT_COLUMNS = SESSION + ["capture_id", "capture_id_source", "product_id", "product_name", "brand", "pack_size_raw", "standard_unit", "total_quantity", "variant", "price_per_litre", "price_per_kg", "source_reported_rank", "ui_verified_rank", "ui_rank_evidence", "rank_verification_status", "sponsored_status", "capture_status", "pagination_evidence", "location_verification_status", "confirmed_pincode", "location_evidence", "duplicate_source_position", "duplicate_verified_position", "raw_json_file"]
VIS_COLUMNS = ["platform", "keyword", "brand", "observed_ranked_placements", "observed_top3", "observed_top5", "observed_top10", "candidate_average_rank", "candidate_median_rank", "candidate_best_rank", "verified_rank_count", "verified_average_rank", "verified_median_rank", "verified_best_rank", "eligible_sessions_top3", "sessions_with_brand_top3", "visibility_top3_pct", "eligible_sessions_top5", "sessions_with_brand_top5", "visibility_top5_pct", "eligible_sessions_top10", "sessions_with_brand_top10", "visibility_top10_pct", "verification_status"]


def _empty(columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=columns)


def _rank(values: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(values, errors="coerce")
    return numeric.where(numeric.gt(0) & numeric.mod(1).eq(0))


def _flag(values: pd.Series) -> pd.Series:
    return values.astype("string").str.casefold().isin(["true", "1", "yes"])


def product_rankings(df: pd.DataFrame) -> pd.DataFrame:
    """Preserve candidate and verified positions, including missing values."""
    if df.empty: return _empty(PRODUCT_COLUMNS)
    d = df.copy().reset_index(drop=True)
    for col in SESSION + ["product_id", "product_name", "brand", "raw_json_file", "pack_size_raw", "standard_unit", "total_quantity", "variant", "price_per_litre", "price_per_kg", "location_verification_status", "confirmed_pincode", "ui_rank_evidence", "pagination_evidence", "location_evidence"]:
        if col not in d: d[col] = pd.NA
    for col in SESSION:
        d[col] = d[col].fillna("").astype(str)
    session_text = d[SESSION].agg("|".join, axis=1)
    derived = session_text.map(lambda s: "derived:" + hashlib.sha256(s.encode("utf-8")).hexdigest()[:16])
    supplied = d.get("capture_id", pd.Series(pd.NA, index=d.index)).astype("string")
    has_capture = supplied.notna() & supplied.str.strip().ne("")
    d["capture_id"] = supplied.where(has_capture, derived)
    d["capture_id_source"] = np.where(has_capture, "source", "derived from session metadata")
    source = d.get("source_reported_rank", d.get("rank", pd.Series(np.nan, index=d.index)))
    d["source_reported_rank"] = _rank(source)
    ui = _rank(d.get("ui_verified_rank", pd.Series(np.nan, index=d.index)))
    verified = _flag(d.get("ranking_verified", pd.Series(False, index=d.index))) & ui.notna()
    d["ui_verified_rank"] = ui.where(verified)
    d["rank_verification_status"] = np.where(verified, "Verified", "Provisional")
    d["sponsored_status"] = d.get("sponsored_status", pd.Series("unknown", index=d.index)).fillna("unknown").astype(str).str.lower()
    d.loc[~d.sponsored_status.isin(["sponsored", "organic", "unknown"]), "sponsored_status"] = "unknown"
    d["capture_status"] = d.get("capture_status", pd.Series("partial", index=d.index)).fillna("partial").astype(str).str.lower()
    # Session identity uses metadata, never an arbitrary cross-platform ID.
    d["duplicate_source_position"] = d.source_reported_rank.notna() & d.duplicated(SESSION + ["source_reported_rank"], keep=False)
    d["duplicate_verified_position"] = d.ui_verified_rank.notna() & d.duplicated(SESSION + ["ui_verified_rank"], keep=False)
    d.loc[d.duplicate_verified_position, "rank_verification_status"] = "Conflicting verified evidence"
    return d[PRODUCT_COLUMNS]


def _eligible_sessions(products: pd.DataFrame, k: int) -> list[tuple[tuple[str, ...], set[str]]]:
    eligible = []
    for key, group in products.groupby(SESSION, dropna=False, sort=False):
        if not all(str(value).strip() for value in key) or not group.capture_status.eq("complete").all(): continue
        top = group[group.ui_verified_rank.between(1, k)]
        ranks = top.ui_verified_rank
        # Duplicate positions anywhere in the session invalidate coverage.
        if group.duplicate_verified_position.any() or len(top) != k or set(ranks.astype(int)) != set(range(1, k + 1)):
            continue
        eligible.append((key, set(top.brand.dropna().astype(str))))
    return eligible


def brand_rank_visibility(products: pd.DataFrame) -> pd.DataFrame:
    if products.empty: return _empty(VIS_COLUMNS)
    products = products.copy()
    complete = products.groupby(SESSION, dropna=False).capture_status.transform(lambda s: s.eq("complete").all())
    identifiable = products[SESSION].astype(str).apply(lambda col: col.str.strip().ne("")).all(axis=1)
    products["eligible_verified_rank"] = products.ui_verified_rank.where(complete & identifiable & ~products.duplicate_verified_position)
    rows = []
    eligible = {k: _eligible_sessions(products, k) for k in (3, 5, 10)}
    for (platform, keyword, brand), group in products.groupby(["platform", "keyword", "brand"], dropna=False):
        source = group.source_reported_rank.dropna()
        verified = group.eligible_verified_rank.dropna()
        record = dict(platform=platform, keyword=keyword, brand=brand, observed_ranked_placements=len(source),
                      observed_top3=int(source.le(3).sum()) if len(source) else np.nan, observed_top5=int(source.le(5).sum()) if len(source) else np.nan, observed_top10=int(source.le(10).sum()) if len(source) else np.nan,
                      candidate_average_rank=source.mean(), candidate_median_rank=source.median(), candidate_best_rank=source.min(),
                      verified_rank_count=len(verified), verified_average_rank=verified.mean(), verified_median_rank=verified.median(), verified_best_rank=verified.min())
        for k in (3, 5, 10):
            scope = [brands for key, brands in eligible[k] if key[0] == platform and key[3] == keyword]
            numerator = sum(str(brand) in brands for brands in scope)
            record[f"eligible_sessions_top{k}"] = len(scope)
            record[f"sessions_with_brand_top{k}"] = numerator if scope else pd.NA
            record[f"visibility_top{k}_pct"] = round(numerator / len(scope) * 100, 1) if scope else np.nan
        record["verification_status"] = "Verified sessions available" if any(record[f"eligible_sessions_top{k}"] for k in (3, 5, 10)) else "Provisional; no eligible sessions"
        rows.append(record)
    return pd.DataFrame(rows, columns=VIS_COLUMNS)


def rank_bands(products: pd.DataFrame) -> pd.DataFrame:
    columns = ["platform", "keyword", "brand", "rank_band", "observations", "verification_status"]
    if products.empty: return _empty(columns)
    d = products[products.source_reported_rank.notna()].copy()
    d["rank_band"] = pd.cut(d.source_reported_rank, [0, 3, 5, 10, 20, float("inf")], labels=["1–3", "4–5", "6–10", "11–20", "21+"])
    result = d.groupby(["platform", "keyword", "brand", "rank_band"], as_index=False, observed=True).size().rename(columns={"size": "observations"})
    result["verification_status"] = "Provisional source positions"
    return result[columns]


def _aggregate(products: pd.DataFrame, groups: list[str]) -> pd.DataFrame:
    columns = groups + ["observations", "ranked_observations", "observed_top3", "observed_top5", "observed_top10", "candidate_average_rank", "candidate_median_rank", "candidate_best_rank", "verified_rank_count", "verified_average_rank", "verified_median_rank", "verified_best_rank", "verification_status"]
    if products.empty: return _empty(columns)
    data = products.copy()
    complete = data.groupby(SESSION, dropna=False).capture_status.transform(lambda s: s.eq("complete").all())
    identifiable = data[SESSION].astype(str).apply(lambda col: col.str.strip().ne("")).all(axis=1)
    data["eligible_ui"] = data.ui_verified_rank.where(complete & identifiable & ~data.duplicate_verified_position)
    result = data.groupby(groups, as_index=False, dropna=False).agg(observations=("product_id", "size"), ranked_observations=("source_reported_rank", "count"),
        observed_top3=("source_reported_rank", lambda s: int(s.le(3).sum())), observed_top5=("source_reported_rank", lambda s: int(s.le(5).sum())), observed_top10=("source_reported_rank", lambda s: int(s.le(10).sum())),
        candidate_average_rank=("source_reported_rank", "mean"), candidate_median_rank=("source_reported_rank", "median"), candidate_best_rank=("source_reported_rank", "min"),
        verified_rank_count=("eligible_ui", "count"), verified_average_rank=("eligible_ui", "mean"), verified_median_rank=("eligible_ui", "median"), verified_best_rank=("eligible_ui", "min"))
    result.loc[result.ranked_observations.eq(0), ["observed_top3", "observed_top5", "observed_top10"]] = np.nan
    result["verification_status"] = np.where(result.verified_rank_count.gt(0), "Verified UI ranks available; source positions provisional; location as recorded", "Provisional source positions; requested location")
    return result[columns]


def crossplatform_rankings(df: pd.DataFrame, products: pd.DataFrame, max_minutes: int = 60) -> pd.DataFrame:
    """Return matched ranks only for same verified PIN/keyword and nearby sessions."""
    columns = ["city", "confirmed_pincode", "keyword", "brand", "product_identity", "standard_unit", "total_quantity", "blinkit_capture_time", "zepto_capture_time", "blinkit_ui_rank", "zepto_ui_rank", "rank_difference", "comparison_status"]
    required = set(SESSION) | {"location_verification_status", "confirmed_pincode", "pack_size_parsed", "standard_unit", "total_quantity", "variant", "capture_status", "brand", "product_name"}
    if df.empty or not required.issubset(df.columns): return _empty(columns)
    d = df.copy().reset_index(drop=True)
    d["ui_verified_rank"] = products.ui_verified_rank
    d["duplicate_verified_position"] = products.duplicate_verified_position
    session_complete = products.groupby(SESSION, dropna=False).capture_status.transform(lambda s: s.eq("complete").all())
    d = d[d.location_verification_status.eq("verified") & d.confirmed_pincode.notna() & d.confirmed_pincode.astype(str).str.strip().ne("") & session_complete & d.ui_verified_rank.notna() & ~d.duplicate_verified_position & d.pack_size_parsed.fillna(False)].copy()
    if d.empty: return _empty(columns)
    d = _identity(d)
    d["capture_time"] = pd.to_datetime(d.scrape_ts, errors="coerce", utc=True)
    keys = ["city", "confirmed_pincode", "keyword", "brand", "product_identity", "standard_unit", "total_quantity", "variant"]
    d["total_quantity"] = pd.to_numeric(d.total_quantity, errors="coerce")
    text_keys = ["city", "confirmed_pincode", "keyword", "brand", "product_identity", "standard_unit", "variant"]
    complete_identity = d[text_keys].notna().all(axis=1) & d[text_keys].astype(str).apply(lambda col: col.str.strip().ne("")).all(axis=1)
    d = d[d.capture_time.notna() & complete_identity & d.standard_unit.isin(["L", "kg"]) & d.total_quantity.gt(0) & ~d.brand.astype(str).str.casefold().eq("unmapped")]
    b, z = d[d.platform.eq("blinkit")], d[d.platform.eq("zepto")]
    if b.empty or z.empty: return _empty(columns)
    merged = b.merge(z, on=keys, suffixes=("_blinkit", "_zepto"), how="inner")
    if merged.empty: return _empty(columns)
    merged["distance"] = (merged.capture_time_blinkit - merged.capture_time_zepto).abs()
    merged = merged[(merged.distance <= pd.Timedelta(minutes=max_minutes)) & (merged.capture_time_blinkit.dt.date == merged.capture_time_zepto.dt.date)].copy()
    if merged.empty: return _empty(columns)
    # A capture may participate in at most one comparison per exact identity;
    # avoid counting a many-to-many session join as independent observations.
    merged = merged.sort_values("distance")
    used_b, used_z, selected = set(), set(), []
    for index, row in merged.iterrows():
        key_b = tuple(row[k] for k in keys) + (row.scrape_ts_blinkit,)
        key_z = tuple(row[k] for k in keys) + (row.scrape_ts_zepto,)
        if key_b in used_b or key_z in used_z: continue
        selected.append(index); used_b.add(key_b); used_z.add(key_z)
    merged = merged.loc[selected].copy()
    merged["blinkit_capture_time"] = merged.scrape_ts_blinkit
    merged["zepto_capture_time"] = merged.scrape_ts_zepto
    merged["blinkit_ui_rank"] = merged.ui_verified_rank_blinkit
    merged["zepto_ui_rank"] = merged.ui_verified_rank_zepto
    merged["rank_difference"] = merged.blinkit_ui_rank - merged.zepto_ui_rank
    merged["comparison_status"] = f"Verified positions; same PIN and keyword within {max_minutes} minutes"
    return merged[columns].reset_index(drop=True)


def verified_city_rankings(products: pd.DataFrame) -> pd.DataFrame:
    columns = ["platform", "keyword", "capture_date", "product_id", "product_name", "brand", "city", "confirmed_pincode", "median_ui_rank", "observations", "comparable_cities"]
    if products.empty: return _empty(columns)
    complete = products.groupby(SESSION, dropna=False).capture_status.transform(lambda s: s.eq("complete").all())
    d = products[complete & products.location_verification_status.eq("verified") & products.confirmed_pincode.notna() & products.confirmed_pincode.astype(str).str.strip().ne("") & products.ui_verified_rank.notna() & ~products.duplicate_verified_position].copy()
    if d.empty: return _empty(columns)
    d["capture_date"] = pd.to_datetime(d.scrape_ts, errors="coerce", utc=True).dt.date
    d = d[d.capture_date.notna() & d.product_id.notna() & d.product_id.astype(str).str.strip().ne("") & d.keyword.str.strip().ne("")]
    keys = ["platform", "keyword", "capture_date", "product_id", "product_name", "brand"]
    result = d.groupby(keys + ["city", "confirmed_pincode"], as_index=False).agg(median_ui_rank=("ui_verified_rank", "median"), observations=("ui_verified_rank", "size"))
    if result.empty: return _empty(columns)
    result["comparable_cities"] = result.groupby(keys).city.transform("nunique")
    return result[result.comparable_cities.ge(2)][columns].reset_index(drop=True)


def low_visibility_value_packs(products: pd.DataFrame) -> pd.DataFrame:
    columns = ["platform", "city", "keyword", "scrape_ts", "product_name", "brand", "standard_unit", "total_quantity", "unit_price", "ui_verified_rank", "peer_count"]
    if products.empty: return _empty(columns)
    eligible = {key for key, _ in _eligible_sessions(products, 10)}
    if not eligible: return _empty(columns)
    data = products.copy()
    data["session_eligible"] = [tuple(values) in eligible for values in data[SESSION].itertuples(index=False, name=None)]
    data["unit_price"] = np.where(data.standard_unit.eq("L"), pd.to_numeric(data.price_per_litre, errors="coerce"), np.where(data.standard_unit.eq("kg"), pd.to_numeric(data.price_per_kg, errors="coerce"), np.nan))
    data["quantity_numeric"] = pd.to_numeric(data.total_quantity, errors="coerce")
    valid = data.session_eligible & data.location_verification_status.eq("verified") & data.confirmed_pincode.notna() & data.confirmed_pincode.astype(str).str.strip().ne("") & data.unit_price.gt(0) & data.quantity_numeric.gt(0) & data.ui_verified_rank.notna() & ~data.duplicate_verified_position & data.standard_unit.isin(["L", "kg"]) & data.variant.notna()
    data = data[valid].copy()
    groups = SESSION + ["standard_unit", "quantity_numeric", "variant"]
    rows = []
    for _, group in data.groupby(groups, dropna=False):
        if group.brand.nunique() < 2: continue
        cheapest = group[group.unit_price.eq(group.unit_price.min()) & group.ui_verified_rank.gt(10)]
        if cheapest.empty: continue
        selected = cheapest.iloc[0].copy(); selected["peer_count"] = len(group); rows.append(selected)
    return pd.DataFrame(rows, columns=columns) if rows else _empty(columns)


def compute_ranking_tables(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    products = product_rankings(df)
    sponsored = products[products.sponsored_status.eq("sponsored")].copy()
    tables = {"product_rankings": products, "brand_rank_visibility": brand_rank_visibility(products),
            "ranking_by_city": _aggregate(products, ["platform", "city", "keyword", "brand"]),
            "ranking_by_platform": _aggregate(products, ["platform", "keyword", "brand"]),
            "sponsored_rankings": sponsored, "ranking_bands": rank_bands(products),
            "crossplatform_rankings": crossplatform_rankings(df, products),
            "verified_city_rankings": verified_city_rankings(products),
            "low_visibility_value_packs": low_visibility_value_packs(products)}
    tables["ranking_insights"] = ranking_insights(tables)
    return tables


def ranking_insights(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Specific ranked observations; never infer sales, causation or missing ranks."""
    columns = ["category", "title", "finding", "supporting_metric", "scope", "implication", "recommendation", "confidence", "limitation"]
    rows = []
    visibility = tables["brand_rank_visibility"]
    if not visibility.empty:
        eligible = visibility[visibility.eligible_sessions_top3.gt(0)].sort_values(["visibility_top3_pct", "eligible_sessions_top3"], ascending=False)
        if not eligible.empty:
            r = eligible.iloc[0]
            rows.append(dict(category="Verified ranking", title=f"{r.brand}: verified top-three visibility", finding=f"{r.brand} appears in the verified top three in {int(r.sessions_with_brand_top3)} of {int(r.eligible_sessions_top3)} eligible sessions.", supporting_metric=f"{r.visibility_top3_pct:.1f}% ({int(r.sessions_with_brand_top3)}/{int(r.eligible_sessions_top3)} sessions)", scope=f"{r.platform} · {r.keyword}", implication="The selected sessions provide a verified basis for reviewing this brand's search presence.", recommendation=f"Review {r.brand} listings in the eligible {r.platform} search sessions.", confidence="Verified within selected sessions", limitation="A limited session sample does not represent platform-wide visibility."))
        provisional = visibility.sort_values("observed_top5", ascending=False)
        if not provisional.empty and provisional.iloc[0].observed_top5 > 0:
            r = provisional.iloc[0]
            rows.append(dict(category="Source ranking", title=f"{r.brand}: observed positions 1–5", finding=f"{r.brand} has {int(r.observed_top5)} observed placements in source-reported positions 1–5.", supporting_metric=f"{int(r.observed_top5)} of {int(r.observed_ranked_placements)} ranked brand observations", scope=f"{r.platform} · {r.keyword}", implication="These captured positions identify listings to investigate for search placement.", recommendation=f"Inspect {r.brand} product titles and customer-visible positions on {r.platform}.", confidence="Provisional", limitation="Source positions are not independently verified UI ranks; partial sessions cannot support a confirmed visibility rate."))
        # Only flag low visibility when at least two complete sessions and a
        # substantial observed assortment provide a meaningful denominator.
        weak = visibility[(visibility.eligible_sessions_top10 >= 2) & visibility.visibility_top10_pct.le(25)]
        if not weak.empty:
            products = tables["product_rankings"]
            for _, r in weak.sort_values("visibility_top10_pct").iterrows():
                subset = products[products.platform.eq(r.platform) & products.keyword.eq(r.keyword) & products.brand.eq(r.brand)]
                sku_count = subset.product_id.nunique()
                if sku_count < 4: continue
                rows.append(dict(category="Visibility opportunity", title=f"{r.brand}: broad observed assortment, limited top-ten presence", finding=f"{r.brand} has {sku_count} observed product IDs and appears in {int(r.sessions_with_brand_top10)} of {int(r.eligible_sessions_top10)} eligible top-ten sessions.", supporting_metric=f"{r.visibility_top10_pct:.1f}% verified session visibility; {sku_count} IDs", scope=f"{r.platform} · {r.keyword}", implication="The observed listings may merit a search-relevance review.", recommendation=f"Review the {r.brand} listings and attributes represented in those {r.platform} sessions.", confidence="Verified within selected sessions", limitation="Search coverage and assortment are limited to the selected captures."))
                break
    ads = tables["sponsored_rankings"]
    if not ads.empty:
        ranked = ads[ads.source_reported_rank.notna()].sort_values("source_reported_rank")
        if not ranked.empty:
            r = ranked.iloc[0]
            rows.append(dict(category="Sponsored ranking", title=f"Sponsored placement: {r.product_name}", finding=f"{r.product_name} has a sponsored marker and source-reported position {int(r.source_reported_rank)}.", supporting_metric=f"Position {int(r.source_reported_rank)}; {len(ads)} sponsored observations in selection", scope=f"{r.platform} · requested {r.city} · {r.scrape_ts}", implication="The marked product is a concrete placement to investigate with campaign evidence.", recommendation=f"Review the {r.product_name} placement alongside authorised campaign data.", confidence="Positive sponsored marker; provisional position", limitation="The position may not match the UI; sponsorship does not establish causality or ROI."))
    matched = tables["crossplatform_rankings"]
    if not matched.empty:
        r = matched.loc[matched.rank_difference.abs().idxmax()]
        rows.insert(0, dict(category="Cross-platform ranking", title=f"Verified rank difference: {r.product_identity}", finding=f"{r.product_identity} appeared at verified position {int(r.blinkit_ui_rank)} on Blinkit and {int(r.zepto_ui_rank)} on Zepto.", supporting_metric=f"Blinkit minus Zepto: {int(r.rank_difference):+d} positions", scope=f"{r.city} · confirmed PIN {r.confirmed_pincode} · {r.keyword}", implication="An eligible observed difference may warrant a listing comparison.", recommendation=f"Compare the exact {r.product_identity} listing and search context across platforms.", confidence="Verified comparable observations", limitation="Point-in-time positions do not establish the cause, sales impact or marketplace-wide ranking."))
    cities = tables["verified_city_rankings"]
    if not cities.empty:
        keys = ["platform", "keyword", "capture_date", "product_id", "product_name", "brand"]
        spread = cities.groupby(keys, as_index=False).median_ui_rank.agg(["min", "max"]).reset_index()
        spread["difference"] = spread["max"] - spread["min"]
        r = spread.sort_values("difference", ascending=False).iloc[0]
        if r.difference > 0:
            subset = cities[(cities.platform == r.platform) & (cities.product_id == r.product_id) & (cities.keyword == r.keyword) & (cities.capture_date == r.capture_date)]
            evidence = "; ".join(f"{item.city}: {item.median_ui_rank:g}" for _, item in subset.iterrows())
            rows.append(dict(category="City ranking", title=f"Verified city positions: {r.product_name}", finding=f"{r.product_name} differs by {r.difference:g} median rank positions across confirmed cities on {r.platform}.", supporting_metric=evidence, scope=f"{r.keyword} · {r.capture_date}", implication="A same-product location difference can guide a local listing review.", recommendation=f"Review {r.product_name} placement in the listed verified locations.", confidence="Verified within selected captures", limitation="A point-in-time comparison does not establish cause, sales or marketplace-wide ranking."))
    value = tables["low_visibility_value_packs"]
    if not value.empty:
        r = value.iloc[0]
        rows.append(dict(category="Unit price and ranking", title=f"Review placement of {r.product_name}", finding=f"{r.product_name} has the lowest observed unit price among {int(r.peer_count)} comparable-unit placements but appears at verified position {int(r.ui_verified_rank)}.", supporting_metric=f"₹{r.unit_price:.2f}/{r.standard_unit}; verified rank {int(r.ui_verified_rank)}; {int(r.peer_count)} observed peers", scope=f"{r.platform} · confirmed {r.city} · {r.keyword} · {r.scrape_ts}", implication="The selected pack may merit a listing-relevance review.", recommendation=f"Check {r.product_name} listing information and placement within this verified search.", confidence="Verified within selected session", limitation="Comparable size and machine variant do not prove identical formulation; this does not establish demand or causation."))
    return pd.DataFrame(rows[:5], columns=columns)
