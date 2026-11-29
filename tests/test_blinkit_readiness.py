"""Verification tests for Blinkit collector preparation, location resolution, offline imports, and BI safety."""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from collectors.base import CaptureResult, CollectionBlockedError
from collectors.blinkit import BlinkitCollector, resolve_delivery_location
import collectors.run_collect as orchestration
from etl.clean import clean_listings
from etl.import_saved import append_captures, prepare_manifest
from etl.parse_raw import RAW_LISTINGS_COLUMNS, _extract_blinkit_rows
from etl.process import run_process
from run_pipeline import has_platform_authorisation, run_stage
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def test_collect_requires_written_authorisation(tmp_path: Path) -> None:
    settings = load_settings(ROOT / "config/settings.yaml")
    assert has_platform_authorisation(settings) is False
    with pytest.raises(PermissionError, match="written platform authorisation"):
        run_stage("collect", settings=settings, project_root=tmp_path, platform_filter=["blinkit"], city_filter=["Chennai"])


def test_correct_pin_selection_with_evidence_vs_without_pin_in_header(tmp_path: Path) -> None:
    ev = tmp_path / "data/verification/chennai_600017.txt"
    ev.parent.mkdir(parents=True)
    ev.write_text("Delivery in 10 minutes | T Nagar, Chennai 600017", encoding="utf-8")

    verified = resolve_delivery_location(
        "Delivery in 10 minutes | T Nagar, Chennai 600017",
        city="Chennai",
        area="T Nagar",
        pincode="600017",
        evidence_path="data/verification/chennai_600017.txt",
        project_root=tmp_path,
    )
    assert verified.location_verification_status == "verified"
    assert verified.confirmed_pincode == "600017"
    assert "600017" in verified.resolved_location

    unverified = resolve_delivery_location(
        "Delivery in 10 minutes | T Nagar, Chennai, Tamil Nadu",
        city="Chennai",
        area="T Nagar",
        pincode="600017",
        evidence_path="data/verification/chennai_600017.txt",
        project_root=tmp_path,
    )
    assert unverified.location_verification_status == "unverified"
    assert unverified.confirmed_pincode is None


def test_unexpected_delivery_resolution_fails_closed() -> None:
    with pytest.raises(ValueError, match="verification failed"):
        resolve_delivery_location("Anna Nagar, Chennai 600040", city="Chennai", area="T Nagar", pincode="600017")
    with pytest.raises(ValueError, match="conflicting city"):
        resolve_delivery_location("T Nagar, Chennai, Bengaluru 600017", city="Chennai", area="T Nagar", pincode="600017")


def test_blinkit_json_parsing_preserves_inventory_sponsored_and_rank() -> None:
    payload = {
        "is_success": True,
        "response": {
            "snippets": [
                {
                    "widget_type": "product_card_snippet_type_2",
                    "data": {
                        "identity": {"id": "p-ad"},
                        "name": {"text": "Surf Excel Matic Liquid"},
                        "brand_name": {"text": "Surf Excel"},
                        "variant": {"text": "1 L"},
                        "inventory": 7,
                        "is_sold_out": False,
                        "overlay_badges": [{"image": {"url": "https://cdn.example/ad_without_bg.png"}}],
                        "atc_action": {"add_to_cart": {"cart_item": {"price": 210, "mrp": 250}}},
                    },
                    "tracking": {"common_attributes": {"product_position": 2}},
                },
                {
                    "widget_type": "product_card_snippet_type_2",
                    "data": {
                        "identity": {"id": "p-unknown"},
                        "name": {"text": "Ariel Liquid Detergent"},
                        "brand_name": {"text": "Ariel"},
                        "variant": {"text": "1 L"},
                        "inventory": 0,
                        "is_sold_out": False,
                        "atc_action": {"add_to_cart": {"cart_item": {"price": 199, "mrp": 230}}},
                    },
                    "tracking": {"common_attributes": {"product_position": 5}},
                },
            ]
        },
    }
    rows = _extract_blinkit_rows(
        payload,
        {
            "platform": "blinkit",
            "city": "Chennai",
            "pincode": "600017",
            "keyword": "liquid detergent",
            "scrape_ts": "2026-11-28T08:00:00Z",
            "raw_json_file": "data/raw_json/blinkit/Chennai/600017/liquid_detergent/sample.json",
        },
        logging.getLogger("test"),
    )
    assert rows is not None and len(rows) == 2
    assert rows[0]["rank"] == 2 and rows[0]["is_sponsored"] is True and rows[0]["inventory"] == 7 and rows[0]["in_stock"] is True
    assert rows[1]["rank"] == 5 and rows[1]["is_sponsored"] is None and rows[1]["inventory"] == 0 and rows[1]["in_stock"] is False

    cleaned = clean_listings(pd.DataFrame(rows))
    assert cleaned.loc[0, "sponsored_status"] == "sponsored"
    assert cleaned.loc[1, "sponsored_status"] == "unknown"
    assert not cleaned["is_organic"].any()


