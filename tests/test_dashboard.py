"""Smoke-test dashboard pages and the offline import path."""
from pathlib import Path

import pytest
import pandas as pd
from streamlit.testing.v1 import AppTest

from app.data_import import process_upload, read_upload
from app import streamlit_app
from reports.excel_builder import build_excel_bytes
from analytics.run_analyse import compute_all_analytics
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("page", ["explorer(ctx)", "platform_page(ctx, 'blinkit')", "platform_page(ctx, 'zepto')", "comparison(ctx)", "methodology(ctx)"])
def test_dashboard_pages_render(page):
    source = f'''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
ctx = {{"df": load_file(ROOT / "data/processed/listings_clean.csv"), "raw": load_file(ROOT / "data/raw/raw_listings.csv"), "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}}
{page}
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception, [e.message for e in app.exception]


def test_import_raw_csv_uses_etl_and_preserves_units():
    data = b"platform,city,pincode,keyword,scrape_ts,product_id,product_name,brand_raw,pack_size_raw,price\nblinkit,Bengaluru,560034,liquid,2026-11-26T15:15:25Z,123,Surf Excel Liquid Detergent,Surf Excel,5 kg,879\n"
    raw = read_upload(data, "observations.csv", {})
    clean, removed = process_upload(raw, ROOT)
    assert len(clean) == 1 and removed.empty
    assert clean.iloc[0].price_per_kg == 175.8
    assert clean.iloc[0].sponsored_status == "unknown"
    assert not clean.iloc[0].ranking_verified


def test_invalid_upload_rejected():
    with pytest.raises(ValueError, match="missing required fields"):
        read_upload(b"foo,bar\na,b\n", "bad.csv", {})


def test_old_insight_schema_is_recomputed(monkeypatch):
    df = pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "product_id": str})
    monkeypatch.setattr(streamlit_app, "_cached_all_analytics", lambda df, settings: {"insights": pd.DataFrame([{"insight": "old"}])})
    result = streamlit_app.analytics_for_selection(df, {})["insights"]
    assert streamlit_app.FINDING_COLUMNS.issubset(result.columns)
    assert not result.empty


def test_stale_brand_pack_matches_are_recomputed(monkeypatch):
    df = pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "product_id": str})
    legacy = pd.DataFrame([{"brand": "Surf Excel", "city": "Bengaluru", "avg_price_blinkit": 100, "avg_price_zepto": 90, "price_gap_inr": 10}])
    insights = pd.DataFrame(columns=list(streamlit_app.FINDING_COLUMNS))
    monkeypatch.setattr(streamlit_app, "_cached_all_analytics", lambda df, settings: {"insights": insights, "crossplatform_matched_city": legacy})
    tables = streamlit_app.analytics_for_selection(df, {})
    assert tables["crossplatform_matched_city"].empty
    assert "Matched product price difference" not in tables["commercial_opportunities"].opportunity.values


def test_incompatible_insight_schema_does_not_crash():
    app = AppTest.from_string("import pandas as pd\nfrom app.streamlit_app import findings\nfindings(pd.DataFrame([{'insight': 'old'}]))").run()
    assert not app.exception
    assert "Restart Streamlit" in app.warning[0].value


def test_filters_and_reset_update_display():
    app = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=30).run()
    assert not app.exception
    city = next(item for item in app.multiselect if item.label == "Requested city")
    city.select("Delhi").run()
    assert not app.exception
    table = app.dataframe[0].value
    assert set(table["city"]) == {"Delhi"}
    next(button for button in app.button if button.label == "Reset filters").click().run()
    assert not app.exception
    assert len(set(app.dataframe[0].value["city"])) > 1


def test_excel_report_can_be_prepared_for_current_selection():
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
ctx = {"df": load_file(ROOT / "data/processed/listings_clean.csv"), "raw": load_file(ROOT / "data/raw/raw_listings.csv"), "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}
methodology(ctx)
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    next(button for button in app.button if button.label == "Prepare Excel workbook").click().run()
    assert not app.exception, [e.message for e in app.exception]


def test_excel_export_handles_entirely_missing_nullable_columns():
    df = pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "product_id": str}).head(10).copy()
    df["confirmed_pincode"] = pd.Series(pd.NA, index=df.index, dtype="string")
    df["ui_verified_rank"] = float("nan")
    tables = compute_all_analytics(df, load_settings(ROOT / "config/settings.yaml"))
    assert build_excel_bytes(df, None, tables, None).startswith(b"PK")


def test_word_report_can_be_prepared_for_current_selection():
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
ctx = {"df": load_file(ROOT / "data/processed/listings_clean.csv"), "raw": load_file(ROOT / "data/raw/raw_listings.csv"), "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}
methodology(ctx)
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    next(button for button in app.button if button.label == "Prepare Word report").click().run(timeout=30)
    assert not app.exception, [e.message for e in app.exception]


def test_unified_comparison_page_has_no_role_switch():
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
ctx = {"df": load_file(ROOT / "data/processed/listings_clean.csv"), "raw": load_file(ROOT / "data/raw/raw_listings.csv"), "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}
comparison(ctx)
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception
    assert not any(item.label == "Choose a view" for item in app.radio)
    assert any(item.value == "Commercial Opportunities" for item in app.subheader)


def test_overview_shows_platform_breakdown_and_dq_counts():
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
ctx = {"df": load_file(ROOT / "data/processed/listings_clean.csv"), "raw": load_file(ROOT / "data/raw/raw_listings.csv"), "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}
explorer(ctx)
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception, [e.message for e in app.exception]
    metric_map = {m.label: m.value for m in app.metric}
    assert metric_map["Raw observations"] == "684"
    assert metric_map["Processed observations"] == "659"
    assert metric_map["Blinkit processed"] == "98"
    assert metric_map["Zepto processed"] == "561"
    assert "PASS" in metric_map["Data quality checks"]
    assert "0 FAIL" in metric_map["Data quality checks"]


@pytest.mark.parametrize("option_index", list(range(14)))
def test_all_decision_questions_render_without_exception(option_index):
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
df = load_file(ROOT / "data/processed/listings_clean.csv")
tables = analytics_for_selection(df, settings)
decision_analysis(df, tables, "qa")
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception, [e.message for e in app.exception]
    q_box = next(s for s in app.selectbox if s.label == "Choose a business question")
    q_box.set_value(q_box.options[option_index]).run(timeout=30)
    assert not app.exception, [e.message for e in app.exception]


@pytest.mark.parametrize("view_index", list(range(6)))
def test_all_ranking_views_render_without_exception(view_index):
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
df = load_file(ROOT / "data/processed/listings_clean.csv")
tables = analytics_for_selection(df, settings)
ranking_analysis(df, tables, "qa_rank")
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception, [e.message for e in app.exception]
    r_box = next(s for s in app.selectbox if s.label == "Ranking question")
    r_box.set_value(r_box.options[view_index]).run(timeout=30)
    assert not app.exception, [e.message for e in app.exception]


def test_empty_filter_selection_does_not_crash_pages():
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
empty_df = load_file(ROOT / "data/processed/listings_clean.csv").iloc[0:0].copy()
ctx = {"df": empty_df, "raw": load_file(ROOT / "data/raw/raw_listings.csv"), "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}
explorer(ctx)
platform_page(ctx, "blinkit")
platform_page(ctx, "zepto")
comparison(ctx)
methodology(ctx)
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception, [e.message for e in app.exception]


def test_methodology_shows_provenance_dq_and_rate_limit_notes():
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
ctx = {"df": load_file(ROOT / "data/processed/listings_clean.csv"), "raw": load_file(ROOT / "data/raw/raw_listings.csv"), "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}
methodology(ctx)
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception, [e.message for e in app.exception]
    metric_map = {m.label: m.value for m in app.metric}
    assert int(metric_map["DQ checks"]) == 36
    assert int(metric_map["FAIL"]) == 0
    subheaders = [s.value for s in app.subheader]
    assert "Collection provenance & response analysis" in subheaders
    assert "Rate-limit & collection coverage limitations" in subheaders


def test_all_sidebar_filters_and_search_execute_cleanly():
    app = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=30).run()
    assert not app.exception
    plat_box = next(m for m in app.multiselect if m.label == "Platform")
    plat_box.select("blinkit").run(timeout=30)
    assert set(app.dataframe[0].value["platform"]) == {"blinkit"}

    pin_box = next(m for m in app.multiselect if m.label == "Requested PIN code")
    pin_box.select("560034").run(timeout=30)
    assert set(app.dataframe[0].value["pincode"]) == {"560034"}

    brand_box = next(m for m in app.multiselect if m.label == "Brand")
    first_brand = brand_box.options[0]
    brand_box.select(first_brand).run(timeout=30)
    assert set(app.dataframe[0].value["brand"]) == {first_brand}

    search_box = next(t for t in app.text_input if t.label == "Search product or brand")
    search_box.set_value(first_brand).run(timeout=30)
    assert not app.exception
    assert set(app.dataframe[0].value["brand"]) == {first_brand}

    sp_box = next(s for s in app.selectbox if s.label == "Sponsored status")
    sp_box.set_value("Sponsored").run(timeout=30)
    assert not app.exception


def test_data_explorer_columns_price_filter_and_source_labels():
    app = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=30).run()
    assert not app.exception
    metric_map = {m.label: m.value for m in app.metric}
    for required_metric in ("Raw observations", "Processed observations", "Requested cities", "PIN codes", "Unique brands", "Available products", "Blinkit processed", "Zepto processed"):
        assert required_metric in metric_map
    table = app.dataframe[0].value
    for required_col in ("platform", "city", "pincode", "product_id", "product_name", "brand", "price", "mrp", "discount_pct", "rank", "scrape_ts", "capture_source", "raw_json_file", "verification_summary"):
        assert required_col in table.columns
    price_slider = next(s for s in app.slider if s.label == "Selling price range (₹)")
    price_slider.set_range(200.0, 400.0).run(timeout=30)
    assert not app.exception
    filtered = app.dataframe[0].value
    assert not filtered.empty
    assert filtered["price"].between(200.0, 400.0).all()


def test_expanded_blinkit_manual_cities_and_zepto_separation():
    source = '''import pandas as pd
