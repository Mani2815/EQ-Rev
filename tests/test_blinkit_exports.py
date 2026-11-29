"""Unit tests for repeatable Blinkit per-city CSV exports and manual-import auditing."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil

import pandas as pd

from etl.blinkit_exports import blinkit_city_slug, export_blinkit_city_csvs, write_blinkit_manual_import_audit
from etl.process import run_process

ROOT = Path(__file__).resolve().parents[1]


def _blinkit_payload(product_id: str = "101", rank: int = 13, next_url: str | None = "/next"):
    payload = {
        "is_success": True,
        "response": {
            "snippets": [
                {
                    "widget_type": "product_card_snippet_type_2",
                    "data": {
                        "identity": {"id": product_id},
                        "name": {"text": "Surf Excel Matic Front Load Liquid Detergent"},
                        "brand_name": {"text": "Surf Excel"},
                        "variant": {"text": "1 L"},
                        "is_sold_out": False,
                        "inventory": 5,
                        "atc_action": {"add_to_cart": {"cart_item": {"price": 220, "mrp": 250}}},
                    },
                    "tracking": {"common_attributes": {"product_position": rank}},
                }
            ]
        },
    }
    if next_url:
        payload["response"]["pagination"] = {"next_url": next_url}
    return payload


def test_export_blinkit_city_csvs_creates_only_populated_cities_and_cleans_stale(tmp_path):
    out_dir = tmp_path / "data" / "processed" / "blinkit"
    out_dir.mkdir(parents=True)
    stale = out_dir / "blinkit_stale_city.csv"
    stale.write_text("stale\n", encoding="utf-8")

    df = pd.DataFrame(
        [
            {"platform": "blinkit", "city": "Bengaluru", "pincode": "560034", "scrape_ts": "2026-11-26T15:15:25Z", "rank": 1, "product_id": "1"},
            {"platform": "blinkit", "city": "Chennai", "pincode": "600017", "scrape_ts": "2026-11-28T10:00:00Z", "rank": 13, "product_id": "2"},
            {"platform": "zepto", "city": "Delhi", "pincode": "110001", "scrape_ts": "2026-11-26T15:23:03Z", "rank": 1, "product_id": "3"},
        ]
    )
    written = export_blinkit_city_csvs(df, tmp_path, output_dir=out_dir)

    assert stale.exists()
    assert {p.name for p in written} == {"blinkit_all_cities.csv", "blinkit_bengaluru.csv", "blinkit_chennai.csv"}
    assert not (out_dir / "blinkit_delhi.csv").exists()
    all_df = pd.read_csv(out_dir / "blinkit_all_cities.csv", dtype={"pincode": str, "product_id": str})
    assert len(all_df) == 2
    assert list(all_df["city"]) == ["Bengaluru", "Chennai"]
    assert blinkit_city_slug("New Delhi") == "new_delhi"


def test_manual_import_audit_detects_missing_metadata_without_fabrication(tmp_path):
    staging = tmp_path / "EQREV_Blinkit_Manual_Captures_Staging"
    staging.mkdir()
    (staging / "blinkit_capture_1.json").write_text(json.dumps(_blinkit_payload()), encoding="utf-8")
    (staging / "bad.json").write_text("{not-json", encoding="utf-8")
    with (staging / "capture_mapping.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["file", "city", "pincode", "capture_timestamp_utc"])
        writer.writerow(["blinkit_capture_1.json", "", "", ""])

    audit_path, audit_df = write_blinkit_manual_import_audit(tmp_path)
    assert audit_path.exists()
    row_valid = audit_df[audit_df["source_file"].str.endswith("blinkit_capture_1.json")].iloc[0]
    assert bool(row_valid["schema_valid"]) is True
    assert int(row_valid["primary_cards"]) == 1
    assert int(row_valid["rank_min"]) == 13
    assert bool(row_valid["pagination_complete"]) is False
    assert row_valid["city"] == ""
    assert row_valid["import_status"] == "pending_metadata"

    row_bad = audit_df[audit_df["source_file"].str.endswith("bad.json")].iloc[0]
    assert bool(row_bad["schema_valid"]) is False
    assert row_bad["import_status"] == "invalid_schema"


def test_run_process_is_idempotent_and_exports_blinkit_city_files(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "data" / "raw").mkdir(parents=True)
    shutil.copy(ROOT / "data/raw/raw_listings.csv", tmp_path / "data/raw/raw_listings.csv")
    (tmp_path / "data" / "processed").mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "data/processed/collection_log.csv", tmp_path / "data/processed/collection_log.csv")

    first = run_process({}, tmp_path)
    second = run_process({}, tmp_path)

    assert len(first) == len(second)
    assert len(first[first["platform"].eq("zepto")]) == 561
    all_blinkit = pd.read_csv(tmp_path / "data/processed/blinkit/blinkit_all_cities.csv", dtype={"pincode": str, "product_id": str})
    blr_blinkit = pd.read_csv(tmp_path / "data/processed/blinkit/blinkit_bengaluru.csv", dtype={"pincode": str, "product_id": str})
    assert len(all_blinkit) == len(second[second["platform"].eq("blinkit")])
    assert len(blr_blinkit) == len(second[second["platform"].eq("blinkit") & second["city"].eq("Bengaluru")])


def test_existing_import_audit_survives_clean_checkout_without_raw_files(tmp_path):
    audit = tmp_path / 'data/manual_imports/blinkit/import_audit.csv'
    audit.parent.mkdir(parents=True)
    content = 'source_file,import_status\ncapture.json,imported\n'
    audit.write_text(content, encoding='utf-8')
    path, frame = write_blinkit_manual_import_audit(tmp_path)
    assert path == audit and frame.iloc[0]['import_status'] == 'imported'
    assert audit.read_text(encoding='utf-8') == content