def test_clean_listings_populates_location_fields_and_rejects_mismatched_resolved_location(tmp_path: Path) -> None:
    ev = tmp_path / "ev.txt"
    ev.write_text("Chennai 600017", encoding="utf-8")
    raw = pd.DataFrame(
        [
            {
                "platform": "blinkit",
                "city": "Chennai",
                "pincode": "600017",
                "keyword": "liquid detergent",
                "scrape_ts": "2026-11-28T08:00:00Z",
                "rank": 1,
                "product_id": "1",
                "product_name": "Surf Excel Liquid",
                "brand_raw": "Surf Excel",
                "price": 200,
                "mrp": 240,
                "pack_size_raw": "1 L",
                "in_stock": True,
                "is_sponsored": None,
                "raw_json_file": "a.json",
                "resolved_location": "Anna Nagar, Chennai 600040",
                "confirmed_pincode": "600017",
                "location_verification_status": "verified",
                "location_evidence": "ev.txt",
                "inventory": 5,
            }
        ]
    )
    cleaned = clean_listings(raw, project_root=tmp_path)
    row = cleaned.iloc[0]
    assert row["requested_city"] == "Chennai"
    assert row["requested_pincode"] == "600017"
    assert row["resolved_location"] == "Anna Nagar, Chennai 600040"
    assert row["location_verification_status"] == "unverified"
    assert pd.isna(row["confirmed_pincode"])
    assert row["location_evidence"] == ""
    assert int(row["inventory"]) == 5


def test_pagination_completeness_and_http429_partial_capture_preservation(tmp_path: Path) -> None:
    collector = object.__new__(BlinkitCollector)
    collector.platform = "blinkit"
    collector.project_root = tmp_path
    collector.logger = logging.getLogger("test")
    collector.timeout_ms = 1000
    collector.delay_min = 0.0
    collector.delay_max = 0.0
    collector.max_retries = 0
    collector.retry_backoff = 0.0
    collector.min_results = 20
    collector.target_results = 30
    collector.max_scrolls = 0
    collector.abort_statuses = {403, 429}
    collector.base_url = "https://blinkit.com"
    collector.search_url_pattern = "/v1/layout/search"
    collector.raw_json_root = tmp_path / "data/raw_json"

    saved_file = tmp_path / "data/raw_json/blinkit/Chennai/600017/liquid_detergent/p00.json"
    saved_file.parent.mkdir(parents=True)
    saved_file.write_text("{}", encoding="utf-8")

    # Simulate partial capture interrupted by HTTP 429 after 12 items were saved
    def blocked_run(*args, **kwargs):
        raise CollectionBlockedError("HTTP 429 received", saved_files=[saved_file], items_captured=12)

    collector._run_once = blocked_run  # type: ignore[method-assign]
    res = collector.collect(Mock(), {"city": "Chennai", "pincode": "600017", "area": "T Nagar"}, {"term": "liquid detergent"})
    assert res.status == "blocked"
    assert res.raw_json_files_count == 1
    assert res.items_captured == 12
    assert res.saved_files == [saved_file]


def test_city_filter_skips_bengaluru_and_zepto(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        orchestration,
        "load_locations",
        lambda root: [
            {"city": "Bengaluru", "pincode": "560034", "area": "Koramangala", "lat": 1, "lon": 1, "enabled": True},
            {"city": "Chennai", "pincode": "600017", "area": "T Nagar", "lat": 1, "lon": 1, "enabled": True},
        ],
    )
    monkeypatch.setattr(orchestration, "load_keywords", lambda root: [{"term": "liquid detergent", "enabled": True}])
    monkeypatch.setattr(orchestration, "load_blocked_platforms", lambda p: set())
    monkeypatch.setattr(orchestration, "load_completed_keys", lambda p: set())

    collected_pins: list[str] = []

    class FakeBlinkit:
        def __init__(self, settings, project_root):
            pass

        def collect(self, browser, location, keyword_cfg):
            collected_pins.append(str(location["pincode"]))
            return CaptureResult("blinkit", location["city"], location["pincode"], location["area"], keyword_cfg["term"], "2026-11-28T08:00:00Z", "partial", 1, 12, "", "dir", [])

    class FakeBrowser:
        def __init__(self):
            self.chromium = self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def launch(self, headless=True):
            return self

        def close(self):
            pass

    class FakeSyncPlaywright:
        def __call__(self):
            return FakeBrowser()

    monkeypatch.setattr(orchestration, "BlinkitCollector", FakeBlinkit)
    monkeypatch.setattr(orchestration, "ZeptoCollector", FakeBlinkit)
    monkeypatch.setattr(orchestration, "sync_playwright", FakeSyncPlaywright())

    results = orchestration.run_collection(
        {"platforms": {"blinkit": {"enabled": True}, "zepto": {"enabled": True}}, "collection": {"delay_min_seconds": 0, "delay_max_seconds": 0}},
        tmp_path,
        platforms_filter=["blinkit"],
        city_filter=["Chennai"],
    )
    assert collected_pins == ["600017"]
    assert len(results) == 1 and results[0].city == "Chennai"


