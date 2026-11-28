"""Five-page offline marketplace intelligence dashboard."""
from __future__ import annotations

from pathlib import Path
import sys
import hashlib
import importlib

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "data" / "processed" / "listings_clean.csv"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analytics.run_analyse import compute_all_analytics
from analytics.decision_support import SESSION, decision_tables, commercial_opportunities
from app.data_import import process_upload, read_upload
from app.decision_views import decision_analysis
from app.ranking_views import ranking_analysis
from reports.excel_builder import build_excel_bytes
from reports.word_builder import build_word_bytes
from utils.config import load_settings, resolve_path

ORANGE = "#C2410C"
LIGHT_ORANGE = "#F97316"
CHART_COLORS = [ORANGE, "#475569", "#F97316", "#111827"]
FILTER_KEYS = ("platform", "city", "pin", "brand", "sponsored", "session", "pack")
FINDING_COLUMNS = {"title", "finding", "supporting_metric", "scope", "implication", "recommendation", "confidence", "limitation"}
MATCH_COLUMNS = {"product_identity", "confirmed_pincode", "capture_date", "city", "avg_price_blinkit", "avg_price_zepto", "price_gap_inr", "comparison_status"}


@st.cache_data(show_spinner=False)
def _cached_all_analytics(df: pd.DataFrame, settings: dict) -> dict[str, pd.DataFrame]:
    """Cache pure analytics by the complete filtered dataset and settings."""
    return compute_all_analytics(df, settings)


def analytics_for_selection(df: pd.DataFrame, settings: dict) -> dict[str, pd.DataFrame]:
    """Recover from older analytics modules retained by a running Streamlit server."""
    tables = _cached_all_analytics(df, settings)
    matches = tables.get("crossplatform_matched_city", pd.DataFrame())
    if not matches.empty and not MATCH_COLUMNS.issubset(matches.columns):
        # A running server may retain the earlier brand/pack matching function.
        # Recompute with the current confirmed-location and exact-identity rules.
        import analytics.crossplatform as crossplatform
        crossplatform = importlib.reload(crossplatform)
        matches = crossplatform.matched_price_comparison(df, include_variant=True, by_city=True)
        tables["crossplatform_matched_city"] = matches
        tables["crossplatform_matched_all"] = matches.copy()
        tables.pop("commercial_opportunities", None)
    insights = tables["insights"]
    current_engine = (FINDING_COLUMNS | {"engine_version"}).issubset(insights.columns) and (insights.empty or insights.engine_version.eq("2026-11-insights-3").all())
    if not current_engine:
        import analytics.insights as insight_module
        insight_module = importlib.reload(insight_module)
        tables["insights"] = insight_module.generate_insights(df, settings)
        tables["commercial_opportunities"] = insight_module.recommendations_from_insights(tables["insights"])
    if not {"decision_placements", "decision_comparable_assortment", "decision_city_brand_verified"}.issubset(tables):
        import analytics.decision_support as decision_module
        decision_module = importlib.reload(decision_module)
        decision = decision_module.decision_tables(df)
        tables.update({f"decision_{name}": table for name, table in decision.items()})
    if "commercial_opportunities" not in tables:
        from analytics.insights import recommendations_from_insights
        tables["commercial_opportunities"] = recommendations_from_insights(tables["insights"])
    if not {"product_rankings", "brand_rank_visibility", "ranking_insights", "crossplatform_rankings"}.issubset(tables):
        import analytics.ranking as ranking_module
        ranking_module = importlib.reload(ranking_module)
        tables.update(ranking_module.compute_ranking_tables(df))
    return tables


@st.cache_data
def read_csv(path: str, modified: float = 0) -> pd.DataFrame:
    source = Path(path)
    return pd.read_csv(source, dtype={"pincode": str, "confirmed_pincode": str, "product_id": str}) if source.exists() else pd.DataFrame()


def load_file(path: Path) -> pd.DataFrame:
    return read_csv(str(path), path.stat().st_mtime if path.exists() else 0)


def money(value: object) -> str:
    return "N/A" if pd.isna(value) else f"₹{float(value):,.2f}"


def csv_download(label: str, frame: pd.DataFrame, filename: str, key: str) -> None:
    st.download_button(label, frame.to_csv(index=False).encode("utf-8"), filename, "text/csv", key=key)


