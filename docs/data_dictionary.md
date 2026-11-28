# Data Dictionary

## 1. `data/raw/raw_listings.csv`

One row per raw product card captured from Blinkit or Zepto search API JSON payloads.

| Column | Type | Description |
|---|---|---|
| `platform` | string | Quick-commerce platform (`blinkit` or `zepto`). |
| `city` | string | Target city name (`Bengaluru`, `Chennai`, `Mumbai`, `Hyderabad`, `Delhi`). |
| `pincode` | string | Requested PIN for the search session; not necessarily confirmed. |
| `keyword` | string | Search query string submitted on the platform. |
| `scrape_ts` | string (ISO-8601 UTC) | Collection run timestamp matching the raw JSON filename prefix. |
| `rank` | integer or missing | One-based source-reported position; not an independently verified UI rank. Zepto zero-based source positions are incremented once. |
| `product_id` | string | Platform product / variant identifier (`identity.id` on Blinkit; `productVariant.id` on Zepto). |
| `product_name` | string | Raw product title as returned by the API. |
| `brand_raw` | string | Untrimmed raw brand string from the API. |
| `price` | float | Selling price in INR (Zepto paise values converted via `/ 100.0`). |
| `mrp` | float | Maximum Retail Price in INR. |
| `pack_size_raw` | string | Raw pack size / variant string (e.g. `5 kg`, `1 pack (800 g)`). |
| `in_stock` | boolean | Availability flag derived from API stock/inventory fields. |
| `is_sponsored` | boolean or missing | Positive sponsored marker when present; missing metadata is unknown, not confirmed organic. |
| `raw_json_file` | string | Relative path to the untouched raw API JSON file (`data/raw_json/...`). |

---

## 2. `data/processed/listings_clean.csv`

Deduplicated, standardized, liquid-laundry-detergent-filtered dataset used by analytics, dashboard, and reports. Includes all `raw_listings.csv` columns (with trimmed text and deduplication on `(platform, pincode, keyword, product_id, scrape_ts)`) plus:

| Column | Type | Description |
|---|---|---|
| `variant` | string | Machine suitability inferred from `product_name`: `front_load`, `top_load`, or `general`. |
| `is_top10` | boolean | `True` when `rank <= 10`. |
| `is_top20` | boolean | `True` when `rank <= 20`. |
| `is_organic` | boolean | True only for explicitly organic evidence; unknown sponsorship is separate. |
| `discount_pct` | float | `round(((mrp - price) / mrp) * 100, 2)` when `mrp > 0`, else `NaN`. |
| `volume_ml` | float | Parsed single-unit volume in mL for volume packs only; weight packs are not converted. |
| `pack_count` | float | Parsed multipack count (`1` for single packs, `N` for `x N` / `pack of N`); `NaN` if unparsed. |
| `pack_size_parsed` | boolean | `True` if `pack_size_raw` matched deterministic pack-size rules. |
| `total_volume_ml` | float | `volume_ml * pack_count`; `NaN` if unparsed. |
| `pack_size_label` | string | Normalized display label including `L` or `kg`, or `Unparsed`. |
| `price_per_litre` | float | `round(price / (total_volume_ml / 1000.0), 2)`; `NaN` if unparsed or non-positive price. |
| `price_per_kg` | float | Selling price divided by total weight in kilograms; only for weight packs. |
| `source_reported_rank` | integer or missing | Original source-reported position retained after relevance filtering. |
| `ui_verified_rank` | integer or missing | A user-reviewed UI position with an explicit verification flag and a non-empty project-local `ui_rank_evidence` file; not inferred from source rank. The pipeline checks file existence, not the truth of its contents. |
| `ui_rank_evidence` | string | Project-relative path to the user-reviewed evidence file for an asserted UI rank; blank when unavailable. |
| `capture_status` | string | Capture completeness/status; partial sessions do not establish complete search coverage. |
| `requested_city` | string | Target city submitted for search capture; distinct from confirmed delivery area. |
| `requested_pincode` | string | Requested six-digit PIN code; distinct from confirmed delivery PIN. |
| `resolved_location` | string | Visible delivery header text observed/supplied during capture, blank if unavailable. |
| `confirmed_pincode` | string or missing | Verified delivery PIN only when confirmed by matching display/sidecar evidence; blank otherwise. |
| `location_verification_status` | string | `verified` only with confirmed city/PIN and local evidence file; `unverified` otherwise. |
| `location_evidence` | string | Project-relative path to the local location confirmation artifact, blank when unavailable. |
| `inventory` | integer or missing | Source-reported stock unit count when available; blank when omitted. |
| `brand` | string | Canonical brand name from `config/brand_map.yaml` (or trimmed `brand_raw` if unmapped). |
| `is_private_label` | boolean | Private-label indicator from `config/brand_map.yaml`. |
| `brand_mapped` | boolean | `True` if `brand_raw` matched an entry in `config/brand_map.yaml`. |

---

## 3. Auxiliary Outputs (`data/processed/`)

- **`collection_log.csv`**: Per `(platform, city, pincode, keyword)` attempt log (`scrape_ts`, `status` = `success`/`partial`/`blocked`/`failed`, `raw_json_files_count`, `items_captured`, `error_message`, `raw_json_dir`).
- **`dq_report.csv`**: Automated completeness, validity, uniqueness, consistency, raw-file traceability, brand-map coverage, and platform × city coverage matrix checks.
- **`relevance_removed.csv`**: Every listing excluded during relevance filtering alongside `removal_reason` and `raw_json_file`.
- **`unmapped_brands.csv`**: Distinct `brand_raw` strings not present in `config/brand_map.yaml` with row counts.

## 4. Ranking analytics (`data/processed/analytics/`)

- `product_rankings.csv` retains session metadata, product, brand, source and UI ranks, sponsorship, completeness and duplicate-position flags. A capture ID marked `derived` is a deterministic hash of platform, requested city/PIN, keyword and capture time; it is not a source-provided ID.
- `brand_rank_visibility.csv` separates observed top-3/5/10 placement counts and candidate rank statistics from verified statistics. Verified visibility is the percentage of eligible complete sessions where a brand appears in the first N UI-verified positions; numerator and denominator are exported. A zero denominator produces a missing percentage, not zero visibility.
- `ranking_by_city.csv` and `ranking_by_platform.csv` describe candidate positions only; city labels are requested locations. `sponsored_rankings.csv` contains positively marked sponsored observations. `ranking_bands.csv` contains source positions 1–3, 4–5, 6–10, 11–20 and 21+.
- `crossplatform_rankings.csv` requires exact product identity and pack, same verified delivery PIN and keyword, complete sessions with non-conflicting UI-verified ranks, and observations within 60 minutes on the same UTC date. Empty output means insufficient evidence, not a zero difference.
