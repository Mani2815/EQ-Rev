"""Shared Playwright collector utilities: compliant delays, retries, block detection, and logging."""

from __future__ import annotations

import csv
from email.utils import parsedate_to_datetime
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass, field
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

CART_ENDPOINT_PATTERN = re.compile(r"/(?:v\d+/)?carts?(?:/|$)", re.IGNORECASE)
SAFE_RATE_LIMIT_HEADER_KEYS = (
    "retry-after",
    "retry-after-ms",
    "x-retry-after",
    "x-retry-after-ms",
    "ratelimit-limit",
    "ratelimit-remaining",
    "ratelimit-reset",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
    "x-ratelimit-policy",
    "cf-ray",
    "server",
)


class CollectionBlockedError(RuntimeError):
    """Raised immediately on HTTP 403/429 or CAPTCHA/bot-protection challenges."""

    def __init__(
        self,
        message: str,
        saved_files: list[Path] | None = None,
        items_captured: int = 0,
        category: str = "search_api_rate_limit",
        scope: str = "platform",
        endpoint_url: str = "",
        retry_after_seconds: float | None = None,
        endpoint_kind: str = "",
        status_code: int | None = None,
        response_headers: dict[str, str] | None = None,
        response_error: str = "",
    ) -> None:
        super().__init__(message)
        self.saved_files = list(saved_files or [])
        self.items_captured = int(items_captured)
        self.category = category
        self.scope = scope
        self.endpoint_url = endpoint_url
        self.retry_after_seconds = retry_after_seconds
        self.endpoint_kind = endpoint_kind
        self.status_code = status_code
        self.response_headers = dict(response_headers or {})
        self.response_error = str(response_error or "")


class LocationSelectionError(ValueError):
    """Raised when delivery-location selection or address verification fails (per-PIN only)."""


class SchemaParsingError(RuntimeError):
    """Raised when intercepted payloads fail schema/product-card extraction (per-PIN only)."""


class BrowserSessionError(RuntimeError):
    """Raised on Playwright/navigation/browser failures unrelated to rate limits (per-PIN only)."""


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
    error_category: str = ""
    retry_after_seconds: float | None = None
    endpoint_kind: str = ""
    status_code: int | None = None
    response_headers: dict[str, str] = field(default_factory=dict)
    response_error: str = ""
    cart_api_responses: list[dict[str, Any]] = field(default_factory=list)
    search_api_statuses: list[int] = field(default_factory=list)
    http_status_counts: dict[int, int] = field(default_factory=dict)
    search_submitted: bool = False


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
                f"Detected anti-bot/CAPTCHA marker {marker!r} on {platform} ({page.url})",
                category="captcha_challenge",
                scope="platform",
                endpoint_url=page.url,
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


