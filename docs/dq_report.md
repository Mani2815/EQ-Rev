# Data Quality Report

Raw observations: 684. Clean observations: 659.

**36 checks total** — **21 PASS**, **5 WARN**, **0 FAIL**, **10 INFO**

| Check | Status | Details |
|---|---|---|
| not_null:product_id | PASS | null_pct=0.0%; applicable records only |
| not_null:product_name | PASS | null_pct=0.0%; applicable records only |
| not_null:brand | PASS | null_pct=0.0%; applicable records only |
| not_null:price | PASS | null_pct=0.0%; applicable records only |
| not_null:mrp | PASS | null_pct=0.0%; applicable records only |
| not_null:pack_size_raw | PASS | null_pct=0.0%; applicable records only |
| not_null:volume_ml | PASS | null_pct=0.0%; applicable records only |
| not_null:pack_count | WARN | null_pct=3.95%; applicable records only |
| not_null:price_per_litre | PASS | null_pct=0.0%; applicable records only |
| not_null:in_stock | PASS | null_pct=0.0%; applicable records only |
| not_null:is_sponsored | PASS | null_pct=0.0%; applicable records only |
| not_null:rank | PASS | null_pct=0.0%; applicable records only |
| not_null:raw_json_file | PASS | null_pct=0.0%; applicable records only |
| price >= 0.01 | PASS | nan |
| price <= mrp | PASS | nan |
| discount_pct in [0.0, 90.0] | PASS | nan |
| missing_product_name | PASS | Rows without a display product name |
| missing_mrp | PASS | MRP may be unavailable in a source response |
| unparsed_or_ambiguous_quantity | WARN | Unit pricing is excluded for these rows |
| missing_capture_timestamp | WARN | Source-observed timestamp missing |
| unknown_sponsored_status | WARN | Unknown is not counted as organic |
| verified_ranking | WARN | Partial sessions cannot support confirmed visibility metrics |
| raw_json_file_exists_on_disk | PASS | unique_raw_files=29, missing=0 |
| unique_on(platform,pincode,keyword,product_id,scrape_ts) | PASS | duplicate_rows=0 |
| pack_size_consistent_per_product_across_locations | PASS | inconsistent_products=0 |
| brand_map_yaml_coverage | PASS | unmapped_brands=0 |
| blinkit:Bengaluru | INFO | pincodes=2, skus=33, in_stock=100.0%, sponsored=21.2%, pack_parsed=100.0% |
| blinkit:Chennai | INFO | pincodes=1, skus=12, in_stock=100.0%, sponsored=25.0%, pack_parsed=100.0% |
| blinkit:Delhi | INFO | pincodes=1, skus=11, in_stock=100.0%, sponsored=18.2%, pack_parsed=100.0% |
| blinkit:Hyderabad | INFO | pincodes=1, skus=12, in_stock=100.0%, sponsored=25.0%, pack_parsed=100.0% |
| blinkit:Mumbai | INFO | pincodes=1, skus=11, in_stock=100.0%, sponsored=18.2%, pack_parsed=100.0% |
| zepto:Bengaluru | INFO | pincodes=2, skus=62, in_stock=100.0%, sponsored=0.0%, pack_parsed=96.4% |
| zepto:Chennai | INFO | pincodes=2, skus=61, in_stock=100.0%, sponsored=0.0%, pack_parsed=96.6% |
| zepto:Delhi | INFO | pincodes=2, skus=61, in_stock=100.0%, sponsored=0.0%, pack_parsed=95.8% |
| zepto:Hyderabad | INFO | pincodes=2, skus=63, in_stock=100.0%, sponsored=0.0%, pack_parsed=95.0% |
| zepto:Mumbai | INFO | pincodes=2, skus=62, in_stock=100.0%, sponsored=0.0%, pack_parsed=93.1% |

Manual locations and UI ranks remain unverified; captures with unknown source timestamps and partial pagination are not complete searches.
