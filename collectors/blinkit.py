"""Blinkit Playwright collector using real response interception."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page, Response

from collectors.base import (
    BaseCollector,
    CaptureResult,
    CollectionBlockedError,
    LocationSelectionError,
    SchemaParsingError,
    check_page_for_block,
    keyword_to_slug,
    parse_retry_after_seconds,
    utc_timestamp_compact,
    utc_timestamp_iso,
)


@dataclass(frozen=True)
class LocationResolution:
    """Structured outcome of validating Blinkit's visible delivery header."""

    requested_city: str
    requested_pincode: str
    resolved_location: str
    confirmed_pincode: str | None
    location_verification_status: str
    location_evidence: str = ""


def _count_blinkit_products(payloads: list[dict[str, Any]]) -> int:
    seen_ids: set[str] = set()
    anon_count = 0
    for body in payloads:
        snippets = (body.get("response") or {}).get("snippets") or []
        for s in snippets:
            if not isinstance(s, dict) or s.get("widget_type") != "product_card_snippet_type_2":
                continue
            data = s.get("data") or {}
            cart_item = ((data.get("atc_action") or {}).get("add_to_cart") or {}).get("cart_item") or {}
            pid = (data.get("identity") or {}).get("id") or data.get("product_id") or cart_item.get("product_id")
            if pid is not None and str(pid).strip():
                seen_ids.add(str(pid).strip())
            else:
                anon_count += 1
    return len(seen_ids) + anon_count


def _has_blinkit_next_page(payloads: list[dict[str, Any]]) -> bool:
    if not payloads:
        return False
    pagination = (payloads[-1].get("response") or {}).get("pagination") or {}
    return bool(pagination.get("next_url"))


def _verify_delivery_address(address: str, city: str, area: str, pincode: str) -> None:
    """Fail closed unless the visible header matches the requested city and area.

    A header without a matching 6-digit PIN establishes a city/area text match only;
    it does not independently verify the requested PIN for downstream comparisons.
    """
    def normalise(value: str) -> str:
        return " ".join(re.findall(r"\w+", str(value).casefold()))

    text, expected_city, expected_area = map(normalise, (address, city, area))
    if not text or not expected_city or not expected_area:
        raise LocationSelectionError("Delivery location verification failed: missing visible address, city or area")
    if any(term in text for term in ("not serviceable", "unserviceable", "no store nearby", "not delivering", "delivery unavailable")):
        raise LocationSelectionError("Delivery location verification failed: address is not serviceable")
    city_matches = f" {expected_city} " in f" {text} " or (expected_city == "bengaluru" and " bangalore " in f" {text} ")
    if not city_matches or f" {expected_area} " not in f" {text} ":
        raise LocationSelectionError("Delivery location verification failed: visible address does not match the requested city and area")
    other_cities = {"bengaluru", "bangalore", "chennai", "delhi", "hyderabad", "mumbai"} - {expected_city}
    if expected_city in {"bengaluru", "bangalore"}:
        other_cities -= {"bengaluru", "bangalore"}
    if any(f" {other} " in f" {text} " for other in other_cities):
        raise LocationSelectionError("Delivery location verification failed: visible address contains a conflicting city")
    displayed_pins = re.findall(r"(?<!\d)\d{6}(?!\d)", address)
    if displayed_pins and any(pin != str(pincode) for pin in displayed_pins):
        raise LocationSelectionError("Delivery location verification failed: displayed PIN differs from the requested PIN")


def resolve_delivery_location(
    address: str,
    city: str,
    area: str,
    pincode: str,
    evidence_path: str = "",
    project_root: Path | None = None,
) -> LocationResolution:
    """Validate visible delivery text and verify PIN only when supported by display and evidence."""
    _verify_delivery_address(address, city, area, pincode)
    cleaned = " ".join(str(address).split())
    displayed_pins = re.findall(r"(?<!\d)\d{6}(?!\d)", cleaned)
    has_matching_pin = str(pincode) in displayed_pins

    has_valid_evidence = False
    if evidence_path:
        if project_root is not None:
            base = project_root.resolve()
            candidate = (base / evidence_path).resolve()
            has_valid_evidence = candidate.is_relative_to(base) and candidate.is_file() and candidate.stat().st_size > 0
        else:
            has_valid_evidence = True

    verified = has_matching_pin and has_valid_evidence
    return LocationResolution(
        requested_city=str(city),
        requested_pincode=str(pincode),
        resolved_location=cleaned,
        confirmed_pincode=str(pincode) if verified else None,
        location_verification_status="verified" if verified else "unverified",
        location_evidence=evidence_path if verified else "",
    )


