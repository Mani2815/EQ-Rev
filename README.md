# Quick-Commerce Detergent Intelligence (EQ-REV)

Offline-first competitive intelligence, search-ranking analytics, and reporting pipeline for **liquid laundry detergent** search results on **Blinkit** and **Zepto**.

**Live Streamlit Dashboard:** https://eqrev-deintern-assignment.streamlit.app/

## 1. Overview & Live Coverage

- **Category:** Liquid laundry detergent (`liquid detergent`).
- **Platforms & requested coverage:** **Zepto** across 5 requested cities (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`; 10 PINs; `561` clean rows) and **Blinkit** in `Bengaluru` (`560034` and `560038`; `52` clean rows; PIN `560038` encountered `HTTP 429`).
- **Evidence-first safeguards:** Source ranks stay `pending` without UI verification, requested PINs remain `unverified` delivery locations, missing sponsorship metadata stays `unknown` (never assumed `organic`), and volume (`INR/L`) is never mixed with weight (`INR/kg`).

## 2. Architecture & One-Command Pipeline

`python run_pipeline.py --stage all` supports two reproducible execution modes and prints an `EQ-REV PIPELINE SUMMARY` with dynamically calculated observation counts, DQ checks, analytics count, reports, and collection gaps:

1. **Offline reproducibility (default `--stage all`):**
   - **Workflow A (from saved raw JSON payloads):** `data/raw_json/*.json` → `parse` → `data/raw/raw_listings.csv` → `process` → `analyse` → `report` (appends only new keys while preserving existing `raw_listings.csv` observations).
   - **Workflow B (from committed raw CSV in a clean Git clone):** `data/raw/raw_listings.csv` (preserved untouched) → `process` → `analyse` → `report`.
2. **Authorised live collection (`--stage all --collect-if-authorized`):**
   - Evaluates verifiable written platform authorisation (`written_authorisation_confirmed: true` **plus** a non-placeholder `written_authorisation_ref`, supplied locally via gitignored `config/authorisation.local.yaml` or `config/settings.yaml`; an optional `written_authorisation_file` is also verified if provided). A boolean flag alone does not authorise requests.
   - Without valid written authorisation, live requests are skipped, the collection restriction is reported, and `--stage all --collect-if-authorized` continues offline from approved local data.

Raw JSON payloads (`data/raw_json/`), unverified sidecars (`data/verification/`), local authorisation configs (`config/*.local.yaml`), secrets, and pre-built report binaries stay excluded from Git, while `data/raw/raw_listings.csv`, `data/processed/listings_clean.csv`, `dq_report.csv`, `collection_log.csv`, and all `46` CSVs in `data/processed/analytics/` are committed so Streamlit Cloud and clean clones work immediately offline.

## 3. Installation

Requires **Python 3.11+**.

### Fresh-Clone Offline Setup (Interviewer / Demo Mode)

No Playwright browser or manual CSV upload is needed:

```bash
git clone https://github.com/Mani2815/EQ-Rev.git
cd EQ-Rev
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python run_pipeline.py --stage all
streamlit run app/streamlit_app.py
```

### Optional Authorised Live Collection & Local Browser Fixture Setup

Collector browser dependencies (`playwright`, `kaleido`) live in `requirements-collect.txt`:

```bash
pip install -r requirements-collect.txt
python -m playwright install chromium

# Preflight diagnostic (Chromium about:blank launch, auth check, pending PINs, historical block status):
python run_pipeline.py --stage collect --preflight --platform blinkit

# Explicit live opt-in (runs offline fallback cleanly unless written authorisation & renewed access are established):
python run_pipeline.py --stage all --collect-if-authorized
```

See [Blinkit Collection Runbook](docs/BLINKIT_COLLECTION_RUNBOOK.md) for the full preflight and post-429 access-resumption procedure. The end-to-end Playwright Chromium tests (`tests/test_blinkit_playwright_e2e.py`) verify browser startup, `about:blank` navigation, PIN selection/rejection, search response interception, HTTP 429 termination, incomplete pagination flags, JSON capture, and cleanup exclusively against a controlled local `127.0.0.1` HTTP test fixture (never contacting external marketplace servers).

## 4. Offline Pipeline & Tests

```bash
# Run full offline pipeline (Workflow A with raw JSONs, or Workflow B from committed raw_listings.csv)
python run_pipeline.py --stage all

# Individual stages (--stage parse requires saved JSON files; --stage collect requires written authorisation)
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
| Data-quality checks | 32 (`22 PASS`, `4 WARN`, `0 FAIL`, `6 INFO` locally; `21 PASS`, `5 WARN` in clean clone) | `data/processed/dq_report.csv` |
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
- **Source-data rights:** Live collection stays off during normal `--stage all` runs (`--stage collect` raises `PermissionError` without verifiable written authorisation, and `--stage all --collect-if-authorized` falls back cleanly to offline mode); inclusion of project CSVs in this repository for offline assignment reproducibility does not grant third-party platform redistribution rights.