def reset_filters() -> None:
    for key in FILTER_KEYS:
        st.session_state.pop("filter_" + key, None)


def filters(df: pd.DataFrame, platform: str | None = None) -> pd.DataFrame:
    """Apply a common set of inclusive filters to the active processed dataset."""
    if df.empty:
        return df
    base = df[df.platform.eq(platform)] if platform else df
    with st.expander("Filter observations", expanded=False):
        st.caption("Selections apply to this page. Leave a selection empty to include all available values.")
        a, b, c = st.columns(3)
        platform_options = sorted(df.platform.dropna().unique())
        city_options = sorted(base.city.dropna().unique())
        if "filter_city" in st.session_state:
            st.session_state.filter_city = [v for v in st.session_state.filter_city if v in city_options]
        platforms = a.multiselect("Platform", platform_options, key="filter_platform", disabled=bool(platform))
        cities = b.multiselect("Requested city", city_options, key="filter_city")
        pool = base[base.city.isin(cities)] if cities else base
        pins = sorted(pool.pincode.dropna().astype(str).unique())
        # A city change can invalidate previously selected PINs.
        if "filter_pin" in st.session_state:
            st.session_state.filter_pin = [p for p in st.session_state.filter_pin if p in pins]
        selected_pins = c.multiselect("Requested PIN code", pins, key="filter_pin")
        d, e, f = st.columns([2, 2, 1])
        brand_options = sorted(base.brand.dropna().unique())
        if "filter_brand" in st.session_state:
            st.session_state.filter_brand = [v for v in st.session_state.filter_brand if v in brand_options]
        brands = d.multiselect("Brand", brand_options, key="filter_brand")
        status = e.selectbox("Sponsored status", ["All", "Sponsored", "Organic", "Unknown"], key="filter_sponsored")
        f.button("Reset filters", on_click=reset_filters, key="reset_filters")
        session_options = sorted(base[SESSION].fillna("").astype(str).agg(" | ".join, axis=1).unique())
        if "filter_session" in st.session_state:
            st.session_state.filter_session = [v for v in st.session_state.filter_session if v in session_options]
        sessions = st.multiselect("Capture session (platform · requested location · keyword · time)", session_options, key="filter_session")
        pack_options = sorted(base.pack_size_label.dropna().astype(str).unique())
        if "filter_pack" in st.session_state:
            st.session_state.filter_pack = [v for v in st.session_state.filter_pack if v in pack_options]
        packs = st.multiselect("Pack-size segment", pack_options, key="filter_pack")
    out = base
    for column, values in (("platform", platforms if not platform else []), ("city", cities), ("pincode", selected_pins), ("brand", brands), ("pack_size_label", packs)):
        if values:
            out = out[out[column].astype(str).isin(values)]
    if status != "All":
        out = out[out.sponsored_status.fillna("unknown").str.lower().eq(status.lower())]
    if sessions:
        out = out[out[SESSION].fillna("").astype(str).agg(" | ".join, axis=1).isin(sessions)]
    return out.copy()


def metrics(items: list[tuple[str, object]]) -> None:
    for col, (label, value) in zip(st.columns(len(items)), items):
        col.metric(label, value)


def display_table(frame: pd.DataFrame, columns: list[str] | None = None, height: int = 360) -> None:
    visible = frame[[col for col in columns if col in frame]] if columns else frame
    st.dataframe(visible, hide_index=True, width="stretch", height=height, column_config={
        "price": st.column_config.NumberColumn("Price (₹)", format="₹%.2f"),
        "mrp": st.column_config.NumberColumn("MRP (₹)", format="₹%.2f"),
        "discount_pct": st.column_config.NumberColumn("Discount (%)", format="%.1f%%"),
        "price_per_litre": st.column_config.NumberColumn("Price (₹/L)", format="₹%.2f"),
        "price_per_kg": st.column_config.NumberColumn("Price (₹/kg)", format="₹%.2f"),
        "pincode": "Requested PIN", "city": "Requested city", "product_name": "Product",
        "pack_size_raw": "Pack size", "rank": "Source position (provisional)",
        "scrape_ts": "Capture time (UTC)", "capture_status": "Capture status",
        "sponsored_status": "Sponsored status", "in_stock": "Availability",
    })


def chart(fig) -> None:
    fig.update_layout(template="plotly_white", font_color="#111827", margin=dict(l=12, r=12, t=50, b=12), legend_title_text="")
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