class BlinkitCollector(BaseCollector):
    """Collects Blinkit search responses via Playwright page.on('response')."""

    platform: str = "blinkit"

    def _set_location(
        self,
        page: Page,
        location: dict[str, Any],
        blocked_state: dict[str, str | None],
        evidence_rel_path: str = "",
    ) -> LocationResolution:
        city = str(location["city"])
        pincode = str(location["pincode"])
        area = str(location["area"])
        pin_query = f"{pincode}, {city}"
        area_query = f"{area}, {city}"

        def _poll_count(locator_fn, max_wait_ms: int) -> None:
            elapsed = 0
            step_ms = 200
            while elapsed < max_wait_ms:
                if blocked_state["reason"]:
                    return
                try:
                    if locator_fn().count() > 0:
                        return
                except Exception:
                    pass
                page.wait_for_timeout(step_ms)
                elapsed += step_ms

        loc_input = page.locator("input[name='select-locality']").first
        if loc_input.count() == 0 or not loc_input.is_visible():
            loc_bar = page.locator("[class*='LocationBar__Container']").first
            if loc_bar.count() > 0:
                loc_bar.click(force=True, timeout=self.timeout_ms)
                page.wait_for_timeout(400)

        loc_input = page.locator("input[name='select-locality']").first
        loc_input.wait_for(state="visible", timeout=self.timeout_ms)
        loc_input.click()
        loc_input.fill(pin_query)
        _poll_count(lambda: page.locator("[class*='LocationSearchList__LocationDetailContainer']").first, min(self.timeout_ms, 3000))

        def _raise_if_blocked() -> None:
            if blocked_state.get("reason"):
                raise CollectionBlockedError(
                    str(blocked_state["reason"]),
                    category=str(blocked_state.get("category") or "search_api_rate_limit"),
                    scope=str(blocked_state.get("scope") or "platform"),
                    endpoint_url=str(blocked_state.get("endpoint") or ""),
                    retry_after_seconds=blocked_state.get("retry_after_seconds"),
                )

        if blocked_state["reason"]:
            _raise_if_blocked()

        sugg = page.locator("[class*='LocationSearchList__LocationDetailContainer']").first
        if sugg.count() == 0:
            loc_input.fill(area_query)
            _poll_count(lambda: page.locator("[class*='LocationSearchList__LocationDetailContainer']").first, min(self.timeout_ms, 3000))
            sugg = page.locator("[class*='LocationSearchList__LocationDetailContainer']").first

        if sugg.count() == 0:
            raise LocationSelectionError(f"No Blinkit location suggestions appeared for {pin_query!r} or {area_query!r}")

        loc_bar = page.locator("[class*='LocationBar__Container']").first
        before_bar = loc_bar.inner_text(timeout=2000) if loc_bar.count() > 0 else ""
        sugg.click(timeout=self.timeout_ms)

        elapsed = 0
        bar_text = before_bar
        while elapsed < min(self.timeout_ms, 4000):
            if blocked_state["reason"]:
                _raise_if_blocked()
            bar_text = loc_bar.inner_text(timeout=5000) if loc_bar.count() > 0 else ""
            norm_bar = " ".join(bar_text.casefold().split())
            if bar_text != before_bar or str(pincode) in norm_bar or city.casefold() in norm_bar:
                break
            page.wait_for_timeout(200)
            elapsed += 200
        if blocked_state["reason"]:
            _raise_if_blocked()

        # Validate city/area/PIN match before writing any verification evidence file.
        _verify_delivery_address(bar_text, city, area, pincode)
        root = getattr(self, "project_root", None)
        saved_evidence = ""
        if evidence_rel_path and root is not None and bar_text.strip():
            displayed_pins = re.findall(r"(?<!\d)\d{6}(?!\d)", bar_text)
            if str(pincode) in displayed_pins:
                target = Path(root) / evidence_rel_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(" | ".join(bar_text.splitlines()), encoding="utf-8")
                saved_evidence = evidence_rel_path

        resolution = resolve_delivery_location(
            bar_text,
            city=city,
            area=area,
            pincode=pincode,
            evidence_path=saved_evidence,
            project_root=Path(root) if root is not None else None,
        )
        self.logger.info(
            "Blinkit location bar resolved to: %s (status=%s)",
            resolution.resolved_location,
            resolution.location_verification_status,
        )
        return resolution

    def _run_once(
        self,
        browser: Browser,
        location: dict[str, Any],
        keyword_cfg: dict[str, Any],
    ) -> CaptureResult:
        city = str(location["city"])
        pincode = str(location["pincode"])
        area = str(location["area"])
        keyword = str(keyword_cfg["term"])
        keyword_slug = keyword_to_slug(keyword_cfg)
        out_dir = self._output_dir(city=city, pincode=pincode, keyword_slug=keyword_slug)
        rel_out_dir = str(out_dir.relative_to(self.project_root))

        saved_files: list[Path] = []
        parsed_bodies: list[dict[str, Any]] = []
        blocked_state: dict[str, Any] = {"reason": None, "category": "", "scope": "", "endpoint": "", "retry_after_seconds": None}
        capture_active = {"enabled": False}

        def _raise_blocked() -> None:
            raise CollectionBlockedError(
                str(blocked_state["reason"]),
                saved_files=saved_files,
                items_captured=_count_blinkit_products(parsed_bodies),
                category=str(blocked_state.get("category") or "search_api_rate_limit"),
                scope=str(blocked_state.get("scope") or "platform"),
                endpoint_url=str(blocked_state.get("endpoint") or ""),
                retry_after_seconds=blocked_state.get("retry_after_seconds"),
            )

        context = self._new_context(browser)
        page = context.new_page()

        run_dt = datetime.now(timezone.utc)
        run_ts_compact = utc_timestamp_compact(run_dt)
        scrape_ts = utc_timestamp_iso(run_dt)
        evidence_rel_path = f"data/verification/locations/blinkit_{pincode}_{run_ts_compact}.txt"

        def is_search_resp(resp: Response) -> bool:
            return capture_active["enabled"] and (self.search_url_pattern in resp.url)

        def _wait_for_new_payload(prev_len: int, max_wait_ms: int) -> None:
            elapsed = 0
            step_ms = 250
            while elapsed < max_wait_ms:
                if blocked_state["reason"] or len(parsed_bodies) > prev_len:
                    return
                page.wait_for_timeout(step_ms)
                elapsed += step_ms

        self._attach_response_listener(
            page=page,
            out_dir=out_dir,
            run_ts_compact=run_ts_compact,
            saved_files=saved_files,
            parsed_bodies=parsed_bodies,
            blocked_state=blocked_state,
            is_target_response=is_search_resp,
        )

        try:
            resp = page.goto(self.base_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            if resp and resp.status in self.abort_statuses:
                retry_after_raw = resp.headers.get("retry-after", "") if hasattr(resp, "headers") else ""
                retry_after_s = parse_retry_after_seconds(retry_after_raw)
                ra_suffix = f" [retry-after={int(round(retry_after_s))}s]" if retry_after_s is not None else ""
                raise CollectionBlockedError(
                    f"HTTP {resp.status} loading {self.base_url}{ra_suffix}",
                    category="search_api_rate_limit",
                    scope="platform",
                    endpoint_url=self.base_url,
                    retry_after_seconds=retry_after_s,
                )

            page.wait_for_timeout(1500)
            check_page_for_block(page, self.platform)
            if blocked_state["reason"]:
                _raise_blocked()

            resolution = self._set_location(
                page=page,
                location=location,
                blocked_state=blocked_state,
                evidence_rel_path=evidence_rel_path,
            )
            self._sleep_compliant("after Blinkit location selection")

            # Open search bar only if a visible trigger is needed to reveal search input
            search_input_selector = (
                "input[placeholder*='Search' i]:visible, "
                "input[type='search']:visible, "
                "input[aria-label*='Search' i]:visible"
            )
            search_input = page.locator(search_input_selector).first
            if search_input.count() == 0:
                search_trigger = page.locator("a[href*='/s']:visible, [class*='SearchBar__Container']:visible").first
                if search_trigger.count() > 0 and search_trigger.is_visible():
                    search_trigger.click(force=True, timeout=self.timeout_ms)
                    page.wait_for_timeout(300)
                search_input = page.locator(search_input_selector).first
            if search_input.count() == 0:
                search_input = page.locator("input:not([name='select-locality']):visible").first
            search_input.wait_for(state="visible", timeout=self.timeout_ms)
            search_input.fill(keyword)
            capture_active["enabled"] = True
            prev_len = len(parsed_bodies)
            search_input.press("Enter")
            _wait_for_new_payload(prev_len, min(self.timeout_ms, 8000))

            if blocked_state["reason"]:
                _raise_blocked()
            check_page_for_block(page, self.platform)

            # Scroll to load additional pages until target_results or no new next_url
            scrolls = 0
            seen_next_urls: set[str] = set()
            while (
                _count_blinkit_products(parsed_bodies) < self.target_results
                and _has_blinkit_next_page(parsed_bodies)
                and scrolls < self.max_scrolls
            ):
                next_url = str(((parsed_bodies[-1].get("response") or {}).get("pagination") or {}).get("next_url") or "")
                if next_url in seen_next_urls:
                    break
                seen_next_urls.add(next_url)

                scrolls += 1
                prev_count = len(parsed_bodies)
                self._sleep_compliant(f"before Blinkit scroll {scrolls}")
                page.mouse.wheel(0, 2600)
                _wait_for_new_payload(prev_count, min(self.timeout_ms, 6000))
                if blocked_state["reason"]:
                    _raise_blocked()
                check_page_for_block(page, self.platform)
                if len(parsed_bodies) == prev_count:
                    # Try one more scroll nudge if lazy loader didn't trigger yet
                    page.mouse.wheel(0, 2600)
                    _wait_for_new_payload(prev_count, min(self.timeout_ms, 4000))
                    if blocked_state["reason"]:
                        _raise_blocked()
                    if len(parsed_bodies) == prev_count:
                        break

            items_captured = _count_blinkit_products(parsed_bodies)
            if not saved_files or items_captured == 0:
                raise SchemaParsingError(
                    f"No Blinkit product listings captured/parsed for {city} {pincode} {keyword!r}"
                )

            pagination_complete = not _has_blinkit_next_page(parsed_bodies)
            if items_captured < self.min_results:
                status = "partial"
                err = f"Only {items_captured} items (< {self.min_results})"
            elif not pagination_complete:
                status = "partial"
                err = "Pagination incomplete (next_url still present)"
            else:
                status = "success"
                err = ""

            pagination_evidence = ""
            if status == "success" and pagination_complete:
                pag_rel = f"data/verification/pagination/blinkit_{pincode}_{run_ts_compact}.txt"
                pag_target = self.project_root / pag_rel
                pag_target.parent.mkdir(parents=True, exist_ok=True)
                captured_rels = [str(p.relative_to(self.project_root)) for p in saved_files]
                pag_target.write_text(
                    f"platform=blinkit\npincode={pincode}\nitems={items_captured}\nnext_url=None\nfiles={','.join(captured_rels)}\n",
                    encoding="utf-8",
                )
                pagination_evidence = pag_rel

            return CaptureResult(
                platform=self.platform,
                city=city,
                pincode=pincode,
                area=area,
                keyword=keyword,
                scrape_ts=scrape_ts,
                status=status,
                raw_json_files_count=len(saved_files),
                items_captured=items_captured,
                error_message=err,
                raw_json_dir=rel_out_dir,
                saved_files=saved_files,
                resolved_location=resolution.resolved_location,
                confirmed_pincode=resolution.confirmed_pincode,
                location_verification_status=resolution.location_verification_status,
                location_evidence=resolution.location_evidence,
                pagination_complete=pagination_complete,
                pagination_evidence=pagination_evidence,
            )
        finally:
            try:
                page.close()
            except Exception:
                pass
            context.close()