def test_offline_manifest_import_preserves_existing_data_and_deduplicates(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    for name in ("keywords.yaml", "brand_map.yaml", "settings.yaml"):
        (tmp_path / "config" / name).write_text((ROOT / "config" / name).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "data/raw").mkdir(parents=True)
    # Seed with one Bengaluru Blinkit row and one Chennai Zepto row
    with (tmp_path / "data/raw/raw_listings.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=RAW_LISTINGS_COLUMNS)
        w.writeheader()
        w.writerow(dict(platform="blinkit", city="Bengaluru", pincode="560034", keyword="liquid detergent", scrape_ts="2026-11-26T15:15:25Z", rank=1, product_id="b-1", product_name="Surf Excel Matic Liquid", brand_raw="Surf Excel", price=200, mrp=220, pack_size_raw="1 L", in_stock=True, is_sponsored=True, raw_json_file="b.json"))
        w.writerow(dict(platform="zepto", city="Chennai", pincode="600017", keyword="liquid detergent", scrape_ts="2026-11-26T15:19:42Z", rank=1, product_id="z-1", product_name="Ariel Liquid Detergent", brand_raw="Ariel", price=210, mrp=230, pack_size_raw="1 L", in_stock=True, is_sponsored="", raw_json_file="z.json"))

    ev_loc = tmp_path / "data/verification/chennai_loc.txt"
    ev_loc.parent.mkdir(parents=True)
    ev_loc.write_text("Delivery to T Nagar, Chennai 600017", encoding="utf-8")

    payload = {
        "is_success": True,
        "response": {
            "snippets": [
                {
                    "widget_type": "product_card_snippet_type_2",
                    "data": {
                        "identity": {"id": "ch-1"},
                        "name": {"text": "Surf Excel Top Load Liquid Detergent"},
                        "brand_name": {"text": "Surf Excel"},
                        "variant": {"text": "1 L"},
                        "atc_action": {"add_to_cart": {"cart_item": {"price": 195, "mrp": 225}}},
                    },
                    "tracking": {"common_attributes": {"product_position": 3}},
                }
            ]
        },
    }
    (tmp_path / "chennai.json").write_text(json.dumps(payload), encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "captures": [
                    {
                        "file": "chennai.json",
                        "city": "Chennai",
                        "pincode": "600017",
                        "keyword": "liquid detergent",
                        "capture_timestamp": "2026-11-28T08:00:00Z",
                        "resolved_location": "T Nagar, Chennai 600017",
                        "confirmed_pincode": "600017",
                        "location_evidence": "data/verification/chennai_loc.txt",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    captures = prepare_manifest(manifest, tmp_path)
    appended = append_captures(captures, tmp_path)
    assert appended == 1

    processed = run_process(load_settings(tmp_path / "config/settings.yaml"), tmp_path)
    assert set(zip(processed["platform"], processed["city"])) == {("blinkit", "Bengaluru"), ("zepto", "Chennai"), ("blinkit", "Chennai")}
    chennai_blinkit = processed[(processed["platform"] == "blinkit") & (processed["city"] == "Chennai")].iloc[0]
    assert chennai_blinkit["source_reported_rank"] == 3
    assert chennai_blinkit["location_verification_status"] == "verified"
    assert chennai_blinkit["confirmed_pincode"] == "600017"
    assert chennai_blinkit["resolved_location"] == "T Nagar, Chennai 600017"
    bengaluru_blinkit = processed[(processed["platform"] == "blinkit") & (processed["city"] == "Bengaluru")].iloc[0]
    assert bengaluru_blinkit["location_verification_status"] == "unverified"


def test_dashboard_explicitly_marks_uncollected_blinkit_cities() -> None:
    app = AppTest.from_string(
        """from app.streamlit_app import *
settings = load_settings(ROOT / "config/settings.yaml")
clean_path = resolve_path(settings.get("paths", {}).get("clean_listings_csv", DATASET_PATH), ROOT)
get = lambda key, default: load_file(resolve_path(settings.get("paths", {}).get(key, default), ROOT))
ctx = {"df": load_file(clean_path), "raw": get("raw_listings_csv", "data/raw/raw_listings.csv"), "dq": get("dq_report_csv", "data/processed/dq_report.csv"), "log": get("collection_log_csv", "data/processed/collection_log.csv"), "settings": settings, "imported": False}
comparison(ctx)
""",
        default_timeout=30,
    ).run()
    assert not app.error and not app.exception
    city_select = next(s for s in app.selectbox if s.label == "Select requested city")
    city_select.set_value("Chennai").run()
    city_table = next(t.value for t in app.dataframe if "collection_status" in t.value.columns)
    blinkit_row = city_table[city_table["platform"] == "blinkit"].iloc[0]
    assert blinkit_row["observations"] == 12 and blinkit_row["collection_status"] != "Not collected"
