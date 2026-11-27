"""Ranking evidence regressions using local saved responses and small fixtures."""
import csv
import json
import logging
import shutil
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from analytics.ranking import compute_ranking_tables, product_rankings
from analytics.run_analyse import compute_all_analytics
from etl.parse_raw import _extract_blinkit_rows, _extract_zepto_rows
from etl.clean import clean_listings
from etl.process import run_process
from etl.parse_raw import RAW_LISTINGS_COLUMNS
from etl.verification import attach_reviewed_evidence
from etl.relevance import filter_relevant_detergents
from reports.excel_builder import build_excel_bytes
from reports.word_builder import build_word_bytes
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def row(platform="blinkit", rank=1, brand="A", timestamp="2026-11-26T12:00:00Z", **changes):
    values = dict(platform=platform, city="Bengaluru", pincode="560034", keyword="liquid detergent", scrape_ts=timestamp,
                  product_id=f"{platform}-{rank}", product_name="A Liquid Detergent", brand=brand, rank=rank,
                  source_reported_rank=rank, ui_verified_rank=rank, ranking_verified=True, capture_status="complete",
                  sponsored_status="unknown", location_verification_status="verified", confirmed_pincode="560034",
                  pack_size_parsed=True, standard_unit="L", total_quantity=1.0, variant="general", raw_json_file="source.json")
    values.update(changes)
    return values


def test_saved_blinkit_and_zepto_positions_match_source_fields():
    blinkit = next((ROOT / "data/raw_json/blinkit/Bengaluru/560034/liquid_detergent").glob("*_p00.json"), None)
    zepto = next((ROOT / "data/raw_json/zepto/Bengaluru/560034/liquid_detergent").glob("*_p00.json"), None)
    if blinkit is None or zepto is None:
        pytest.skip("Saved raw JSON captures are excluded from clean Git clones.")
    b = json.loads(blinkit.read_text())
    card = next(x for x in b["response"]["snippets"] if x.get("widget_type") == "product_card_snippet_type_2")
    extracted = _extract_blinkit_rows(b, {"raw_json_file": str(blinkit)}, logging.getLogger("test"))
    assert extracted[0]["rank"] == int(card["tracking"]["common_attributes"]["product_position"])
    z = json.loads(zepto.read_text())
    grid = next(x for x in z["layout"] if x.get("widgetId") == "PRODUCT_GRID")
    item = grid["data"]["resolver"]["data"]["items"][0]
    extracted = _extract_zepto_rows(z, {"raw_json_file": str(zepto)}, logging.getLogger("test"))
    assert extracted[0]["rank"] == int(item["position"]) + 1


def test_source_position_extraction_converts_zepto_zero_based_to_one_based():
    b = {"is_success": True, "response": {"snippets": [{"widget_type": "product_card_snippet_type_2", "data": {"identity": {"id": "1"}, "name": {"text": "Liquid"}}, "tracking": {"common_attributes": {"product_position": 3}}}]}}
    z = {"currentPage": 0, "layout": [{"widgetId": "PRODUCT_GRID", "data": {"resolver": {"data": {"items": [{"position": 0, "productResponse": {"product": {"id": "x", "name": "Liquid"}}}]}}}}]}
    assert _extract_blinkit_rows(b, {"raw_json_file": "b.json"}, logging.getLogger("test"))[0]["rank"] == 3
    assert _extract_zepto_rows(z, {"raw_json_file": "z.json"}, logging.getLogger("test"))[0]["rank"] == 1


def test_missing_positions_are_preserved_without_invention():
    b = {"is_success": True, "response": {"snippets": [{"widget_type": "product_card_snippet_type_2", "data": {"identity": {"id": "1"}, "name": {"text": "Liquid"}}, "tracking": {"common_attributes": {}}}]}}
    rows = _extract_blinkit_rows(b, {"raw_json_file": "x"}, logging.getLogger("test"))
    assert len(rows) == 1 and rows[0]["rank"] is None


