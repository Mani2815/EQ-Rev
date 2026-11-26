"""Regression tests for evidence thresholds and decision-table denominators."""
import pandas as pd
import pytest

from analytics.crossplatform import matched_price_comparison
from analytics.decision_support import commercial_opportunities, decision_tables, verified_session_visibility
from analytics.insights import generate_insights
from app import streamlit_app
from streamlit.testing.v1 import AppTest


@pytest.fixture
def sample():
    base = dict(platform="blinkit", city="Bengaluru", pincode="560034", keyword="liquid", scrape_ts="2026-11-26T12:00:00Z", capture_status="complete", ranking_verified=True, location_verification_status="verified", confirmed_pincode="560034", product_name="A Liquid Detergent", variant="general", pack_size_parsed=True, standard_unit="L", total_quantity=1.0, pack_size_raw="1 L", pack_size_label="1 L", mrp=100, is_sponsored=False, is_organic=False, sponsored_status="unknown")
    rows = [dict(base, brand=brand, product_id=str(rank), rank=rank, source_reported_rank=rank, ui_verified_rank=rank, price=80.0) for rank, brand in [(1, "A"), (2, "B"), (3, "A")]]
    rows.append(dict(base, platform="zepto", brand="A", product_id="z", rank=1, source_reported_rank=1, ui_verified_rank=1, price=90.0, sponsored_status="sponsored", is_sponsored=True))
    return pd.DataFrame(rows)


def test_placements_and_verified_session_denominators(sample):
    tables = decision_tables(sample)
    row = tables["placements"].query("platform == 'blinkit' and brand == 'A'").iloc[0]
    assert row.placements == 2 and row.placement_share_pct == 66.7 and row.sessions == 1
    verified = tables["verified_visibility"].query("platform == 'blinkit' and brand == 'A' and top_k == 3").iloc[0]
    assert verified.sessions_with_brand == verified.eligible_sessions == 1 and verified.visibility_pct == 100
    assert not (tables["verified_visibility"].top_k == 10).any()


def test_partial_or_missing_positions_cannot_produce_visibility(sample):
    partial = sample.copy(); partial.loc[partial.platform.eq("blinkit"), "capture_status"] = "partial"
    assert verified_session_visibility(partial).empty
    assert verified_session_visibility(sample[sample['rank'] != 2]).empty


def test_discount_unit_prices_and_sponsorship(sample):
    sample.loc[0, ["standard_unit", "total_quantity", "price"]] = ["kg", 5.0, 90.0]
    sample.loc[1, "mrp"] = float("nan")
    tables = decision_tables(sample)
    assert tables["decision_discounts" if "decision_discounts" in tables else "discounts"].shape[0] == 3
    assert tables["unit_prices"].query("standard_unit == 'kg'").iloc[0].unit_price == 18
    assert set(tables["sponsored"].sponsored_status) == {"unknown", "sponsored"}
    assert set(tables["city_brand"].city) == {"Bengaluru"}


def test_matched_prices_require_confirmed_location_and_date(sample):
    a = sample[(sample.brand == "A") & sample['rank'].eq(1)].copy()
    assert len(matched_price_comparison(a)) == 1
    a.loc[a.platform.eq("zepto"), "confirmed_pincode"] = pd.NA
    assert matched_price_comparison(a).empty
    a.loc[a.platform.eq("zepto"), "confirmed_pincode"] = "560034"
    a.loc[a.platform.eq("zepto"), "scrape_ts"] = "2026-11-27T12:00:00Z"
    assert matched_price_comparison(a).empty


def test_opportunities_use_observed_markers_and_order(sample):
    tables = decision_tables(sample)
    actions = commercial_opportunities(sample, tables, pd.DataFrame())
    assert actions.iloc[0].opportunity == "Sponsored placement concentration"
    assert "1 sponsored-marked" in actions.iloc[0].supporting_evidence


