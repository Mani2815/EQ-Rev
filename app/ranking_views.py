"""Interactive views of shared ranking tables, without inferring missing ranks."""
from __future__ import annotations
import pandas as pd
import plotly.express as px
import streamlit as st

from analytics.ranking import brand_rank_visibility, rank_bands

PALETTE = ["#C2410C", "#475569", "#F97316", "#111827", "#9A3412"]


def _plot(fig, data: pd.DataFrame, note: str) -> None:
    fig.update_layout(template="plotly_white", font_color="#111827", margin=dict(l=12, r=12, t=45, b=12))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption(note)
    with st.expander("Ranking chart data"):
        st.dataframe(data, hide_index=True, width="stretch")


def ranking_analysis(df: pd.DataFrame, tables: dict[str, pd.DataFrame], key: str) -> None:
    st.subheader("Search ranking intelligence")
    products = tables["product_rankings"]
    if products.empty:
        st.info("No ranking observations match this selection.")
        return
    scope = st.selectbox("Source position range", ["All positions", "1–3", "1–5", "1–10", "11–20", "21+"], key=f"rank_scope_{key}")
    rank = products.source_reported_rank
    masks = {"All positions": pd.Series(True, index=products.index), "1–3": rank.between(1, 3), "1–5": rank.between(1, 5), "1–10": rank.between(1, 10), "11–20": rank.between(11, 20), "21+": rank.ge(21)}
    selected = products[masks[scope]].copy()
    for col, cutoff in zip(st.columns(3), (3, 5, 10)):
        col.metric(f"Observed positions 1–{cutoff}", int(selected.source_reported_rank.le(cutoff).sum()))
    st.caption("Counts describe selected product observations with provisional source positions; they are not verified session visibility percentages.")
    options = ["Product positions by session", "Brand rank distribution", "Verified top-N visibility", "Sponsored and unknown positions", "City ranking evidence", "Cross-platform ranking"]
    view = st.selectbox("Ranking question", options, key=f"ranking_view_{key}")
    if view == options[0]:
        sessions = products[SESSION_FIELDS].drop_duplicates().copy()
        sessions["label"] = sessions.astype(str).agg(" · ".join, axis=1)
        chosen = st.selectbox("Capture session", sessions.label.tolist(), key=f"ranking_session_{key}")
        row = sessions[sessions.label.eq(chosen)].iloc[0]
        mask = pd.Series(True, index=selected.index)
        for field in SESSION_FIELDS: mask &= selected[field].eq(row[field])
        subset = selected[mask].sort_values("source_reported_rank", na_position="last")
        top = subset[subset.source_reported_rank.le(10)]
        st.caption(f"First-ten source positions observed: {len(top)} rows. The table is not renumbered; missing positions and filtered-out products are not filled. Sponsored, organic and unknown are labelled explicitly.")
        if top.empty:
            st.info("No observed positions 1–10 for this session and range. Missing ranks may still be present in the full dataset.")
        else:
            st.dataframe(top[["source_reported_rank", "ui_verified_rank", "rank_verification_status", "product_name", "brand", "sponsored_status", "duplicate_source_position", "capture_status"]], hide_index=True, width="stretch")
        missing = subset.source_reported_rank.isna().sum()
        st.caption(f"{int(missing)} rows in the selected session have no valid source position. UI verification and complete pagination must be independently evidenced.")
    elif view == options[1]:
        data = rank_bands(selected)
        if data.empty: st.info("No valid source positions are available in this range."); return
        fig = px.bar(data, x="observations", y="brand", color="rank_band", barmode="stack", orientation="h", facet_col="platform", hover_data=["keyword"], color_discrete_sequence=PALETTE, labels={"observations": "Observed placements", "brand": "Brand", "rank_band": "Source position"})
        _plot(fig, data, f"{int(data.observations.sum())} observed product placements across the selected range. Positions are provisional; incomplete sessions and filtering prevent confirmed top-N rates.")
    elif view == options[2]:
        # Use all selected brands and ranges only when the full set of required
        # positions survives filtering; the shared engine enforces this.
        data = brand_rank_visibility(selected)
        frames = []
        for k in (3, 5, 10):
            subset = data[data[f"eligible_sessions_top{k}"].gt(0)].copy()
            if not subset.empty:
                frames.append(pd.DataFrame({"platform": subset.platform, "keyword": subset.keyword, "brand": subset.brand, "top_n": f"Top {k}", "visibility_pct": subset[f"visibility_top{k}_pct"], "sessions_with_brand": subset[f"sessions_with_brand_top{k}"], "eligible_sessions": subset[f"eligible_sessions_top{k}"]}))
        if not frames:
            st.info("Insufficient evidence: no complete sessions contain every required independently UI-verified position. Source positions remain available as provisional observations.")
            return
        data = pd.concat(frames, ignore_index=True)
        fig = px.bar(data, x="visibility_pct", y="brand", color="top_n", barmode="group", orientation="h", facet_col="platform", hover_data=["keyword", "sessions_with_brand", "eligible_sessions"], color_discrete_sequence=PALETTE, labels={"visibility_pct": "Eligible sessions with brand (%)", "brand": "Brand"})
        _plot(fig, data, "Verified session-level visibility uses only complete sessions with unique, independently verified positions covering the full top-N band. Filtering can make a session ineligible.")
    elif view == options[3]:
        subset = selected[selected.source_reported_rank.notna()].copy()
        if subset.empty: st.info("No source positions are available in this selection."); return
        subset = subset.head(200)
        fig = px.scatter(subset, x="source_reported_rank", y="brand", color="sponsored_status", symbol="sponsored_status", hover_data=["product_name", "platform", "city", "keyword", "capture_status", "rank_verification_status"], color_discrete_map={"sponsored": "#C2410C", "organic": "#475569", "unknown": "#9A3412"}, labels={"source_reported_rank": "Source position (provisional)", "brand": "Brand", "sponsored_status": "Status"})
        _plot(fig, subset, f"Showing {len(subset)} observations (maximum 200). Sponsored, confirmed organic and unknown are distinct; position is not proof that sponsorship caused a rank.")
    elif view == options[4]:
        source = df.reset_index(drop=True)
        required = {"location_verification_status", "confirmed_pincode"}
        if not required.issubset(source.columns):
            st.info("Insufficient evidence: independently verified delivery locations are required for city ranking comparisons."); return
        valid = source.location_verification_status.eq("verified") & source.confirmed_pincode.notna() & source.confirmed_pincode.astype(str).str.strip().ne("")
        complete = products.groupby(SESSION_FIELDS, dropna=False).capture_status.transform(lambda s: s.eq("complete").all())
        candidate = products[valid.to_numpy() & products.ui_verified_rank.notna().to_numpy() & ~products.duplicate_verified_position.to_numpy() & complete.to_numpy()].copy()
        if candidate.city.nunique() < 2:
            st.info("Insufficient evidence: at least two confirmed cities with independently verified ranks from complete sessions are required."); return
        data = candidate.groupby(["platform", "city", "brand"], as_index=False).agg(average_verified_rank=("ui_verified_rank", "mean"), observations=("ui_verified_rank", "size"))
        platform = st.selectbox("Platform for verified city ranks", sorted(data.platform.unique()), key=f"rank_city_platform_{key}")
        data = data[data.platform.eq(platform)]
        if data.city.nunique() < 2: st.info("This platform has fewer than two confirmed cities with verified rankings."); return
        matrix = data.pivot(index="city", columns="brand", values="average_verified_rank").reindex(["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai"])
        fig = px.imshow(matrix, color_continuous_scale=["#FFF7ED", "#C2410C"], aspect="auto", labels={"x": "Brand", "y": "Confirmed city", "color": "Average rank"})
        _plot(fig, data, "Blank cells mean no eligible observations, not zero visibility. Averages describe verified positions in the selected sessions only.")
    else:
        matched = tables["crossplatform_rankings"]
        if matched.empty:
            st.info("Not comparable: matching products need complete sessions, independently verified ranks, the same confirmed delivery PIN and keyword, and capture times within 60 minutes on the same UTC day.")
            return
        fig = px.bar(matched, x="rank_difference", y="product_identity", orientation="h", color_discrete_sequence=["#C2410C"], hover_data=["city", "confirmed_pincode", "keyword", "blinkit_ui_rank", "zepto_ui_rank", "blinkit_capture_time", "zepto_capture_time"], labels={"rank_difference": "Blinkit rank minus Zepto rank", "product_identity": "Matched product"})
        _plot(fig, matched, "Lower rank numbers are more prominent. Comparisons use exact product identity and same confirmed location/keyword within 60 minutes; rank differences do not establish cause or sales impact.")


SESSION_FIELDS = ["platform", "city", "pincode", "keyword", "scrape_ts"]