def findings(frame: pd.DataFrame) -> None:
    if frame.empty:
        st.info("No findings are available for this selection.")
        return
    if not FINDING_COLUMNS.issubset(frame.columns):
        st.warning("The insights engine is out of date. Restart Streamlit to load the current analytics code.")
        return
    for _, row in frame.head(5).iterrows():
        with st.container(border=True):
            st.markdown(f"**{row['title']}**")
            st.write(row["finding"])
            st.caption(f"Evidence: {row['supporting_metric']} · Scope: {row['scope']}")
            st.write(f"Why it matters: {row['implication']}")
            st.write(f"Action to consider: {row['recommendation']}")
            st.caption(f"Confidence: {row['confidence']}. {row['limitation']}")


PRODUCT_COLUMNS = ["platform", "city", "pincode", "product_name", "brand", "pack_size_raw", "price", "mrp", "discount_pct", "rank", "sponsored_status", "in_stock", "scrape_ts", "capture_status"]


def import_panel(ctx: dict) -> None:
    with st.expander("Import saved observations", expanded=False):
        st.write("Upload permitted raw observation CSV, saved marketplace JSON, or a sanitised HAR. The imported dataset stays in this browser session and does not overwrite saved files.")
        upload = st.file_uploader("Choose an offline data file (maximum 10 MB)", type=["csv", "json", "har"])
        previous = st.session_state.get("import_preview")
        if previous and (upload is None or previous.get("file_hash") != hashlib.sha256(upload.getvalue()).hexdigest()):
            st.session_state.pop("import_preview", None)
        st.caption("For JSON or HAR, provide capture metadata. Location describes the requested location and remains unverified.")
        a, b, c = st.columns(3)
        platform = a.selectbox("Response platform", ["blinkit", "zepto"], key="import_platform")
        city = b.text_input("Requested city", key="import_city")
        pin = c.text_input("Requested PIN", key="import_pin")
        d, e = st.columns(2)
        keyword = d.text_input("Search keyword", value="liquid detergent", key="import_keyword")
        timestamp = e.text_input("Capture time (ISO 8601 with timezone)", key="import_timestamp", placeholder="2026-11-26T15:15:25Z")
        if st.button("Validate and preview upload", disabled=upload is None):
            try:
                raw = read_upload(upload.getvalue(), upload.name, {"platform": platform, "city": city, "pincode": pin, "keyword": keyword, "scrape_ts": timestamp})
                processed, removed = process_upload(raw, ROOT)
                if processed.empty:
                    raise ValueError("No liquid detergent observations remained after validation.")
                st.session_state.import_preview = {"raw": raw, "df": processed, "removed": removed, "name": upload.name, "file_hash": hashlib.sha256(upload.getvalue()).hexdigest()}
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                st.session_state.pop("import_preview", None)
                st.error(f"Upload could not be validated: {exc}")
        preview = st.session_state.get("import_preview")
        if preview:
            st.success(f"Preview: {len(preview['raw']):,} raw rows, {len(preview['df']):,} retained, {len(preview['removed']):,} excluded by relevance rules.")
            display_table(preview["df"].head(20), PRODUCT_COLUMNS, 240)
            if st.button("Confirm and use imported dataset", type="primary"):
                st.session_state.active_import = preview
                st.session_state.pop("import_preview", None)
                reset_filters()
                st.rerun()
        if st.session_state.get("active_import") and st.button("Restore saved dataset"):
            st.session_state.pop("active_import")
            reset_filters()
            st.rerun()


