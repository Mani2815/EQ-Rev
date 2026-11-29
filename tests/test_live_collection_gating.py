"""Tests for live collection authorisation gating, one-command pipeline execution, and duplicate safeguards."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pandas as pd
import pytest

import collectors.base as base_mod
from collectors.blinkit import BlinkitCollector, _count_blinkit_products
from collectors.run_collect import format_collection_preflight, inspect_collection_preflight
from etl.parse_raw import RAW_LISTINGS_COLUMNS
from run_pipeline import (
    evaluate_platform_authorisation,
    format_pipeline_summary,
    has_platform_authorisation,
    run_stage,
)
from tests.test_blinkit_playwright_e2e import _FixtureState, _collector_settings, _run_server
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def _write_nov26_baseline_log(log_path: Path) -> None:
    """Seed deterministic Nov 26 collection log (560034 success, 560038 /v5/carts 429, 10 Zepto success)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        "\n".join(
            [
                "platform,city,pincode,area,keyword,scrape_ts,status,raw_json_files_count,items_captured,error_message,raw_json_dir",
                "blinkit,Bengaluru,560034,Koramangala,liquid detergent,2026-11-26T15:15:25Z,success,3,36,,data/raw_json/blinkit/Bengaluru/560034/liquid_detergent",
                "zepto,Bengaluru,560034,Koramangala,liquid detergent,2026-11-26T15:16:01Z,success,2,57,,data/raw_json/zepto/Bengaluru/560034/liquid_detergent",
                "blinkit,Bengaluru,560038,Indiranagar,liquid detergent,2026-11-26T15:16:55Z,blocked,2,24,HTTP 429 received from https://blinkit.com/v5/carts,data/raw_json/blinkit/Bengaluru/560038/liquid_detergent",
                "zepto,Bengaluru,560038,Indiranagar,liquid detergent,2026-11-26T15:19:07Z,success,2,57,,data/raw_json/zepto/Bengaluru/560038/liquid_detergent",
                "zepto,Chennai,600017,T Nagar,liquid detergent,2026-11-26T15:19:42Z,success,2,60,,data/raw_json/zepto/Chennai/600017/liquid_detergent",
                "zepto,Chennai,600040,Anna Nagar,liquid detergent,2026-11-26T15:20:14Z,success,2,60,,data/raw_json/zepto/Chennai/600040/liquid_detergent",
                "zepto,Mumbai,400050,Bandra West,liquid detergent,2026-11-26T15:20:47Z,success,2,60,,data/raw_json/zepto/Mumbai/400050/liquid_detergent",
                "zepto,Mumbai,400076,Powai,liquid detergent,2026-11-26T15:21:23Z,success,2,60,,data/raw_json/zepto/Mumbai/400076/liquid_detergent",
                "zepto,Hyderabad,500081,Madhapur,liquid detergent,2026-11-26T15:21:59Z,success,2,60,,data/raw_json/zepto/Hyderabad/500081/liquid_detergent",
                "zepto,Hyderabad,500034,Banjara Hills,liquid detergent,2026-11-26T15:22:30Z,success,2,60,,data/raw_json/zepto/Hyderabad/500034/liquid_detergent",
                "zepto,Delhi,110001,Connaught Place,liquid detergent,2026-11-26T15:23:03Z,success,2,60,,data/raw_json/zepto/Delhi/110001/liquid_detergent",
                "zepto,Delhi,110016,Hauz Khas,liquid detergent,2026-11-26T15:23:35Z,success,2,42,,data/raw_json/zepto/Delhi/110016/liquid_detergent",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _setup_minimal_offline_workspace(tmp_path: Path, baseline_log: bool = True) -> Path:
    for folder in ("config", "data/raw", "data/raw_json", "data/processed"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    for cfg in ("settings.yaml", "brand_map.yaml", "keywords.yaml", "locations.yaml"):
        shutil.copy2(ROOT / "config" / cfg, tmp_path / "config" / cfg)
    shutil.copy2(ROOT / "data/raw/raw_listings.csv", tmp_path / "data/raw/raw_listings.csv")
    if baseline_log:
        _write_nov26_baseline_log(tmp_path / "data/processed/collection_log.csv")
    else:
        shutil.copy2(ROOT / "data/processed/collection_log.csv", tmp_path / "data/processed/collection_log.csv")
    return tmp_path


def test_flag_alone_and_placeholder_refs_are_rejected_without_launching_playwright(monkeypatch, tmp_path: Path) -> None:
    ws = _setup_minimal_offline_workspace(tmp_path)
    base_settings = load_settings(ws / "config/settings.yaml")

    flag_only = json.loads(json.dumps(base_settings))
    flag_only["collection"]["written_authorisation_confirmed"] = True
    assert has_platform_authorisation(flag_only, project_root=ws) is False
    ok, reason = evaluate_platform_authorisation(flag_only, project_root=ws)
    assert ok is False and "placeholder" in reason.lower()

    for bad_ref in (
        "",
        "TBD",
        "PLACEHOLDER",
        "test",
        "none",
        "xx",
        "demo@example.invalid",
        "developer@example.com",
        "mailto:user@domain.org",
    ):
        bad = json.loads(json.dumps(base_settings))
        bad["collection"]["written_authorisation_confirmed"] = True
        bad["collection"]["written_authorisation_ref"] = bad_ref
        assert has_platform_authorisation(bad, project_root=ws) is False

    email_only = json.loads(json.dumps(base_settings))
    email_only["collection"]["written_authorisation_confirmed"] = True
    email_only["collection"]["written_authorisation_ref"] = "demo@example.invalid"
    ok_email, reason_email = evaluate_platform_authorisation(email_only, project_root=ws)
    assert ok_email is False and "email address" in reason_email.lower()

    missing_file = json.loads(json.dumps(base_settings))
    missing_file["collection"]["written_authorisation_confirmed"] = True
    missing_file["collection"]["written_authorisation_ref"] = "BLINKIT-LEGAL-2026-01"
    missing_file["collection"]["written_authorisation_file"] = "docs/does_not_exist.pdf"
    assert has_platform_authorisation(missing_file, project_root=ws) is False

    called = False

    def _boom(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Playwright collector must never launch without valid written authorisation")

    monkeypatch.setattr("collectors.run_collect.run_collection", _boom)
    with pytest.raises(PermissionError, match="written platform authorisation"):
        run_stage("collect", settings=flag_only, project_root=ws, platform_filter=["blinkit"], city_filter=["Chennai"])
    assert called is False


def test_all_stage_default_never_triggers_live_collection_even_when_authorized(monkeypatch, tmp_path: Path) -> None:
    ws = _setup_minimal_offline_workspace(tmp_path)
    auth_doc = ws / "config/auth_letter.txt"
    auth_doc.write_text("Signed permission reference BLINKIT-AUTH-2026-09", encoding="utf-8")
    (ws / "config/authorisation.local.yaml").write_text(
        "collection:\n"
        "  written_authorisation_confirmed: true\n"
        "  written_authorisation_ref: BLINKIT-AUTH-2026-09\n"
        "  written_authorisation_file: config/auth_letter.txt\n",
        encoding="utf-8",
    )
    settings = load_settings(ws / "config/settings.yaml")
    assert has_platform_authorisation(settings, project_root=ws) is True

    called = False

    def _unexpected_collect(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr("collectors.run_collect.run_collection", _unexpected_collect)
    summary = run_stage("all", settings=settings, project_root=ws, collect_if_authorized=False)
    assert called is False
    assert summary is not None
    assert summary["collection_mode"] == "Offline"
    assert summary["source"] == "Raw CSV"
    assert summary["raw_observations"] == 684
    assert summary["clean_observations"] == 659
    assert summary["analytics_tables"] == 46
    assert summary["execution_status"] == "SUCCESS"


def test_all_stage_collect_if_authorized_falls_back_to_offline_when_unauthorized(tmp_path: Path) -> None:
    ws = _setup_minimal_offline_workspace(tmp_path)
    raw_path = ws / "data/raw/raw_listings.csv"
    before_sha = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    settings = load_settings(ws / "config/settings.yaml")

    summary = run_stage(
        "all",
        settings=settings,
        project_root=ws,
        platform_filter=["blinkit"],
        city_filter=["Chennai"],
        collect_if_authorized=True,
    )
    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == before_sha
    assert summary is not None
    assert summary["collection_mode"].startswith("Offline")
    assert summary["source"] == "Raw CSV"
    assert summary["execution_status"] == "PARTIAL"
    assert any("Live collection restriction:" in g for g in summary["collection_gaps"])
    assert any("Blinkit uncollected:" in g for g in summary["collection_gaps"])
    rendered = format_pipeline_summary(summary)
    assert "EQ-REV PIPELINE SUMMARY" in rendered
    assert "Raw observations: 684" in rendered
    assert "Clean observations: 659" in rendered


def test_authorised_live_fixture_stage_all_preserves_existing_and_populates_sidecars(tmp_path: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    ws = _setup_minimal_offline_workspace(tmp_path)
    # Seed raw CSV with 1 Bengaluru Blinkit + 1 Chennai Zepto row and an unblocked log so local Chromium runs Chennai only.
    with (ws / "data/raw/raw_listings.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=RAW_LISTINGS_COLUMNS)
        w.writeheader()
        w.writerow(
            dict(
                platform="blinkit",
                city="Bengaluru",
                pincode="560034",
                keyword="liquid detergent",
                scrape_ts="2026-11-26T15:15:25Z",
                rank=1,
                product_id="b-seed-1",
                product_name="Surf Excel Matic Liquid Detergent",
                brand_raw="Surf Excel",
                price=210,
                mrp=250,
                pack_size_raw="1 L",
                in_stock=True,
                is_sponsored=True,
                raw_json_file="data/raw_json/blinkit/Bengaluru/560034/seed.json",
            )
        )
        w.writerow(
            dict(
                platform="zepto",
                city="Chennai",
                pincode="600017",
                keyword="liquid detergent",
                scrape_ts="2026-11-26T15:19:42Z",
                rank=1,
                product_id="z-seed-1",
                product_name="Ariel Matic Liquid Detergent",
                brand_raw="Ariel",
                price=220,
                mrp=260,
                pack_size_raw="1 L",
                in_stock=True,
                is_sponsored="",
                raw_json_file="data/raw_json/zepto/Chennai/600017/seed.json",
            )
        )
    (ws / "data/processed/collection_log.csv").write_text(
        "platform,city,pincode,area,keyword,scrape_ts,status,raw_json_files_count,items_captured,error_message,raw_json_dir\n"
        "blinkit,Bengaluru,560034,Koramangala,liquid detergent,2026-11-26T15:15:25Z,success,1,1,,data/raw_json/blinkit/Bengaluru/560034/liquid_detergent\n"
        "zepto,Chennai,600017,T Nagar,liquid detergent,2026-11-26T15:19:42Z,success,1,1,,data/raw_json/zepto/Chennai/600017/liquid_detergent\n",
        encoding="utf-8",
    )

    auth_doc = ws / "config/auth_grant.txt"
    auth_doc.write_text("Written authorisation for local fixture test", encoding="utf-8")
    (ws / "config/authorisation.local.yaml").write_text(
        "collection:\n"
        "  written_authorisation_confirmed: true\n"
        "  written_authorisation_ref: LOCAL-FIXTURE-AUTH-2026\n"
        "  written_authorisation_file: config/auth_grant.txt\n",
        encoding="utf-8",
    )

    state = _FixtureState("Delivery in 10 minutes | T Nagar, Chennai 600017", mode="complete")
    server = _run_server(state)
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        settings = load_settings(ws / "config/settings.yaml")
        settings["platforms"]["blinkit"]["base_url"] = base_url
        settings["platforms"]["blinkit"]["search_url_pattern"] = "/v1/layout/search"
        settings["collection"].update({"delay_min_seconds": 0.0, "delay_max_seconds": 0.0, "headed": False, "timeout_ms": 5000})

        summary = run_stage(
            "all",
            settings=settings,
            project_root=ws,
            platform_filter=["blinkit"],
            city_filter=["Chennai"],
            pincode_filter="600017",
            collect_if_authorized=True,
        )
    finally:
        server.shutdown()
        server.server_close()

    assert summary is not None
    assert summary["collection_mode"] == "Authorised Live"
    assert summary["source"] == "New authorised capture + Saved JSON"
    assert summary["execution_status"] == "SUCCESS"
    # Existing Bengaluru Blinkit + Chennai Zepto rows preserved alongside 22 newly captured Chennai Blinkit rows
    raw_df = pd.read_csv(ws / "data/raw/raw_listings.csv", dtype={"pincode": str, "product_id": str})
    assert len(raw_df) == 24
    assert "b-seed-1" in set(raw_df["product_id"])
    assert "z-seed-1" in set(raw_df["product_id"])

    clean_df = pd.read_csv(ws / "data/processed/listings_clean.csv", dtype={"pincode": str, "confirmed_pincode": str, "product_id": str})
    ch_blinkit = clean_df[(clean_df["platform"] == "blinkit") & (clean_df["city"] == "Chennai")]
    assert len(ch_blinkit) == 22
    assert (ch_blinkit["confirmed_pincode"] == "600017").all()
    assert (ch_blinkit["location_verification_status"] == "verified").all()
    assert (ch_blinkit["capture_status"] == "complete").all()
    assert (ws / "data/processed/reports/quickcommerce_detergent_intel.xlsx").is_file()
    assert (ws / "data/processed/reports/quickcommerce_detergent_intel.docx").is_file()


def test_duplicate_response_deduplication_and_product_counting(tmp_path: Path) -> None:
    payload = {
        "is_success": True,
        "response": {
            "snippets": [
                {
                    "widget_type": "product_card_snippet_type_2",
                    "data": {"identity": {"id": "p-1"}, "name": {"text": "Liquid Detergent A"}},
                },
                {
                    "widget_type": "product_card_snippet_type_2",
                    "data": {"identity": {"id": "p-2"}, "name": {"text": "Liquid Detergent B"}},
                },
            ]
        },
    }
    assert _count_blinkit_products([payload, payload]) == 2

    class _FakeResp:
        def __init__(self, url: str, raw: bytes) -> None:
            self.url = url
            self.status = 200
            self.headers = {"content-type": "application/json"}
            self._raw = raw

        def body(self) -> bytes:
            return self._raw

    class _FakePage:
        def __init__(self) -> None:
            self.cb = None

        def on(self, event: str, fn) -> None:
            if event == "response":
                self.cb = fn

    collector = BlinkitCollector(settings=_collector_settings("http://127.0.0.1:9999"), project_root=tmp_path)
    page = _FakePage()
    saved: list[Path] = []
    bodies: list[dict] = []
    blocked = {"reason": None}
    collector._attach_response_listener(
        page=page,
        out_dir=tmp_path / "data/raw_json/blinkit/Chennai/600017/liquid_detergent",
        run_ts_compact="20261128T090000Z",
        saved_files=saved,
        parsed_bodies=bodies,
        blocked_state=blocked,
        is_target_response=lambda r: "/v1/layout/search" in r.url,
    )
    raw = json.dumps(payload).encode("utf-8")
    assert page.cb is not None
    page.cb(_FakeResp("http://127.0.0.1:9999/v1/layout/search?page=0", raw))
    page.cb(_FakeResp("http://127.0.0.1:9999/v1/layout/search?page=0", raw))
    assert len(saved) == 1
    assert len(bodies) == 1


def test_cli_stage_all_prints_execution_summary(monkeypatch, tmp_path: Path, capsys) -> None:
    raw_path = ROOT / "data/raw/raw_listings.csv"
    before_sha = hashlib.sha256(raw_path.read_bytes()).hexdigest()

    proc = subprocess.run(
        [sys.executable, str(ROOT / "run_pipeline.py"), "--stage", "all"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == before_sha
    assert "EQ-REV PIPELINE SUMMARY" in proc.stdout
    assert "Raw observations: 684" in proc.stdout
    assert "Clean observations: 659" in proc.stdout
    assert "Analytics tables: 46" in proc.stdout
    assert "Excel report: Generated" in proc.stdout
    assert "Word report: Generated" in proc.stdout
    assert "Execution status: SUCCESS" in proc.stdout

    # Test --collect-if-authorized CLI summary in an isolated workspace so tests never hit live Blinkit
    import run_pipeline as cli_mod

    ws = _setup_minimal_offline_workspace(tmp_path)
    monkeypatch.setattr("utils.config.get_project_root", lambda: ws)
    rc = cli_mod.main(["--stage", "all", "--collect-if-authorized"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "EQ-REV PIPELINE SUMMARY" in captured.out
    assert "Collection mode: Offline (collection restricted)" in captured.out
    assert "Execution status: PARTIAL" in captured.out


def test_preflight_diagnostic_reports_playwright_auth_pending_pins_and_http429_block(tmp_path: Path) -> None:
    ws = _setup_minimal_offline_workspace(tmp_path)
    settings = load_settings(ws / "config/settings.yaml")
    diag = inspect_collection_preflight(
        settings=settings,
        project_root=ws,
        platforms_filter=["blinkit"],
        check_browser=True,
    )
    assert diag["playwright_installed"] is True
    assert diag["browser_check"]["about_blank_ok"] is True
    assert diag["authorisation"]["authorized"] is False
    assert diag["completed_count"] == 1  # Bengaluru 560034 already completed
    pending_pins = {row["pincode"] for row in diag["pending_targets"]}
    assert pending_pins == {"600017", "600040", "110001", "110016", "500081", "500034", "400050", "400076"}
    assert {row["pincode"] for row in diag["skipped_blocked_targets"]} == {"560038"}
    # /v5/carts HTTP 429 on Bengaluru 560038 is endpoint-session scoped, NOT a platform-wide Search API block
    assert diag["block_status"]["blinkit"]["blocked"] is False
    hist = diag["historical_blocks"][0]
    assert hist["pincode"] == "560038" and "429" in hist["error_message"]
    assert hist["category"] == "unrelated_endpoint_rate_limit"
    assert hist["endpoint_kind"] == "cart_api"
    assert hist["scope"] == "endpoint_session"
    assert "/v5/carts" in hist["endpoint"]

    text = format_collection_preflight(diag)
    assert "EQ-REV COLLECTION PREFLIGHT DIAGNOSTIC" in text
    assert "Chromium about:blank OK" in text
    assert "Pending targets (8):" in text
    assert "Skipped historical blocked targets (1): blinkit: Bengaluru 560038" in text
    assert "No active platform-wide block" in text
    assert "unrelated_endpoint_rate_limit" in text
    assert "endpoint_kind=cart_api" in text

    proc = subprocess.run(
        [sys.executable, str(ROOT / "run_pipeline.py"), "--stage", "collect", "--preflight", "--platform", "blinkit"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "EQ-REV COLLECTION PREFLIGHT DIAGNOSTIC" in proc.stdout


def test_historical_429_block_preserved_and_resumption_requires_explicit_renewal(tmp_path: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    ws = _setup_minimal_offline_workspace(tmp_path)
    orig_log = (ws / "data/processed/collection_log.csv").read_text(encoding="utf-8")
    assert "blinkit,Bengaluru,560038" in orig_log and "/v5/carts" in orig_log

    # Part A: Historical /v5/carts 429 on 560038 keeps 560038 isolated without blocking Chennai platform-wide
    (ws / "config/authorisation.local.yaml").write_text(
        "collection:\n"
        "  written_authorisation_confirmed: true\n"
        "  written_authorisation_ref: BLINKIT-PERM-2026-88\n",
        encoding="utf-8",
    )
    settings = load_settings(ws / "config/settings.yaml")
    diag_carts_only = inspect_collection_preflight(
        settings=settings,
        project_root=ws,
        platforms_filter=["blinkit"],
        city_filter=["Bengaluru", "Chennai"],
        resume_after_access_renewal=False,
    )
    assert diag_carts_only["block_status"]["blinkit"]["blocked"] is False
    assert {r["pincode"] for r in diag_carts_only["skipped_blocked_targets"]} == {"560038"}
    assert {r["pincode"] for r in diag_carts_only["pending_targets"]} == {"600017", "600040"}

    # Part B: Genuine Search API 429 with Retry-After IS platform-wide and enforces cooldown + renewal
    with (ws / "data/processed/collection_log.csv").open("a", newline="", encoding="utf-8") as fh:
        fh.write(
            "blinkit,Chennai,600040,Anna Nagar,liquid detergent,2026-11-26T15:00:00Z,blocked,0,0,"
            "HTTP 429 on search API https://blinkit.com/v1/layout/search [retry-after=90000s],"
            "data/raw_json/blinkit/Chennai/600040/liquid_detergent\n"
        )

    diag_search_block = inspect_collection_preflight(
        settings=settings,
        project_root=ws,
        platforms_filter=["blinkit"],
        city_filter=["Chennai"],
        force=True,
        resume_after_access_renewal=False,
    )
    assert diag_search_block["block_status"]["blinkit"]["blocked"] is True

    before_sha = hashlib.sha256((ws / "data/raw/raw_listings.csv").read_bytes()).hexdigest()
    summary_blocked = run_stage(
        "all",
        settings=settings,
        project_root=ws,
        platform_filter=["blinkit"],
        city_filter=["Chennai"],
        collect_if_authorized=True,
    )
    assert summary_blocked is not None
    assert summary_blocked["collection_mode"] == "Offline (historical block active)"
    assert summary_blocked["execution_status"] == "PARTIAL"
    assert hashlib.sha256((ws / "data/raw/raw_listings.csv").read_bytes()).hexdigest() == before_sha

    # Retry-After (90000s = 25h) still blocks if less than 25h elapsed, even with renewal flag
    from datetime import datetime, timezone
    from collectors.base import load_blocked_records
    from collectors.run_collect import evaluate_block_resumption

    (ws / "config/authorisation.local.yaml").write_text(
        "collection:\n"
        "  written_authorisation_confirmed: true\n"
        "  written_authorisation_ref: BLINKIT-PERM-2026-88\n"
        "  renewed_access_confirmed: true\n"
        "  renewed_access_ref: BLINKIT-RENEWAL-2026-01\n",
        encoding="utf-8",
    )
    plat_blocks = [r for r in load_blocked_records(ws / "data/processed/collection_log.csv") if r["scope"] == "platform"]
    ok_early, early_reason = evaluate_block_resumption(
        "blinkit",
        settings,
        ws,
        plat_blocks,
        resume_after_access_renewal=True,
        now_utc=datetime(2026, 11, 27, 15, 30, 0, tzinfo=timezone.utc),  # 24.5h elapsed < 25h Retry-After
    )
    assert ok_early is False and "90000s" in early_reason

    # After Retry-After (25h+) AND genuine renewal + permission, live fixture collection runs and flows to ETL
    state = _FixtureState("Delivery in 10 minutes | T Nagar, Chennai 600017", mode="complete")
    server = _run_server(state)
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        settings["platforms"]["blinkit"]["base_url"] = base_url
        settings["platforms"]["blinkit"]["search_url_pattern"] = "/v1/layout/search"
        settings["collection"].update({"delay_min_seconds": 0.0, "delay_max_seconds": 0.0, "headed": False, "timeout_ms": 5000})

        summary_resumed = run_stage(
            "all",
            settings=settings,
            project_root=ws,
            platform_filter=["blinkit"],
            city_filter=["Chennai"],
            pincode_filter="600017",
            collect_if_authorized=True,
            resume_after_access_renewal=True,
        )
    finally:
        server.shutdown()
        server.server_close()

    assert summary_resumed is not None
    assert summary_resumed["collection_mode"] == "Authorised Live"
    assert summary_resumed["execution_status"] == "SUCCESS"
    # Existing 636 observations preserved alongside 22 newly captured Chennai rows, and all historical blocked rows kept
    raw_df = pd.read_csv(ws / "data/raw/raw_listings.csv", dtype={"pincode": str, "product_id": str})
    assert len(raw_df) == 684 + 22
    updated_log = (ws / "data/processed/collection_log.csv").read_text(encoding="utf-8")
    assert "blinkit,Bengaluru,560038,Indiranagar,liquid detergent,2026-11-26T15:16:55Z,blocked" in updated_log
    assert "blinkit,Chennai,600017,T Nagar,liquid detergent" in updated_log


def test_location_parsing_and_browser_errors_do_not_block_unrelated_locations(monkeypatch, tmp_path: Path) -> None:
    import collectors.run_collect as run_collect
    from collectors.base import CaptureResult, load_blocked_platforms

    (tmp_path / "config").mkdir()
    for name in ("settings.yaml", "brand_map.yaml", "keywords.yaml"):
        shutil.copy2(ROOT / "config" / name, tmp_path / "config" / name)
    (tmp_path / "config/locations.yaml").write_text(
        "locations:\n"
        "  - {city: Chennai, pincode: '600017', area: T Nagar, lat: 13.0, lon: 80.2, enabled: true}\n"
        "  - {city: Chennai, pincode: '600040', area: Anna Nagar, lat: 13.1, lon: 80.2, enabled: true}\n"
        "  - {city: Delhi, pincode: '110001', area: CP, lat: 28.6, lon: 77.2, enabled: true}\n"
        "  - {city: Delhi, pincode: '110016', area: Hauz Khas, lat: 28.5, lon: 77.2, enabled: true}\n",
        encoding="utf-8",
    )
    settings = load_settings(tmp_path / "config/settings.yaml")
    settings["collection"].update({"delay_min_seconds": 0.0, "delay_max_seconds": 0.0, "headed": False})

    outcomes = {
        "600017": ("failed", "location_selection_failure", "[location_selection_failure] address mismatch"),
        "600040": ("failed", "parsing_error", "[parsing_error] zero product cards"),
        "110001": ("failed", "browser_error", "[browser_error] navigation timeout"),
        "110016": ("success", "", ""),
    }

    class _FakeCollector:
        def __init__(self, settings, project_root):
            pass

        def collect(self, browser, location, keyword_cfg):
            pin = str(location["pincode"])
            st, cat, err = outcomes[pin]
            return CaptureResult(
                platform="blinkit",
                city=location["city"],
                pincode=pin,
                area=location["area"],
                keyword=keyword_cfg["term"],
                scrape_ts="2026-11-28T09:00:00Z",
                status=st,
                raw_json_files_count=1 if st == "success" else 0,
                items_captured=22 if st == "success" else 0,
                error_message=err,
                raw_json_dir="data/raw_json/blinkit",
                saved_files=[],
                error_category=cat,
            )

    class _FakeBrowser:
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

    monkeypatch.setattr(run_collect, "BlinkitCollector", _FakeCollector)
    monkeypatch.setattr(run_collect, "ZeptoCollector", _FakeCollector)
    monkeypatch.setattr(run_collect, "sync_playwright", lambda: _FakeBrowser())

    results = run_collect.run_collection(settings=settings, project_root=tmp_path, platforms_filter=["blinkit"])
    assert [(r.pincode, r.status, r.error_category) for r in results] == [
        ("600017", "failed", "location_selection_failure"),
        ("600040", "failed", "parsing_error"),
        ("110001", "failed", "browser_error"),
        ("110016", "success", ""),
    ]
    assert load_blocked_platforms(tmp_path / "data/processed/collection_log.csv") == set()


def test_cart_api_429_enforces_server_retry_after_and_keeps_unrelated_pins_pending_when_absent(tmp_path: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    from datetime import datetime, timezone

    ws = _setup_minimal_offline_workspace(tmp_path)
    (ws / "config/authorisation.local.yaml").write_text(
        "collection:\n"
        "  written_authorisation_confirmed: true\n"
        "  written_authorisation_ref: BLINKIT-PERM-2026-88\n",
        encoding="utf-8",
    )
    settings = load_settings(ws / "config/settings.yaml")
    coll_cfg = settings["collection"]
    assert coll_cfg["delay_min_seconds"] == 10
    assert coll_cfg["delay_max_seconds"] == 20
    assert coll_cfg["max_retries"] == 0
    assert coll_cfg["retry_backoff_seconds"] == 30
    assert coll_cfg["target_results_per_search"] == 30
    assert coll_cfg["max_scrolls"] == 2
    assert coll_cfg["headed"] is True
    assert coll_cfg["timeout_ms"] == 30000
    assert coll_cfg["abort_status_codes"] == [403, 429]

    # Case 1: /v5/carts 429 WITHOUT Retry-After does NOT invent a synthetic cooldown or mark Search API blocked.
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with (ws / "data/processed/collection_log.csv").open("a", newline="", encoding="utf-8") as fh:
        fh.write(
            f"blinkit,Mumbai,400076,Powai,liquid detergent,{now_iso},blocked,0,0,"
            "HTTP 429 received from cart API https://blinkit.com/v5/carts [endpoint_kind=cart_api] [status=429] [retry-after=none],"
            "data/raw_json/blinkit/Mumbai/400076/liquid_detergent\n"
        )

    diag_no_retry_after = inspect_collection_preflight(
        settings=settings,
        project_root=ws,
        platforms_filter=["blinkit"],
        city_filter=["Mumbai"],
        resume_after_access_renewal=False,
    )
    assert diag_no_retry_after["block_status"]["blinkit"]["blocked"] is False
    assert {r["pincode"] for r in diag_no_retry_after["pending_targets"]} == {"400050"}
    assert {r["pincode"] for r in diag_no_retry_after["skipped_blocked_targets"]} == {"400076"}

    # Case 2: When server DOES supply Retry-After, Blinkit stays blocked strictly for that server cooldown window.
    with (ws / "data/processed/collection_log.csv").open("a", newline="", encoding="utf-8") as fh:
        fh.write(
            f"blinkit,Chennai,600017,T Nagar,liquid detergent,{now_iso},blocked,0,0,"
            "HTTP 429 received from cart API https://blinkit.com/v5/carts [endpoint_kind=cart_api] [status=429] [retry-after=120s],"
            "data/raw_json/blinkit/Chennai/600017/liquid_detergent\n"
        )

    diag_active = inspect_collection_preflight(
        settings=settings,
        project_root=ws,
        platforms_filter=["blinkit"],
        city_filter=["Chennai"],
        pincode_filter="600017",
        force=True,
        resume_after_access_renewal=True,
    )
    assert diag_active["block_status"]["blinkit"]["blocked"] is True
    assert diag_active["ready_for_live_collection"] is False
    assert "Retry-After cooldown" in diag_active["block_status"]["blinkit"]["reason"]

    # Backdate the logged cart 429 block so its explicit 120s Retry-After has elapsed, without renewal
    old_ts = "2026-11-28T00:00:00Z"
    _write_nov26_baseline_log(ws / "data/processed/collection_log.csv")
    with (ws / "data/processed/collection_log.csv").open("a", newline="", encoding="utf-8") as fh:
        fh.write(
            f"blinkit,Chennai,600017,T Nagar,liquid detergent,{old_ts},blocked,0,0,"
            "HTTP 429 received from cart API https://blinkit.com/v5/carts [endpoint_kind=cart_api] [status=429] [retry-after=120s],"
            "data/raw_json/blinkit/Chennai/600017/liquid_detergent\n"
        )

    # Without renewal, forced pilot on 600017 is refused while unrelated Chennai 600040 stays pending
    diag_no_renewal = inspect_collection_preflight(
        settings=settings,
        project_root=ws,
        platforms_filter=["blinkit"],
        city_filter=["Chennai"],
        pincode_filter="600017",
        force=True,
        resume_after_access_renewal=False,
    )
    assert diag_no_renewal["block_status"]["blinkit"]["blocked"] is False
    assert diag_no_renewal["ready_for_live_collection"] is False
    assert any("renewed_access_confirmed=true" in r for r in diag_no_renewal["blocking_reasons"])

    # Once access restoration is confirmed + --resume-after-access-renewal, zero-capture Chennai 600017 resumes cleanly
    # while captured partial Bengaluru 560038 (items_captured=24) remains skipped and preserved.
    (ws / "config/authorisation.local.yaml").write_text(
        "collection:\n"
        "  written_authorisation_confirmed: true\n"
        "  written_authorisation_ref: BLINKIT-PERM-2026-88\n"
        "  renewed_access_confirmed: true\n"
        "  renewed_access_ref: BLINKIT-CART-RESTORED-2026\n",
        encoding="utf-8",
    )
    diag_restored = inspect_collection_preflight(
        settings=settings,
        project_root=ws,
        platforms_filter=["blinkit"],
        city_filter=["Bengaluru", "Chennai"],
        resume_after_access_renewal=True,
    )
    assert diag_restored["ready_for_live_collection"] is True
    assert {r["pincode"] for r in diag_restored["pending_targets"]} == {"600017", "600040"}
    assert {r["pincode"] for r in diag_restored["skipped_blocked_targets"]} == {"560038"}
