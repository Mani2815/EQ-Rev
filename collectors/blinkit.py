"""Blinkit Playwright collector using real response interception."""

from __future__ import annotations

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
    check_page_for_block,
    keyword_to_slug,
    utc_timestamp_compact,
    utc_timestamp_iso,
)


def _count_blinkit_products(payloads: list[dict[str, Any]]) -> int:
    total = 0
    for body in payloads:
        snippets = (body.get("response") or {}).get("snippets") or []
        total += sum(
            1 for s in snippets if isinstance(s, dict) and s.get("widget_type") == "product_card_snippet_type_2"
        )
    return total


def _has_blinkit_next_page(payloads: list[dict[str, Any]]) -> bool:
    if not payloads:
        return False
    pagination = (payloads[-1].get("response") or {}).get("pagination") or {}
    return bool(pagination.get("next_url"))


def _verify_delivery_address(address: str, city: str, area: str, pincode: str) -> None:
    """Fail closed unless the visible header matches the requested city and area.

    A header without a PIN establishes a city/area text match only; it does not
    independently verify the requested PIN for downstream comparisons.
    """
    def normalise(value: str) -> str:
        return " ".join(re.findall(r"\w+", str(value).casefold()))

    text, expected_city, expected_area = map(normalise, (address, city, area))
    if not text or not expected_city or not expected_area:
        raise ValueError("Delivery location verification failed: missing visible address, city or area")
    if any(term in text for term in ("not serviceable", "unserviceable", "no store nearby", "not delivering", "delivery unavailable")):
        raise ValueError("Delivery location verification failed: address is not serviceable")
    if f" {expected_city} " not in f" {text} " or f" {expected_area} " not in f" {text} ":
        raise ValueError("Delivery location verification failed: visible address does not match the requested city and area")
    other_cities = {"bengaluru", "bangalore", "chennai", "delhi", "hyderabad", "mumbai"} - {expected_city}
    if expected_city in {"bengaluru", "bangalore"}:
        other_cities -= {"bengaluru", "bangalore"}
    if any(f" {other} " in f" {text} " for other in other_cities):
        raise ValueError("Delivery location verification failed: visible address contains a conflicting city")
    displayed_pins = re.findall(r"(?<!\d)\d{6}(?!\d)", address)
    if displayed_pins and any(pin != str(pincode) for pin in displayed_pins):
        raise ValueError("Delivery location verification failed: displayed PIN differs from the requested PIN")


class BlinkitCollector(BaseCollector):
    """Collects Blinkit search responses via Playwright page.on('response')."""

    platform: str = "blinkit"

    def _set_location(self, page: Page, location: dict[str, Any], blocked_state: dict[str, str | None]) -> None:
        city = str(location["city"])
        pincode = str(location["pincode"])
        area = str(location["area"])
        loc_query = f"{area}, {city}"

        loc_input = page.locator("input[name='select-locality']").first
        if loc_input.count() == 0 or not loc_input.is_visible():
            loc_bar = page.locator("[class*='LocationBar__Container']").first
            if loc_bar.count() > 0:
                loc_bar.click(force=True, timeout=self.timeout_ms)
                page.wait_for_timeout(1200)

        loc_input = page.locator("input[name='select-locality']").first
        loc_input.wait_for(state="visible", timeout=self.timeout_ms)
        loc_input.click()
        loc_input.fill(loc_query)
        page.wait_for_timeout(2500)

        if blocked_state["reason"]:
            raise CollectionBlockedError(blocked_state["reason"])

        sugg = page.locator("[class*='LocationSearchList__LocationDetailContainer']").first
        if sugg.count() == 0:
            loc_input.fill(f"{pincode}, {city}")
            page.wait_for_timeout(2500)
            sugg = page.locator("[class*='LocationSearchList__LocationDetailContainer']").first

        if sugg.count() == 0:
            raise RuntimeError(f"No Blinkit location suggestions appeared for {loc_query!r}")

        sugg.click(timeout=self.timeout_ms)
        page.wait_for_timeout(3500)

        loc_bar = page.locator("[class*='LocationBar__Container']").first
        bar_text = loc_bar.inner_text(timeout=5000) if loc_bar.count() > 0 else ""
        if blocked_state["reason"]:
            raise CollectionBlockedError(blocked_state["reason"])
        _verify_delivery_address(bar_text, city, area, pincode)
        self.logger.info("Blinkit location bar set to: %s", " | ".join(bar_text.splitlines()))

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
        blocked_state: dict[str, str | None] = {"reason": None}

        context = self._new_context(browser)
        page = context.new_page()

        run_dt = datetime.now(timezone.utc)
        run_ts_compact = utc_timestamp_compact(run_dt)
        scrape_ts = utc_timestamp_iso(run_dt)

        def is_search_resp(resp: Response) -> bool:
            return self.search_url_pattern in resp.url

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
                raise CollectionBlockedError(f"HTTP {resp.status} loading {self.base_url}")

            page.wait_for_timeout(4000)
            check_page_for_block(page, self.platform)
            if blocked_state["reason"]:
                raise CollectionBlockedError(blocked_state["reason"])

            self._set_location(page=page, location=location, blocked_state=blocked_state)
            self._sleep_compliant("after Blinkit location selection")

            # Open search bar and submit keyword
            search_trigger = page.locator("a[href*='/s'], [class*='SearchBar__Container']").first
            if search_trigger.count() > 0:
                search_trigger.click(force=True, timeout=self.timeout_ms)
                page.wait_for_timeout(1500)

            search_input = page.locator("input[placeholder*='Search' i]:visible, input:visible").first
            search_input.wait_for(state="visible", timeout=self.timeout_ms)
            search_input.fill(keyword)
            search_input.press("Enter")
            page.wait_for_timeout(4500)

            if blocked_state["reason"]:
                raise CollectionBlockedError(blocked_state["reason"])
            check_page_for_block(page, self.platform)

            # Scroll to load additional pages until target_results or no next_url
            scrolls = 0
            while (
                _count_blinkit_products(parsed_bodies) < self.target_results
                and _has_blinkit_next_page(parsed_bodies)
                and scrolls < self.max_scrolls
            ):
                scrolls += 1
                prev_count = len(parsed_bodies)
                self._sleep_compliant(f"before Blinkit scroll {scrolls}")
                page.mouse.wheel(0, 2600)
                page.wait_for_timeout(3000)
                if blocked_state["reason"]:
                    raise CollectionBlockedError(blocked_state["reason"])
                check_page_for_block(page, self.platform)
                if len(parsed_bodies) == prev_count:
                    # Try one more scroll nudge if lazy loader didn't trigger yet
                    page.mouse.wheel(0, 2600)
                    page.wait_for_timeout(2500)

            items_captured = _count_blinkit_products(parsed_bodies)
            if not saved_files or items_captured == 0:
                raise RuntimeError(
                    f"No Blinkit product listings captured for {city} {pincode} {keyword!r}"
                )

            status = "success" if items_captured >= self.min_results else "partial"
            err = "" if status == "success" else f"Only {items_captured} items (< {self.min_results})"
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
            )
        finally:
            context.close()