def explorer(ctx: dict) -> None:
    st.title("Marketplace Data Explorer")
    st.caption("Explore collected liquid detergent observations across Blinkit and Zepto.")
    df = filters(ctx["df"])
    metrics([("Raw observations", f"{len(ctx['raw']):,}"), ("Processed observations", f"{len(df):,}"), ("Brands", df.brand.nunique()), ("Platforms", df.platform.nunique()), ("Requested cities", df.city.nunique())])
    if df.empty:
        st.warning("No observations match these filters. Reset or broaden your selection.")
    else:
        st.subheader("Product observations")
        query = st.text_input("Search product or brand", placeholder="For example, Surf Excel")
        view = df[df.product_name.fillna("").str.contains(query, case=False, regex=False) | df.brand.fillna("").str.contains(query, case=False, regex=False)] if query else df
        display_table(view, PRODUCT_COLUMNS)
        csv_download(f"Download displayed observations ({len(view):,} rows)", view, "filtered_observations.csv", "explorer_download")
        st.caption("Sorting is available in the table. Missing values are blank; PIN codes and cities represent requested locations.")
    with st.expander("Raw observations and quality summary"):
        st.caption(f"Raw view: entire active dataset ({len(ctx['raw']):,} rows); not restricted by the processed-data filters.")
        display_table(ctx["raw"], ["platform", "city", "pincode", "product_name", "brand_raw", "pack_size_raw", "price", "mrp", "rank", "scrape_ts"])
        st.write(f"Active processed rows: {len(ctx['df']):,} · Missing or invalid prices: {int((pd.to_numeric(ctx['df'].price, errors='coerce').isna() | (pd.to_numeric(ctx['df'].price, errors='coerce') <= 0)).sum()):,} · Unparsed packs: {int((~ctx['df'].pack_size_parsed.fillna(False)).sum()):,}")
    import_panel(ctx)


def platform_page(ctx: dict, platform: str) -> None:
    st.title(f"{platform.title()} Search Intelligence")
    st.caption("An evidence-led view of captured product placements, prices and source positions.")
    df = filters(ctx["df"], platform)
    if df.empty:
        st.warning("No observations match these filters. Reset or broaden your selection.")
        return
    tables = analytics_for_selection(df, ctx["settings"])
    st.subheader("Search ranking findings")
    findings(tables["ranking_insights"])
    st.subheader("Key business findings")
    findings(tables["insights"])
    sessions = df.groupby(["city", "pincode", "keyword", "scrape_ts"], dropna=False).ngroups
    st.caption(f"Requested cities: {', '.join(sorted(df.city.dropna().astype(str).unique())) or 'Unknown'} · Requested PINs: {df.pincode.nunique()} · Capture sessions: {sessions} · UI rank verification: pending unless separately evidenced.")
    metrics([("Observations", f"{len(df):,}"), ("Brands", df.brand.nunique()), ("Sponsored markers", int(df.sponsored_status.eq("sponsored").sum())), ("Average selling price", money(df.price[df.price > 0].mean())), ("Verified UI ranks", int(df.ranking_verified.fillna(False).sum()))])
    ranking_analysis(df, tables, platform)
    left, right = st.columns([3, 2])
    with left:
        st.subheader("Observed brand placements")
        brands = df.brand.value_counts().head(12).rename_axis("brand").reset_index(name="placements").sort_values("placements")
        chart(px.bar(brands, x="placements", y="brand", orientation="h", color_discrete_sequence=[ORANGE], labels={"placements": "Observed placements", "brand": "Brand"}))
        leading = brands.sort_values("placements", ascending=False).iloc[0]
        st.markdown(f"**What the chart shows:** {leading.brand} appears in {int(leading.placements)} selected observations.  \n**Why it matters:** captured placement breadth can guide a listing review.  \n**Recommended next step:** inspect the leading listings and their session coverage.  \n**Limitation:** counts are not market share or verified search visibility.")
        with st.expander("Brand placement data"): display_table(brands, height=240)
    with right:
        st.subheader("Sponsored evidence")
        statuses = df.sponsored_status.fillna("unknown").str.title().value_counts().rename_axis("status").reset_index(name="observations")
        chart(px.bar(statuses, x="status", y="observations", text="observations", color_discrete_sequence=[LIGHT_ORANGE], labels={"status": "Classification", "observations": "Observations"}))
        sponsored_count = int(df.sponsored_status.eq("sponsored").sum())
        st.markdown(f"**What the chart shows:** {sponsored_count} placements have a sponsored marker.  \n**Why it matters:** these observations can focus a retail-media review.  \n**Recommended next step:** inspect marked listings alongside campaign data.  \n**Limitation:** unknown is not organic; spend and ROI are unavailable.")
        with st.expander("Sponsored evidence data"): display_table(statuses, height=190)
    st.subheader("Price and discount intelligence")
    choice = st.radio("Price measure", ["Selling price (₹)", "Price per litre (₹/L)", "Price per kilogram (₹/kg)"], horizontal=True, key=f"price_measure_{platform}")
    field = {"Selling price (₹)": "price", "Price per litre (₹/L)": "price_per_litre", "Price per kilogram (₹/kg)": "price_per_kg"}[choice]
    priced = df[pd.to_numeric(df[field], errors="coerce") > 0]
    if priced.empty:
        st.info(f"No valid observations are available for {choice} in this selection.")
    else:
        chart(px.histogram(priced, x=field, nbins=25, color_discrete_sequence=[ORANGE], labels={field: choice, "count": "Observations"}))
        st.markdown(f"**What the chart shows:** {len(priced):,} valid observations have a median of {money(priced[field].median())} for {choice}.  \n**Why it matters:** the distribution highlights the range of captured prices.  \n**Recommended next step:** compare equivalent product types and packs.  \n**Limitation:** product mixes differ; weight and volume prices are never combined.")
    st.subheader("Source positions and product details")
    display_table(df.sort_values("rank", na_position="last"), PRODUCT_COLUMNS)
    csv_download("Download platform observations", df, f"{platform}_observations.csv", f"download_{platform}")
    st.subheader(f"What the {platform.title()} data tells us")
    decision_analysis(df, tables, platform)


