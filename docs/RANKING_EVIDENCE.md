# Search ranking evidence and exports

The source response position is retained even when a preceding result is removed by detergent filtering. Blinkit `product_position` is used as reported; Zepto `position` or `index` is converted from zero-based to one-based. Missing or invalid positions remain blank. Source ranks alone are provisional.

Ranking exports are written to `data/processed/analytics/` and can be downloaded for the current dashboard selection: `product_rankings.csv`, `brand_rank_visibility.csv`, `ranking_by_city.csv`, `ranking_by_platform.csv`, `sponsored_rankings.csv`, `ranking_bands.csv`, `crossplatform_rankings.csv` and `ranking_insights.csv`. Session IDs labelled `derived` are deterministic hashes of session metadata, not source-provided identifiers.

Observed top-3/5/10 counts are counts of product observations with a candidate source position, not percentages of sessions or sales. Verified session visibility requires a complete session, all independently reviewed UI positions in the first N, and no conflicting verified positions in that session. Missing filtered-out non-detergent positions make the session ineligible; they are never renumbered or filled. Verified mean/median/best ranks use reviewed positions from complete, non-conflicting sessions. A missing denominator produces N/A, not zero.

Cross-platform ranking requires the same keyword, exact normalised product identity/pack/variant, independently confirmed city and PIN, complete sessions, non-conflicting UI-verified ranks, and capture timestamps within 60 minutes on the same UTC date. City-level ranking comparisons also require matching source product identity and date plus independently confirmed locations. These rules describe point-in-time observations, not causality, sales or marketplace coverage.

## Optional reviewed verification sidecars

Existing saved data has no such reviewed evidence, so these files are not created automatically. If a human later reviews independent evidence, add optional CSVs under `data/verification/` (ignored by Git) and rerun `python run_pipeline.py --stage process`, `--stage analyse`, and `--stage report`. Each sidecar must use the exact session key `platform,city,pincode,keyword,scrape_ts`, as found in the raw CSV, with PIN codes preserved as strings:

- `ui_rank_verifications.csv`: session key plus `product_id,rank,ui_verified_rank,ranking_verified,ui_rank_evidence`. `rank` is the original source position; `ranking_verified` must be `true`; UI rank must be a positive integer.
- `session_completeness.csv`: session key plus `completeness_verified,pagination_evidence`. The flag must be `true`. Captures recorded as blocked or failed cannot be promoted to complete.
- `location_verifications.csv`: session key plus `location_verified,confirmed_city,confirmed_pincode,location_evidence`. The flag must be `true` and confirmed city/PIN must match the requested city/PIN.

Evidence fields must point to non-empty files inside the project directory. The pipeline checks the keys, flags and file existence; it **does not inspect screenshots or independently verify that their contents support the assertion**. A human reviewer is responsible for the evidence. Incorrect, missing, duplicated or unmatched sidecar records fail processing instead of creating verified metrics. Sidecars, screenshots and other sensitive data are not committed or suitable for redistribution without review.
