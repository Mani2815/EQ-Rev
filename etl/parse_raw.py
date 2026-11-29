"""Parse untouched raw JSON API payloads into data/raw/raw_listings.csv.

Strictly follows field mappings verified in docs/api_mapping.md. Performs
schema validation before extracting rows; skips and logs schema mismatches
without guessing. No cleaning or standardization is done at this stage.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from utils.config import load_keywords, resolve_path
from utils.logging_config import get_logger

RAW_LISTINGS_COLUMNS = [
    "platform",
    "city",
    "pincode",
    "keyword",
    "scrape_ts",
    "rank",
    "product_id",
    "product_name",
    "brand_raw",
    "price",
    "mrp",
    "pack_size_raw",
    "in_stock",
    "is_sponsored",
    "raw_json_file",
]

TS_PREFIX_RE = re.compile(r"^(\d{8}T\d{6})(?:\d{6})?Z")


def _parse_scrape_ts_from_filename(filename: str) -> str:
    """Convert filename timestamp prefix (YYYYMMDDTHHMMSS[ffffff]Z...) to ISO-8601 UTC."""
    if filename.startswith("unknown_"):
        return ""
    match = TS_PREFIX_RE.match(filename)
    if not match:
        raise ValueError(f"Unrecognized raw JSON timestamp filename format: {filename!r}")
    dt = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_blinkit_rows(
    payload: Any,
    meta: dict[str, str],
    logger,
) -> list[dict[str, Any]] | None:
    """Validate Blinkit search response schema and flatten product cards."""
    if not isinstance(payload, dict) or payload.get("is_success") is not True:
        logger.error("Blinkit schema mismatch (missing is_success=True) in %s", meta["raw_json_file"])
        return None
    response = payload.get("response")
    if not isinstance(response, dict) or not isinstance(response.get("snippets"), list):
        logger.error("Blinkit schema mismatch (missing response.snippets list) in %s", meta["raw_json_file"])
        return None

    rows: list[dict[str, Any]] = []
    for snippet in response["snippets"]:
        if not isinstance(snippet, dict):
            continue
        if snippet.get("widget_type") != "product_card_snippet_type_2":
            continue

        data = snippet.get("data")
        if not isinstance(data, dict):
            logger.warning("Skipping malformed Blinkit snippet without data dict in %s", meta["raw_json_file"])
            continue

        tracking = snippet.get("tracking") or {}
        ca = tracking.get("common_attributes") or {}
        imp = tracking.get("impression_map") or {}
        cart_item = ((data.get("atc_action") or {}).get("add_to_cart") or {}).get("cart_item") or {}

        product_id = (data.get("identity") or {}).get("id") or data.get("product_id") or cart_item.get("product_id")
        product_name = (data.get("name") or {}).get("text") or (data.get("display_name") or {}).get("text")
        if product_id is None or product_name is None:
            logger.warning("Skipping Blinkit snippet missing product_id/name in %s", meta["raw_json_file"])
            continue

        brand_raw = (
            (data.get("brand_name") or {}).get("text")
            if isinstance(data.get("brand_name"), dict)
            else None
        ) or cart_item.get("brand") or ca.get("brand")

        price = cart_item.get("price")
        if price is None:
            price = (data.get("normal_price") or {}).get("text") if isinstance(data.get("normal_price"), dict) else None
        if price is None:
            price = ca.get("price")

        mrp = cart_item.get("mrp")
        if mrp is None:
            mrp = (data.get("mrp") or {}).get("text") if isinstance(data.get("mrp"), dict) else None
        if mrp is None:
            mrp = ca.get("mrp")

        pack_size_raw = (
            (data.get("variant") or {}).get("text")
            if isinstance(data.get("variant"), dict)
            else None
        ) or cart_item.get("unit")

        is_sold_out = data.get("is_sold_out")
        inventory = data.get("inventory")
        try:
            inventory_count = int(inventory) if inventory is not None else None
        except (TypeError, ValueError):
            inventory_count = None
        if is_sold_out is True or (inventory_count is not None and inventory_count <= 0):
            in_stock = False
        elif is_sold_out is False or inventory_count is not None:
            in_stock = True
        else:
            in_stock = None

        overlay_badges = data.get("overlay_badges") or []
        has_ad_overlay = any(
            isinstance(b, dict) and "ad_without_bg" in str((b.get("image") or {}).get("url", "")).lower()
            for b in overlay_badges
        )
        is_sponsored = True if (
            str(ca.get("badge", "")).upper() == "AD"
            or ca.get("ads_type") == "monet_product_listing"
            or has_ad_overlay
            or "ad" in str(imp.get("overlay_badges", "")).lower().split(",")
        ) else None

        rank_val = ca.get("product_position")
        try:
            value = float(rank_val) if rank_val is not None else float("nan")
            source_rank = int(value) if value > 0 and value.is_integer() else None
        except (TypeError, ValueError, OverflowError):
            source_rank = None
        if source_rank is None:
            logger.warning("Blinkit product has no valid source position in %s", meta["raw_json_file"])

        rows.append(
            {
                **meta,
                "rank": source_rank,
                "product_id": str(product_id),
                "product_name": product_name,
                "brand_raw": brand_raw if brand_raw is not None else "",
                "price": price,
                "mrp": mrp,
                "pack_size_raw": pack_size_raw if pack_size_raw is not None else "",
                "in_stock": in_stock,
                "is_sponsored": is_sponsored,
                "inventory": inventory_count,
            }
        )
    return rows


def _extract_zepto_rows(
    payload: Any,
    meta: dict[str, str],
    logger,
) -> list[dict[str, Any]] | None:
    """Validate Zepto search response schema and flatten product items."""
    if not isinstance(payload, dict) or not isinstance(payload.get("layout"), list) or "currentPage" not in payload:
        logger.error("Zepto schema mismatch (missing layout list / currentPage) in %s", meta["raw_json_file"])
        return None

    rows: list[dict[str, Any]] = []
    for widget in payload["layout"]:
        if not isinstance(widget, dict):
            continue
        if widget.get("widgetId") != "PRODUCT_GRID":
            continue

        items = (((widget.get("data") or {}).get("resolver") or {}).get("data") or {}).get("items")
        if not isinstance(items, list):
            continue

        for item in items:
            if not isinstance(item, dict):
                continue
            pr = item.get("productResponse")
            if not isinstance(pr, dict):
                logger.warning("Skipping Zepto item without productResponse in %s", meta["raw_json_file"])
                continue

            product = pr.get("product") or {}
            variant = pr.get("productVariant") or {}
            product_id = variant.get("id") or pr.get("id") or product.get("id")
            product_name = product.get("name")
            if product_id is None or product_name is None:
                logger.warning("Skipping Zepto item missing product_id/name in %s", meta["raw_json_file"])
                continue

            brand_raw = product.get("brand")

            # Zepto stores monetary prices as integer paise -> divide by 100.0 for INR
            raw_price_paise = pr.get("discountedSellingPrice")
            if raw_price_paise is None:
                raw_price_paise = pr.get("sellingPrice")
            price = (float(raw_price_paise) / 100.0) if raw_price_paise is not None else None

            raw_mrp_paise = pr.get("mrp")
            if raw_mrp_paise is None:
                raw_mrp_paise = variant.get("mrp")
            mrp = (float(raw_mrp_paise) / 100.0) if raw_mrp_paise is not None else None

            pack_size_raw = variant.get("formattedPacksize")
            if not pack_size_raw and variant.get("packsize") is not None and variant.get("unitOfMeasure"):
                pack_size_raw = f"{variant.get('packsize')} {variant.get('unitOfMeasure')}"

            out_of_stock = bool(pr.get("outOfStock", False))
            avail_qty = pr.get("availableQuantity")
            in_stock = (not out_of_stock) and (int(avail_qty) > 0 if avail_qty is not None else True)

            vm = variant.get("meta") or {}
            pm = pr.get("meta") or {}
            is_sponsored = True if (
                vm.get("is_fly_wheel_ad")
                or pm.get("is_fly_wheel_ad")
                or (vm.get("ads_flywheel_new_position") or 0) > 0
                or (pm.get("ads_flywheel_new_position") or 0) > 0
                or bool(pr.get("isSponsored"))
            ) else None

            pos = item.get("position")
            if pos is None:
                pos = item.get("index")
            try:
                value = float(pos) if pos is not None else float("nan")
                source_rank = int(value) + 1 if value >= 0 and value.is_integer() else None
            except (TypeError, ValueError, OverflowError):
                source_rank = None
            if source_rank is None:
                logger.warning("Zepto product has no valid source position/index in %s", meta["raw_json_file"])

            rows.append(
                {
                    **meta,
                    "rank": source_rank,
                    "product_id": str(product_id),
                    "product_name": product_name,
                    "brand_raw": brand_raw if brand_raw is not None else "",
                    "price": price,
                    "mrp": mrp,
                    "pack_size_raw": pack_size_raw if pack_size_raw is not None else "",
                    "in_stock": in_stock,
                    "is_sponsored": is_sponsored,
                    "inventory": int(avail_qty) if avail_qty is not None else None,
                }
            )
    return rows


def run_parse(settings: dict[str, Any], project_root: Path) -> Path:
    """Flatten all valid raw JSON responses under data/raw_json into data/raw/raw_listings.csv."""
    logger = get_logger("etl.parse_raw")
    paths_cfg = settings.get("paths", {})
    raw_json_root = resolve_path(paths_cfg.get("raw_json_dir", "data/raw_json"), project_root)
    raw_csv_path = resolve_path(paths_cfg.get("raw_listings_csv", "data/raw/raw_listings.csv"), project_root)

    if not raw_json_root.exists():
        raise FileNotFoundError(f"Raw JSON directory does not exist: {raw_json_root}")

    slug_to_term = {}
    for kw in load_keywords(project_root / "config"):
        slug = str(kw.get("slug") or "_".join(str(kw["term"]).strip().lower().split()))
        slug_to_term[slug] = str(kw["term"])

    json_files = sorted(raw_json_root.rglob("*.json"))
    if not json_files:
        raise RuntimeError(
            f"No raw JSON files found in {raw_json_root}. Run collection first (--stage collect)."
        )

    all_rows: list[dict[str, Any]] = []
    skipped_files = 0

    for json_path in json_files:
        rel_to_raw = json_path.relative_to(raw_json_root)
        parts = rel_to_raw.parts
        if len(parts) != 5:
            logger.warning("Skipping unexpected path layout (expected platform/city/pincode/keyword/ts.json): %s", rel_to_raw)
            skipped_files += 1
            continue

        platform, city, pincode, keyword_slug, filename = parts
        keyword = slug_to_term.get(keyword_slug, keyword_slug.replace("_", " "))
        try:
            scrape_ts = _parse_scrape_ts_from_filename(filename)
        except ValueError as exc:
            logger.warning("Skipping file with invalid timestamp name (%s): %s", json_path, exc)
            skipped_files += 1
            continue

        try:
            payload = json.loads(json_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            logger.error("Corrupt JSON in %s: %s", json_path, exc)
            skipped_files += 1
            continue

        meta = {
            "platform": platform,
            "city": city,
            "pincode": str(pincode),
            "keyword": keyword,
            "scrape_ts": scrape_ts,
            "raw_json_file": json_path.relative_to(project_root).as_posix(),
        }

        if platform == "blinkit":
            extracted = _extract_blinkit_rows(payload, meta, logger)
        elif platform == "zepto":
            extracted = _extract_zepto_rows(payload, meta, logger)
        else:
            logger.warning("Unsupported platform %r for file %s; skipping.", platform, json_path)
            skipped_files += 1
            continue

        if extracted is None:
            skipped_files += 1
            continue

        all_rows.extend(extracted)

    if not all_rows:
        raise RuntimeError(
            f"Zero listings extracted from {len(json_files)} raw JSON files (skipped={skipped_files})."
        )

    raw_csv_path.parent.mkdir(parents=True, exist_ok=True)
    # Preserve pre-existing observations even when their source files are not
    # available locally. Re-runs append only new capture/product identities.
    keys = ("platform", "pincode", "keyword", "product_id", "scrape_ts")
    existing = set()
    has_csv = raw_csv_path.exists() and raw_csv_path.stat().st_size > 0
    if has_csv:
        with raw_csv_path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames != RAW_LISTINGS_COLUMNS:
                raise ValueError("Existing raw CSV schema does not match; refusing to modify it")
            existing = {tuple(str(row.get(key) or "") for key in keys) for row in reader}
    new_rows = []
    for row in all_rows:
        key = tuple(str(row.get(field) or "") for field in keys)
        if key not in existing:
            existing.add(key)
            new_rows.append(row)
    if new_rows or not has_csv:
        with raw_csv_path.open("a" if has_csv else "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=RAW_LISTINGS_COLUMNS, extrasaction="ignore")
            if not has_csv:
                writer.writeheader()
            writer.writerows(new_rows)

    logger.info(
        "Parsed %d source listings, appended %d new observations from %d JSON files (skipped=%d) -> %s",
        len(all_rows), len(new_rows),
        len(json_files),
        skipped_files,
        raw_csv_path,
    )
    return raw_csv_path
