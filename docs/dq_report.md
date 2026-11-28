# Data Quality Report

Generated from `data/processed/dq_report.csv` after running the offline ETL validation stage (`etl/process.py` & `etl/validate.py`) on the captured Blinkit and Zepto search observations.

## 1. Record Funnel (`raw` → `clean`)

| Stage | Row Count | Notes |
|---|---:|---|
| Raw parsed (`data/raw/raw_listings.csv`) | 636 | Flattened from 25 raw JSON payloads (`skipped=0`; 25 distinct `brand_raw` strings). |
| After deduplication (`etl/clean.py`) | 621 | Dropped 15 duplicate key rows from Zepto pagination overlap (kept lowest rank per `(platform, pincode, keyword, product_id, scrape_ts)`). |
| After relevance filter (`etl/relevance.py`) | 613 | Excluded 8 non-liquid-detergent listings logged in `data/processed/relevance_removed.csv`: 4 machine descalers, 3 detergent pod packs (`17 pcs` / `28 pcs`), 1 fabric whitener. |

## 2. Automated Validation Results (`data/processed/dq_report.csv`)

Summary: **32 checks total** — **22 PASS**, **4 WARN**, **0 FAIL**, **6 INFO** with local saved JSON payloads (**21 PASS**, **5 WARN**, **0 FAIL**, **6 INFO** in a clean Git clone where `raw_json_file_exists_on_disk` logs `WARN`).

- **Completeness (`13` column checks — `12 PASS`, `1 WARN`):**
  - **100.0% PASS (`613/613`):** `product_id`, `product_name`, `brand`, `price`, `mrp`, `pack_size_raw`, `in_stock`, `is_sponsored`, `rank`, and `raw_json_file`.
  - **Applicable volume metrics (`232/232`, `100.0% PASS`):** `volume_ml` and `price_per_litre` pass for all liquid-volume observations (`355` weight-pack rows and `26` unparsed rows are kept separate and never converted or imputed).
  - **`not_null:pack_count` (`587/613`, `95.76%` — `WARN`):** `26` rows (`4.24%`) with ambiguous `'X or Y'` pack strings (for example, `'1 pack (2 L or 1.8 L)'`) remain `NaN` rather than guessed.
- **Validity (`3/3 PASS`):**
  - `price >= 0.01`: **613/613 PASS (100.0%)**
  - `price <= mrp`: **613/613 PASS (100.0%)**
  - `discount_pct in [0.0, 90.0]`: **613/613 PASS (100.0%)**
- **Evidence Quality (`3 PASS`, `3 WARN`):**
  - `missing_product_name`, `missing_mrp`, `missing_capture_timestamp`: **613/613 PASS (100.0%)**.
  - `unparsed_or_ambiguous_quantity` (`587/613`, `95.76%` — **`WARN`**): `26` ambiguous pack-size rows are retained for listing counts but excluded from unit-price (`INR/L` / `INR/kg`) calculations.
  - `unknown_sponsored_status` (`11/613`, `1.79%` — **`WARN`**): `602` rows lack positive sponsorship markers (`sponsored_status='unknown'`) and are never assumed to be organic (`is_organic=False` across all `613` rows).
  - `verified_ranking` (`0/613`, `0.0%` — **`WARN`**): `0` observations have independently UI-verified rankings (`rank_verification_status='pending'`) or confirmed delivery locations (`location_verification_status='unverified'`), and sessions remain `partial`.
- **Traceability (`raw_json_file_exists_on_disk`):**
  - In the full local workspace with the 25 source JSON files under `data/raw_json/`, traceability checks pass **613/613 PASS (100.0%)** (`unique_raw_files=25, missing=0`).
  - In a clean Git clone where raw JSON files are excluded from Git tracking, all `613` records preserve their relative `raw_json_file` reference and the disk check logs a **`WARN`** rather than fabricating disk presence.
- **Uniqueness:**
  - `unique_on(platform,pincode,keyword,product_id,scrape_ts)`: **613/613 PASS (100.0%)**, `duplicate_rows=0`.
- **Cross-Location Consistency:**
  - `pack_size_consistent_per_product_across_locations`: **111/111 parsed `(platform, product_id)` SKUs PASS (100.0%)**, `inconsistent_products=0`.
- **Brand Map Coverage:**
  - `brand_map_yaml_coverage`: **613/613 PASS (100.0%)** (`unmapped_brands=0` across all `23` clean `brand_raw` values mapped into `20` canonical brands via `config/brand_map.yaml`; `25` raw `brand_raw` strings total including removed non-detergent rows).

## 3. Coverage Matrix (`6 INFO` checks)

| Platform | Requested City | Pincodes | Clean Listings | Unique SKUs | In-Stock % | Sponsored % | Pack Parsed % |
|---|---|---:|---:|---:|---:|---:|---:|
| `blinkit` | Bengaluru | 2 | 52 | 33 | 100.0% | 21.2% | 100.0% |
| `zepto` | Bengaluru | 2 | 112 | 62 | 100.0% | 0.0% | 96.4% |
| `zepto` | Chennai | 2 | 118 | 61 | 100.0% | 0.0% | 96.6% |
| `zepto` | Delhi | 2 | 95 | 61 | 100.0% | 0.0% | 95.8% |
| `zepto` | Hyderabad | 2 | 120 | 63 | 100.0% | 0.0% | 95.0% |
| `zepto` | Mumbai | 2 | 116 | 62 | 100.0% | 0.0% | 93.1% |

*(Requested cities and PIN codes reflect query inputs rather than independently verified delivery locations; Blinkit PIN `560038` ended with HTTP 429 in `data/processed/collection_log.csv`.)*