def test_ui_rank_assertions_require_a_local_evidence_file(tmp_path):
    evidence = tmp_path / "verified-ui.txt"; evidence.write_text("Reviewed UI evidence", encoding="utf-8")
    raw = pd.DataFrame([dict(row(rank=3), brand_raw="A", pack_size_raw="1 L", price=100, mrp=120, in_stock=True, is_sponsored=False, ui_rank_evidence="verified-ui.txt")])
    validated = clean_listings(raw, project_root=tmp_path)
    assert validated.iloc[0].ranking_verified and validated.iloc[0].ui_verified_rank == 3
    raw["ui_rank_evidence"] = "missing.png"
    invalid = clean_listings(raw, project_root=tmp_path)
    assert not invalid.iloc[0].ranking_verified and pd.isna(invalid.iloc[0].ui_verified_rank)


def test_reviewed_sidecars_attach_rank_location_and_completeness(tmp_path):
    folder = tmp_path / "data/verification"; folder.mkdir(parents=True)
    (folder / "evidence.txt").write_text("User-reviewed evidence", encoding="utf-8")
    df = pd.DataFrame([row(rank=i, ranking_verified=False, ui_verified_rank=None, capture_status="partial", location_verification_status="unverified", confirmed_pincode=None) for i in range(1, 4)])
    session = {key: df.iloc[0][key] for key in ("platform", "city", "pincode", "keyword", "scrape_ts")}
    evidence = "data/verification/evidence.txt"
    rank_rows = [dict(session, product_id=f"blinkit-{i}", rank=i, ui_verified_rank=i, ranking_verified="true", ui_rank_evidence=evidence) for i in range(1, 4)]
    pd.DataFrame(rank_rows).to_csv(folder / "ui_rank_verifications.csv", index=False)
    pd.DataFrame([dict(session, completeness_verified="true", pagination_evidence=evidence)]).to_csv(folder / "session_completeness.csv", index=False)
    pd.DataFrame([dict(session, location_verified="true", confirmed_city="Bengaluru", confirmed_pincode="560034", location_evidence=evidence)]).to_csv(folder / "location_verifications.csv", index=False)
    out = attach_reviewed_evidence(df, tmp_path)
    assert out.ranking_verified.all() and out.capture_status.eq("complete").all()
    assert out.location_verification_status.eq("verified").all()
    assert compute_ranking_tables(out)["brand_rank_visibility"].iloc[0].visibility_top3_pct == 100
    # A log entry showing a block is never upgraded to complete by a sidecar.
    log = pd.DataFrame([dict(session, status="blocked")])
    with pytest.raises(ValueError, match="blocked or failed"):
        attach_reviewed_evidence(df, tmp_path, log)


def test_reviewed_evidence_rejects_wrong_location_or_missing_file(tmp_path):
    folder = tmp_path / "data/verification"; folder.mkdir(parents=True)
    df = pd.DataFrame([row(rank=1)])
    session = {key: df.iloc[0][key] for key in ("platform", "city", "pincode", "keyword", "scrape_ts")}
    pd.DataFrame([dict(session, product_id="blinkit-1", rank=1, ui_verified_rank=1, ranking_verified="true", ui_rank_evidence="missing.png")]).to_csv(folder / "ui_rank_verifications.csv", index=False)
    with pytest.raises(ValueError, match="project-local evidence"):
        attach_reviewed_evidence(df, tmp_path)