def comparison(ctx: dict) -> None:
    st.title("Competitive Intelligence — Blinkit vs Zepto")
    st.caption("Brand presence, pricing and assortment in the captured search results.")
    df = filters(ctx["df"])
    if df.empty:
        st.warning("No observations match these filters. Reset or broaden your selection.")
        return
    tables = analytics_for_selection(df, ctx["settings"])
    matches = tables["crossplatform_matched_city"]
    brand_sets = {p: set(df.loc[df.platform.eq(p), "brand"].dropna()) for p in ("blinkit", "zepto")}
    for platform in ("blinkit", "zepto"):
        cities = sorted(df.loc[df.platform.eq(platform), "city"].dropna().unique())
        st.caption(f"{platform.title()} requested cities: {', '.join(cities) or 'None'}")
    median = money(matches.price_gap_inr.median()) if not matches.empty else "N/A"
    metrics([("Common observed brands", len(brand_sets["blinkit"] & brand_sets["zepto"])), ("Eligible matched products", len(matches)), ("Comparable cities", "N/A"), ("Median matched price gap", median)])
    st.subheader("Key Business Findings")
    findings(tables["insights"])
    st.subheader("Search ranking findings")
    findings(tables["ranking_insights"])
    ranking_analysis(df, tables, "comparison")
    st.subheader("Explore a business question")
    decision_analysis(df, tables, "comparison")
    st.subheader("Commercial Opportunities")
    opportunities = tables["commercial_opportunities"]
    if opportunities.empty:
        st.info("Insufficient Evidence: no supported commercial opportunities for this selection.")
    else:
        display_table(opportunities.rename(columns={"opportunity": "Opportunity", "supporting_evidence": "Supporting Evidence", "potential_impact": "Business Implication", "recommended_action": "Suggested Action", "confidence": "Confidence"}), ["Opportunity", "Supporting Evidence", "Business Implication", "Suggested Action", "Confidence"])
        st.caption("Recommendations are ordered with the findings above; confidence and limitations describe the available evidence. No revenue or ROI is inferred.")
        csv_download("Download commercial opportunities", opportunities, "commercial_opportunities.csv", "opportunities_download")
    st.subheader("Matched-SKU pricing")
    if matches.empty:
        st.info("No confirmed comparable matches: independent delivery-location evidence is unavailable, or the selected records do not match on identity, pack, city and date.")
    else:
        display_table(matches)
        csv_download("Download eligible matched products", matches, "eligible_matches.csv", "matches_download")
    st.subheader("City coverage")
    city = st.selectbox("Select requested city", ["Bengaluru", "Chennai", "Mumbai", "Hyderabad", "Delhi"])
    city_df = df[df.city.eq(city)]
    rows = []
    for plat in ("blinkit", "zepto"):
        sub = city_df[city_df.platform.eq(plat)]
        rows.append(
            {
                "platform": plat,
                "observations": int(len(sub)),
                "brands": int(sub.brand.nunique()) if not sub.empty else 0,
                "collection_status": "Collected (requested location)" if not sub.empty else "Not collected",
            }
        )
    city_summary = pd.DataFrame(rows)
    display_table(city_summary, height=180)
    st.caption("Counts describe requested-location captures; uncollected platform/city cells are never treated as zero inventory, and confirmed city comparisons require location verification.")
    st.subheader("Comparable assortment overlap")
    overlap = tables.get("decision_comparable_assortment", pd.DataFrame())
    if overlap.empty:
        st.info("Comparable assortment differences need complete searches at independently confirmed locations. Brand placements remain available above as descriptive evidence.")
    else:
        summary = overlap.presence_status.value_counts().rename_axis("Observed in search results").reset_index(name="Product identities")
        display_table(summary, height=200)
        with st.expander("View comparable assortment evidence"):
            display_table(overlap)
    st.caption("Absence from captured results does not prove absence from a platform's catalogue.")


