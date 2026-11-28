"""Shared Playwright collector utilities: compliant delays, retries, block detection, and logging."""

from __future__ import annotations

import csv
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlparse

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Response

from utils.config import resolve_path
from utils.logging_config import get_logger

COLLECTION_LOG_COLUMNS = [
    "platform",
    "city",
    "pincode",
    "area",
    "keyword",
    "scrape_ts",
    "status",
    "raw_json_files_count",
    "items_captured",
    "error_message",
    "raw_json_dir",
]

BLOCK_TEXT_MARKERS = (
    "captcha",
    "verify you are human",
    "attention required",
    "access denied",
    "just a moment",
    "enable javascript and cookies",
    "pardon our interruption",
    "too many requests",
)


class CollectionBlockedError(RuntimeError):
    """Raised immediately on HTTP 403/429 or CAPTCHA/bot-protection challenges."""

    def __init__(
        self,
        message: str,
        saved_files: list[Path] | None = None,
        items_captured: int = 0,
    ) -> None:
        super().__init__(message)
        self.saved_files = list(saved_files or [])
        self.items_captured = int(items_captured)


@dataclass
class CaptureResult:
    """Result summary for one (platform, location, keyword) collection attempt."""

    platform: str
    city: str
    pincode: str
    area: str
    keyword: str
    scrape_ts: str
    status: str
    raw_json_files_count: int
    items_captured: int
    error_message: str
    raw_json_dir: str
    saved_files: list[Path]
    resolved_location: str = ""
    confirmed_pincode: str | None = None
    location_verification_status: str = "unverified"
    location_evidence: str = ""
    pagination_complete: bool = False
    pagination_evidence: str = ""


def jittered_delay(min_seconds: float, max_seconds: float) -> float:
    """Sleep for a jittered duration in [min_seconds, max_seconds] without using stdlib random."""
    low = max(0.0, float(min_seconds))
    high = max(low, float(max_seconds))
    span_ms = int((high - low) * 1000)
    offset_ms = secrets.randbelow(span_ms + 1) if span_ms > 0 else 0
    duration = low + (offset_ms / 1000.0)
    time.sleep(duration)
    return duration


def utc_timestamp_compact(dt: datetime | None = None) -> str:
    """Return a UTC filename-safe timestamp."""
    now = dt or datetime.now(timezone.utc)
    return now.strftime("%Y%m%dT%H%M%SZ")


def utc_timestamp_iso(dt: datetime | None = None) -> str:
    """Return an ISO-8601 UTC timestamp."""
    now = dt or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def keyword_to_slug(keyword_cfg: dict[str, Any]) -> str:
    """Return filesystem-safe slug for a keyword config item."""
    if keyword_cfg.get("slug"):
        return str(keyword_cfg["slug"]).strip()
    term = str(keyword_cfg["term"]).strip().lower()
    return "_".join(term.split())


def check_page_for_block(page: Page, platform: str) -> None:
    """Inspect current page content for CAPTCHA or bot-protection walls and abort if found."""
    try:
        body_text = page.locator("body").inner_text(timeout=3000).lower()
    except Exception:
        return

    for marker in BLOCK_TEXT_MARKERS:
        if marker in body_text:
            # Guard against benign marketing copy containing words like 'verify' unless exact challenge phrases.
            raise CollectionBlockedError(
                f"Detected anti-bot/CAPTCHA marker {marker!r} on {platform} ({page.url})"
            )


def append_collection_log(log_csv_path: Path, result: CaptureResult) -> None:
    """Append one collection status record to collection_log.csv, creating header if needed."""
    log_csv_path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = log_csv_path.exists() and log_csv_path.stat().st_size > 0
    with log_csv_path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLLECTION_LOG_COLUMNS)
        if not file_exists:
            writer.writeheader()
        writer.writerow(
            {
                "platform": result.platform,
                "city": result.city,
                "pincode": result.pincode,
                "area": result.area,
                "keyword": result.keyword,
                "scrape_ts": result.scrape_ts,
                "status": result.status,
                "raw_json_files_count": result.raw_json_files_count,
                "items_captured": result.items_captured,
                "error_message": result.error_message,
                "raw_json_dir": result.raw_json_dir,
            }
        )


def load_completed_keys(log_csv_path: Path) -> set[tuple[str, str, str]]:
    """Return set of (platform, pincode, keyword) already recorded as success."""
    if not log_csv_path.exists() or log_csv_path.stat().st_size == 0:
        return set()
    completed: set[tuple[str, str, str]] = set()
    with log_csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if row.get("status") == "success":
                completed.add(
                    (
                        str(row.get("platform", "")).strip(),
                        str(row.get("pincode", "")).strip(),
                        str(row.get("keyword", "")).strip(),
                    )
                )
    return completed


