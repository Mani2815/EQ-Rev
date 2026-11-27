"""Zepto Playwright collector using real response interception."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote_plus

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


def _count_zepto_products(payloads: list[dict[str, Any]]) -> int:
    total = 0
    for body in payloads:
        for widget in body.get("layout") or []:
            if not isinstance(widget, dict):
                continue
            items = ((widget.get("data") or {}).get("resolver") or {}).get("data", {}).get("items") or []
            total += len(items)
    return total


def _has_zepto_next_page(payloads: list[dict[str, Any]]) -> bool:
    if not payloads:
        return False
    return not bool(payloads[-1].get("hasReachedEnd", True))


class ZeptoCollector(BaseCollector):
    """Collects Zepto search responses via Playwright page.on('response')."""

    platform: str = "zepto"

    def _set_location(self, page: Page, location: dict[str, Any], blocked_state: dict[str, str | None]) -> None:
        city = str(location["city"])
        pincode = str(location["pincode"])
        area = str(location["area"])
        loc_query = f"{area} {pincode} {city}"

        loc_btn = page.locator("button[aria-label='Select Location'], button:has-text('Select Location')").first
        loc_btn.wait_for(state="visible", timeout=self.timeout_ms)
        loc_btn.click(timeout=self.timeout_ms)
        page.wait_for_timeout(1200)

        loc_input = page.locator("input:visible").first
        loc_input.wait_for(state="visible", timeout=self.timeout_ms)
        loc_input.fill(loc_query)
        page.wait_for_timeout(2500)

        if blocked_state["reason"]:
            raise CollectionBlockedError(blocked_state["reason"])

        chosen = page.evaluate(
            """(city) => {
                const els = Array.from(document.querySelectorAll('div, li, button')).filter(e => {
                    const t = (e.innerText || '').trim();
                    return t.length > 10 && t.length < 200 && e.children.length <= 3 &&
                        t.toLowerCase().includes(city.toLowerCase());
                });
                if (els.length > 0) {
                    els[els.length - 1].click();
                    return els[els.length - 1].innerText;
                }
                return null;
            }""",
            city,
        )
        if not chosen:
            # Retry with broader city-alias fallback if e.g. New Delhi vs Delhi
            chosen = page.evaluate(
                """(area) => {
                    const els = Array.from(document.querySelectorAll('div, li, button')).filter(e => {
                        const t = (e.innerText || '').trim();
                        return t.length > 10 && t.length < 200 && e.children.length <= 3 &&
                            t.toLowerCase().includes(area.toLowerCase());
                    });
                    if (els.length > 0) {
                        els[els.length - 1].click();
                        return els[els.length - 1].innerText;
                    }
                    return null;
                }""",
                area,
            )

        if not chosen:
            raise RuntimeError(f"No Zepto location suggestion matched for {loc_query!r}")

        page.wait_for_timeout(2500)
        confirm_btn = page.locator("button:has-text('Confirm'), button:has-text('Continue')").first
        if confirm_btn.count() > 0 and confirm_btn.is_visible():
            confirm_btn.click()
            page.wait_for_timeout(2500)

        self.logger.info("Zepto location selected: %s", " ".join(str(chosen).split()))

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
        serviceable_state: dict[str, Any] = {"serviceable": None}

        context = self._new_context(browser)
        page = context.new_page()

        run_dt = datetime.now(timezone.utc)
        run_ts_compact = utc_timestamp_compact(run_dt)
        scrape_ts = utc_timestamp_iso(run_dt)

        def is_search_resp(resp: Response) -> bool:
            if "/lms/api/v2/get_page" in resp.url and resp.status == 200:
                try:
                    data = resp.json()
                    sr = data.get("storeServiceableResponse")
                    if isinstance(sr, dict) and "serviceable" in sr:
                        serviceable_state["serviceable"] = sr.get("serviceable")
                except Exception:
                    pass
                return False
            return self.search_url_pattern in resp.url and "mode=SHOW_ALL_RESULTS" in resp.url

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

            page.wait_for_timeout(4500)
            check_page_for_block(page, self.platform)
            if blocked_state["reason"]:
                raise CollectionBlockedError(blocked_state["reason"])

            self._set_location(page=page, location=location, blocked_state=blocked_state)
            if serviceable_state["serviceable"] is False:
                raise RuntimeError(f"Zepto reports unserviceable for {city} {pincode} ({area})")

            self._sleep_compliant("after Zepto location selection")

            search_url = f"{self.base_url.rstrip('/')}/search?query={quote_plus(keyword)}"
            search_resp = page.goto(search_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            if search_resp and search_resp.status in self.abort_statuses:
                raise CollectionBlockedError(f"HTTP {search_resp.status} on {search_url}")

            page.wait_for_timeout(4500)
            if blocked_state["reason"]:
                raise CollectionBlockedError(blocked_state["reason"])
            check_page_for_block(page, self.platform)

            # Scroll at least once so page 1+ are also captured if available, or until target_results met
            scrolls = 0
            while _has_zepto_next_page(parsed_bodies) and scrolls < self.max_scrolls:
                if _count_zepto_products(parsed_bodies) >= self.target_results and scrolls >= 1:
                    break
                scrolls += 1
                self._sleep_compliant(f"before Zepto scroll {scrolls}")
                page.mouse.wheel(0, 2600)
                page.wait_for_timeout(3000)
                if blocked_state["reason"]:
                    raise CollectionBlockedError(blocked_state["reason"])
                check_page_for_block(page, self.platform)

            items_captured = _count_zepto_products(parsed_bodies)
            if not saved_files or items_captured == 0:
                raise RuntimeError(
                    f"No Zepto product listings captured for {city} {pincode} {keyword!r}"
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