def evidence_matrix(ctx: dict) -> pd.DataFrame:
    df = ctx["df"]
    if df.empty: return pd.DataFrame()
    data = df.groupby(["platform", "city", "pincode", "capture_status"], dropna=False, as_index=False).agg(
        observations=("product_id", "size"),
        sponsored_markers=("is_sponsored", "sum"),
        verified_ui_ranks=("ranking_verified", "sum"),
        verified_locations=("location_verification_status", lambda s: int(s.astype(str).str.lower().eq("verified").sum())),
    )
    data["location_status"] = data.apply(
        lambda r: "Verified" if r["verified_locations"] == r["observations"] and r["observations"] > 0 else "Requested; unverified",
        axis=1,
    )
    data["source_rank_status"] = data.apply(
        lambda r: "Verified" if r["verified_ui_ranks"] == r["observations"] and r["observations"] > 0 else "Source positions provisional",
        axis=1,
    )
    return data


def methodology(ctx: dict) -> None:
    st.title("Data Engineering & Reverse Engineering")
    st.caption("Evidence, validation, and downloads for the active dataset.")
    df = filters(ctx["df"])
    st.subheader("Pipeline overview")
    st.code("Authorised saved observations → Extractors → Raw CSV → Cleaning and validation → Analytics → Dashboard and reports", language=None)
    st.caption("The dashboard works offline and never invokes marketplace collection.")
    st.subheader("Response analysis")
    st.markdown("**Blinkit:** product cards are extracted from `response.snippets`; price and pack fields come from card/cart data. `product_position` is a source-reported position. Ad badges provide positive sponsored evidence.")
    st.markdown("**Zepto:** products are extracted from `PRODUCT_GRID` items; prices are converted from paise to rupees and zero-based positions to one-based candidate positions. Missing ad evidence remains unknown.")
    st.caption("The captured positions are not independently verified customer-visible ranks. Location labels are requested locations; neither proprietary ranking algorithms nor complete marketplace coverage can be inferred.")
    st.subheader("Evidence matrix")
    scoped_ctx = {**ctx, "df": df}
    display_table(evidence_matrix(scoped_ctx))
    st.subheader("Data quality and collection evidence")
    a, b, c = st.columns(3)
    a.metric("Active raw observations", len(ctx["raw"]))
    b.metric("Selected processed observations", len(df))
    c.metric("Unparsed packs", int((~df.pack_size_parsed.fillna(False)).sum()))
    st.caption("Quality report and collection log below describe the saved dataset, unless an upload is active.")
    if ctx["imported"]:
        st.info("The saved collection log and saved quality report do not describe the imported dataset.")
    else:
        with st.expander("Saved data quality checks"): display_table(ctx["dq"])
        with st.expander("Saved collection log"): display_table(ctx["log"])
    st.subheader("Report centre")
    st.caption("Filtered downloads use the selection on this page. Dataset-wide downloads are explicitly labelled.")
    st.markdown("**Datasets**")
    csv_download(f"Raw observations — active dataset ({len(ctx['raw']):,} rows)", ctx["raw"], "raw_observations.csv", "raw_download")
    csv_download(f"Processed observations — active dataset ({len(ctx['df']):,} rows)", ctx["df"], "processed_observations.csv", "all_download")
    csv_download(f"Processed observations — current filters ({len(df):,} rows)", df, "filtered_observations.csv", "filtered_download")
    if df.empty:
        st.info("Select at least one observation to prepare analytics and business reports.")
        return
    tables = analytics_for_selection(df, ctx["settings"])
    st.markdown("**Analytics — current filters**")
    for title, name in [("Product rankings", "product_rankings"), ("Brand rank visibility", "brand_rank_visibility"), ("Ranking by requested city", "ranking_by_city"), ("Ranking by platform", "ranking_by_platform"), ("Sponsored rankings", "sponsored_rankings"), ("Cross-platform verified rankings", "crossplatform_rankings"), ("Ranking findings", "ranking_insights"), ("Brand placements", "decision_placements"), ("Verified session visibility", "decision_verified_visibility"), ("Provisional rank bands", "decision_candidate_ranks"), ("Pricing", "pricing_brands"), ("Discounts", "decision_discounts"), ("Unit prices", "decision_unit_prices"), ("Sponsored analysis", "decision_sponsored"), ("City and brand coverage", "decision_city_brand"), ("Platform comparison", "crossplatform_matched_city"), ("Commercial opportunities", "commercial_opportunities"), ("Business findings", "insights")]:
        csv_download(f"{title} ({len(tables[name]):,} rows)", tables[name], f"{name}.csv", f"analytics_{name}")
    st.markdown("**Business reports — current filters**")
    st.caption("Reports use the filtered active dataset. Saved collection logs and dataset-wide quality checks are excluded from filtered reports to prevent scope confusion.")
    signature = hashlib.sha256(pd.util.hash_pandas_object(df, index=True).values.tobytes()).hexdigest()
    if st.button("Prepare Excel workbook"):
        # Streamlit keeps imported modules in memory across app reruns. Reload
        # the builder so an already-running server picks up report fixes.
        import reports.excel_builder as excel_builder
        excel_builder = importlib.reload(excel_builder)
        st.session_state.report_excel = (signature, excel_builder.build_excel_bytes(df, None, tables, None))
    if st.session_state.get("report_excel", (None,))[0] == signature:
        st.download_button("Download Excel workbook", st.session_state.report_excel[1], "EQREV_Analysis.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if st.button("Prepare Word report"):
        st.session_state.report_word = (signature, build_word_bytes(df, None, tables, None))
    if st.session_state.get("report_word", (None,))[0] == signature:
        st.download_button("Download Word report", st.session_state.report_word[1], "EQREV_Business_Insights_Report.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    validation = ROOT / "docs/REVERSE_ENGINEERING_VALIDATION.md"
    if validation.exists():
        st.download_button("Download reverse-engineering validation", validation.read_bytes(), "REVERSE_ENGINEERING_VALIDATION.md", "text/markdown")


def main() -> None:
    st.set_page_config(page_title="Detergent Intelligence", page_icon="🟠", layout="wide")
    settings = load_settings(ROOT / "config/settings.yaml")
    paths = settings.get("paths", {})
    clean_path = resolve_path(paths.get("clean_listings_csv", DATASET_PATH), ROOT)
    get = lambda key, default: load_file(resolve_path(paths.get(key, default), ROOT))
    saved = {"df": load_file(clean_path), "raw": get("raw_listings_csv", "data/raw/raw_listings.csv"), "dq": get("dq_report_csv", "data/processed/dq_report.csv"), "log": get("collection_log_csv", "data/processed/collection_log.csv"), "settings": settings, "imported": False}
    imported = st.session_state.get("active_import")
    ctx = {**saved, **({"df": imported["df"], "raw": imported["raw"], "imported": True} if imported else {})}
    st.sidebar.title("Detergent Intelligence")
    st.sidebar.caption(f"Active dataset: {'session import' if imported else 'saved observations'} · {len(ctx['df']):,} processed rows")
    st.sidebar.caption("Source ranks and requested locations may be unverified.")
    if ctx["df"].empty:
        if not imported and not clean_path.exists():
            st.error(f"No processed dataset was found at `{clean_path}` (missing file). Run the offline pipeline or include the processed CSV in Git.")
        elif not imported:
            st.error(f"No processed dataset was loaded from `{clean_path}` (file is empty or contains 0 observations).")
        else:
            st.error("No processed dataset was found in the active session.")
        return
    pages = [
        st.Page(lambda: explorer(ctx), title="Data Explorer", url_path="explorer"),
        st.Page(lambda: platform_page(ctx, "blinkit"), title="Blinkit Analysis", url_path="blinkit"),
        st.Page(lambda: platform_page(ctx, "zepto"), title="Zepto Analysis", url_path="zepto"),
        st.Page(lambda: comparison(ctx), title="Comparison & BI", url_path="comparison"),
        st.Page(lambda: methodology(ctx), title="Reverse Engineering & Reports", url_path="methodology"),
    ]
    st.navigation(pages, position="sidebar").run()


if __name__ == "__main__":
    main()