def parse_retry_after_seconds(value: str | None, now_utc: datetime | None = None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date) into non-negative seconds."""
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return float(max(0, int(raw)))
    try:
        target_dt = parsedate_to_datetime(raw)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=timezone.utc)
        ref = now_utc or datetime.now(timezone.utc)
        return max(0.0, (target_dt.astimezone(timezone.utc) - ref).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def extract_retry_after_from_message(message: str) -> float | None:
    """Extract Retry-After delay recorded in a collection_log error_message."""
    match = re.search(r"retry-after=([0-9]+(?:\.[0-9]+)?)s", str(message or ""), re.IGNORECASE)
    if match:
        try:
            return max(0.0, float(match.group(1)))
        except ValueError:
            return None
    return None


def classify_endpoint_kind(url: str, req_type: str = "", search_url_pattern: str = "") -> str:
    """Distinguish search API, cart API, document, and other endpoints from URL/request type."""
    target_url = str(url or "")
    path = urlparse(target_url).path or target_url
    hints = tuple(h for h in (*SEARCH_ENDPOINT_HINTS, search_url_pattern) if h)
    if any(h in target_url for h in hints):
        return "search_api"
    if CART_ENDPOINT_PATTERN.search(path):
        return "cart_api"
    if str(req_type or "").casefold() == "document":
        return "document"
    return "other_endpoint"


def _read_response_headers(resp: Any) -> dict[str, str]:
    """Safely read HTTP response headers from a Playwright Response or test mock."""
    raw_headers: Any = {}
    all_headers_fn = getattr(resp, "all_headers", None)
    if callable(all_headers_fn):
        try:
            raw_headers = all_headers_fn() or {}
        except Exception:
            raw_headers = {}
    if not raw_headers and hasattr(resp, "headers"):
        try:
            raw_headers = getattr(resp, "headers") or {}
        except Exception:
            raw_headers = {}
    if not isinstance(raw_headers, dict):
        return {}
    return {
        str(k).strip().casefold(): str(v).strip()
        for k, v in raw_headers.items()
        if str(k).strip()
    }


def _read_response_error_message(resp: Any) -> str:
    """Safely extract a compact error message from an HTTP 403/429 JSON or text body."""
    headers = _read_response_headers(resp)
    ct = headers.get("content-type", "").lower()
    if ct and not any(tok in ct for tok in ("json", "text", "xml", "problem", "javascript")):
        return ""

    raw_text = ""
    text_fn = getattr(resp, "text", None)
    if callable(text_fn):
        try:
            raw_text = str(text_fn() or "")
        except Exception:
            raw_text = ""
    elif callable(getattr(resp, "body", None)):
        try:
            raw_bytes = resp.body() or b""
            if isinstance(raw_bytes, bytes):
                raw_text = raw_bytes[:4096].decode("utf-8", errors="replace")
            else:
                raw_text = str(raw_bytes)[:4096]
        except Exception:
            raw_text = ""

    raw_text = raw_text.strip()
    if not raw_text:
        return ""

    try:
        parsed = json.loads(raw_text)
    except Exception:
        parsed = None

    if isinstance(parsed, dict):
        for key in ("message", "error_message", "error", "detail", "error_description", "title"):
            val = parsed.get(key)
            if isinstance(val, dict):
                val = val.get("message") or val.get("error") or val.get("detail")
            if isinstance(val, str) and val.strip():
                return " ".join(val.split())[:180]
        if parsed.get("code") is not None:
            return f"code={parsed.get('code')}"[:180]
    elif isinstance(parsed, str) and parsed.strip():
        return " ".join(parsed.split())[:180]

    lowered = raw_text.casefold()
    if "<html" in lowered or "<!doctype" in lowered:
        title_match = re.search(r"<title>(.*?)</title>", raw_text, re.IGNORECASE | re.DOTALL)
        if title_match:
            return " ".join(title_match.group(1).split())[:160]
        return ""
    return " ".join(raw_text.split())[:160]


def extract_http_block_details(resp: Any, now_utc: datetime | None = None) -> dict[str, Any]:
    """Inspect HTTP 403/429 headers (Retry-After, RateLimit-*) and response body error message."""
    headers = _read_response_headers(resp)
    ref_utc = now_utc or datetime.now(timezone.utc)
    retry_after_seconds: float | None = None
    retry_after_source = "none"

    for key in ("retry-after", "x-retry-after"):
        parsed = parse_retry_after_seconds(headers.get(key), now_utc=ref_utc)
        if parsed is not None:
            retry_after_seconds = parsed
            retry_after_source = key
            break

    if retry_after_seconds is None:
        for key in ("retry-after-ms", "x-retry-after-ms"):
            raw_ms = headers.get(key, "")
            if raw_ms:
                try:
                    retry_after_seconds = max(0.0, float(raw_ms) / 1000.0)
                    retry_after_source = key
                    break
                except ValueError:
                    pass

    if retry_after_seconds is None:
        for key in ("ratelimit-reset", "x-ratelimit-reset"):
            raw_reset = headers.get(key, "")
            if raw_reset:
                try:
                    val = float(raw_reset)
                    if val >= 1_000_000_000:
                        retry_after_seconds = max(0.0, val - ref_utc.timestamp())
                    else:
                        retry_after_seconds = max(0.0, val)
                    retry_after_source = key
                    break
                except ValueError:
                    pass

    diag_headers = {
        k: headers[k]
        for k in SAFE_RATE_LIMIT_HEADER_KEYS
        if k in headers and headers[k]
    }
    response_error = _read_response_error_message(resp)
    return {
        "retry_after_seconds": retry_after_seconds,
        "retry_after_source": retry_after_source,
        "headers": diag_headers,
        "response_error": response_error,
    }


def format_block_error_message(
    *,
    status: int | None,
    endpoint_url: str,
    endpoint_kind: str,
    retry_after_seconds: float | None = None,
    headers: dict[str, str] | None = None,
    response_error: str = "",
    blocked_at: str = "",
    session_id: str = "",
) -> str:
    """Format an auditable rate-limit error summary preserving URL parsing and Retry-After tags."""
    status_str = f"HTTP {status}" if status is not None else "HTTP block"
    if endpoint_kind == "search_api":
        base = f"{status_str} on search API {endpoint_url}"
    elif endpoint_kind == "document":
        base = f"{status_str} on document {endpoint_url}"
    elif endpoint_kind == "cart_api":
        base = f"{status_str} received from cart API {endpoint_url}"
    else:
        base = f"{status_str} received from non-search endpoint {endpoint_url}"

    parts = [base, f"[endpoint_kind={endpoint_kind or 'other_endpoint'}]"]
    if status is not None:
        parts.append(f"[status={status}]")
    if retry_after_seconds is not None:
        parts.append(f"[retry-after={int(round(retry_after_seconds))}s]")
    else:
        parts.append("[retry-after=none]")
    if blocked_at:
        parts.append(f"[blocked_at={blocked_at}]")
    if session_id:
        parts.append(f"[session={session_id}]")
    if headers:
        hdr_summary = ", ".join(f"{k}={v}" for k, v in sorted(headers.items()))
        parts.append(f"[headers={hdr_summary}]")
    else:
        parts.append("[headers=none]")
    if response_error:
        clean_err = " ".join(str(response_error).replace("]", ")").split())[:180]
        parts.append(f"[response_error={clean_err}]")
    return " ".join(parts)


def load_blocked_platforms(log_csv_path: Path) -> set[str]:
    """Return platforms with platform-wide historical blocks (search API / document / CAPTCHA).

    Unrelated single-endpoint 429s (for example /v5/carts on a single PIN) remain
    recorded per-(platform, pincode, keyword) in blocked records without poisoning
    unrelated cities platform-wide.
    """
    return {
        row["platform"]
        for row in load_blocked_records(log_csv_path)
        if row.get("scope", "platform") == "platform"
    }


SEARCH_ENDPOINT_HINTS = ("/v1/layout/search", "/search-federator-service/api/v1/search")


def classify_blocked_record(record: dict[str, str], search_url_pattern: str = "") -> dict[str, str]:
    """Classify a logged 'blocked' entry by failure category, endpoint kind, and scope."""
    err = str(record.get("error_message", "") or "").strip()
    lower = err.casefold()
    url_match = re.search(r"https?://\S+", err)
    endpoint_url = url_match.group(0).rstrip(".,;)") if url_match else ""
    endpoint_path = urlparse(endpoint_url).path if endpoint_url else ""
    endpoint_kind = classify_endpoint_kind(endpoint_url, search_url_pattern=search_url_pattern)
    if "document" in lower and endpoint_kind == "other_endpoint":
        endpoint_kind = "document"

    resp_err_match = re.search(r"\[response_error=([^\]]+)\]", err)
    response_error = resp_err_match.group(1).strip() if resp_err_match else ""
    hdr_match = re.search(r"\[headers=([^\]]+)\]", err)
    headers_summary = hdr_match.group(1).strip() if hdr_match else ""

    if any(tok in lower for tok in ("captcha", "anti-bot", "verify you are human", "access denied", "api challenge")):
        return {
            "category": "captcha_challenge",
            "scope": "platform",
            "endpoint": endpoint_url,
            "endpoint_kind": "challenge",
            "headers_summary": headers_summary,
            "response_error": response_error,
            "explanation": "CAPTCHA or bot-protection challenge triggered during collection",
        }

    hints = tuple(h for h in (*SEARCH_ENDPOINT_HINTS, search_url_pattern) if h)
    if "search api" in lower or any(h in endpoint_url for h in hints):
        return {
            "category": "search_api_rate_limit",
            "scope": "platform",
            "endpoint": endpoint_url,
            "endpoint_kind": "search_api",
            "headers_summary": headers_summary,
            "response_error": response_error,
            "explanation": f"Search API endpoint ({endpoint_path or 'search'}) returned rate-limit/access block",
        }

    if "document" in lower:
        return {
            "category": "search_api_rate_limit",
            "scope": "platform",
            "endpoint": endpoint_url,
            "endpoint_kind": "document",
            "headers_summary": headers_summary,
            "response_error": response_error,
            "explanation": f"Top-level document navigation ({endpoint_path or endpoint_url}) returned HTTP 403/429",
        }

    if endpoint_path:
        if endpoint_kind == "cart_api":
            desc = (
                f"Cart API endpoint ({endpoint_path}) returned HTTP 403/429 during "
                f"{record.get('city', '')} {record.get('pincode', '')}; distinct from search API rate limit"
            )
        else:
            desc = (
                f"Non-search endpoint ({endpoint_path}) returned HTTP 403/429 during "
                f"{record.get('city', '')} {record.get('pincode', '')}; not a search API rate limit"
            )
        return {
            "category": "unrelated_endpoint_rate_limit",
            "scope": "endpoint_session",
            "endpoint": endpoint_url,
            "endpoint_kind": endpoint_kind,
            "headers_summary": headers_summary,
            "response_error": response_error,
            "explanation": desc,
        }

    return {
        "category": "search_api_rate_limit",
        "scope": "platform",
        "endpoint": endpoint_url,
        "endpoint_kind": endpoint_kind,
        "headers_summary": headers_summary,
        "response_error": response_error,
        "explanation": err or "Unspecified platform access block",
    }


def load_blocked_records(log_csv_path: Path) -> list[dict[str, str]]:
    """Return historical 'blocked' records from collection_log.csv enriched with endpoint classification."""
    if not log_csv_path.exists() or log_csv_path.stat().st_size == 0:
        return []
    records: list[dict[str, str]] = []
    with log_csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if str(row.get("status", "")).strip().lower() == "blocked":
                rec = {
                    "platform": str(row.get("platform", "")).strip().lower(),
                    "city": str(row.get("city", "")).strip(),
                    "pincode": str(row.get("pincode", "")).strip(),
                    "area": str(row.get("area", "")).strip(),
                    "keyword": str(row.get("keyword", "")).strip(),
                    "scrape_ts": str(row.get("scrape_ts", "")).strip(),
                    "items_captured": str(row.get("items_captured", "0")).strip(),
                    "raw_json_files_count": str(row.get("raw_json_files_count", "0")).strip(),
                    "error_message": str(row.get("error_message", "")).strip(),
                }
                rec.update(classify_blocked_record(rec))
                records.append(rec)
    return records


class BaseCollector:
    """Base Playwright response-interception collector with retry, backoff, and compliance guards."""

    platform: str = "base"

    def __init__(self, settings: dict[str, Any], project_root: Path) -> None:
        self.settings = settings
        self.project_root = project_root
        self.logger = get_logger(f"collectors.{self.platform}")

        coll_cfg = settings.get("collection", {})
        self.delay_min = float(coll_cfg.get("delay_min_seconds", 10.0))
        self.delay_max = float(coll_cfg.get("delay_max_seconds", 20.0))
        self.max_retries = int(coll_cfg.get("max_retries", 0))
        self.retry_backoff = float(coll_cfg.get("retry_backoff_seconds", 30.0))
        self.min_results = int(coll_cfg.get("min_results_per_search", 20))
        self.target_results = int(coll_cfg.get("target_results_per_search", 30))
        self.max_scrolls = int(coll_cfg.get("max_scrolls", 2))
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

    def _log_rate_limit_event(
        self,
        *,
        city: str,
        pincode: str,
        keyword: str,
        endpoint: str,
        endpoint_kind: str,
        status_code: int | None,
        timestamp: str,
        retry_after_seconds: float | None,
        headers: dict[str, str] | None,
        response_error: str,
        items_captured_before_block: int,
    ) -> None:
        hdrs = headers or {}
        ra_disp = f"{int(round(retry_after_seconds))}s" if retry_after_seconds is not None else "none"
        status_disp = str(status_code) if status_code is not None else "none"
        tag = f"HTTP_{status_code}" if status_code is not None else "HTTP_BLOCK"
        self.logger.error(
            "%s | platform=%s | city=%s | pincode=%s | keyword=%s | endpoint=%s | endpoint_kind=%s | "
            "status_code=%s | timestamp=%s | retry_after=%s | server=%s | cf_ray=%s | response_error=%s | "
            "items_captured_before_block=%d",
            tag,
            self.platform,
            city or "unknown",
            pincode or "unknown",
            keyword or "unknown",
            endpoint or "unknown",
            endpoint_kind or "other_endpoint",
            status_disp,
            timestamp or "unknown",
            ra_disp,
            hdrs.get("server") or "none",
            hdrs.get("cf-ray") or "none",
            response_error or "none",
            int(items_captured_before_block),
        )

    def _attach_response_listener(
        self,
        page: Page,
        out_dir: Path,
        run_ts_compact: str,
        saved_files: list[Path],
        parsed_bodies: list[dict[str, Any]],
        blocked_state: dict[str, Any],
        is_target_response: Callable[[Response], bool],
        session_label: str = "",
        session_meta: dict[str, str] | None = None,
        telemetry: dict[str, Any] | None = None,
        count_items: Callable[[], int] | None = None,
    ) -> None:
        target_host = urlparse(self.base_url).netloc
        seen_digests: set[str] = set()
        meta = session_meta or {}
        tel = telemetry if telemetry is not None else {}
        tel.setdefault("cart_api_responses", [])
        tel.setdefault("search_api_statuses", [])
        tel.setdefault("http_status_counts", {})

        def on_response(resp: Response) -> None:
            is_search_api = bool(self.search_url_pattern and self.search_url_pattern in resp.url)
            is_target = is_target_response(resp)
            host_matches = bool(
                (target_host and target_host in resp.url)
                or (self.platform in resp.url)
            )
            req_type = str(getattr(getattr(resp, "request", None), "resource_type", "") or "").lower()
            endpoint_kind = classify_endpoint_kind(
                resp.url,
                req_type=req_type,
                search_url_pattern=str(self.search_url_pattern or ""),
            )
            if is_target:
                endpoint_kind = "search_api"

            if host_matches or is_target:
                counts = tel["http_status_counts"]
                counts[resp.status] = int(counts.get(resp.status, 0)) + 1
                if endpoint_kind == "cart_api":
                    tel["cart_api_responses"].append({"url": resp.url, "status": resp.status})
                elif endpoint_kind == "search_api":
                    tel["search_api_statuses"].append(resp.status)

            if resp.status in self.abort_statuses:
                if is_target or endpoint_kind == "search_api":
                    category = "search_api_rate_limit"
                    scope = "platform"
                    endpoint_kind = "search_api"
                elif host_matches and endpoint_kind == "document":
                    category = "search_api_rate_limit"
                    scope = "platform"
                elif host_matches:
                    category = "unrelated_endpoint_rate_limit"
                    scope = "endpoint_session"
                else:
                    return

                # Preserve existing higher/equal priority block without log spam across concurrent responses
                if blocked_state.get("reason") and (
                    blocked_state.get("scope") == "platform" or scope != "platform"
                ):
                    return

                details = extract_http_block_details(resp)
                blocked_ts = utc_timestamp_iso()
                captured_now = count_items() if count_items is not None else len(parsed_bodies)
                reason_msg = format_block_error_message(
                    status=resp.status,
                    endpoint_url=resp.url,
                    endpoint_kind=endpoint_kind,
                    retry_after_seconds=details["retry_after_seconds"],
                    headers=details["headers"],
                    response_error=details["response_error"],
                    blocked_at=blocked_ts,
                    session_id=session_label or self.platform,
                )
                blocked_state["reason"] = reason_msg
                blocked_state["category"] = category
                blocked_state["scope"] = scope
                blocked_state["endpoint"] = resp.url
                blocked_state["endpoint_kind"] = endpoint_kind
                blocked_state["status_code"] = resp.status
                blocked_state["retry_after_seconds"] = details["retry_after_seconds"]
                blocked_state["response_headers"] = details["headers"]
                blocked_state["response_error"] = details["response_error"]
                blocked_state["blocked_at"] = blocked_ts
                blocked_state["telemetry"] = tel

                self._log_rate_limit_event(
                    city=meta.get("city", ""),
                    pincode=meta.get("pincode", ""),
                    keyword=meta.get("keyword", ""),
                    endpoint=resp.url,
                    endpoint_kind=endpoint_kind,
                    status_code=resp.status,
                    timestamp=blocked_ts,
                    retry_after_seconds=details["retry_after_seconds"],
                    headers=details["headers"],
                    response_error=details["response_error"],
                    items_captured_before_block=captured_now,
                )
                return

            if not is_target:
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
                        blocked_ts = utc_timestamp_iso()
                        blocked_state["reason"] = (
                            f"API challenge/rejection payload received from {resp.url} "
                            f"[endpoint_kind=challenge] [blocked_at={blocked_ts}]"
                            + (f" [session={session_label}]" if session_label else "")
                        )
                        blocked_state["category"] = "captcha_challenge"
                        blocked_state["scope"] = "platform"
                        blocked_state["endpoint"] = resp.url
                        blocked_state["endpoint_kind"] = "challenge"
                        blocked_state["status_code"] = resp.status
                        blocked_state["blocked_at"] = blocked_ts
                        blocked_state["telemetry"] = tel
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
        session_id = f"{self.platform}/{city}/{pincode}/{keyword_slug}"
        out_dir = self._output_dir(city=city, pincode=pincode, keyword_slug=keyword_slug)
        rel_out_dir = str(out_dir.relative_to(self.project_root))

        last_error = ""
        last_category = ""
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
                err_msg = str(exc)
                if "[session=" not in err_msg:
                    err_msg = f"{err_msg} [session={session_id}]"
                if "[blocked_at=" not in err_msg:
                    err_msg = f"{err_msg} [blocked_at={scrape_ts}]"
                if "[items_captured_before_block=" not in err_msg:
                    err_msg = f"{err_msg} [items_captured_before_block={exc.items_captured}]"
                self._log_rate_limit_event(
                    city=city,
                    pincode=pincode,
                    keyword=keyword,
                    endpoint=exc.endpoint_url,
                    endpoint_kind=exc.endpoint_kind,
                    status_code=exc.status_code,
                    timestamp=scrape_ts,
                    retry_after_seconds=exc.retry_after_seconds,
                    headers=exc.response_headers,
                    response_error=exc.response_error,
                    items_captured_before_block=exc.items_captured,
                )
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
                    error_message=err_msg,
                    raw_json_dir=rel_out_dir,
                    saved_files=exc.saved_files,
                    error_category=exc.category,
                    retry_after_seconds=exc.retry_after_seconds,
                    endpoint_kind=exc.endpoint_kind,
                    status_code=exc.status_code,
                    response_headers=exc.response_headers,
                    response_error=exc.response_error,
                )
            except LocationSelectionError as exc:
                last_error = f"[location_selection_failure] {exc}"
                last_category = "location_selection_failure"
                self.logger.error("Location selection/verification failed cleanly (per-PIN only, no retry): %s", exc)
                break
            except SchemaParsingError as exc:
                last_error = f"[parsing_error] {exc}"
                last_category = "parsing_error"
                self.logger.error("Search payload parsing failed (per-PIN only, no retry): %s", exc)
                break
            except ValueError as exc:
                last_error = f"[location_selection_failure] {exc}"
                last_category = "location_selection_failure"
                self.logger.error("Validation failed cleanly without retry (per-PIN only): %s", exc)
                break
            except Exception as exc:
                last_error = f"[browser_error] {exc}"
                last_category = "browser_error"
                self.logger.warning(
                    "Attempt %d browser/session error for %s | %s | %s (does not block other locations): %s",
                    attempt,
                    self.platform,
                    pincode,
                    keyword,
                    exc,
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
            error_category=last_category,
        )