def test_pack_pricing_opportunity_requires_comparable_evidence(sample):
    pack = sample[(sample.platform == "blinkit") & (sample['rank'] == 1)].copy()
    larger = pack.copy()
    larger["total_quantity"] = 2.0
    larger["price"] = 190.0
    larger["pack_size_label"] = "2 L"
    both = pd.concat([pack, larger], ignore_index=True)
    actions = commercial_opportunities(both, decision_tables(both), pd.DataFrame())
    assert "Larger pack has higher unit price" in actions.opportunity.values
    both["location_verification_status"] = "unverified"
    assert "Larger pack has higher unit price" not in commercial_opportunities(both, decision_tables(both), pd.DataFrame()).opportunity.values


def test_city_prices_require_verified_cities_and_same_date(sample):
    first = sample[(sample.platform == "blinkit") & (sample['rank'] == 1)].copy()
    second = first.copy()
    second["city"] = "Delhi"; second["confirmed_pincode"] = "110001"; second["pincode"] = "110001"; second["price"] = 90.0
    both = pd.concat([first, second], ignore_index=True)
    assert len(decision_tables(both)["city_prices"]) == 2
    both.loc[both.city.eq("Delhi"), "scrape_ts"] = "2026-11-27T12:00:00Z"
    assert decision_tables(both)["city_prices"].empty


def test_sponsored_and_matching_opportunities_prioritise_confirmed_gap(sample):
    a = sample[(sample.brand == "A") & sample['rank'].eq(1)].copy()
    actions = commercial_opportunities(a, decision_tables(a), matched_price_comparison(a))
    assert actions.iloc[0].opportunity == "Matched product price difference"
    assert "₹-10.00" in actions.iloc[0].supporting_evidence


def test_comparable_price_finding_uses_actual_gap_and_disappears_without_location(sample):
    a = sample[(sample.brand == "A") & sample['rank'].eq(1)].copy()
    result = generate_insights(a, {})
    pricing = result[result.category.eq("Competitive pricing")]
    assert len(pricing) == 1
    assert "₹-10.00" in pricing.iloc[0].supporting_metric
    assert "-11.1%" in pricing.iloc[0].supporting_metric
    a["location_verification_status"] = "unverified"
    assert not generate_insights(a, {}).category.eq("Competitive pricing").any()


def test_pack_size_economics_finding_only_with_comparable_packs(sample):
    pack = sample[(sample.platform == "blinkit") & sample['rank'].eq(1)].copy()
    larger = pack.copy()
    larger["total_quantity"] = 2.0; larger["price"] = 190.0
    larger["pack_size_label"] = "2 L"
    combined = pd.concat([pack, larger], ignore_index=True)
    finding = generate_insights(combined, {})
    assert finding.category.eq("Pack economics").any()
    larger["standard_unit"] = "kg"
    combined = pd.concat([pack, larger], ignore_index=True)
    assert not generate_insights(combined, {}).category.eq("Pack economics").any()


def test_legacy_matches_are_not_treated_as_confirmed_opportunities(sample):
    legacy = pd.DataFrame([{"brand": "A", "city": "Bengaluru", "avg_price_blinkit": 80, "avg_price_zepto": 90, "price_gap_inr": -10}])
    actions = commercial_opportunities(sample, decision_tables(sample), legacy)
    assert "Matched product price difference" not in actions.opportunity.values


@pytest.mark.parametrize("choice", ["Brand placement leaderboard", "Verified top-three / top-ten", "Source rank distribution", "Price distribution", "Brand price positioning", "Displayed discounts", "Unit pricing", "Sponsored by brand", "Sponsored positions", "Assortment breadth", "City and brand coverage", "Matched-SKU price gaps", "Competitive positioning", "City-level matched product prices"])
def test_each_chart_choice_renders(choice):
    source = '''from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
df = load_file(ROOT / "data/processed/listings_clean.csv")
decision_analysis(df, analytics_for_selection(df, settings), "test")
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    app.selectbox[0].set_value(choice).run()
    assert not app.exception, [e.message for e in app.exception]
