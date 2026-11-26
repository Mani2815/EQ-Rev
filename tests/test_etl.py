"""Unit tests for pack_size, brand normalization, variant, and relevance using real observed strings."""

from __future__ import annotations

import pandas as pd
import pytest

from etl.brands import normalize_brands
from etl.clean import extract_variant
from etl.pack_size import apply_pack_size, parse_pack_size
from etl.relevance import classify_relevance
from utils.config import get_project_root, load_brand_map


@pytest.mark.parametrize(
    ("raw_str", "expected_total", "expected_unit", "expected_count", "expected_ok"),
    [
        ("5 kg", 5.0, "kg", 1, True),
        ("1 ltr", 1.0, "L", 1, True),
        ("1.8 ltr", 1.8, "L", 1, True),
        ("850 grams", .85, "kg", 1, True),
        ("1 pack (2 kg)", 2.0, "kg", 1, True),
        ("1 pack (800 g)", .8, "kg", 1, True),
        ("1 pack (960ml )", .96, "L", 1, True),
        ("1 pack (3.2 L)", 3.2, "L", 1, True),
        ("1 pack (2 L or 1.8 L)", None, None, None, False),
        ("1 pc (850 ml or 900 ml)", None, None, None, False),
        ("1 pc (880 ml or 1 L)", None, None, None, False),
        ("250 ml + 250 ml", .5, "L", 1, True),
        ("1 pack (1 kg + 900 g)", 1.9, "kg", 1, True),
        ("500 ml x 2", 1.0, "L", 2, True),
        ("17 pcs", None, None, None, False),
        ("28 pcs", None, None, None, False),
    ],
)
def test_parse_pack_size_real_strings(
    raw_str: str,
    expected_total: float | None,
    expected_unit: str | None,
    expected_count: int | None,
    expected_ok: bool,
) -> None:
    res = parse_pack_size(raw_str)
    assert res.parsed_ok is expected_ok
    assert res.total_quantity == expected_total
    assert res.standard_unit == expected_unit
    assert res.pack_count == expected_count


def test_apply_pack_size_price_per_litre_and_unparsed_nan() -> None:
    df = pd.DataFrame(
        [
            {"pack_size_raw": "1 pack (2 L)", "price": 269.0},
            {"pack_size_raw": "5 kg", "price": 879.0},
            {"pack_size_raw": "17 pcs", "price": 299.0},
        ]
    )
    out = apply_pack_size(df)
    assert out.loc[0, "price_per_litre"] == 134.5
    assert pd.isna(out.loc[1, "price_per_litre"])
    assert out.loc[1, "price_per_kg"] == 175.8
    assert pd.isna(out.loc[2, "volume_ml"])
    assert pd.isna(out.loc[2, "price_per_litre"])
    assert bool(out.loc[2, "pack_size_parsed"]) is False


def test_brand_normalization_real_observed_aliases() -> None:
    brand_map = load_brand_map(get_project_root() / "config")
    df = pd.DataFrame(
        [
            {"platform": "zepto", "brand_raw": "SafeWash "},
            {"platform": "blinkit", "brand_raw": "Wipro Safewash"},
            {"platform": "zepto", "brand_raw": "Genteel"},
            {"platform": "blinkit", "brand_raw": "Godrej Genteel"},
            {"platform": "zepto", "brand_raw": "Morelight"},
            {"platform": "blinkit", "brand_raw": "More Light"},
            {"platform": "zepto", "brand_raw": "Surf Excel"},
            {"platform": "zepto", "brand_raw": "Moon&Mount"},
        ]
    )
    out = normalize_brands(df, brand_map=brand_map)
    assert out["brand"].tolist() == [
        "Wipro Safewash",
        "Wipro Safewash",
        "Godrej Genteel",
        "Godrej Genteel",
        "More Light",
        "More Light",
        "Surf Excel",
        "Moon & Mount",
    ]
    assert out["brand_mapped"].all()


def test_variant_and_relevance_real_titles() -> None:
    assert extract_variant("Surf Excel Matic Front Load Liquid Detergent") == "front_load"
    assert extract_variant("Rin Matic Top Load Detergent Liquid | Pouch") == "top_load"
    assert extract_variant("Mr. White Front & Top Load Detergent Liquid") == "general"
    assert extract_variant("Ghadi Top & Front Load Liquid Detergent - Lavendar") == "general"
    assert extract_variant("Tide Power Gel Liquid Detergent for Top Load & Front Load Washing Machine") == "general"
    assert extract_variant("Godrej Fab Machine & Hand Wash Detergent Liquid Refill Pouch") == "general"

    assert classify_relevance("Godrej Fab Machine & Hand Wash Detergent Liquid Refill Pouch", "1 pack (800 g)")[0] is True
    assert classify_relevance("Godrej Ezee Detergent Liquid For Winterwear", "1 pc (500 g)")[0] is True
    assert classify_relevance("Surf Excel 3 In 1 Smart Shots Detergent Pods", "17 pcs")[0] is False
    assert classify_relevance("Dettol 5-in-1 Washing Machine De-Scalers (Lemon)", "250 ml")[0] is False
    assert classify_relevance("Robin Pre-Wash Cuffs and Collars Fabric Whitener", "200 ml")[0] is False
