"""Executive Word report builder using python-docx and Plotly + Kaleido chart exports."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import tempfile
from typing import Any

import pandas as pd
import plotly.express as px
from docx import Document
from docx.shared import Inches

from utils.logging_config import get_logger


def _add_dataframe_table(doc: Document, df: pd.DataFrame, max_rows: int = 20) -> None:
    if df is None or df.empty:
        doc.add_paragraph("No records available for this section.")
        return

    sub = df.head(max_rows)
    table = doc.add_table(rows=1, cols=len(sub.columns))
    table.style = "Table Grid"
    hdr_cells = table.rows[0].cells
    for i, col in enumerate(sub.columns):
        hdr_cells[i].text = str(col)

    for _, row in sub.iterrows():
        cells = table.add_row().cells
        for i, col in enumerate(sub.columns):
            val = row[col]
            cells[i].text = "" if pd.isna(val) else str(val)


def _export_charts(
    analytics_tables: dict[str, pd.DataFrame],
    chart_dir: Path,
) -> list[tuple[str, Path]]:
    """Generate and export Plotly figures as PNGs via kaleido."""
    logger = get_logger("reports.word_builder")
    chart_dir.mkdir(parents=True, exist_ok=True)
    exported: list[tuple[str, Path]] = []

    charts_spec: list[tuple[str, str, Any]] = []

    vis = analytics_tables.get("visibility_brands", pd.DataFrame())
    if not vis.empty and vis["top10_share_pct"].notna().any():
        top_brands = vis.groupby("brand")["top10_slots"].sum().nlargest(10).index.tolist()
        vis_sub = vis[vis["brand"].isin(top_brands)]
        fig1 = px.bar(
            vis_sub,
            x="brand",
            y="top10_share_pct",
            color="platform",
            barmode="group",
            title="Top-10 Search Visibility Share (%) by Brand & Platform",
            labels={"top10_share_pct": "Top-10 Share (%)", "brand": "Brand"},
        )
        charts_spec.append(("Top-10 Visibility Share by Brand", "chart_visibility.png", fig1))

    pri = analytics_tables.get("pricing_brands", pd.DataFrame()).dropna(subset=["avg_price_per_litre"])
    if not pri.empty:
        top_p_brands = pri.groupby("brand")["listings"].sum().nlargest(10).index.tolist()
        pri_sub = pri[pri["brand"].isin(top_p_brands)]
        fig2 = px.bar(
            pri_sub,
            x="brand",
            y="avg_price_per_litre",
            color="platform",
            barmode="group",
            title="Average Pack-Normalized Price (INR/Litre) by Brand",
            labels={"avg_price_per_litre": "Avg Price / Litre (INR)", "brand": "Brand"},
        )
        charts_spec.append(("Average Price per Litre by Brand", "chart_pricing_ppl.png", fig2))

    spon = analytics_tables.get("sponsored_platform_summary", pd.DataFrame())
    if not spon.empty:
        fig3 = px.bar(
            spon,
            x="platform",
            y="sponsored_share_pct",
            color="platform",
            title="Sponsored Listing Share (%) by Platform",
            labels={"sponsored_share_pct": "Sponsored Share (%)", "platform": "Platform"},
        )
        charts_spec.append(("Sponsored Listing Share by Platform", "chart_sponsored.png", fig3))

    loc_city = analytics_tables.get("locations_city", pd.DataFrame())
    if not loc_city.empty:
        fig4 = px.bar(
            loc_city,
            x="city",
            y="avg_price_per_litre",
            color="platform",
            barmode="group",
            title="City-Wise Average Price per Litre (INR/L)",
            labels={"avg_price_per_litre": "Avg Price / Litre (INR)", "city": "City"},
        )
        charts_spec.append(("City-Wise Average Price per Litre", "chart_locations.png", fig4))

    for caption, fname, fig in charts_spec:
        fig.update_layout(template="plotly_white", width=900, height=480)
        out_png = chart_dir / fname
        try:
            fig.write_image(str(out_png), format="png", scale=2)
            if out_png.exists():
                exported.append((caption, out_png))
        except Exception as exc:
            logger.warning("Could not export chart %s via kaleido: %s", fname, exc)

    return exported


def _build_document(
    df_clean: pd.DataFrame,
    dq_df: pd.DataFrame | None,
    analytics_tables: dict[str, pd.DataFrame],
    collection_log_df: pd.DataFrame | None,
    chart_dir: Path,
) -> Document:
    doc = Document()

    doc.add_heading("Quick-Commerce Liquid Detergent Intelligence Report", level=0)
    doc.add_paragraph(
        "Real-data competitive analysis of liquid laundry detergent search listings on Blinkit and Zepto."
    )

    doc.add_heading("1. Executive Summary", level=1)
    doc.add_paragraph(
        "Describe captured search observations, their pricing and evidence limitations for the selected dataset."
    )

    doc.add_heading("2. Data Coverage", level=1)
    doc.add_paragraph(
        "Saved response or CSV observations are processed through the project's cleaning and analytics pipeline. "
        "Source positions and requested delivery locations require independent verification."
    )

    doc.add_heading("3. Data Quality Summary", level=1)
    if not df_clean.empty:
        snapshots = sorted(df_clean["scrape_ts"].dropna().unique().tolist())
        doc.add_paragraph(
            f"Clean dataset contains {len(df_clean)} liquid laundry detergent listings across "
            f"{df_clean['platform'].nunique()} platform(s), {df_clean['city'].nunique()} requested city/cities, "
            f"{df_clean['pincode'].nunique()} requested PIN codes, {df_clean['product_id'].nunique()} source product identifiers, "
            f"and {df_clean['brand'].nunique()} canonical brands. Snapshots: {', '.join(snapshots)}."
        )

    if collection_log_df is not None and not collection_log_df.empty:
        doc.add_heading("Collection Execution Status", level=2)
        _add_dataframe_table(
            doc,
            collection_log_df[["platform", "city", "pincode", "status", "raw_json_files_count", "items_captured", "error_message"]],
            max_rows=30,
        )

    if dq_df is not None and not dq_df.empty:
        doc.add_heading("Data Quality Checks Summary", level=2)
        _add_dataframe_table(doc, dq_df, max_rows=35)

    sections = [
        ("4. Brand Visibility", "decision_placements", ["platform", "brand", "placements", "placement_share_pct", "sessions", "session_coverage_pct"]),
        ("5. Search Ranking Evidence", "brand_rank_visibility", ["platform", "keyword", "brand", "observed_ranked_placements", "observed_top3", "observed_top5", "observed_top10", "eligible_sessions_top3", "visibility_top3_pct", "eligible_sessions_top10", "visibility_top10_pct", "verification_status"]),
        ("6. Pricing and Discounts", "decision_discounts", ["platform", "brand", "product_name", "pack_size_raw", "price", "mrp", "discount_pct"]),
        ("7. Unit Pricing (L and kg kept separate)", "decision_unit_prices", ["platform", "brand", "product_name", "standard_unit", "unit_price", "price"]),
        ("8. Sponsored Search Analysis", "decision_sponsored", ["platform", "brand", "sponsored_status", "placements"]),
        ("9. Product Assortment", "decision_assortment_breadth", ["platform", "brand", "observed_products"]),
        ("10. Requested-City Coverage", "decision_city_brand", ["platform", "city", "brand", "placements"]),
        ("11. Competitive Comparison", "crossplatform_matched_city", ["product_identity", "brand", "city", "confirmed_pincode", "avg_price_blinkit", "avg_price_zepto", "price_gap_inr"]),
    ]
    for heading, name, columns in sections:
        doc.add_heading(heading, level=1)
        table = analytics_tables.get(name, pd.DataFrame())
        if name == "decision_verified_visibility" and table.empty:
            doc.add_paragraph("Insufficient evidence: no complete sessions with independently verified ranking coverage.")
        elif name == "crossplatform_matched_city" and table.empty:
            doc.add_paragraph("Not comparable: no matches with confirmed delivery location and compatible identity, date and prices.")
        elif table.empty:
            doc.add_paragraph("No records available for this selection.")
        else:
            _add_dataframe_table(doc, table[[c for c in columns if c in table]], max_rows=15)

    doc.add_heading("Search ranking details", level=1)
    doc.add_paragraph("Source positions are provisional. Verified session visibility requires complete sessions and independently verified positions. Requested locations are not confirmed delivery locations.")
    for label, name, cols in [
        ("Product positions", "product_rankings", ["platform", "city", "pincode", "keyword", "scrape_ts", "product_name", "brand", "source_reported_rank", "ui_verified_rank", "rank_verification_status", "sponsored_status", "capture_status"]),
        ("Source rank distribution", "ranking_bands", ["platform", "brand", "rank_band", "observations", "verification_status"]),
        ("Sponsored product positions", "sponsored_rankings", ["platform", "city", "product_name", "brand", "source_reported_rank", "sponsored_status"]),
        ("Comparable verified cross-platform ranks", "crossplatform_rankings", ["city", "confirmed_pincode", "keyword", "product_identity", "blinkit_ui_rank", "zepto_ui_rank", "rank_difference", "comparison_status"]),
    ]:
        doc.add_heading(label, level=2)
        table = analytics_tables.get(name, pd.DataFrame())
        if table.empty:
            doc.add_paragraph("No eligible observations for this selection.")
        else:
            _add_dataframe_table(doc, table[[c for c in cols if c in table]], max_rows=10)
    ranking_findings = analytics_tables.get("ranking_insights", pd.DataFrame())
    if not ranking_findings.empty:
        doc.add_heading("Ranking findings", level=2)
        for _, row in ranking_findings.iterrows():
            doc.add_paragraph(f"{row['finding']} Evidence: {row['supporting_metric']}. {row['limitation']}", style="List Bullet")

    doc.add_heading("12. Key Business Findings", level=1)
    insights_df = analytics_tables.get("insights", pd.DataFrame())
    if not insights_df.empty:
        for _, row in insights_df.iterrows():
            doc.add_paragraph(f"[{row['category']} | {row['scope']}] {row['insight']}", style="List Bullet")
            doc.add_paragraph(f"Evidence: {row.get('supporting_metric', 'N/A')}. Implication: {row.get('implication', 'N/A')}. Limitation: {row.get('limitation', 'N/A')}")
    else:
        doc.add_paragraph("No insights crossed the configured reporting thresholds.")

    doc.add_heading("13. Sales and Category Opportunities", level=1)
    opportunities = analytics_tables.get("commercial_opportunities", pd.DataFrame())
    _add_dataframe_table(doc, opportunities, max_rows=10)
    doc.add_heading("14. Prioritised Recommendations", level=1)
    recs = insights_df["recommendation"].dropna().unique().tolist() if "recommendation" in insights_df else []
    if not recs:
        recs.append("No evidence-backed recommendations are available for this selection.")
    for rec in recs:
        doc.add_paragraph(rec, style="List Bullet")

    doc.add_heading("15. Data Limitations and Methodology", level=1)
    lim_points = [
        "Snapshots reflect point-in-time search availability and pricing at the logged UTC timestamps.",
        "Missing advertising metadata does not establish organic placement. Search positions and requested delivery locations are unverified unless independently evidenced.",
    ]
    if collection_log_df is not None and not collection_log_df.empty:
        blocked = collection_log_df[collection_log_df["status"] != "success"]
        if not blocked.empty:
            summary_str = "; ".join(
                f"{r['platform']} {r['city']} ({r['pincode']}): {r['status']} ({r['error_message']})"
                for _, r in blocked.iterrows()
            )
            lim_points.append(f"Blocked or incomplete collections (not bypassed per compliance rules): {summary_str}.")
    for pt in lim_points:
        doc.add_paragraph(pt, style="List Bullet")

    return doc


def build_word_report(
    df_clean: pd.DataFrame,
    dq_df: pd.DataFrame | None,
    analytics_tables: dict[str, pd.DataFrame],
    output_path: Path,
    collection_log_df: pd.DataFrame | None = None,
    chart_dir: Path | None = None,
) -> Path:
    """Generate Word report (.docx) at output_path."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmpdir:
        cdir = chart_dir or Path(tmpdir)
        doc = _build_document(
            df_clean=df_clean,
            dq_df=dq_df,
            analytics_tables=analytics_tables,
            collection_log_df=collection_log_df,
            chart_dir=cdir,
        )
        doc.save(str(output_path))
    return output_path


def build_word_bytes(
    df_clean: pd.DataFrame,
    dq_df: pd.DataFrame | None,
    analytics_tables: dict[str, pd.DataFrame],
    collection_log_df: pd.DataFrame | None = None,
) -> bytes:
    """Generate Word report (.docx) in memory for Streamlit download."""
    with tempfile.TemporaryDirectory() as tmpdir:
        doc = _build_document(
            df_clean=df_clean,
            dq_df=dq_df,
            analytics_tables=analytics_tables,
            collection_log_df=collection_log_df,
            chart_dir=Path(tmpdir),
        )
        buf = BytesIO()
        doc.save(buf)
        return buf.getvalue()