from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
base_df = load_file(ROOT / "data/processed/listings_clean.csv")
sample = base_df[base_df["platform"].eq("blinkit")].head(2).copy().reset_index(drop=True)
sample.loc[0, ["city", "requested_city", "pincode", "requested_pincode", "product_id", "product_name", "price", "mrp", "scrape_ts", "capture_status", "location_verification_status", "rank_verification_status", "raw_json_file"]] = [
    "Chennai", "Chennai", "600017", "600017", "manual-chn-1", "Surf Excel Matic Liquid 1 L", 249.0, 299.0, "2026-11-28T10:00:00Z", "partial", "unverified", "unverified",
    "data/raw_json/blinkit/Chennai/600017/liquid_detergent/20261128T100000Z_0123456789abcdef.json",
]
sample.loc[1, ["city", "requested_city", "pincode", "requested_pincode", "product_id", "product_name", "price", "mrp", "scrape_ts", "capture_status", "location_verification_status", "rank_verification_status", "raw_json_file"]] = [
    "Mumbai", "Mumbai", "400050", "400050", "manual-mum-1", "Ariel Matic Liquid 2 L", 399.0, 460.0, "2026-11-28T10:05:00Z", "partial", "unverified", "unverified",
    "data/raw_json/blinkit/Mumbai/400050/liquid_detergent/20261128T100500Z_fedcba9876543210.json",
]
combined = pd.concat([base_df, sample], ignore_index=True)
raw_df = load_file(ROOT / "data/raw/raw_listings.csv")
ctx = {"df": combined, "raw": raw_df, "dq": load_file(ROOT / "data/processed/dq_report.csv"), "log": load_file(ROOT / "data/processed/collection_log.csv"), "settings": settings, "imported": False}
explorer(ctx)
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception, [e.message for e in app.exception]
    metric_map = {m.label: m.value for m in app.metric}
    assert metric_map["Blinkit processed"] == "100"
    assert metric_map["Zepto processed"] == "561"
    assert "Chennai" in metric_map["Blinkit cities"]
    assert "Mumbai" in metric_map["Blinkit cities"]

    city_box = next(m for m in app.multiselect if m.label == "Requested city")
    city_box.select("Chennai").run(timeout=30)
    plat_box = next(m for m in app.multiselect if m.label == "Platform")
    plat_box.select("blinkit").run(timeout=30)
    table = app.dataframe[0].value
    assert "manual-chn-1" in list(table["product_id"])
    assert table["capture_source"].eq("Manual API capture").all()
    assert "unverified" in table.iloc[0]["verification_summary"].lower()

    blinkit_app = AppTest.from_string(source.replace("explorer(ctx)", "platform_page(ctx, 'blinkit')"), default_timeout=30).run()
    assert not blinkit_app.exception
    blinkit_cities = next(m for m in blinkit_app.multiselect if m.label == "Requested city").options
    assert {"Bengaluru", "Chennai", "Mumbai"}.issubset(set(blinkit_cities))
    price_radio = next(r for r in blinkit_app.radio if r.label == "Price measure")
    assert "Displayed discount (%)" in price_radio.options
    price_radio.set_value("Displayed discount (%)").run(timeout=30)
    assert not blinkit_app.exception

    zepto_app = AppTest.from_string(source.replace("explorer(ctx)", "platform_page(ctx, 'zepto')"), default_timeout=30).run()
    assert not zepto_app.exception
    assert {m.label: m.value for m in zepto_app.metric}["Observations"] == "561"

    comp_app = AppTest.from_string(source.replace("explorer(ctx)", "comparison(ctx)"), default_timeout=30).run()
    assert not comp_app.exception
    city_matrix = next(d.value for d in comp_app.dataframe if "blinkit_observations" in d.value.columns)
    chn_row = city_matrix[city_matrix["city"] == "Chennai"].iloc[0]
    assert int(chn_row["blinkit_observations"]) == 13 and int(chn_row["zepto_observations"]) == 118


def test_blinkit_exported_city_csvs_match_unified_dataset():
    clean_df = pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "product_id": str})
    blinkit_clean = clean_df[clean_df["platform"].eq("blinkit")]
    all_cities_csv = pd.read_csv(ROOT / "data/processed/blinkit/blinkit_all_cities.csv", dtype={"pincode": str, "product_id": str})
    assert len(all_cities_csv) == len(blinkit_clean)
    assert (ROOT / "data/manual_imports/blinkit/import_audit.csv").is_file()
