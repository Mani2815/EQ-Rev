"""Collection orchestrator across configured platforms, locations, and keywords."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:  # pragma: no cover - optional for offline-only test/cloud installs
    sync_playwright = None  # type: ignore[assignment]

from collectors.base import (
    CaptureResult,
    append_collection_log,
    classify_blocked_record,
    extract_retry_after_from_message,
    jittered_delay,
    load_blocked_platforms,
    load_blocked_records,
    load_completed_keys,
)
from collectors.blinkit import BlinkitCollector
from collectors.zepto import ZeptoCollector
from etl.verification import record_session_sidecars
from utils.config import (
    effective_collection_config,
    evaluate_platform_authorisation,
    is_valid_reference,
    load_keywords,
    load_locations,
    resolve_path,
)
from utils.logging_config import get_logger

BLOCK_COOLDOWN_HOURS = 24.0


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


def verify_playwright_browser(headless: bool = True) -> dict[str, Any]:
    """Verify Playwright and Chromium launch lifecycle safely against about:blank only."""
    if sync_playwright is None:
        return {
            "installed": False,
            "chromium_launch_ok": False,
            "about_blank_ok": False,
            "browser_version": "",
            "error": "Playwright package is not installed in the active environment",
        }

    browser = None
    context = None
    page = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            version = str(getattr(browser, "version", "") or "")
            context = browser.new_context(viewport={"width": 1366, "height": 860})
            page = context.new_page()
            page.goto("about:blank", timeout=10000)
            url = page.url
            page.close()
            page = None
            context.close()
            context = None
            browser.close()
            browser = None
            return {
                "installed": True,
                "chromium_launch_ok": True,
                "about_blank_ok": url == "about:blank",
                "browser_version": version,
                "error": "" if url == "about:blank" else f"Unexpected URL after about:blank: {url!r}",
            }
    except Exception as exc:
        return {
            "installed": True,
            "chromium_launch_ok": False,
            "about_blank_ok": False,
            "browser_version": "",
            "error": str(exc),
        }
    finally:
        for obj in (page, context, browser):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass


def _parse_utc_iso(ts_str: str) -> datetime | None:
    raw = str(ts_str or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        return datetime.fromisoformat(raw).astimezone(timezone.utc)
    except ValueError:
        return None


def evaluate_block_resumption(
    platform: str,
    settings: dict[str, Any],
    project_root: Path,
    blocked_records: list[dict[str, str]],
    resume_after_access_renewal: bool = False,
    now_utc: datetime | None = None,
) -> tuple[bool, str]:
    """Check whether a historically blocked platform meets all requirements for cautious resumption.

    Historical block rows in collection_log.csv are never deleted or bypassed via --force.
    """
    plat_blocks = [r for r in blocked_records if r.get("platform") == platform]
    if not plat_blocks:
        return True, "no historical block recorded"

    latest = plat_blocks[-1]
    latest_ts = latest.get("scrape_ts", "")
    info = classify_blocked_record(latest) if "category" not in latest else latest
    latest_desc = (
        f"{latest.get('city', '')} {latest.get('pincode', '')} at {latest_ts or 'unknown time'} "
        f"[{info.get('category', 'blocked')}, scope={info.get('scope', 'platform')}: {latest.get('error_message', '')}]"
    )

    if not resume_after_access_renewal:
        return (
            False,
            f"historical block logged on {latest_desc}; pass --resume-after-access-renewal only after written authorisation, renewed access confirmation, and >={int(BLOCK_COOLDOWN_HOURS)}h cooldown",
        )

    auth_ok, auth_reason = evaluate_platform_authorisation(settings, project_root=project_root)
    if not auth_ok:
        return False, f"cannot resume {platform} while platform authorisation is absent ({auth_reason})"

    coll_cfg = effective_collection_config(settings, project_root=project_root)
    if coll_cfg.get("renewed_access_confirmed") is not True or not is_valid_reference(coll_cfg.get("renewed_access_ref")):
        return (
            False,
            f"renewed_access_confirmed=true and valid renewed_access_ref are required in config/authorisation.local.yaml or config/settings.yaml to resume after {latest_desc}",
        )

    parsed_ts = _parse_utc_iso(latest_ts)
    if parsed_ts is None:
        return False, f"historical block timestamp is unparseable ({latest_ts!r}); refusing automatic resumption"

    retry_after_s = extract_retry_after_from_message(latest.get("error_message", ""))
    required_cooldown = max(
        timedelta(hours=BLOCK_COOLDOWN_HOURS),
        timedelta(seconds=retry_after_s or 0.0),
    )
    current = now_utc or datetime.now(timezone.utc)
    if (current - parsed_ts) < required_cooldown:
        return (
            False,
            f"cooldown period ({int(required_cooldown.total_seconds())}s required) has not elapsed since block {latest_ts}",
        )

    return (
        True,
        f"resumption acknowledged via {str(coll_cfg['renewed_access_ref']).strip()} (historical block on {latest_desc} preserved in collection_log.csv)",
    )


def evaluate_active_platform_blocks(
    settings: dict[str, Any],
    project_root: Path,
    active_platforms: list[str],
    log_csv_path: Path,
    force: bool = False,
    resume_after_access_renewal: bool = False,
) -> dict[str, dict[str, Any]]:
    """Shared platform-wide block gate used by preflight diagnostics, run_collection, and CLI."""
    blocked_platforms_raw = load_blocked_platforms(log_csv_path)
    blocked_records = load_blocked_records(log_csv_path)
    status_by_platform: dict[str, dict[str, Any]] = {}
    for plat in active_platforms:
        if plat not in blocked_platforms_raw or (plat == "zepto" and force):
            status_by_platform[plat] = {"blocked": False, "reason": "no active platform-wide block"}
            continue
        plat_records = [r for r in blocked_records if r["platform"] == plat and r.get("scope", "platform") == "platform"]
        if not plat_records:
            plat_records = [r for r in blocked_records if r["platform"] == plat] or [
                {"platform": plat, "city": "", "pincode": "", "scrape_ts": "", "error_message": "logged blocked"}
            ]
        can_resume, resume_reason = evaluate_block_resumption(
            platform=plat,
            settings=settings,
            project_root=project_root,
            blocked_records=plat_records,
            resume_after_access_renewal=resume_after_access_renewal,
        )
        status_by_platform[plat] = {"blocked": not can_resume, "reason": resume_reason}
    return status_by_platform


def _select_targets(
    settings: dict[str, Any],
    project_root: Path,
    platforms_filter: list[str] | None = None,
    pincode_filter: str | None = None,
    keyword_filter: str | None = None,
    city_filter: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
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
    return locations, keywords, active_platforms


def inspect_collection_preflight(
    settings: dict[str, Any],
    project_root: Path,
    platforms_filter: list[str] | None = None,
    pincode_filter: str | None = None,
    keyword_filter: str | None = None,
    city_filter: list[str] | None = None,
    force: bool = False,
    check_browser: bool = False,
    resume_after_access_renewal: bool = False,
) -> dict[str, Any]:
    """Diagnose Playwright/Chromium readiness, written authorisation, pending targets, and historical blocks."""
    target_error = ""
    try:
        locations, keywords, active_platforms = _select_targets(
            settings=settings,
            project_root=project_root,
            platforms_filter=platforms_filter,
            pincode_filter=pincode_filter,
            keyword_filter=keyword_filter,
            city_filter=city_filter,
        )
    except (FileNotFoundError, ValueError) as exc:
        locations, keywords = [], []
        active_platforms = [
            name
            for name in ("blinkit", "zepto")
            if settings.get("platforms", {}).get(name, {}).get("enabled", True)
            and (not platforms_filter or name in platforms_filter)
        ]
        target_error = str(exc)
    log_csv_path = resolve_path(
        settings.get("paths", {}).get("collection_log_csv", "data/processed/collection_log.csv"),
        project_root,
    )
    completed = set() if force else load_completed_keys(log_csv_path)
    blocked_records = load_blocked_records(log_csv_path)

    playwright_installed = sync_playwright is not None
    browser_check = verify_playwright_browser(headless=True) if check_browser else None
    auth_ok, auth_reason = evaluate_platform_authorisation(settings, project_root=project_root)

    blocked_keys = {
        (b["platform"], b["pincode"], b["keyword"])
        for b in blocked_records
    }
    pending_targets: list[dict[str, str]] = []
    skipped_blocked_targets: list[dict[str, str]] = []
    completed_count = 0
    for plat in active_platforms:
        for loc in locations:
            pin = str(loc["pincode"])
            for kw in keywords:
                term = str(kw["term"])
                entry = {
                    "platform": plat,
                    "city": str(loc["city"]),
                    "pincode": pin,
                    "area": str(loc["area"]),
                    "keyword": term,
                }
                if (plat, pin, term) in completed:
                    completed_count += 1
                elif (plat, pin, term) in blocked_keys and (not force or str(pincode_filter or "") != pin):
                    skipped_blocked_targets.append(entry)
                else:
                    pending_targets.append(entry)

    block_status = evaluate_active_platform_blocks(
        settings=settings,
        project_root=project_root,
        active_platforms=active_platforms,
        log_csv_path=log_csv_path,
        force=force,
        resume_after_access_renewal=resume_after_access_renewal,
    )

    blocking_reasons: list[str] = []
    if not playwright_installed:
        blocking_reasons.append("Playwright package is not installed")
    elif browser_check is not None and not browser_check.get("about_blank_ok"):
        blocking_reasons.append(f"Chromium about:blank check failed: {browser_check.get('error', '')}")
    if not auth_ok:
        blocking_reasons.append(f"Written platform authorisation unavailable: {auth_reason}")
    for plat in active_platforms:
        if block_status[plat]["blocked"]:
            blocking_reasons.append(f"Historical block active for {plat}: {block_status[plat]['reason']}")
    if target_error:
        blocking_reasons.append(f"Target config issue: {target_error}")
    elif not pending_targets:
        blocking_reasons.append("No pending (platform, pincode, keyword) targets remain")

    return {
        "playwright_installed": playwright_installed,
        "browser_check": browser_check,
        "authorisation": {"authorized": auth_ok, "reason": auth_reason},
        "active_platforms": active_platforms,
        "completed_count": completed_count,
        "pending_targets": pending_targets,
        "skipped_blocked_targets": skipped_blocked_targets,
        "historical_blocks": blocked_records,
        "block_status": block_status,
        "blocking_reasons": blocking_reasons,
        "ready_for_live_collection": len(blocking_reasons) == 0,
    }


def format_collection_preflight(diag: dict[str, Any]) -> str:
    """Render human-readable collection preflight report without mutating project files."""
    pw_line = "Installed" if diag["playwright_installed"] else "Not installed (install via pip install -r requirements-collect.txt)"
    browser_check = diag.get("browser_check")
    if isinstance(browser_check, dict):
        if browser_check.get("about_blank_ok"):
            pw_line += f" | Chromium about:blank OK (v{browser_check.get('browser_version') or 'unknown'})"
        else:
            pw_line += f" | Chromium about:blank FAILED ({browser_check.get('error', 'unknown')})"

    auth = diag["authorisation"]
    auth_line = f"Authorised (ref={auth['reason']})" if auth["authorized"] else f"NOT authorised ({auth['reason']})"

    def _group_targets(items: list[dict[str, str]]) -> str:
        grouped: dict[str, list[str]] = {}
        for row in items:
            grouped.setdefault(row["platform"], []).append(f"{row['city']} {row['pincode']}")
        return (
            "; ".join(f"{plat}: {', '.join(locs)}" for plat, locs in sorted(grouped.items()))
            if grouped
            else "None"
        )

    pending = diag["pending_targets"]
    pending_desc = _group_targets(pending)
    skipped_blocked = diag.get("skipped_blocked_targets") or []
    skipped_blocked_desc = _group_targets(skipped_blocked)

    blocks = diag["historical_blocks"]
    if blocks:
        block_lines = [
            f"{b['platform'].title()} {b['city']} {b['pincode']} @ {b['scrape_ts']} "
            f"[category={b.get('category', 'unknown')}, scope={b.get('scope', 'unknown')}] "
            f"({b['error_message']} — {b.get('explanation', '')})"
            for b in blocks
        ]
        hist_line = "; ".join(block_lines)
    else:
        hist_line = "None logged in collection_log.csv"

    active_blocks = [
        f"{plat}: {info['reason']}"
        for plat, info in sorted(diag["block_status"].items())
        if info["blocked"]
    ]
    if active_blocks:
        block_gate_line = "; ".join(active_blocks)
    elif skipped_blocked:
        block_gate_line = f"No active platform-wide block ({len(skipped_blocked)} historical session block isolated per PIN)"
    else:
        block_gate_line = "No active platform-wide block"
    reasons = "; ".join(diag["blocking_reasons"]) if diag["blocking_reasons"] else "None (ready for authorised live run)"

    return "\n".join(
        [
            "",
            "EQ-REV COLLECTION PREFLIGHT DIAGNOSTIC",
            "",
            f"Playwright / Chromium: {pw_line}",
            f"Written authorisation: {auth_line}",
            f"Completed logged targets: {diag['completed_count']}",
            f"Skipped historical blocked targets ({len(skipped_blocked)}): {skipped_blocked_desc}",
            f"Pending targets ({len(pending)}): {pending_desc}",
            f"Historical block records: {hist_line}",
            f"Historical block gate: {block_gate_line}",
            "Failure isolation policy: location_selection_failure, parsing_error, and browser_error log status='failed' per PIN and never block unrelated locations",
            f"Ready for live collection: {'YES' if diag['ready_for_live_collection'] else 'NO'}",
            f"Preventing launch / collection: {reasons}",
            "",
        ]
    )


def run_collection(
    settings: dict[str, Any],
    project_root: Path,
    platforms_filter: list[str] | None = None,
    pincode_filter: str | None = None,
    keyword_filter: str | None = None,
    force: bool = False,
    city_filter: list[str] | None = None,
    resume_after_access_renewal: bool = False,
) -> list[CaptureResult]:
    """Execute Playwright collection for all enabled (platform, location, keyword) combinations."""
    logger = get_logger("collectors.run_collect")

    locations, keywords, active_platforms = _select_targets(
        settings=settings,
        project_root=project_root,
        platforms_filter=platforms_filter,
        pincode_filter=pincode_filter,
        keyword_filter=keyword_filter,
        city_filter=city_filter,
    )

    coll_cfg = settings.get("collection", {})
    headed = bool(coll_cfg.get("headed", True))
    delay_min = float(coll_cfg.get("delay_min_seconds", 3.0))
    delay_max = float(coll_cfg.get("delay_max_seconds", 6.0))

    log_csv_path = resolve_path(
        settings.get("paths", {}).get("collection_log_csv", "data/processed/collection_log.csv"),
        project_root,
    )
    completed = set() if force else load_completed_keys(log_csv_path)
    blocked_records = load_blocked_records(log_csv_path)
    block_status = evaluate_active_platform_blocks(
        settings=settings,
        project_root=project_root,
        active_platforms=active_platforms,
        log_csv_path=log_csv_path,
        force=force,
        resume_after_access_renewal=resume_after_access_renewal,
    )

    collectors = {
        "blinkit": BlinkitCollector(settings=settings, project_root=project_root),
        "zepto": ZeptoCollector(settings=settings, project_root=project_root),
    }

    blocked_key_set = {
        (r["platform"], r["pincode"], r["keyword"])
        for r in blocked_records
    }

    results: list[CaptureResult] = []
    platforms_to_run = []
    for platform in active_platforms:
        if block_status[platform]["blocked"]:
            logger.warning(
                "Skipping platform %s (%s).",
                platform,
                block_status[platform]["reason"],
            )
            continue
        elif any(r["platform"] == platform for r in blocked_records):
            logger.info(
                "Proceeding for %s on unblocked targets (%d endpoint-session record(s) isolated per PIN).",
                platform,
                sum(1 for r in blocked_records if r["platform"] == platform),
            )
        # Check if all combinations for this platform are already completed
        pending = [
            (str(loc["pincode"]), str(kw["term"]))
            for loc in locations
            for kw in keywords
            if (platform, str(loc["pincode"]), str(kw["term"])) not in completed
            and (
                (platform, str(loc["pincode"]), str(kw["term"])) not in blocked_key_set
                or (force and str(pincode_filter or "") == str(loc["pincode"]))
            )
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
                        if (platform, pincode, term) in blocked_key_set and (not force or str(pincode_filter or "") != pincode):
                            logger.warning(
                                "Preserving historical blocked session (%s, %s, %r); skipping automatic retry (requires explicit single-PIN pilot --pincode %s --force after renewal).",
                                platform,
                                pincode,
                                term,
                                pincode,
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
                                "Stopping %s collection [%s] due to rate-limit/access restriction on %s (%s): %s",
                                platform,
                                res.error_category or "blocked",
                                pincode,
                                loc.get("city"),
                                res.error_message,
                            )
                            platform_blocked = True
                            break
                        if res.status == "failed":
                            logger.warning(
                                "Non-blocking per-PIN failure [%s] on %s %s (%s): %s — remaining locations unaffected",
                                res.error_category or "failed",
                                platform,
                                pincode,
                                loc.get("city"),
                                res.error_message,
                            )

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
