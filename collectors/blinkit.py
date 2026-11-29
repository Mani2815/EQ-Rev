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
    extract_http_block_details,
    format_block_error_message,
    keyword_to_slug,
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


_DIRECTION_ABBREV = {"west": "w", "east": "e", "north": "n", "south": "s"}
_DIRECTION_EXPAND = {abbr: full for full, abbr in _DIRECTION_ABBREV.items()}
_CONFLICTING_CITY_NAMES = ("bengaluru", "bangalore", "chennai", "delhi", "hyderabad", "mumbai")
_TRANSITIONAL_BAR_MARKERS = (
    "select location",
    "select your location",
    "choose location",
    "detecting",
    "updating",
    "loading",
    "fetching",
    "locating",
)
_LOCALITY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "t nagar": ("t nagar", "thyagaraya nagar", "tiyagaraya nagar"),
}


def _normalise_loc_text(value: str) -> str:
    """Normalise unicode accents and punctuation into lowercase alphanumeric space-separated tokens."""
    import unicodedata

    ascii_text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.findall(r"\w+", ascii_text.casefold()))


def _city_aliases(city: str) -> tuple[str, ...]:
    norm = _normalise_loc_text(city)
    if norm in {"bengaluru", "bangalore"}:
        return ("bengaluru", "bangalore")
    if norm == "delhi":
        return ("delhi", "new delhi")
    return (norm,) if norm else ()


def _area_variants(area: str) -> tuple[str, ...]:
    """Generate legitimate non-weakening variations of an area name (e.g. Bandra West <-> Bandra W)."""
    norm = _normalise_loc_text(area)
    if not norm:
        return ()
    variants: list[str] = [norm]
    variants.extend(_LOCALITY_SYNONYMS.get(norm, ()))

    tokens = norm.split()
    if len(tokens) >= 2 and tokens[-1] in _DIRECTION_ABBREV:
        variants.append(" ".join([*tokens[:-1], _DIRECTION_ABBREV[tokens[-1]]]))
    elif len(tokens) >= 2 and tokens[-1] in _DIRECTION_EXPAND:
        variants.append(" ".join([*tokens[:-1], _DIRECTION_EXPAND[tokens[-1]]]))

    expanded: list[str] = list(variants)
    for item in variants:
        compact = item.replace(" ", "")
        if len(compact) >= 6:
            expanded.append(compact)
    deduped: list[str] = []
    for item in expanded:
        if item and item not in deduped:
            deduped.append(item)
    return tuple(deduped)


def _text_matches_area(norm_text: str, area: str) -> bool:
    """Check whether normalised address text contains the requested locality or a valid variant."""
    if not norm_text:
        return False
    padded_text = f" {norm_text} "
    compact_text = norm_text.replace(" ", "")
    tokens = norm_text.split()
    for variant in _area_variants(area):
        if " " in variant:
            if f" {variant} " in padded_text:
                return True
        else:
            if f" {variant} " in padded_text or variant in compact_text:
                return True
    # Also normalise direction abbreviations inside multi-word header strings (e.g. "Bandra W, Pali Hill")
    if len(tokens) >= 2:
        replaced_tokens = []
        for idx, tok in enumerate(tokens):
            if idx > 0 and tok in _DIRECTION_EXPAND:
                replaced_tokens.append(_DIRECTION_EXPAND[tok])
            else:
                replaced_tokens.append(tok)
        rewritten = f" {' '.join(replaced_tokens)} "
        norm_area = _normalise_loc_text(area)
        if norm_area and f" {norm_area} " in rewritten:
            return True
    return False


