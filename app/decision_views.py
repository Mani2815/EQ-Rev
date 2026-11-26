"""Interactive, evidence-labelled analysis views over shared analytics tables."""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

ORANGE = "#C2410C"
PALETTE = ["#C2410C", "#475569", "#F97316", "#111827"]


def _chart(fig, data: pd.DataFrame, description: str, significance: str, action: str, limitation: str) -> None:
    fig.update_layout(template="plotly_white", font_color="#111827", margin=dict(l=12, r=12, t=40, b=12), legend_title_text="")
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.markdown(f"**What the chart shows:** {description}  \n**Why it matters:** {significance}  \n**Recommended next step:** {action}  \n**Limitation:** {limitation}")
    with st.expander("View chart data"):
        st.dataframe(data, hide_index=True, width="stretch")


def decision_analysis(df: pd.DataFrame, tables: dict[str, pd.DataFrame], key: str) -> None:
    """A compact chart selector; all numeric inputs are shared exported tables."""
    options = ["Brand placement leaderboard", "Verified top-three / top-ten", "Source rank distribution", "Price distribution", "Brand price positioning", "Displayed discounts", "Unit pricing", "Sponsored by brand", "Sponsored positions", "Assortment breadth", "City and brand coverage", "Matched-SKU price gaps", "Competitive positioning", "City-level matched product prices"]
    selected = st.selectbox("Choose a business question", options, key=f"analysis_{key}")
    placements = tables["decision_placements"]
    if selected == options[0]:
        data = placements.sort_values("placements", ascending=False).head(20).sort_values("placements")
        if data.empty: st.info("Insufficient Evidence: no brand placements for this selection."); return
        top = data.sort_values("placements", ascending=False).iloc[0]
        fig = px.bar(data, x="placements", y="brand", color="platform", orientation="h", barmode="group", color_discrete_sequence=PALETTE, hover_data=["placement_share_pct", "sessions", "session_coverage_pct", "rank_status"], labels={"placements": "Observed placements", "brand": "Brand"})
        _chart(fig, data, f"{top.brand} on {top.platform.title()} has {int(top.placements)} captured placements ({top.placement_share_pct:.1f}% of that platform's selected observations).", "Placement concentration can guide a listing review.", "Inspect the leading brand's captured listings and session coverage.", "Observed placements are not market share; filters alter denominators and platform coverage differs.")
    elif selected == options[1]:
        data = tables["decision_verified_visibility"]
        if data.empty: st.info("Insufficient Evidence: no complete sessions with independently verified positions 1–3 or 1–10. Source ranks alone do not establish this metric."); return
        fig = px.bar(data, x="visibility_pct", y="brand", color="top_k", barmode="group", orientation="h", hover_data=["platform", "sessions_with_brand", "eligible_sessions"], color_discrete_sequence=PALETTE, labels={"visibility_pct": "Eligible sessions with brand (%)", "brand": "Brand"})
        _chart(fig, data, f"The table contains {len(data):,} brand and top-K results from verified complete sessions.", "Session-level visibility helps investigate persistent placement patterns.", "Review the numerator and denominator for the relevant platform.", "A filtered selection may exclude positions needed to verify session coverage.")
    elif selected == options[2]:
        data = tables["decision_candidate_ranks"]
        if data.empty: st.info("Insufficient Evidence: no source-reported positions are available."); return
        fig = px.bar(data, x="placements", y="brand", color="rank_band", barmode="stack", orientation="h", facet_col="platform", color_discrete_sequence=PALETTE, labels={"placements": "Observed placements", "brand": "Brand", "rank_band": "Source position"})
        _chart(fig, data, f"{int(data.placements.sum()):,} observations have a source position in the selected rank bands.", "Rank bands help identify where captured listings appeared.", "Inspect product positions and obtain independent UI verification.", "Provisional: incomplete sessions and unverified source ranks cannot support confirmed top-K rates.")
    elif selected == options[3]:
        data = tables["decision_price_observations"]
        if data.empty: st.info("Insufficient Evidence: no valid selling prices."); return
        medians = data.groupby("platform").price.agg(["median", "count"]).reset_index()
        fig = px.box(data, x="platform", y="price", points=False, color="platform", color_discrete_sequence=PALETTE, labels={"price": "Selling price (₹)", "platform": "Platform"})
        _chart(fig, medians, "; ".join(f"{r.platform.title()}: median ₹{r['median']:.2f} (n={int(r['count'])})" for _, r in medians.iterrows()), "Distributions describe the captured price range.", "Filter to comparable packs before investigating individual prices.", "Different product mixes and unverified locations make platform-level price performance Not Comparable.")
    elif selected == options[4]:
        data = tables["decision_price_observations"].head(500)
        if data.empty: st.info("Insufficient Evidence: no valid selling prices."); return
        fig = px.scatter(data, x="price", y="brand", color="platform", symbol="platform", hover_data=["product_name", "pack_size_raw", "city"], color_discrete_sequence=PALETTE, labels={"price": "Selling price (₹)", "brand": "Brand"})
        _chart(fig, data, f"The plot displays {len(data):,} captured products, capped at 500 observations.", "Price positions identify products worth reviewing by pack.", "Compare similar pack sizes and product lines before acting.", "No sales-volume data is used; price alone does not establish competitive value.")
    elif selected == options[5]:
        data = tables["decision_discounts"].head(20).copy()
        if data.empty: st.info("Insufficient Evidence: no valid price and MRP pairs."); return
        data["label"] = data.product_name.astype(str) + " · " + data.platform.astype(str)
        fig = px.bar(data.sort_values("discount_pct"), x="discount_pct", y="label", orientation="h", hover_data=["price", "mrp", "discount_amount", "city"], color_discrete_sequence=[ORANGE], labels={"discount_pct": "Displayed discount (%)", "label": "Product"})
        _chart(fig, data, f"The largest displayed discount in the selection is {data.discount_pct.max():.1f}% across {len(data)} displayed observations.", "Discount depth can flag products for price review.", "Check the listed MRP and selling price for the product.", "Displayed discounts do not measure promotional effectiveness or sales.")
    elif selected == options[6]:
        unit = st.radio("Unit", ["L", "kg"], horizontal=True, key=f"unit_{key}")
        data = tables["decision_unit_prices"]; data = data[data.standard_unit.eq(unit)].head(20).copy()
        if data.empty: st.info(f"Insufficient Evidence: no valid ₹/{unit} observations."); return
        data["label"] = data.product_name.astype(str) + " · " + data.platform.astype(str)
        fig = px.bar(data.sort_values("unit_price", ascending=False), x="unit_price", y="label", orientation="h", hover_data=["pack_size_raw", "price", "city"], color_discrete_sequence=[ORANGE], labels={"unit_price": f"Unit price (₹/{unit})", "label": "Product"})
        _chart(fig, data, f"The lowest displayed unit price is ₹{data.unit_price.min():.2f}/{unit} among {len(data)} selected observations.", "Normalisation helps compare pack-level pricing within one measurement dimension.", "Inspect comparable product lines and pack quantities.", "Volume and weight are separate; unlike variants and unverified locations remain non-comparable.")
    elif selected == options[7]:
        data = tables["decision_sponsored"]
        if data.empty: st.info("Insufficient Evidence: no sponsorship records."); return
        fig = px.bar(data, x="placements", y="brand", color="sponsored_status", barmode="stack", orientation="h", facet_col="platform", color_discrete_map={"sponsored": ORANGE, "organic": "#475569", "unknown": "#D1D5DB"}, labels={"placements": "Observed placements", "brand": "Brand", "sponsored_status": "Status"})
        n = int(data.loc[data.sponsored_status.eq("sponsored"), "placements"].sum())
        _chart(fig, data, f"{n} placements have positive sponsored markers in this selection.", "Observed sponsorship can guide a retail media review.", "Inspect the marked listings alongside campaign information.", "Unknown metadata is not organic; spending, sales and advertising ROI are unavailable.")
    elif selected == options[8]:
        data = df[pd.to_numeric(df['rank'], errors="coerce").gt(0)].head(200).copy()
        if data.empty: st.info("Insufficient Evidence: no source positions are available."); return
        data["sponsored_status"] = data.sponsored_status.fillna("unknown")
        fig = px.scatter(data, x="rank", y="brand", color="sponsored_status", symbol="sponsored_status", hover_data=["product_name", "pack_size_raw", "price", "city", "platform"], color_discrete_map={"sponsored": ORANGE, "organic": "#475569", "unknown": "#9A3412"}, labels={"rank": "Source position (provisional)", "brand": "Brand"})
        _chart(fig, data, f"{len(data):,} source-position observations are shown, capped at 200.", "The plot identifies where marked placements appeared in captured responses.", "Review sponsored product details and independently validate UI order.", "Position is provisional; association does not establish that sponsorship caused a ranking.")
    elif selected == options[9]:
        data = tables["decision_assortment_breadth"].sort_values("observed_products", ascending=False).head(20).sort_values("observed_products")
        if data.empty: st.info("Insufficient Evidence: no product identifiers."); return
        top = data.sort_values("observed_products", ascending=False).iloc[0]
        fig = px.bar(data, x="observed_products", y="brand", color="platform", barmode="group", orientation="h", color_discrete_sequence=PALETTE, labels={"observed_products": "Distinct source product IDs", "brand": "Brand"})
        _chart(fig, data, f"{top.brand} on {top.platform.title()} has {int(top.observed_products)} distinct observed product identifiers.", "Breadth indicates the range represented in the captured results.", "Check listing and catalogue coverage with the platform before acting.", "Identifiers are platform-specific; unobserved products may still be available.")
    elif selected == options[10]:
        platform = st.selectbox("Platform for city coverage", sorted(df.platform.unique()), key=f"city_platform_{key}")
        data = tables["decision_city_brand_verified"]; data = data[data.platform.eq(platform)]
        if data.city.nunique() < 2: st.info("Insufficient Evidence: comparing brand representation across cities requires observations from at least two independently confirmed delivery cities."); return
        top = data.groupby("brand").placements.sum().nlargest(10).index
        heat = data[data.brand.isin(top)].pivot(index="city", columns="brand", values="placements").reindex(["Bengaluru", "Chennai", "Mumbai", "Hyderabad", "Delhi"])
        # Missing city/platform combinations remain NaN; missing brands in observed
        # cities are zero observed placements in these captured results.
        observed_cities = set(data.city)
        for city in observed_cities:
            if city in heat.index: heat.loc[city] = heat.loc[city].fillna(0)
        fig = px.imshow(heat, color_continuous_scale=["#FFF7ED", "#C2410C"], labels={"x": "Brand", "y": "Requested city", "color": "Placements"}, aspect="auto")
        _chart(fig, data, f"{platform.title()} has observations associated with {len(observed_cities)} confirmed cities in the selection.", "Coverage helps locate evidence gaps before making comparisons.", "Use the supporting counts to target further permitted verification.", "Blank cells mean no captured city/platform data; captures may remain incomplete.")
    elif selected == options[11]:
        data = tables["crossplatform_matched_city"]
        if data.empty: st.info("Not Comparable: no exact matching products with confirmed location, compatible date and valid prices."); return
        fig = px.bar(data, x="price_gap_inr", y="product_identity", orientation="h", color="cheaper_platform", hover_data=["city", "confirmed_pincode", "avg_price_blinkit", "avg_price_zepto", "price_gap_pct"], color_discrete_sequence=PALETTE, labels={"price_gap_inr": "Blinkit minus Zepto (₹)", "product_identity": "Matched product"})
        _chart(fig, data, f"{len(data)} comparable product observations are available.", "A matched price gap may warrant an account review.", "Verify current prices and commercial terms for the exact product.", "Point-in-time evidence does not establish sales, margin or future pricing.")
    elif selected == options[12]:
        data = tables["decision_position_matrix"]
        if data.empty: st.info("Insufficient Evidence: a competitive position matrix requires a complete, independently verified top-ten session, confirmed location and comparable unit prices."); return
        session = st.selectbox("Verified search session", sorted(data.session.unique()), key=f"matrix_session_{key}")
        available = data[data.session.eq(session)]
        unit = st.selectbox("Unit", sorted(available.standard_unit.unique()), key=f"matrix_unit_{key}")
        data = available[available.standard_unit.eq(unit)]
        fig = px.scatter(data, x="median_verified_rank", y="median_unit_price", size="observed_products", text="brand", hover_data=["observed_products"], color_discrete_sequence=[ORANGE], labels={"median_verified_rank": "Median verified UI rank", "median_unit_price": f"Median price (₹/{unit})", "observed_products": "Observed product IDs"})
        _chart(fig, data, f"{len(data)} brands have eligible rank and ₹/{unit} price observations in this verified session.", "The matrix supports an exploratory review of placement and unit-price positioning.", "Inspect matched product types and pack sizes within the session.", "Different variants can still differ; the matrix is not market share or a causal result.")
    else:
        data = tables["decision_city_prices"]
        if data.empty: st.info("Not Comparable: no same-platform product and date has price observations across two confirmed cities."); return
        products = data.assign(label=data.platform + " · " + data.product_name + " · " + data.pack_size_label + " · " + data.capture_date.astype(str))
        chosen = st.selectbox("Comparable product and capture date", sorted(products.label.unique()), key=f"city_product_{key}")
        data = products[products.label.eq(chosen)]
        fig = px.bar(data, x="city", y="median_price", text="observations", color_discrete_sequence=[ORANGE], labels={"city": "Confirmed city", "median_price": "Median selling price (₹)", "observations": "Observations"})
        _chart(fig, data, f"This product has eligible price observations in {data.city.nunique()} confirmed cities on the same capture date.", "Location-specific differences may warrant an account review.", "Check current prices and commercial terms in each confirmed location.", "Price is a point-in-time observation; PIN-level differences and sales effects remain possible.")
