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
