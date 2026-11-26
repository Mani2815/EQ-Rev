"""Regression checks for evidence that must not be inferred from capture success."""
import pandas as pd
from analytics.crossplatform import matched_price_comparison
from etl.clean import clean_listings

def test_capture_success_does_not_verify_ui_rank_or_location():
    raw = pd.DataFrame([dict(platform="blinkit", city="Bengaluru", pincode="560034", keyword="liquid", scrape_ts="2026-11-26T00:00:00Z", product_id="1", product_name="Liquid detergent", brand_raw="A", pack_size_raw="1 L", raw_json_file="a.json", price=100, mrp=None, rank=1, in_stock=True, is_sponsored=None, capture_status="complete")])
    row = clean_listings(raw).iloc[0]
    assert not row.ranking_verified
    assert row.rank_verification_status == "pending"
    assert row.location_verification_status == "unverified"
    assert row.sponsored_status == "unknown"

def test_matching_requires_verified_location():
    rows = [dict(platform=p, brand="A", pack_size_parsed=True, standard_unit="L", total_quantity=1, price=100, city="Bengaluru", scrape_ts="2026-11-26T00:00:00Z", product_name="A liquid", product_id=p, rank=1, location_verification_status="unverified") for p in ("blinkit", "zepto")]
    assert matched_price_comparison(pd.DataFrame(rows)).empty
