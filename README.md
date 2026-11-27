# Quick-Commerce Detergent Intelligence (EQ-REV)

Offline-first competitive intelligence, search-ranking analytics, and reporting pipeline for **liquid laundry detergent** search results on **Blinkit** and **Zepto**.

**Live Streamlit Dashboard:** https://eqrev-deintern-assignment.streamlit.app/

## 1. Overview & Live Coverage

- **Category:** Liquid laundry detergent (`liquid detergent`).
- **Platforms & requested coverage:** **Zepto** across 5 requested cities (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`; 10 PINs; `561` clean rows) and **Blinkit** in `Bengaluru` (`560034` and `560038`; `52` clean rows; PIN `560038` encountered `HTTP 429`).
- **Evidence-first safeguards:** Source ranks stay `pending` without UI verification, requested PINs remain `unverified` delivery locations, missing sponsorship metadata stays `unknown` (never assumed `organic`), and volume (`INR/L`) is never mixed with weight (`INR/kg`).

## 2. Architecture & Offline Workflows

`run_pipeline.py --stage all` automatically detects which reviewed inputs exist on disk:

- **Workflow A (from saved raw JSON payloads):** `data/raw_json/*.json` → `parse` → `data/raw/raw_listings.csv` → `process` → `analyse` → `report`.
- **Workflow B (from committed raw CSV in a clean Git clone):** `data/raw/raw_listings.csv` (preserved untouched) → `process` → `analyse` → `report`.

Raw JSON payloads (`data/raw_json/`), unverified sidecars (`data/verification/`), secrets, and pre-built report binaries stay excluded from Git, while `data/raw/raw_listings.csv`, `data/processed/listings_clean.csv`, `dq_report.csv`, `collection_log.csv`, and all `46` CSVs in `data/processed/analytics/` are committed so Streamlit Cloud and clean clones work immediately offline.

## 3. Installation

Requires **Python 3.11+**.

```bash
git clone https://github.com/Mani2815/EQ-Rev.git
cd EQ-Rev
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Collector browser dependencies (`playwright`, `kaleido`) are separated into `requirements-collect.txt` and are not needed for offline ETL, dashboard execution, report generation, or automated tests.

## 4. Offline Pipeline & Tests

```bash
# Run full offline pipeline (Workflow A with raw JSONs, or Workflow B from committed raw_listings.csv)
python run_pipeline.py --stage all

# Individual stages (--stage parse requires saved JSON files; --stage collect is disabled)
python run_pipeline.py --stage process
python run_pipeline.py --stage analyse
python run_pipeline.py --stage report

# Run automated regression tests
python -m pytest -q
```

## 5. Streamlit Dashboard

```bash
streamlit run app/streamlit_app.py
```

The app loads `data/processed/listings_clean.csv` automatically from the repository root using the white-and-orange theme (`.streamlit/config.toml`) across five pages:

1. **Data Explorer** — filterable product table, raw/clean metrics, and CSV export.
2. **Blinkit Analysis** — Bengaluru placements, sponsored markers, source ranks, and pricing distributions.
3. **Zepto Analysis** — five-city coverage, pack-normalised pricing (`INR/L` and `INR/kg`), and search rankings.
4. **Comparison & BI** — commercial findings, decision questions, city coverage, and conservative match guards.
5. **Reverse Engineering & Reports** — API mappings, DQ & collection logs, analytics CSV downloads, and in-memory Excel (`EQREV_Analysis.xlsx`) and Word (`EQREV_Business_Insights_Report.docx`) report generation.

## 6. Dataset Summary

| Artifact | Verified Count | Location |
|---|---:|---|
| Raw observations | 636 | `data/raw/raw_listings.csv` |
| Processed observations | 613 | `data/processed/listings_clean.csv` |
| Canonical brands | 20 | `config/brand_map.yaml` |
| Analytics CSV tables | 46 | `data/processed/analytics/*.csv` |
| Data-quality checks | 32 (`22 PASS`, `4 WARN`, `0 FAIL`, `6 INFO`) | `data/processed/dq_report.csv` |
| Capture log entries | 12 (`11 success`, `1 blocked`) | `data/processed/collection_log.csv` |

## 7. Documentation

Detailed specifications, schemas, validation rules, and metrics definitions live in `docs/`:

- [API Mapping](docs/api_mapping.md) & [Reverse-Engineering Validation](docs/REVERSE_ENGINEERING_VALIDATION.md)
- [Data Dictionary](docs/data_dictionary.md) & [Data Quality Report](docs/dq_report.md)
- [Ranking Evidence](docs/RANKING_EVIDENCE.md), [Decision Support](docs/DECISION_SUPPORT.md) & [Business Insights Validation](docs/BUSINESS_INSIGHTS_VALIDATION.md)
- [Evidence Limitations](docs/limitations.md) & [Manual Blinkit Import Guide](docs/BLINKIT_MANUAL_IMPORT.md)

Assignment documentation with implementation screenshots is stored in `EQREV_Assignment_Documentation.docx`.

## 8. Known Limitations

- **Uneven platform coverage:** Zepto observations cover five requested cities; Blinkit observations cover Bengaluru only (`560038` was interrupted by HTTP 429).
- **Pending UI & location verification:** All `613` processed rows remain `location_verification_status='unverified'` and `rank_verification_status='pending'` (`0` eligible matched cross-platform SKU comparisons).
- **Incomplete metadata & units:** `602` rows have `sponsored_status='unknown'` (not counted as organic), and `26` ambiguous `'X or Y'` pack strings keep unit pricing `NaN`.
- **Source-data rights:** Live collection stays disabled (`run_pipeline.py --stage collect` raises `PermissionError`); inclusion of project CSVs in this repository for offline assignment reproducibility does not grant third-party platform redistribution rights.
