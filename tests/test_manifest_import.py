"""Tests use synthetic fixtures only; never contact a marketplace."""
import csv
import json
from pathlib import Path
import shutil

import pytest

from etl.import_saved import append_captures, prepare_manifest
from etl.parse_raw import RAW_LISTINGS_COLUMNS, run_parse

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def workspace(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config/keywords.yaml", tmp_path / "config/keywords.yaml")
    (tmp_path / "data/raw").mkdir(parents=True)
    original = dict.fromkeys(RAW_LISTINGS_COLUMNS, "")
    original.update(platform="zepto", city="Delhi", pincode="110001", keyword="liquid detergent", scrape_ts="2026-11-26T12:00:00Z", product_id="old", product_name="Existing product", rank=1, raw_json_file="existing.json")
    with (tmp_path / "data/raw/raw_listings.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=RAW_LISTINGS_COLUMNS); writer.writeheader(); writer.writerow(original)
    return tmp_path


def write_capture(root, payload, **updates):
    (root / "capture.json").write_text(json.dumps(payload), encoding="utf-8")
    entry = dict(file="capture.json", city="Chennai", pincode="600001", keyword="liquid detergent", capture_timestamp="2026-11-26T12:00:00Z")
    entry.update(updates)
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({"captures": [entry]}), encoding="utf-8")
    return manifest


def payload():
    return {"is_success": True, "response": {"snippets": [{"widget_type": "product_card_snippet_type_2", "data": {"identity": {"id": "123"}, "name": {"text": "Test detergent"}, "variant": {"text": "1 L"}}, "tracking": {"common_attributes": {"product_position": 4}}}, {"widget_type": "recommendations", "data": {"identity": {"id": "ignore"}}}]}}


def test_manifest_preview_and_append_preserve_existing_rows_and_raw_link(workspace):
    manifest = write_capture(workspace, payload())
    captures = prepare_manifest(manifest, workspace)
    assert len(captures) == 1 and len(captures[0].rows) == 1
    assert captures[0].rows[0]["rank"] == 4
    assert captures[0].rows[0]["in_stock"] is None
    assert not (workspace / captures[0].destination).exists()
    assert append_captures(captures, workspace) == 1
    with (workspace / "data/raw/raw_listings.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 2 and rows[0]["product_id"] == "old"
    assert rows[1]["city"] == "Chennai" and rows[1]["pincode"] == "600001"
    assert (workspace / rows[1]["raw_json_file"]).read_bytes() == (workspace / "capture.json").read_bytes()
    assert append_captures(captures, workspace) == 0


@pytest.mark.parametrize("bad", [{"response": {"snippets": []}}, {"is_success": True, "response": {"snippets": [{"widget_type": "product_card_snippet_type_2", "data": {}}]}}])
def test_malformed_schema_rejected_without_writes(workspace, bad):
    manifest = write_capture(workspace, bad)
    with pytest.raises(ValueError):
        prepare_manifest(manifest, workspace)
    assert not (workspace / "data/raw_json").exists()


def test_invalid_manifest_fields_rejected(workspace):
    manifest = write_capture(workspace, payload(), pincode="not-a-pin")
    with pytest.raises(ValueError, match="six-digit"):
        prepare_manifest(manifest, workspace)


def test_parse_preserves_existing_rows_and_handles_utf8_bom(workspace):
    manifest = write_capture(workspace, payload())
    source = workspace / "capture.json"
    source.write_bytes(b"\xef\xbb\xbf" + source.read_bytes())
    captures = prepare_manifest(manifest, workspace)
    assert append_captures(captures, workspace) == 1
    run_parse({}, workspace)
    run_parse({}, workspace)
    with (workspace / "data/raw/raw_listings.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 2
    assert [row["product_id"] for row in rows] == ["old", "123"]
    assert (workspace / rows[1]["raw_json_file"]).exists()


def test_unknown_capture_time_has_separate_import_timestamp_and_is_idempotent(workspace):
    manifest = write_capture(workspace, payload(), capture_timestamp=None, capture_timestamp_unknown=True)
    captures = prepare_manifest(manifest, workspace)
    assert captures[0].rows[0]["scrape_ts"] == ""
    assert append_captures(captures, workspace) == 1
    assert append_captures(captures, workspace) == 0
    with (workspace / "data/manual_imports/blinkit/import_timestamps.csv").open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1 and rows[0]["import_timestamp_utc"].endswith("Z")
    run_parse({}, workspace)
    with (workspace / "data/raw/raw_listings.csv").open(newline="") as fh:
        assert len(list(csv.DictReader(fh))) == 2
