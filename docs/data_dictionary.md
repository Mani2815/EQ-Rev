# Data Dictionary

## 1. `data/raw/raw_listings.csv`

One row per raw product card captured from Blinkit or Zepto search API JSON payloads.

| Column | Type | Description |
|---|---|---|
| `platform` | string | Quick-commerce platform (`blinkit` or `zepto`). |
| `city` | string | Target city name (`Bengaluru`, `Chennai`, `Mumbai`, `Hyderabad`, `Delhi`). |
| `pincode` | string | Delivery pincode tested for the search session. |
| `keyword` | string | Search query string submitted on the platform. |
| `scrape_ts` | string (ISO-8601 UTC) | Collection run timestamp matching the raw JSON filename prefix. |
| `rank` | integer | 1-based display rank across paginated search results. |
| `product_id` | string | Platform product / variant identifier (`identity.id` on Blinkit; `productVariant.id` on Zepto). |
| `product_name` | string | Raw product title as returned by the API. |
| `brand_raw` | string | Untrimmed raw brand string from the API. |
| `price` | float | Selling price in INR (Zepto paise values converted via `/ 100.0`). |
| `mrp` | float | Maximum Retail Price in INR. |
| `pack_size_raw` | string | Raw pack size / variant string (e.g. `5 kg`, `1 pack (800 g)`). |
| `in_stock` | boolean | Availability flag derived from API stock/inventory fields. |
| `is_sponsored` | boolean | Sponsored/ad listing indicator per `docs/api_mapping.md`. |
| `raw_json_file` | string | Relative path to the untouched raw API JSON file (`data/raw_json/...`). |

---

## 2. `data/processed/listings_clean.csv`

Deduplicated, standardized, liquid-laundry-detergent-filtered dataset used by analytics, dashboard, and reports. Includes all `raw_listings.csv` columns (with trimmed text and deduplication on `(platform, pincode, keyword, product_id, scrape_ts)`) plus:

| Column | Type | Description |
|---|---|---|
| `variant` | string | Machine suitability inferred from `product_name`: `front_load`, `top_load`, or `general`. |
| `is_top10` | boolean | `True` when `rank <= 10`. |
| `is_top20` | boolean | `True` when `rank <= 20`. |
| `is_organic` | boolean | Logical negation of `is_sponsored`. |
| `discount_pct` | float | `round(((mrp - price) / mrp) * 100, 2)` when `mrp > 0`, else `NaN`. |
| `volume_ml` | float | Parsed single-unit volume in mL (1 L / 1 kg = 1000 mL; 1 g = 1 mL); `NaN` if unparsed. |
| `pack_count` | float | Parsed multipack count (`1` for single packs, `N` for `x N` / `pack of N`); `NaN` if unparsed. |
| `pack_size_parsed` | boolean | `True` if `pack_size_raw` matched deterministic pack-size rules. |
| `total_volume_ml` | float | `volume_ml * pack_count`; `NaN` if unparsed. |
| `pack_size_label` | string | Normalized display label (e.g. `1L`, `2L`, `800ml`, `5L`, or `Unparsed`). |
| `price_per_litre` | float | `round(price / (total_volume_ml / 1000.0), 2)`; `NaN` if unparsed or non-positive price. |
| `brand` | string | Canonical brand name from `config/brand_map.yaml` (or trimmed `brand_raw` if unmapped). |
| `is_private_label` | boolean | Private-label indicator from `config/brand_map.yaml`. |
| `brand_mapped` | boolean | `True` if `brand_raw` matched an entry in `config/brand_map.yaml`. |

---

## 3. Auxiliary Outputs (`data/processed/`)

- **`collection_log.csv`**: Per `(platform, city, pincode, keyword)` attempt log (`scrape_ts`, `status` = `success`/`partial`/`blocked`/`failed`, `raw_json_files_count`, `items_captured`, `error_message`, `raw_json_dir`).
- **`dq_report.csv`**: Automated completeness, validity, uniqueness, consistency, raw-file traceability, brand-map coverage, and platform × city coverage matrix checks.
- **`relevance_removed.csv`**: Every listing excluded during relevance filtering alongside `removal_reason` and `raw_json_file`.
- **`unmapped_brands.csv`**: Distinct `brand_raw` strings not present in `config/brand_map.yaml` with row counts.
