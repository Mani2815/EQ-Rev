"""Executive Word report builder using python-docx with dynamic analytics summary."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import tempfile
from typing import Any

import pandas as pd
import plotly.express as px
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt, RGBColor

from utils.logging_config import get_logger

PRIMARY_ORANGE = RGBColor(0xC2, 0x41, 0x0C)
TEXT_DARK = RGBColor(0x11, 0x18, 0x27)
MUTED_SLATE = RGBColor(0x47, 0x55, 0x69)


def _style_document(doc: Document) -> None:
    """Apply clean white-and-orange typography matching the Streamlit theme."""
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = TEXT_DARK

    for level, size, color in [(0, 20, PRIMARY_ORANGE), (1, 14, PRIMARY_ORANGE), (2, 11.5, TEXT_DARK)]:
        style_name = "Title" if level == 0 else f"Heading {level}"
        if style_name in doc.styles:
            style = doc.styles[style_name]
            style.font.name = "Calibri"
            style.font.size = Pt(size)
            style.font.bold = True
            style.font.color.rgb = color


def _shade_header_cell(cell: Any, fill_hex: str = "C2410C") -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _add_dataframe_table(doc: Document, df: pd.DataFrame, max_rows: int = 20) -> None:
    if df is None or df.empty:
        doc.add_paragraph("No records available for this section.")
        return

    sub = df.head(max_rows)
    table = doc.add_table(rows=1, cols=len(sub.columns))
    table.style = "Table Grid"
    hdr_cells = table.rows[0].cells
    for i, col in enumerate(sub.columns):
        cell = hdr_cells[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(str(col))
        run.bold = True
        run.font.size = Pt(9.5)
        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        _shade_header_cell(cell)

    for _, row in sub.iterrows():
        cells = table.add_row().cells
        for i, col in enumerate(sub.columns):
            val = row[col]
            cells[i].text = "" if pd.isna(val) else str(val)
            for p in cells[i].paragraphs:
                for r in p.runs:
                    r.font.size = Pt(9.0)


def _export_charts(
    analytics_tables: dict[str, pd.DataFrame],
    chart_dir: Path,
) -> list[tuple[str, Path]]:
    """Generate and export Plotly figures as PNGs via optional kaleido."""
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


def _build_executive_summary(
    doc: Document,
    df_clean: pd.DataFrame,
    analytics_tables: dict[str, pd.DataFrame],
    collection_log_df: pd.DataFrame | None,
) -> None:
    """Populate Section 1 dynamically from processed observations and analytics tables."""
    if df_clean is None or df_clean.empty:
        doc.add_paragraph("No processed liquid laundry detergent observations are present in the selected dataset.")
        return

    total_obs = int(len(df_clean))
    brands_count = int(df_clean["brand"].nunique())
    skus_count = int(df_clean.groupby(["platform", "product_id"], dropna=False).ngroups)

    platform_parts: list[str] = []
    for plat, grp in df_clean.groupby("platform", dropna=False):
        cities = sorted(grp["city"].dropna().astype(str).unique().tolist())
        pins = int(grp["pincode"].nunique())
        city_text = ", ".join(cities) if cities else "no recorded city"
        platform_parts.append(
            f"{str(plat).title()} ({len(grp):,} observations across {len(cities)} requested "
            f"{'city' if len(cities) == 1 else 'cities'}: {city_text}; {pins} PIN codes)"
        )

    doc.add_paragraph(
        f"This report analyses {total_obs:,} processed liquid laundry detergent search observations covering "
        f"{brands_count} canonical brands and {skus_count} distinct platform product identifiers across "
        f"{'; '.join(platform_parts)}."
    )

    prices = pd.to_numeric(df_clean.get("price"), errors="coerce")
    valid_prices = prices[prices > 0]
    ppl = pd.to_numeric(df_clean.get("price_per_litre"), errors="coerce")
    valid_ppl = ppl[ppl > 0]
    ppkg = pd.to_numeric(df_clean.get("price_per_kg"), errors="coerce")
    valid_ppkg = ppkg[ppkg > 0]
    unparsed_packs = int((~df_clean.get("pack_size_parsed", pd.Series(False, index=df_clean.index)).fillna(False)).sum())

    price_bits: list[str] = []
    if not valid_prices.empty:
        price_bits.append(
            f"selling prices average INR {valid_prices.mean():.2f} (median INR {valid_prices.median():.2f}) across {len(valid_prices):,} priced rows"
        )
    if not valid_ppl.empty:
        price_bits.append(
            f"volume packs average INR {valid_ppl.mean():.2f}/L (median INR {valid_ppl.median():.2f}/L; n={len(valid_ppl):,})"
        )
    if not valid_ppkg.empty:
        price_bits.append(
            f"weight packs average INR {valid_ppkg.mean():.2f}/kg (median INR {valid_ppkg.median():.2f}/kg; n={len(valid_ppkg):,})"
        )
    if price_bits:
        doc.add_paragraph(
            "Pricing metrics retain volume and weight units separately without cross-unit conversion: "
            + "; ".join(price_bits)
            + f" ({unparsed_packs:,} ambiguous pack strings left unparsed)."
        )

    insights_df = analytics_tables.get("insights", pd.DataFrame())
    ranking_df = analytics_tables.get("ranking_insights", pd.DataFrame())
    finding_bullets: list[str] = []
    if insights_df is not None and not insights_df.empty:
        for _, row in insights_df.head(3).iterrows():
            finding_bullets.append(f"{row['finding']} ({row['supporting_metric']}; scope: {row['scope']}).")
    if ranking_df is not None and not ranking_df.empty:
        top_rank = ranking_df.iloc[0]
        finding_bullets.append(
            f"{top_rank['finding']} ({top_rank['supporting_metric']}; {top_rank['confidence']})."
        )
    if finding_bullets:
        p = doc.add_paragraph("Key supported findings from the shared analytics engine:")
        p.paragraph_format.space_after = Pt(2)
        for item in finding_bullets:
            doc.add_paragraph(item, style="List Bullet")

    verified_ranks = int(df_clean.get("ranking_verified", pd.Series(False, index=df_clean.index)).fillna(False).sum())
    verified_locs = int(
        df_clean.get("location_verification_status", pd.Series("unverified", index=df_clean.index))
        .astype(str)
        .str.lower()
        .eq("verified")
        .sum()
    )
    sponsored_cnt = int(df_clean.get("sponsored_status", pd.Series("unknown", index=df_clean.index)).eq("sponsored").sum())
    unknown_cnt = int(df_clean.get("sponsored_status", pd.Series("unknown", index=df_clean.index)).eq("unknown").sum())
    matches = analytics_tables.get("crossplatform_matched_city", pd.DataFrame())
    matched_cnt = int(len(matches)) if matches is not None else 0

    blocked_note = ""
    if collection_log_df is not None and not collection_log_df.empty and "status" in collection_log_df:
        blocked = collection_log_df[collection_log_df["status"].astype(str).str.lower() != "success"]
        if not blocked.empty:
            details = "; ".join(
                f"{r['platform']} {r['city']} ({r['pincode']}): {r['status']}"
                for _, r in blocked.iterrows()
            )
            blocked_note = f" Non-complete capture status recorded for {details}."

    doc.add_paragraph(
        f"Verification and evidence limits: {verified_ranks:,}/{total_obs:,} observations carry independently verified UI ranks, "
        f"{verified_locs:,}/{total_obs:,} carry independently verified delivery locations, and {matched_cnt:,} eligible cross-platform "
        f"matched-SKU comparisons pass exact location/date/identity rules. Sponsorship flags identify {sponsored_cnt:,} marked placements "
        f"while {unknown_cnt:,} rows lack ad metadata and remain 'unknown' (not organic).{blocked_note}"
    )


def _build_document(
    df_clean: pd.DataFrame,
    dq_df: pd.DataFrame | None,
    analytics_tables: dict[str, pd.DataFrame],
    collection_log_df: pd.DataFrame | None,
    chart_dir: Path,
) -> Document:
    doc = Document()
    _style_document(doc)

    doc.add_heading("Quick-Commerce Liquid Detergent Intelligence Report", level=0)
    subtitle = doc.add_paragraph(
        "Real-data competitive analysis of liquid laundry detergent search listings on Blinkit and Zepto."
    )
    for run in subtitle.runs:
        run.font.color.rgb = MUTED_SLATE

    doc.add_heading("1. Executive Summary", level=1)
    _build_executive_summary(
        doc=doc,
        df_clean=df_clean,
        analytics_tables=analytics_tables,
        collection_log_df=collection_log_df,
    )

    doc.add_heading("2. Data Coverage", level=1)
    doc.add_paragraph(
        "Saved response or CSV observations are processed through the project's cleaning and analytics pipeline. "
        "Source positions and requested delivery locations require independent verification before cross-platform claims."
    )
    city_cov = analytics_tables.get("locations_city", pd.DataFrame())
    if city_cov is not None and not city_cov.empty:
        _add_dataframe_table(
            doc,
            city_cov[[c for c in ["platform", "city", "pincodes_covered", "listings", "unique_skus", "in_stock_pct", "sponsored_pct"] if c in city_cov]],
            max_rows=20,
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
        doc.add_heading("3.1 Collection Execution Status", level=2)
        _add_dataframe_table(
            doc,
            collection_log_df[["platform", "city", "pincode", "status", "raw_json_files_count", "items_captured", "error_message"]],
            max_rows=30,
        )

    if dq_df is not None and not dq_df.empty:
        doc.add_heading("3.2 Data Quality Checks Summary", level=2)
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

        if heading.startswith("5."):
            doc.add_paragraph(
                "Source positions are provisional. Verified session visibility requires complete sessions and independently "
                "verified positions. Requested locations are not confirmed delivery locations."
            )
            for label, sub_name, cols in [
                ("5.1 Product Positions", "product_rankings", ["platform", "city", "pincode", "keyword", "scrape_ts", "product_name", "brand", "source_reported_rank", "ui_verified_rank", "rank_verification_status", "sponsored_status", "capture_status"]),
                ("5.2 Source Rank Distribution", "ranking_bands", ["platform", "brand", "rank_band", "observations", "verification_status"]),
                ("5.3 Sponsored Product Positions", "sponsored_rankings", ["platform", "city", "product_name", "brand", "source_reported_rank", "sponsored_status"]),
                ("5.4 Comparable Verified Cross-Platform Ranks", "crossplatform_rankings", ["city", "confirmed_pincode", "keyword", "product_identity", "blinkit_ui_rank", "zepto_ui_rank", "rank_difference", "comparison_status"]),
            ]:
                doc.add_heading(label, level=2)
                sub_table = analytics_tables.get(sub_name, pd.DataFrame())
                if sub_table.empty:
                    doc.add_paragraph("No eligible observations for this selection.")
                else:
                    _add_dataframe_table(doc, sub_table[[c for c in cols if c in sub_table]], max_rows=10)
            ranking_findings = analytics_tables.get("ranking_insights", pd.DataFrame())
            if not ranking_findings.empty:
                doc.add_heading("5.5 Ranking Findings", level=2)
                for _, row in ranking_findings.iterrows():
                    doc.add_paragraph(
                        f"{row['finding']} Evidence: {row['supporting_metric']}. {row['limitation']}",
                        style="List Bullet",
                    )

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
        "Volume (INR/L) and weight (INR/kg) unit pricing are analysed separately without mass-to-volume conversion.",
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