def _has_wrong_directional_suffix(norm_text: str, area: str) -> bool:
    """Detect explicit opposite directional qualifier for the same stem (e.g. Bandra East vs Bandra West)."""
    area_tokens = _normalise_loc_text(area).split()
    if len(area_tokens) < 2:
        return False
    last_tok = area_tokens[-1]
    expected_dir = _DIRECTION_EXPAND.get(last_tok, last_tok if last_tok in _DIRECTION_ABBREV else "")
    if not expected_dir:
        return False
    stem = " ".join(area_tokens[:-1])
    other_dirs = (
        set(_DIRECTION_ABBREV) - {expected_dir}
    ) | {abbr for full, abbr in _DIRECTION_ABBREV.items() if full != expected_dir}
    padded = f" {norm_text} "
    return any(f" {stem} {d} " in padded for d in other_dirs)


def _conflicting_cities_present(norm_text: str, city: str) -> list[str]:
    expected_norm = _normalise_loc_text(city)
    allowed = set(_city_aliases(city))
    if expected_norm == "delhi":
        allowed.add("delhi")
    other_cities = set(_CONFLICTING_CITY_NAMES) - allowed
    padded = f" {norm_text} "
    return sorted(other for other in other_cities if f" {other} " in padded)


def select_best_location_suggestion(
    suggestions: list[str],
    city: str,
    area: str,
    pincode: str,
) -> tuple[int, dict[str, Any]]:
    """Score autocomplete suggestions using PIN, normalised locality, and city evidence."""
    best_idx = 0
    best_score = -10_000
    best_meta: dict[str, Any] = {
        "score": best_score,
        "pin_match": False,
        "area_match": False,
        "city_match": False,
        "has_conflict": False,
        "text": "",
    }
    city_aliases = _city_aliases(city)
    area_stem_tokens = [tok for tok in _normalise_loc_text(area).split() if tok not in _DIRECTION_ABBREV and tok not in _DIRECTION_EXPAND]

    for idx, raw_text in enumerate(suggestions):
        cleaned = " ".join(str(raw_text or "").split())
        norm = _normalise_loc_text(cleaned)
        displayed_pins = re.findall(r"(?<!\d)\d{6}(?!\d)", cleaned)
        pin_match = str(pincode) in displayed_pins
        wrong_pin = any(p != str(pincode) for p in displayed_pins)
        conflicts = _conflicting_cities_present(norm, city)
        city_match = any(f" {alias} " in f" {norm} " for alias in city_aliases)
        area_match = _text_matches_area(norm, area)
        wrong_dir = _has_wrong_directional_suffix(norm, area)
        unserviceable = any(
            term in norm
            for term in ("not serviceable", "unserviceable", "no store nearby", "not delivering", "delivery unavailable")
        )

        score = 0
        if pin_match:
            score += 100
        if area_match:
            score += 60
        elif area_stem_tokens and all(f" {tok} " in f" {norm} " for tok in area_stem_tokens):
            score += 15
        if city_match:
            score += 25
        if wrong_pin:
            score -= 300
        if conflicts:
            score -= 300
        if wrong_dir:
            score -= 150
        if unserviceable:
            score -= 500

        has_conflict = wrong_pin or bool(conflicts) or wrong_dir or unserviceable
        meta = {
            "score": score,
            "pin_match": pin_match,
            "area_match": area_match,
            "city_match": city_match,
            "has_conflict": has_conflict,
            "text": cleaned,
        }
        if score > best_score:
            best_score = score
            best_idx = idx
            best_meta = meta

    return best_idx, best_meta