def test_offline_process_retains_reviewed_sidecar_evidence(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config/brand_map.yaml", tmp_path / "config/brand_map.yaml")
    raw_dir = tmp_path / "data/raw"; raw_dir.mkdir(parents=True)
    source = [dict(row(rank=i), brand_raw="A", pack_size_raw="1 L", price=100, mrp=120, in_stock=True, is_sponsored=False) for i in range(1, 4)]
    pd.DataFrame(source)[RAW_LISTINGS_COLUMNS].to_csv(raw_dir / "raw_listings.csv", index=False)
    folder = tmp_path / "data/verification"; folder.mkdir()
    (folder / "review.txt").write_text("Reviewed evidence", encoding="utf-8")
    evidence = "data/verification/review.txt"
    session = {key: source[0][key] for key in ("platform", "city", "pincode", "keyword", "scrape_ts")}
    pd.DataFrame([dict(session, product_id=f"blinkit-{i}", rank=i, ui_verified_rank=i, ranking_verified="true", ui_rank_evidence=evidence) for i in range(1, 4)]).to_csv(folder / "ui_rank_verifications.csv", index=False)
    pd.DataFrame([dict(session, completeness_verified="true", pagination_evidence=evidence)]).to_csv(folder / "session_completeness.csv", index=False)
    processed = run_process({}, tmp_path)
    assert processed.ranking_verified.all() and processed.capture_status.eq("complete").all()
    assert compute_ranking_tables(processed)["brand_rank_visibility"].iloc[0].visibility_top3_pct == 100
    z = {"currentPage": 0, "layout": [{"widgetId": "PRODUCT_GRID", "data": {"resolver": {"data": {"items": [{"productResponse": {"product": {"name": "Liquid", "id": "x"}}}]}}}}]}
    rows = _extract_zepto_rows(z, {"raw_json_file": "x"}, logging.getLogger("test"))
    assert len(rows) == 1 and rows[0]["rank"] is None


def test_non_liquid_early_result_does_not_renumber_or_verify_coverage():
    df = pd.DataFrame([row(rank=1, product_name="Detergent pods", pack_size_raw="17 pcs"), row(rank=2, product_name="Liquid detergent", pack_size_raw="1 L"), row(rank=3, product_name="Liquid detergent", pack_size_raw="1 L")])
    kept, _ = filter_relevant_detergents(df)
    result = compute_ranking_tables(kept)
    assert result["product_rankings"].source_reported_rank.tolist() == [2, 3]
    assert result["brand_rank_visibility"].iloc[0].eligible_sessions_top3 == 0
    assert pd.isna(result["brand_rank_visibility"].iloc[0].visibility_top3_pct)


def test_confirmed_top_n_uses_complete_unique_positions_and_session_denominators():
    first = [row(rank=i, brand="A" if i in (1, 4) else "B", timestamp="2026-11-26T12:00:00Z") for i in range(1, 6)]
    second = [row(rank=i, brand="B", timestamp="2026-11-26T13:00:00Z") for i in range(1, 6)]
    partial = [row(rank=i, brand="A", timestamp="2026-11-26T14:00:00Z", capture_status="partial") for i in range(1, 6)]
    df = pd.DataFrame(first + second + partial)
    vis = compute_ranking_tables(df)["brand_rank_visibility"]
    a = vis[vis.brand.eq("A")].iloc[0]
    assert a.eligible_sessions_top3 == 2 and a.sessions_with_brand_top3 == 1 and a.visibility_top3_pct == 50
    assert a.eligible_sessions_top5 == 2 and a.visibility_top5_pct == 50
    assert a.eligible_sessions_top10 == 0 and pd.isna(a.visibility_top10_pct)
    duplicate = pd.concat([df, pd.DataFrame([row(rank=1, product_id="duplicate", brand="B")])], ignore_index=True)
    products = product_rankings(duplicate)
    assert products.duplicate_verified_position.sum() == 2
    assert compute_ranking_tables(duplicate)["brand_rank_visibility"].query("brand == 'A'").iloc[0].eligible_sessions_top3 == 1


def test_crossplatform_rank_requires_verified_same_location_keyword_and_time():
    df = pd.DataFrame([row(platform="blinkit", rank=2), row(platform="zepto", rank=5, timestamp="2026-11-26T12:20:00Z")])
    result = compute_ranking_tables(df)["crossplatform_rankings"]
    assert len(result) == 1 and result.iloc[0].rank_difference == -3
    for field, value in [("confirmed_pincode", "110001"), ("city", "Delhi"), ("keyword", "other"), ("scrape_ts", "2026-11-26T14:00:00Z"), ("capture_status", "partial"), ("ranking_verified", False), ("variant", None), ("total_quantity", 0), ("brand", "Unmapped")]:
        bad = df.copy(); bad.loc[bad.platform.eq("zepto"), field] = value
        assert compute_ranking_tables(bad)["crossplatform_rankings"].empty


def test_sponsored_unknown_and_missing_ranks_are_distinct():
    df = pd.DataFrame([row(rank=1, sponsored_status="sponsored"), row(rank=2, sponsored_status="unknown"), row(rank=None, product_id="missing", ui_verified_rank=None, ranking_verified=False, sponsored_status="organic")])
    result = compute_ranking_tables(df)
    assert len(result["sponsored_rankings"]) == 1
    assert set(result["product_rankings"].sponsored_status) == {"sponsored", "unknown", "organic"}
    assert result["product_rankings"].source_reported_rank.isna().sum() == 1
    missing_only = compute_ranking_tables(df[df.product_id.eq("missing")])["brand_rank_visibility"].iloc[0]
    assert pd.isna(missing_only.observed_top3) and pd.isna(missing_only.candidate_average_rank)


def test_verified_same_product_city_ranking_requires_two_confirmed_cities():
    df = pd.DataFrame([row(rank=2, product_id="same"), row(rank=5, product_id="same", city="Delhi", pincode="110001", confirmed_pincode="110001", timestamp="2026-11-26T12:20:00Z")])
    result = compute_ranking_tables(df)
    assert len(result["verified_city_rankings"]) == 2
    assert result["ranking_insights"].category.eq("City ranking").any()
    df.loc[df.city.eq("Delhi"), "location_verification_status"] = "unverified"
    assert compute_ranking_tables(df)["verified_city_rankings"].empty


def test_low_visibility_value_pack_requires_verified_complete_top_ten():
    rows = [row(rank=i, brand="B" if i == 11 else "A", price_per_litre=100.0 if i == 11 else 200.0) for i in range(1, 12)]
    df = pd.DataFrame(rows)
    result = compute_ranking_tables(df)
    assert len(result["low_visibility_value_packs"]) == 1
    assert result["ranking_insights"].category.eq("Unit price and ranking").any()
    df.loc[df['rank'].eq(2), "ranking_verified"] = False
    assert compute_ranking_tables(df)["low_visibility_value_packs"].empty


@pytest.mark.parametrize("view", ["Product positions by session", "Brand rank distribution", "Verified top-N visibility", "Sponsored and unknown positions", "City ranking evidence", "Cross-platform ranking"])
def test_ranking_views_render_and_unsupported_states_are_safe(view):
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
df = load_file(ROOT / "data/processed/listings_clean.csv")
ranking_analysis(df, analytics_for_selection(df, settings), "test")
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    next(x for x in app.selectbox if x.label == "Ranking question").set_value(view).run()
    assert not app.exception, [e.message for e in app.exception]
    if view in {"Verified top-N visibility", "City ranking evidence", "Cross-platform ranking"}:
        assert app.info


@pytest.mark.parametrize("view", ["Verified top-N visibility", "City ranking evidence"])
def test_ranking_views_render_when_verified_evidence_is_available(view):
    source = '''import pandas as pd
from tests.test_ranking_intelligence import row
from analytics.ranking import compute_ranking_tables
from app.ranking_views import ranking_analysis
first = [row(rank=i) for i in range(1, 4)]
second = [row(rank=i, city="Delhi", pincode="110001", confirmed_pincode="110001", timestamp="2026-11-26T12:20:00Z") for i in range(1, 4)]
df = pd.DataFrame(first + second)
ranking_analysis(df, compute_ranking_tables(df), "verified")
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    next(x for x in app.selectbox if x.label == "Ranking question").set_value(view).run()
    assert not app.exception, [e.message for e in app.exception]
    assert not app.info


def test_ranking_exports_and_reports_use_same_evidence():
    df = pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "product_id": str})
    tables = compute_all_analytics(df, load_settings(ROOT / "config/settings.yaml"))
    assert len(tables["product_rankings"]) == len(df)
    assert tables["brand_rank_visibility"].eligible_sessions_top3.sum() == 0
    assert tables["crossplatform_rankings"].empty
    evidence = tables["ranking_insights"].iloc[0].supporting_metric
    with ZipFile(BytesIO(build_excel_bytes(df, None, tables, None))) as archive:
        assert evidence in archive.read("xl/sharedStrings.xml").decode("utf-8")
    with ZipFile(BytesIO(build_word_bytes(df, None, tables, None))) as archive:
        assert evidence in archive.read("word/document.xml").decode("utf-8")
