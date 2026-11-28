"""Collection orchestrator across configured platforms, locations, and keywords."""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:  # pragma: no cover - optional for offline-only test/cloud installs
    sync_playwright = None  # type: ignore[assignment]

from collectors.base import (
    CaptureResult,
    append_collection_log,
    jittered_delay,
    load_blocked_platforms,
    load_completed_keys,
)
from collectors.blinkit import BlinkitCollector
from collectors.zepto import ZeptoCollector
from etl.verification import record_session_sidecars
from utils.config import load_keywords, load_locations, resolve_path
from utils.logging_config import get_logger


def _validate_locations(locations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enabled = [loc for loc in locations if loc.get("enabled")]
    if not enabled:
        raise ValueError(
            "No enabled locations found in config/locations.yaml. "
            "Populate and enable real locations first."
        )
    for loc in enabled:
        for req in ("city", "pincode", "area", "lat", "lon"):
            if loc.get(req) in (None, "", "PLACEHOLDER"):
                raise ValueError(f"Invalid location entry missing {req!r}: {loc}")
    return enabled


def _validate_keywords(keywords: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enabled = [kw for kw in keywords if kw.get("enabled")]
    if not enabled:
        raise ValueError("No enabled keywords found in config/keywords.yaml.")
    return enabled


def run_collection(
    settings: dict[str, Any],
    project_root: Path,
    platforms_filter: list[str] | None = None,
    pincode_filter: str | None = None,
    keyword_filter: str | None = None,
    force: bool = False,
    city_filter: list[str] | None = None,
) -> list[CaptureResult]:
    """Execute Playwright collection for all enabled (platform, location, keyword) combinations."""
    logger = get_logger("collectors.run_collect")

    config_dir = project_root / "config"
    locations = _validate_locations(load_locations(config_dir))
    keywords = _validate_keywords(load_keywords(config_dir))

    if city_filter:
        wanted_cities = {str(c).strip().casefold() for c in city_filter if str(c).strip()}
        locations = [loc for loc in locations if str(loc.get("city", "")).strip().casefold() in wanted_cities]
        if not locations:
            raise ValueError(f"No enabled location matched city_filter={city_filter!r}")

    if pincode_filter:
        locations = [loc for loc in locations if str(loc["pincode"]) == str(pincode_filter)]
        if not locations:
            raise ValueError(f"No enabled location matched pincode={pincode_filter!r}")

    if keyword_filter:
        keywords = [kw for kw in keywords if kw["term"] == keyword_filter or kw.get("slug") == keyword_filter]
        if not keywords:
            raise ValueError(f"No enabled keyword matched keyword={keyword_filter!r}")

    platforms_cfg = settings.get("platforms", {})
    active_platforms = [
        name
        for name in ("blinkit", "zepto")
        if platforms_cfg.get(name, {}).get("enabled", True)
        and (not platforms_filter or name in platforms_filter)
    ]
    if not active_platforms:
        raise ValueError("No enabled platforms selected for collection.")

    coll_cfg = settings.get("collection", {})
    headed = bool(coll_cfg.get("headed", True))
    delay_min = float(coll_cfg.get("delay_min_seconds", 3.0))
    delay_max = float(coll_cfg.get("delay_max_seconds", 6.0))

    log_csv_path = resolve_path(
        settings.get("paths", {}).get("collection_log_csv", "data/processed/collection_log.csv"),
        project_root,
    )
    completed = set() if force else load_completed_keys(log_csv_path)
    blocked_platforms = load_blocked_platforms(log_csv_path)
    if force:
        # --force is not permission to clear the recorded Blinkit 429 block.
        # Keep the historical Zepto behaviour unchanged.
        blocked_platforms.discard("zepto")

    collectors = {
        "blinkit": BlinkitCollector(settings=settings, project_root=project_root),
        "zepto": ZeptoCollector(settings=settings, project_root=project_root),
    }

    results: list[CaptureResult] = []
    platforms_to_run = []
    for platform in active_platforms:
        if platform in blocked_platforms:
            logger.warning(
                "Skipping platform %s (previously logged as 'blocked' in collection_log.csv).",
                platform,
            )
            continue
        # Check if all combinations for this platform are already completed
        pending = [
            (str(loc["pincode"]), str(kw["term"]))
            for loc in locations
            for kw in keywords
            if (platform, str(loc["pincode"]), str(kw["term"])) not in completed
        ]
        if not pending:
            logger.info("All configured combinations already collected for platform=%s.", platform)
            continue
        platforms_to_run.append(platform)

    if not platforms_to_run:
        logger.info("No pending collection work (idempotent skip).")
        return results

    if sync_playwright is None:
        raise ModuleNotFoundError(
            "Playwright is required to execute collection. Install collector dependencies via: "
            "pip install -r requirements-collect.txt"
        )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        try:
            for platform in platforms_to_run:
                collector = collectors[platform]
                platform_blocked = False
                for loc in locations:
                    pincode = str(loc["pincode"])
                    for kw in keywords:
                        term = str(kw["term"])
                        if (platform, pincode, term) in completed:
                            logger.info(
                                "Skipping already-collected (%s, %s, %r) [use --force to re-collect]",
                                platform,
                                pincode,
                                term,
                            )
                            continue

                        res = collector.collect(browser=browser, location=loc, keyword_cfg=kw)
                        append_collection_log(log_csv_path, res)
                        if res.saved_files and res.status in {"success", "partial"}:
                            session = {
                                "platform": res.platform,
                                "city": res.city,
                                "pincode": str(res.pincode),
                                "keyword": res.keyword,
                                "scrape_ts": res.scrape_ts,
                            }
                            loc_rows: list[dict[str, str]] = []
                            comp_rows: list[dict[str, str]] = []
                            if (
                                res.location_verification_status == "verified"
                                and res.confirmed_pincode
                                and res.location_evidence
                                and (project_root / res.location_evidence).is_file()
                            ):
                                loc_rows.append(
                                    {
                                        **session,
                                        "location_verified": "true",
                                        "confirmed_city": res.city,
                                        "confirmed_pincode": str(res.confirmed_pincode),
                                        "location_evidence": res.location_evidence,
                                        "resolved_location": res.resolved_location,
                                    }
                                )
                            if (
                                res.status == "success"
                                and res.pagination_complete
                                and res.pagination_evidence
                                and (project_root / res.pagination_evidence).is_file()
                            ):
                                comp_rows.append(
                                    {
                                        **session,
                                        "completeness_verified": "true",
                                        "pagination_evidence": res.pagination_evidence,
                                    }
                                )
                            record_session_sidecars(project_root, loc_rows, comp_rows)
                        results.append(res)

                        if res.status == "blocked":
                            logger.error(
                                "Stopping %s collection due to block on %s (%s): %s",
                                platform,
                                pincode,
                                loc.get("city"),
                                res.error_message,
                            )
                            platform_blocked = True
                            break

                        jittered_delay(delay_min, delay_max)
                    if platform_blocked:
                        break
        finally:
            browser.close()

    logger.info(
        "Collection run finished: %d executed (%d success, %d non-success)",
        len(results),
        sum(1 for r in results if r.status == "success"),
        sum(1 for r in results if r.status != "success"),
    )
    return results