def _verify_delivery_address(address: str, city: str, area: str, pincode: str) -> None:
    """Fail closed unless the visible header matches the requested locality and PIN/city.

    A header without a matching 6-digit PIN establishes a city/area text match only;
    it does not independently verify the requested PIN for downstream comparisons.
    """
    text = _normalise_loc_text(address)
    expected_city = _normalise_loc_text(city)
    expected_area = _normalise_loc_text(area)
    if not text or not expected_city or not expected_area:
        raise LocationSelectionError("Delivery location verification failed: missing visible address, city or area")
    if any(term in text for term in ("not serviceable", "unserviceable", "no store nearby", "not delivering", "delivery unavailable")):
        raise LocationSelectionError("Delivery location verification failed: address is not serviceable")

    if _conflicting_cities_present(text, city):
        raise LocationSelectionError("Delivery location verification failed: visible address contains a conflicting city")

    displayed_pins = re.findall(r"(?<!\d)\d{6}(?!\d)", str(address))
    if displayed_pins and any(pin != str(pincode) for pin in displayed_pins):
        raise LocationSelectionError("Delivery location verification failed: displayed PIN differs from the requested PIN")

    city_matches = any(f" {alias} " in f" {text} " for alias in _city_aliases(city))
    exact_pin_matches = bool(displayed_pins) and all(pin == str(pincode) for pin in displayed_pins)
    area_matches = _text_matches_area(text, area)
    if not area_matches or not (city_matches or exact_pin_matches):
        raise LocationSelectionError("Delivery location verification failed: visible address does not match the requested city and area")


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

    @staticmethod
    def _raise_if_blocked_state(
        blocked_state: dict[str, Any],
        saved_files: list[Path] | None = None,
        items_captured: int = 0,
    ) -> None:
        if blocked_state.get("reason"):
            raise CollectionBlockedError(
                str(blocked_state["reason"]),
                saved_files=saved_files,
                items_captured=items_captured,
                category=str(blocked_state.get("category") or "search_api_rate_limit"),
                scope=str(blocked_state.get("scope") or "platform"),
                endpoint_url=str(blocked_state.get("endpoint") or ""),
                retry_after_seconds=blocked_state.get("retry_after_seconds"),
                endpoint_kind=str(blocked_state.get("endpoint_kind") or ""),
                status_code=blocked_state.get("status_code"),
                response_headers=blocked_state.get("response_headers"),
                response_error=str(blocked_state.get("response_error") or ""),
            )

    @staticmethod
    def _wait_or_stop_on_block(
        page: Page,
        blocked_state: dict[str, Any],
        max_wait_ms: int,
        step_ms: int = 150,
    ) -> None:
        """Sleep up to max_wait_ms in short intervals, returning early as soon as a block triggers."""
        elapsed = 0
        while elapsed < max_wait_ms:
            if blocked_state.get("reason"):
                return
            chunk = min(step_ms, max_wait_ms - elapsed)
            page.wait_for_timeout(chunk)
            elapsed += chunk

    @staticmethod
    def _extract_suggestion_texts(sugg_locator: Any) -> list[str] | None:
        """Read available autocomplete texts cleanly, returning None only for unit-test Mock fallback."""
        try:
            raw_count = sugg_locator.count()
        except Exception:
            return []
        if not isinstance(raw_count, int):
            try:
                first = sugg_locator.first
                first_cnt = first.count()
                if not isinstance(first_cnt, int) or first_cnt <= 0:
                    return []
                txt = first.inner_text(timeout=1500)
                return [" ".join(txt.split())] if isinstance(txt, str) else None
            except Exception:
                return None

        texts: list[str] = []
        for idx in range(min(raw_count, 10)):
            try:
                raw_txt = sugg_locator.nth(idx).inner_text(timeout=1500)
                if isinstance(raw_txt, str):
                    texts.append(" ".join(raw_txt.split()))
            except Exception:
                texts.append("")
        return texts

    def _save_location_mismatch_screenshot(
        self,
        page: Page,
        pincode: str,
        run_ts_compact: str = "",
    ) -> str:
        """Persist a diagnostic PNG screenshot on location mismatch when project_root and Playwright page exist."""
        root = getattr(self, "project_root", None)
        if root is None:
            return ""
        ts_label = run_ts_compact or utc_timestamp_compact()
        rel_path = f"logs/screenshots/blinkit_location_mismatch_{pincode}_{ts_label}.png"
        target = Path(root) / rel_path
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(target), full_page=False)
            if target.is_file() and target.stat().st_size > 0:
                return rel_path
        except Exception as exc:
            self.logger.debug("Could not capture location mismatch screenshot: %s", exc)
        return ""

    def _wait_for_location_bar_update(
        self,
        page: Page,
        loc_bar: Any,
        blocked_state: dict[str, Any],
        before_bar: str,
        city: str,
        area: str,
        pincode: str,
        max_wait_ms: int,
    ) -> str:
        """Wait reliably for Blinkit delivery bar to settle after selecting a suggestion."""
        elapsed = 0
        step_ms = 200
        before_norm = _normalise_loc_text(before_bar)
        last_changed = ""
        stable_ticks = 0
        bar_text = before_bar

        while elapsed < max_wait_ms:
            self._raise_if_blocked_state(blocked_state)
            try:
                bar_cnt = loc_bar.count()
                has_bar = (isinstance(bar_cnt, int) and bar_cnt > 0) or (not isinstance(bar_cnt, int))
                raw_bar = loc_bar.inner_text(timeout=2500) if has_bar else ""
                bar_text = " ".join(str(raw_bar).split()) if isinstance(raw_bar, str) else ""
            except Exception:
                bar_text = ""

            norm_bar = _normalise_loc_text(bar_text)
            changed = bool(norm_bar) and (norm_bar != before_norm)
            is_transitional = (not norm_bar) or any(tok in norm_bar for tok in _TRANSITIONAL_BAR_MARKERS)

            if bar_text:
                try:
                    _verify_delivery_address(bar_text, city=city, area=area, pincode=pincode)
                    return bar_text
                except LocationSelectionError as exc:
                    if "not serviceable" in str(exc).casefold():
                        return bar_text

            if changed and not is_transitional:
                if bar_text == last_changed:
                    stable_ticks += 1
                else:
                    last_changed = bar_text
                    stable_ticks = 1
                try:
                    sugg_cnt = page.locator("[class*='LocationSearchList__LocationDetailContainer']").count()
                    sugg_closed = isinstance(sugg_cnt, int) and sugg_cnt == 0
                except Exception:
                    sugg_closed = False
                if stable_ticks >= (2 if sugg_closed else 3):
                    return bar_text

            page.wait_for_timeout(step_ms)
            elapsed += step_ms

        self._raise_if_blocked_state(blocked_state)
        return bar_text

    def _set_location(
        self,
        page: Page,
        location: dict[str, Any],
        blocked_state: dict[str, Any],
        evidence_rel_path: str = "",
        run_ts_compact: str = "",
    ) -> LocationResolution:
        city = str(location["city"])
        pincode = str(location["pincode"])
        area = str(location["area"])
        pin_query = f"{pincode}, {city}"
        area_query = f"{area}, {city}"
        combined_query = f"{area}, {pincode}, {city}"
        requested_desc = f"{city} / {area} ({pincode})"

        def _poll_count(locator_fn, max_wait_ms: int) -> None:
            elapsed = 0
            step_ms = 200
            while elapsed < max_wait_ms:
                if blocked_state.get("reason"):
                    return
                try:
                    cnt = locator_fn().count()
                    if isinstance(cnt, int):
                        if cnt > 0:
                            return
                    elif cnt:
                        return
                except Exception:
                    pass
                page.wait_for_timeout(step_ms)
                elapsed += step_ms

        def _query_candidates(loc_input: Any, query: str) -> list[str] | None:
            self._raise_if_blocked_state(blocked_state)
            loc_input.fill(query)
            _poll_count(
                lambda: page.locator("[class*='LocationSearchList__LocationDetailContainer']").first,
                min(self.timeout_ms, 6000),
            )
            self._raise_if_blocked_state(blocked_state)
            candidates = self._extract_suggestion_texts(
                page.locator("[class*='LocationSearchList__LocationDetailContainer']")
            )
            if candidates is not None:
                preview = [f"[{i}] {txt}" for i, txt in enumerate(candidates)]
                self.logger.info(
                    "Blinkit location suggestions | requested=%s | query=%r | count=%d | options=%s",
                    requested_desc,
                    query,
                    len(candidates),
                    preview or ["<none>"],
                )
            return candidates

        self.logger.info("Setting Blinkit delivery location | requested=%s", requested_desc)
        self._raise_if_blocked_state(blocked_state)
        loc_input = page.locator("input[name='select-locality']").first
        if loc_input.count() == 0 or not loc_input.is_visible():
            loc_bar = page.locator("[class*='LocationBar__Container']").first
            if loc_bar.count() > 0:
                loc_bar.click(force=True, timeout=self.timeout_ms)
                self._wait_or_stop_on_block(page, blocked_state, 400)
                self._raise_if_blocked_state(blocked_state)

        loc_input = page.locator("input[name='select-locality']").first
        loc_input.wait_for(state="visible", timeout=self.timeout_ms)
        self._raise_if_blocked_state(blocked_state)
        loc_input.click()

        sugg_locator = page.locator("[class*='LocationSearchList__LocationDetailContainer']")
        best_query = pin_query
        active_query = pin_query
        best_candidates = _query_candidates(loc_input, pin_query)
        best_idx = 0
        best_meta: dict[str, Any] = {
            "score": -10_000,
            "pin_match": False,
            "area_match": False,
            "city_match": False,
            "has_conflict": False,
            "text": "",
        }
        all_seen_suggestions: list[str] = list(best_candidates or [])

        if best_candidates is not None:
            if best_candidates:
                best_idx, best_meta = select_best_location_suggestion(best_candidates, city=city, area=area, pincode=pincode)

            is_generic_placeholder = (
                len(best_candidates) == 1
                and not best_meta["has_conflict"]
                and "suggested" in best_candidates[0].casefold()
            )
            strong_match = (
                (not best_meta["has_conflict"])
                and (best_meta["pin_match"] or best_meta["area_match"])
            )

            if not best_candidates or (not strong_match and not is_generic_placeholder):
                for fallback_query in (area_query, combined_query):
                    active_query = fallback_query
                    cand_list = _query_candidates(loc_input, fallback_query)
                    if cand_list:
                        all_seen_suggestions.extend(c for c in cand_list if c not in all_seen_suggestions)
                        idx, meta = select_best_location_suggestion(cand_list, city=city, area=area, pincode=pincode)
                        if (not best_candidates) or meta["score"] > best_meta["score"]:
                            best_query = fallback_query
                            best_candidates = cand_list
                            best_idx = idx
                            best_meta = meta
                        if (not meta["has_conflict"]) and (meta["pin_match"] or meta["area_match"]):
                            break

            if not best_candidates:
                shot_rel = self._save_location_mismatch_screenshot(page, pincode, run_ts_compact=run_ts_compact)
                self.logger.error(
                    "Blinkit location selection failed (no suggestions) | requested=%s | screenshot=%s",
                    requested_desc,
                    shot_rel or "none",
                )
                raise LocationSelectionError(
                    f"No Blinkit location suggestions appeared for {pin_query!r} or {area_query!r} "
                    f"(requested={requested_desc}; screenshot={shot_rel or 'none'})"
                )

            if best_meta["has_conflict"]:
                shot_rel = self._save_location_mismatch_screenshot(page, pincode, run_ts_compact=run_ts_compact)
                self.logger.error(
                    "Blinkit location selection rejected conflicting suggestions | requested=%s | candidates=%s | screenshot=%s",
                    requested_desc,
                    all_seen_suggestions,
                    shot_rel or "none",
                )
                raise LocationSelectionError(
                    f"Delivery location verification failed: only conflicting suggestions appeared "
                    f"(requested={requested_desc}; suggestions={all_seen_suggestions!r}; screenshot={shot_rel or 'none'})"
                )

            if best_query != active_query:
                _query_candidates(loc_input, best_query)

            self.logger.info(
                "Blinkit selecting suggestion #%d (%r) | requested=%s | score=%s pin_match=%s area_match=%s city_match=%s",
                best_idx,
                best_meta.get("text", ""),
                requested_desc,
                best_meta["score"],
                best_meta["pin_match"],
                best_meta["area_match"],
                best_meta["city_match"],
            )

        loc_bar = page.locator("[class*='LocationBar__Container']").first
        raw_before = loc_bar.inner_text(timeout=2000) if loc_bar.count() > 0 else ""
        before_bar = " ".join(str(raw_before).split()) if isinstance(raw_before, str) else ""
        self._raise_if_blocked_state(blocked_state)

        try:
            target_sugg = sugg_locator.nth(best_idx) if best_candidates is not None else sugg_locator.first
        except Exception:
            target_sugg = sugg_locator.first
        target_sugg.click(timeout=self.timeout_ms)

        bar_text = self._wait_for_location_bar_update(
            page=page,
            loc_bar=loc_bar,
            blocked_state=blocked_state,
            before_bar=before_bar,
            city=city,
            area=area,
            pincode=pincode,
            max_wait_ms=min(self.timeout_ms, 8000),
        )
        self.logger.info(
            "Blinkit location header update | requested=%s | before=%r | resolved=%r",
            requested_desc,
            before_bar,
            bar_text,
        )

        # Validate city/area/PIN match before writing any verification evidence file.
        try:
            _verify_delivery_address(bar_text, city, area, pincode)
        except LocationSelectionError as exc:
            shot_rel = self._save_location_mismatch_screenshot(page, pincode, run_ts_compact=run_ts_compact)
            self.logger.error(
                "Blinkit delivery location mismatch | requested=%s | resolved=%r | suggestions=%s | screenshot=%s | reason=%s",
                requested_desc,
                bar_text,
                all_seen_suggestions or ["<unreadable>"],
                shot_rel or "none",
                exc,
            )
            raise LocationSelectionError(
                f"{exc} (requested={requested_desc}; resolved={bar_text!r}; "
                f"suggestions={all_seen_suggestions or ['<unreadable>']!r}; screenshot={shot_rel or 'none'})"
            ) from exc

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
            "Blinkit delivery location verified | requested=%s | resolved=%r | confirmed_pin=%s | status=%s",
            requested_desc,
            resolution.resolved_location,
            resolution.confirmed_pincode,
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
        session_label = f"{self.platform}/{city}/{pincode}/{keyword_slug}"
        out_dir = self._output_dir(city=city, pincode=pincode, keyword_slug=keyword_slug)
        rel_out_dir = str(out_dir.relative_to(self.project_root))

        saved_files: list[Path] = []
        parsed_bodies: list[dict[str, Any]] = []
        blocked_state: dict[str, Any] = {
            "reason": None,
            "category": "",
            "scope": "",
            "endpoint": "",
            "endpoint_kind": "",
            "retry_after_seconds": None,
            "response_headers": {},
            "response_error": "",
            "blocked_at": "",
        }
        capture_active = {"enabled": False}

        def _raise_blocked() -> None:
            self._raise_if_blocked_state(
                blocked_state,
                saved_files=saved_files,
                items_captured=_count_blinkit_products(parsed_bodies),
            )

        context = self._new_context(browser)
        page = context.new_page()

        run_dt = datetime.now(timezone.utc)
        run_ts_compact = utc_timestamp_compact(run_dt)
        scrape_ts = utc_timestamp_iso(run_dt)
        evidence_rel_path = f"data/verification/locations/blinkit_{pincode}_{run_ts_compact}.txt"

        def is_search_resp(resp: Response) -> bool:
            return capture_active["enabled"] and (self.search_url_pattern in resp.url)

        telemetry: dict[str, Any] = {
            "cart_api_responses": [],
            "search_api_statuses": [],
            "http_status_counts": {},
            "search_submitted": False,
        }

        def _wait_for_new_payload(prev_len: int, max_wait_ms: int) -> None:
            elapsed = 0
            step_ms = 250
            while elapsed < max_wait_ms:
                if blocked_state.get("reason") or len(parsed_bodies) > prev_len:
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
            session_label=session_label,
            session_meta={"city": city, "pincode": pincode, "keyword": keyword},
            telemetry=telemetry,
            count_items=lambda: _count_blinkit_products(parsed_bodies),
        )

        try:
            resp = page.goto(self.base_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            if resp and resp.status in self.abort_statuses:
                details = extract_http_block_details(resp)
                blocked_ts = utc_timestamp_iso()
                err_msg = format_block_error_message(
                    status=resp.status,
                    endpoint_url=resp.url or self.base_url,
                    endpoint_kind="document",
                    retry_after_seconds=details["retry_after_seconds"],
                    headers=details["headers"],
                    response_error=details["response_error"],
                    blocked_at=blocked_ts,
                    session_id=session_label,
                )
                raise CollectionBlockedError(
                    err_msg,
                    category="search_api_rate_limit",
                    scope="platform",
                    endpoint_url=resp.url or self.base_url,
                    retry_after_seconds=details["retry_after_seconds"],
                    endpoint_kind="document",
                    status_code=resp.status,
                    response_headers=details["headers"],
                    response_error=details["response_error"],
                )

            _raise_blocked()
            self._wait_or_stop_on_block(page, blocked_state, 1500)
            _raise_blocked()
            check_page_for_block(page, self.platform)

            resolution = self._set_location(
                page=page,
                location=location,
                blocked_state=blocked_state,
                evidence_rel_path=evidence_rel_path,
                run_ts_compact=run_ts_compact,
            )
            _raise_blocked()
            self._sleep_compliant("after Blinkit location selection")
            _raise_blocked()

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
                    self._wait_or_stop_on_block(page, blocked_state, 300)
                    _raise_blocked()
                search_input = page.locator(search_input_selector).first
            if search_input.count() == 0:
                search_input = page.locator("input:not([name='select-locality']):visible").first
            search_input.wait_for(state="visible", timeout=self.timeout_ms)
            _raise_blocked()
            search_input.fill(keyword)
            capture_active["enabled"] = True
            prev_len = len(parsed_bodies)
            telemetry["search_submitted"] = True
            search_input.press("Enter")
            _wait_for_new_payload(prev_len, min(self.timeout_ms, 8000))

            _raise_blocked()
            check_page_for_block(page, self.platform)

            # Scroll up to max_scrolls without extra speculative scroll nudges to minimise requests
            scrolls = 0
            seen_next_urls: set[str] = set()
            while (
                _count_blinkit_products(parsed_bodies) < self.target_results
                and _has_blinkit_next_page(parsed_bodies)
                and scrolls < self.max_scrolls
            ):
                next_url = str(((parsed_bodies[-1].get("response") or {}).get("pagination") or {}).get("next_url") or "")
                if not next_url or next_url in seen_next_urls:
                    break
                seen_next_urls.add(next_url)

                scrolls += 1
                prev_count = len(parsed_bodies)
                self._sleep_compliant(f"before Blinkit scroll {scrolls}")
                _raise_blocked()
                page.mouse.wheel(0, 2600)
                _wait_for_new_payload(prev_count, min(self.timeout_ms, 8000))
                _raise_blocked()
                check_page_for_block(page, self.platform)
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

            self.logger.info(
                "Blinkit session summary | session=%s | resolved_location=%r | search_submitted=%s | "
                "cart_api_responses=%s | search_api_statuses=%s | http_status_counts=%s | saved_files=%d | "
                "items_captured=%d | pagination_complete=%s",
                session_label,
                resolution.resolved_location,
                telemetry["search_submitted"],
                telemetry["cart_api_responses"],
                telemetry["search_api_statuses"],
                telemetry["http_status_counts"],
                len(saved_files),
                items_captured,
                pagination_complete,
            )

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
                cart_api_responses=list(telemetry["cart_api_responses"]),
                search_api_statuses=list(telemetry["search_api_statuses"]),
                http_status_counts=dict(telemetry["http_status_counts"]),
                search_submitted=bool(telemetry["search_submitted"]),
            )
        finally:
            try:
                page.close()
            except Exception:
                pass
            context.close()
