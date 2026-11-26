"""Formatted multi-sheet Excel workbook builder using xlsxwriter."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
import xlsxwriter


def _clean_df_for_excel(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    return out


def _write_table_block(
    workbook: xlsxwriter.Workbook,
    worksheet: xlsxwriter.worksheet.Worksheet,
    df: pd.DataFrame,
    start_row: int,
    title: str | None = None,
    apply_autofilter: bool = False,
    freeze_header: bool = False,
) -> int:
    """Write an optional section title and a styled DataFrame table, returning next free row."""
    title_fmt = workbook.add_format({"bold": True, "font_size": 12, "font_color": "#1B365D"})
    header_fmt = workbook.add_format(
        {
            "bold": True,
            "font_color": "#FFFFFF",
            "bg_color": "#1B365D",
            "border": 1,
            "align": "center",
            "valign": "vcenter",
            "text_wrap": True,
        }
    )
    cell_fmt = workbook.add_format({"border": 1, "valign": "vcenter"})
    num_fmt = workbook.add_format({"border": 1, "valign": "vcenter", "num_format": "#,##0.00"})
    int_fmt = workbook.add_format({"border": 1, "valign": "vcenter", "num_format": "#,##0"})

    row = start_row
    if title:
        worksheet.write(row, 0, title, title_fmt)
        row += 1

    clean = _clean_df_for_excel(df)
    if clean.empty:
        worksheet.write(row, 0, "No rows available for current selection.", cell_fmt)
        return row + 2

    cols = list(clean.columns)
    for col_idx, col_name in enumerate(cols):
        worksheet.write(row, col_idx, str(col_name), header_fmt)
    worksheet.set_row(row, 24)

    header_row = row
    row += 1

    for _, series in clean.iterrows():
        for col_idx, col_name in enumerate(cols):
            val = series[col_name]
            if pd.isna(val):
                worksheet.write(row, col_idx, "", cell_fmt)
            elif isinstance(val, bool):
                worksheet.write(row, col_idx, "TRUE" if val else "FALSE", cell_fmt)
            elif isinstance(val, int) and not isinstance(val, bool):
                worksheet.write_number(row, col_idx, int(val), int_fmt)
            elif isinstance(val, float):
                worksheet.write_number(row, col_idx, float(val), num_fmt)
            else:
                worksheet.write(row, col_idx, str(val), cell_fmt)
        row += 1

    if apply_autofilter and len(clean) > 0:
        worksheet.autofilter(header_row, 0, row - 1, len(cols) - 1)
    if freeze_header:
        worksheet.freeze_panes(header_row + 1, 0)

    # Widen columns based on header and sample content
    for col_idx, col_name in enumerate(cols):
        max_len = len(str(col_name))
        sample_vals = clean[col_name].head(100).dropna()
        max_len = max(max_len, max((len(str(value)) for value in sample_vals), default=0))
        worksheet.set_column(col_idx, col_idx, min(max(max_len + 3, 12), 48))

    return row + 2


def _build_workbook_to_target(
    target: str | BytesIO,
    df_clean: pd.DataFrame,
    dq_df: pd.DataFrame | None,
    analytics_tables: dict[str, pd.DataFrame],
    collection_log_df: pd.DataFrame | None = None,
) -> None:
    workbook = xlsxwriter.Workbook(target, {"nan_inf_to_errors": True})

    # 1. Summary sheet
    ws_sum = workbook.add_worksheet("Summary")
    kpi_rows = [
        {"Metric": "Total Clean Listings", "Value": int(len(df_clean))},
        {"Metric": "Platforms Covered", "Value": int(df_clean["platform"].nunique()) if not df_clean.empty else 0},
        {"Metric": "Requested Cities (unverified)", "Value": int(df_clean["city"].nunique()) if not df_clean.empty else 0},
        {"Metric": "Requested PIN codes (unverified)", "Value": int(df_clean["pincode"].nunique()) if not df_clean.empty else 0},
        {"Metric": "Distinct source product IDs", "Value": int(df_clean.groupby(["platform", "product_id"]).ngroups) if not df_clean.empty else 0},
        {"Metric": "Unique Brands", "Value": int(df_clean["brand"].nunique()) if not df_clean.empty else 0},
        {
            "Metric": "Avg Price per Litre (INR/L)",
            "Value": round(float(df_clean["price_per_litre"].mean()), 2)
            if not df_clean.empty and df_clean["price_per_litre"].notna().any()
            else None,
        },
        {
            "Metric": "Avg Discount (%)",
            "Value": round(float(df_clean["discount_pct"].mean()), 1)
            if not df_clean.empty and df_clean["discount_pct"].notna().any()
            else None,
        },
        {
            "Metric": "In-Stock Rate (%)",
            "Value": round(float(df_clean["in_stock"].mean() * 100.0), 1) if not df_clean.empty else 0.0,
        },
        {
            "Metric": "Sponsored-marked observations (%)",
            "Value": round(float(df_clean["is_sponsored"].mean() * 100.0), 1) if not df_clean.empty else 0.0,
        },
    ]
    next_r = _write_table_block(
        workbook,
        ws_sum,
        pd.DataFrame(kpi_rows),
        start_row=0,
        title="Executive KPIs",
        freeze_header=True,
    )
    _write_table_block(
        workbook,
        ws_sum,
        analytics_tables.get("insights", pd.DataFrame()),
        start_row=next_r,
        title="Computed Key Insights",
    )

    # 2. Visibility
    ws_vis = workbook.add_worksheet("Visibility")
    r = _write_table_block(
        workbook,
        ws_vis,
        analytics_tables.get("visibility_brands", pd.DataFrame()),
        start_row=0,
        title="Brand Visibility & Slot Share",
        apply_autofilter=True,
        freeze_header=True,
    )
    r = _write_table_block(
        workbook,
        ws_vis,
        analytics_tables.get("top3_dominance", pd.DataFrame()),
        start_row=r,
        title="Top-3 Dominance",
    )
    _write_table_block(
        workbook,
        ws_vis,
        analytics_tables.get("organic_vs_sponsored", pd.DataFrame()),
        start_row=r,
        title="Provisional source positions by sponsorship status",
    )

    # 3. Pricing
    ws_pri = workbook.add_worksheet("Pricing")
    r = _write_table_block(
        workbook,
        ws_pri,
        analytics_tables.get("pricing_brands", pd.DataFrame()),
        start_row=0,
        title="Pricing & Price/L by Brand",
        apply_autofilter=True,
        freeze_header=True,
    )
    r = _write_table_block(
        workbook,
        ws_pri,
        analytics_tables.get("pricing_pack_sizes", pd.DataFrame()),
        start_row=r,
        title="Pricing by Pack Size",
    )
    _write_table_block(
        workbook,
        ws_pri,
        analytics_tables.get("pricing_ladders", pd.DataFrame()),
        start_row=r,
        title="Brand x Pack Size Price Ladders",
    )

    # 4. Assortment
    ws_ass = workbook.add_worksheet("Assortment")
    r = _write_table_block(
        workbook,
        ws_ass,
        analytics_tables.get("assortment_brands", pd.DataFrame()),
        start_row=0,
        title="SKUs & Assortment Breadth by Brand",
        apply_autofilter=True,
        freeze_header=True,
    )
    r = _write_table_block(
        workbook,
        ws_ass,
        analytics_tables.get("assortment_pack_mix", pd.DataFrame()),
        start_row=r,
        title="Pack-Size Mix",
    )
    _write_table_block(
        workbook,
        ws_ass,
        analytics_tables.get("assortment_gaps", pd.DataFrame()),
        start_row=r,
        title="Brand x Variant Coverage & Gaps",
    )

    # 5. Locations
    ws_loc = workbook.add_worksheet("Locations")
    r = _write_table_block(
        workbook,
        ws_loc,
        analytics_tables.get("locations_city", pd.DataFrame()),
        start_row=0,
        title="City-Level Summary",
        apply_autofilter=True,
        freeze_header=True,
    )
    r = _write_table_block(
        workbook,
        ws_loc,
        analytics_tables.get("locations_pincode", pd.DataFrame()),
        start_row=r,
        title="Pincode-Level Summary",
    )
    _write_table_block(
        workbook,
        ws_loc,
        analytics_tables.get("locations_price_variance", pd.DataFrame()),
        start_row=r,
        title="Intra-Platform Price & Stock-Out Variance",
    )

    # 6. Cross-Platform
    ws_cp = workbook.add_worksheet("Cross-Platform")
    r = _write_table_block(
        workbook,
        ws_cp,
        analytics_tables.get("crossplatform_brands", pd.DataFrame()),
        start_row=0,
        title="Blinkit vs Zepto Brand Comparison",
        apply_autofilter=True,
        freeze_header=True,
    )
    r = _write_table_block(
        workbook,
        ws_cp,
        analytics_tables.get("crossplatform_matched_all", pd.DataFrame()),
        start_row=r,
        title="Eligible exact-identity matched price gaps",
    )
    _write_table_block(
        workbook,
        ws_cp,
        analytics_tables.get("crossplatform_matched_city", pd.DataFrame()),
        start_row=r,
        title="Eligible exact-identity matched price gaps (by confirmed location)",
    )

    # 7. Sponsored
    ws_sp = workbook.add_worksheet("Sponsored")
    r = _write_table_block(
        workbook,
        ws_sp,
        analytics_tables.get("sponsored_platform_summary", pd.DataFrame()),
        start_row=0,
        title="Platform Sponsored Summary",
        freeze_header=True,
    )
    r = _write_table_block(
        workbook,
        ws_sp,
        analytics_tables.get("sponsored_brands", pd.DataFrame()),
        start_row=r,
        title="Sponsored Share by Brand & Platform",
    )
    _write_table_block(
        workbook,
        ws_sp,
        analytics_tables.get("sponsored_ad_density", pd.DataFrame()),
        start_row=r,
        title="Ad Density per Search",
    )

    # 8. DQ
    ws_dq = workbook.add_worksheet("DQ")
    r = _write_table_block(
        workbook,
        ws_dq,
        dq_df if dq_df is not None else pd.DataFrame(),
        start_row=0,
        title="Data Quality Validation Report",
        apply_autofilter=True,
        freeze_header=True,
    )
    if collection_log_df is not None:
        _write_table_block(
            workbook,
            ws_dq,
            collection_log_df,
            start_row=r,
            title="Collection Execution Log",
        )

    # 9. Clean Data
    ws_data = workbook.add_worksheet("Clean Data")
    _write_table_block(
        workbook,
        ws_data,
        df_clean,
        start_row=0,
        title=None,
        apply_autofilter=True,
        freeze_header=True,
    )

    for sheet, title, table in [
        ("Observed Placements", "Observed placements and session coverage", "decision_placements"),
        ("Verified Visibility", "Verified session-level top-K visibility", "decision_verified_visibility"),
        ("Source Rank Bands", "Provisional source rank bands", "decision_candidate_ranks"),
        ("Discounts", "Valid observed price and MRP pairs", "decision_discounts"),
        ("Unit Prices", "Unit prices: L and kg are separate", "decision_unit_prices"),
        ("City Brand", "Requested-city and brand observations", "decision_city_brand"),
        ("Opportunities", "Evidence-based commercial opportunities", "commercial_opportunities"),
        ("Product Rankings", "Product source and UI-verified positions", "product_rankings"),
        ("Brand Rank Visibility", "Brand ranking counts and eligible session visibility", "brand_rank_visibility"),
        ("Ranking City", "Provisional rankings by requested city", "ranking_by_city"),
        ("Ranking Platform", "Provisional rankings by platform", "ranking_by_platform"),
        ("Sponsored Rankings", "Positively identified sponsored observations", "sponsored_rankings"),
        ("Ranking Bands", "Provisional source positions by rank band", "ranking_bands"),
        ("Cross Platform Rankings", "Comparable UI-verified rankings", "crossplatform_rankings"),
        ("Ranking Findings", "Evidence-backed ranking findings", "ranking_insights"),
    ]:
        frame = analytics_tables.get(table, pd.DataFrame())
        if not frame.empty:
            ws = workbook.add_worksheet(sheet)
            _write_table_block(workbook, ws, frame, start_row=0, title=title, freeze_header=True)

    workbook.close()


def build_excel_report(
    df_clean: pd.DataFrame,
    dq_df: pd.DataFrame | None,
    analytics_tables: dict[str, pd.DataFrame],
    output_path: Path,
    collection_log_df: pd.DataFrame | None = None,
) -> Path:
    """Write formatted Excel report to output_path."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _build_workbook_to_target(
        target=str(output_path),
        df_clean=df_clean,
        dq_df=dq_df,
        analytics_tables=analytics_tables,
        collection_log_df=collection_log_df,
    )
    return output_path


def build_excel_bytes(
    df_clean: pd.DataFrame,
    dq_df: pd.DataFrame | None,
    analytics_tables: dict[str, pd.DataFrame],
    collection_log_df: pd.DataFrame | None = None,
) -> bytes:
    """Build Excel workbook in memory for Streamlit download."""
    buf = BytesIO()
    _build_workbook_to_target(
        target=buf,
        df_clean=df_clean,
        dq_df=dq_df,
        analytics_tables=analytics_tables,
        collection_log_df=collection_log_df,
    )
    return buf.getvalue()
