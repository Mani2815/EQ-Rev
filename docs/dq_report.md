# Data Quality Report

Generated from `data/processed/dq_report.csv` after running the end-to-end pipeline (`python run_pipeline.py --stage all`) on real Playwright-captured Blinkit and Zepto search payloads.

## 1. Record Funnel (`raw` → `clean`)

| Stage | Row Count | Notes |
|---|---:|---|
| Raw parsed (`data/raw/raw_listings.csv`) | 636 | Flattened from 25 untouched raw JSON files (`skipped=0`). |
| After deduplication (`etl/clean.py`) | 621 | Dropped 15 duplicate key rows from Zepto pagination overlap (kept lowest rank per `(platform, pincode, keyword, product_id, scrape_ts)`). |
| After relevance filter (`etl/relevance.py`) | 613 | Excluded 8 non-liquid-detergent listings logged in `data/processed/relevance_removed.csv`: 4 machine descalers, 3 detergent pod packs (`17 pcs` / `28 pcs`), 1 fabric whitener. |

## 2. Automated Validation Results (`data/processed/dq_report.csv`)

Summary: **26 checks total** — **20 PASS**, **0 WARN**, **0 FAIL**, **6 INFO** (coverage matrix rows).

- **Completeness (13 key columns):** **100.0% PASS** (`0.0%` null rate) across `product_id`, `product_name`, `brand`, `price`, `mrp`, `pack_size_raw`, `volume_ml`, `pack_count`, `price_per_litre`, `in_stock`, `is_sponsored`, `rank`, and `raw_json_file`.
  *(Note: the 3 unparsed pod packs `'17 pcs'` / `'28 pcs'` were kept `NaN` during `pack_size` parsing—never imputed—and subsequently excluded by the relevance filter.)*
- **Validity:**
  - `price >= 0.01`: **613/613 PASS (100.0%)**
  - `price <= mrp`: **613/613 PASS (100.0%)**
  - `discount_pct in [0.0, 90.0]`: **613/613 PASS (100.0%)**
- **Raw JSON Traceability:**
  - `raw_json_file_exists_on_disk`: **613/613 PASS (100.0%)** across **25 unique raw JSON files** (`missing=0`).
- **Uniqueness:**
  - `unique_on(platform,pincode,keyword,product_id,scrape_ts)`: **613/613 PASS (100.0%)**, `duplicate_rows=0`.
- **Cross-Location Consistency:**
  - `pack_size_consistent_per_product_across_locations`: **115/115 unique `(platform, product_id)` SKUs PASS (100.0%)**, `inconsistent_products=0`.
- **Brand Map Coverage:**
  - `brand_map_yaml_coverage`: **613/613 PASS (100.0%)** (`unmapped_brands=0` across all 25 observed `brand_raw` aliases mapped in `config/brand_map.yaml`).

## 3. Coverage Matrix

| Platform | City | Pincodes | Clean Listings | Unique SKUs | In-Stock % | Sponsored % | Pack Parsed % |
|---|---|---:|---:|---:|---:|---:|---:|
| `blinkit` | Bengaluru | 2 | 52 | 33 | 100.0% | 21.2% | 100.0% |
| `zepto` | Bengaluru | 2 | 112 | 62 | 100.0% | 0.0% | 100.0% |
| `zepto` | Chennai | 2 | 118 | 61 | 100.0% | 0.0% | 100.0% |
| `zepto` | Delhi | 2 | 95 | 61 | 100.0% | 0.0% | 100.0% |
| `zepto` | Hyderabad | 2 | 120 | 63 | 100.0% | 0.0% | 100.0% |
| `zepto` | Mumbai | 2 | 116 | 62 | 100.0% | 0.0% | 100.0% |