def load_blocked_platforms(log_csv_path: Path) -> set[str]:
    """Return platforms that have a recorded 'blocked' status in collection_log.csv."""
    return {row["platform"] for row in load_blocked_records(log_csv_path)}


def load_blocked_records(log_csv_path: Path) -> list[dict[str, str]]:
    """Return historical 'blocked' records from collection_log.csv with normalised fields."""
    if not log_csv_path.exists() or log_csv_path.stat().st_size == 0:
        return []
    records: list[dict[str, str]] = []
    with log_csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if str(row.get("status", "")).strip().lower() == "blocked":
                records.append(
                    {
                        "platform": str(row.get("platform", "")).strip().lower(),
                        "city": str(row.get("city", "")).strip(),
                        "pincode": str(row.get("pincode", "")).strip(),
                        "area": str(row.get("area", "")).strip(),
                        "keyword": str(row.get("keyword", "")).strip(),
                        "scrape_ts": str(row.get("scrape_ts", "")).strip(),
                        "error_message": str(row.get("error_message", "")).strip(),
                    }
                )
    return records


class BaseCollector:
    """Base Playwright response-interception collector with retry, backoff, and compliance guards."""

    platform: str = "base"

    def __init__(self, settings: dict[str, Any], project_root: Path) -> None:
        self.settings = settings
        self.project_root = project_root
        self.logger = get_logger(f"collectors.{self.platform}")

        coll_cfg = settings.get("collection", {})
        self.delay_min = float(coll_cfg.get("delay_min_seconds", 3.0))
        self.delay_max = float(coll_cfg.get("delay_max_seconds", 6.0))
        self.max_retries = int(coll_cfg.get("max_retries", 2))
        self.retry_backoff = float(coll_cfg.get("retry_backoff_seconds", 5.0))
        self.min_results = int(coll_cfg.get("min_results_per_search", 20))
        self.target_results = int(coll_cfg.get("target_results_per_search", 30))
        self.max_scrolls = int(coll_cfg.get("max_scrolls", 4))
        self.timeout_ms = int(coll_cfg.get("timeout_ms", 30000))
        self.abort_statuses = {int(c) for c in coll_cfg.get("abort_status_codes", [403, 429])}

        paths_cfg = settings.get("paths", {})
        self.raw_json_root = resolve_path(paths_cfg.get("raw_json_dir", "data/raw_json"), project_root)

        plat_cfg = settings.get("platforms", {}).get(self.platform, {})
        self.base_url = plat_cfg.get("base_url")
        self.search_url_pattern = plat_cfg.get("search_url_pattern")
        if not self.base_url or not self.search_url_pattern:
            raise ValueError(
                f"Platform {self.platform!r} base_url/search_url_pattern missing in settings.yaml. "
                "Complete Phase 1 API mapping first."
            )

    def _output_dir(self, city: str, pincode: str, keyword_slug: str) -> Path:
        return self.raw_json_root / self.platform / city / str(pincode) / keyword_slug

    def _save_raw_response(
        self,
        out_dir: Path,
        raw_bytes: bytes,
        run_ts_compact: str,
        page_seq: int,
    ) -> Path:
        """Persist untouched API JSON response bytes to a run-timestamped file."""
        out_dir.mkdir(parents=True, exist_ok=True)
        # Validate JSON parseability strictly without altering raw bytes saved to disk.
        json.loads(raw_bytes.decode("utf-8"))
        file_path = out_dir / f"{run_ts_compact}_p{page_seq:02d}.json"
        file_path.write_bytes(raw_bytes)
        return file_path

    def _new_context(self, browser: Browser) -> BrowserContext:
        return browser.new_context(viewport={"width": 1366, "height": 860})

    def _sleep_compliant(self, reason: str) -> None:
        slept = jittered_delay(self.delay_min, self.delay_max)
        self.logger.debug("Compliant delay %.2fs (%s)", slept, reason)

    def _attach_response_listener(
        self,
        page: Page,
        out_dir: Path,
        run_ts_compact: str,
        saved_files: list[Path],
        parsed_bodies: list[dict[str, Any]],
        blocked_state: dict[str, str | None],
        is_target_response: Callable[[Response], bool],
    ) -> None:
        target_host = urlparse(self.base_url).netloc
        seen_digests: set[str] = set()

        def on_response(resp: Response) -> None:
            if resp.status in self.abort_statuses and (
                self.platform in resp.url or "zepto" in resp.url or (target_host and target_host in resp.url)
            ):
                blocked_state["reason"] = f"HTTP {resp.status} received from {resp.url}"
                return

            if not is_target_response(resp):
                return

            if resp.status in self.abort_statuses:
                blocked_state["reason"] = f"HTTP {resp.status} on search API {resp.url}"
                return
            if resp.status != 200:
                self.logger.warning("Non-200 search response status=%s url=%s", resp.status, resp.url)
                return

            ct = resp.headers.get("content-type", "")
            if "json" not in ct.lower():
                return

            try:
                raw_bytes = resp.body()
                digest = hashlib.sha256(raw_bytes).hexdigest()
                if digest in seen_digests:
                    self.logger.debug("Skipping duplicate %s search response (sha256=%s)", self.platform, digest[:12])
                    return
                payload = json.loads(raw_bytes.decode("utf-8"))
                if isinstance(payload, dict) and payload.get("is_success") is False:
                    err_text = json.dumps(payload).lower()
                    if any(marker in err_text for marker in BLOCK_TEXT_MARKERS) or "429" in err_text or "403" in err_text:
                        blocked_state["reason"] = f"API challenge/rejection payload received from {resp.url}"
                    else:
                        self.logger.warning("Skipping unsuccessful %s JSON payload (is_success=false) from %s", self.platform, resp.url)
                    return
                saved_path = self._save_raw_response(
                    out_dir=out_dir,
                    raw_bytes=raw_bytes,
                    run_ts_compact=run_ts_compact,
                    page_seq=len(saved_files),
                )
                seen_digests.add(digest)
                saved_files.append(saved_path)
                parsed_bodies.append(payload)
                self.logger.info(
                    "Captured %s search JSON (%d bytes) -> %s",
                    self.platform,
                    len(raw_bytes),
                    saved_path.relative_to(self.project_root),
                )
            except Exception as exc:
                self.logger.warning("Failed saving intercepted response from %s: %s", resp.url, exc)

        page.on("response", on_response)

    def _run_once(
        self,
        browser: Browser,
        location: dict[str, Any],
        keyword_cfg: dict[str, Any],
    ) -> CaptureResult:
        raise NotImplementedError

    def collect(
        self,
        browser: Browser,
        location: dict[str, Any],
        keyword_cfg: dict[str, Any],
    ) -> CaptureResult:
        """Run collection with retries and immediate abort on CAPTCHA/403/429."""
        city = str(location["city"])
        pincode = str(location["pincode"])
        area = str(location["area"])
        keyword = str(keyword_cfg["term"])
        keyword_slug = keyword_to_slug(keyword_cfg)
        out_dir = self._output_dir(city=city, pincode=pincode, keyword_slug=keyword_slug)
        rel_out_dir = str(out_dir.relative_to(self.project_root))

        last_error = ""
        for attempt in range(1, self.max_retries + 2):
            scrape_ts = utc_timestamp_iso()
            try:
                self.logger.info(
                    "Collecting %s | %s (%s - %s) | %r | attempt %d/%d",
                    self.platform,
                    city,
                    pincode,
                    area,
                    keyword,
                    attempt,
                    self.max_retries + 1,
                )
                result = self._run_once(browser=browser, location=location, keyword_cfg=keyword_cfg)
                return result
            except CollectionBlockedError as exc:
                self.logger.error("BLOCKED (aborting immediately, no retry/evasion): %s", exc)
                return CaptureResult(
                    platform=self.platform,
                    city=city,
                    pincode=pincode,
                    area=area,
                    keyword=keyword,
                    scrape_ts=scrape_ts,
                    status="blocked",
                    raw_json_files_count=len(exc.saved_files),
                    items_captured=exc.items_captured,
                    error_message=str(exc),
                    raw_json_dir=rel_out_dir,
                    saved_files=exc.saved_files,
                )
            except ValueError as exc:
                last_error = str(exc)
                self.logger.error("Location or schema validation failed cleanly without retry: %s", last_error)
                break
            except Exception as exc:
                last_error = str(exc)
                self.logger.warning(
                    "Attempt %d failed for %s | %s | %s: %s",
                    attempt,
                    self.platform,
                    pincode,
                    keyword,
                    last_error,
                )
                if attempt <= self.max_retries:
                    wait_s = self.retry_backoff * attempt
                    self.logger.info("Backing off %.1fs before retry...", wait_s)
                    time.sleep(wait_s)

        return CaptureResult(
            platform=self.platform,
            city=city,
            pincode=pincode,
            area=area,
            keyword=keyword,
            scrape_ts=utc_timestamp_iso(),
            status="failed",
            raw_json_files_count=0,
            items_captured=0,
            error_message=last_error,
            raw_json_dir=rel_out_dir,
            saved_files=[],
        )
