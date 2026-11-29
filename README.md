# Quick-Commerce Detergent Intelligence (EQ-REV)

Offline-first competitive intelligence, search-ranking analytics, and reporting pipeline for **liquid laundry detergent** search results on **Blinkit** and **Zepto**.

**Live Streamlit Dashboard:** https://eqrev-deintern-assignment.streamlit.app/

## 1. Overview & Live Coverage

- **Category:** Liquid laundry detergent (`liquid detergent`).
- **Platforms & requested coverage:** **Zepto** across 5 requested cities (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`; 10 PINs; `561` clean rows) and **Blinkit** across five user-mapped cities (`98` clean rows; Bengaluru PIN `560038` encountered `HTTP 429`; four city captures are partial and unverified).
- **Evidence-first safeguards:** Source ranks stay `pending` without UI verification, requested PINs remain `unverified` delivery locations, missing sponsorship metadata stays `unknown` (never assumed `organic`), and volume (`INR/L`) is never mixed with weight (`INR/kg`).

## 2. Architecture & One-Command Pipeline

`python run_pipeline.py --stage all` supports two reproducible execution modes and prints an `EQ-REV PIPELINE SUMMARY` with dynamically calculated observation counts, DQ checks, analytics count, reports, and collection gaps:

1. **Offline reproducibility (default `--stage all`):**
   - **Workflow A (from saved raw JSON payloads):** `data/raw_json/*.json` → `parse` → `data/raw/raw_listings.csv` → `process` → `analyse` → `report` (appends only new keys while preserving existing `raw_listings.csv` observations).
   - **Workflow B (from committed raw CSV in a clean Git clone):** `data/raw/raw_listings.csv` (preserved untouched) → `process` → `analyse` → `report`.
2. **Authorised live collection (`--stage all --collect-if-authorized`):**
   - Requires either `--research-use` (an explicit user acceptance of responsibility, not proof of platform permission) or configured written authorisation. A written-authorisation boolean alone is insufficient.
   - Without either choice, live requests are skipped and the offline workflow continues with a restriction reported.

Raw JSON payloads (`data/raw_json/`), unverified sidecars (`data/verification/`), local authorisation configs (`config/*.local.yaml`), secrets, and pre-built report binaries stay excluded from Git, while `data/raw/raw_listings.csv`, `data/processed/listings_clean.csv`, `dq_report.csv`, `collection_log.csv`, and all `46` CSVs in `data/processed/analytics/` are committed so Streamlit Cloud and clean clones work immediately offline.

### Extraction-first run for an interviewer

The explicit live command starts the existing Playwright collectors for enabled
Blinkit and Zepto targets, then runs parse, cleaning and data-quality checks,
analytics, and report generation. It refreshes eligible completed targets; it
never clears a historical block. A blocked or failed collection, or a run that
produces no new response files, is reported as partial and returns exit code 2.
Existing observations are retained and deduplicated. This command does not
silently describe an offline fallback as a successful extraction.

A fresh checkout needs local Python and a headed Chromium session. If you
accept responsibility for low-volume research-use collection, pass
`--research-use` explicitly. This self-attestation does not assert that a
platform has granted permission. If you have written permission instead, place
its real reference in the gitignored `config/authorisation.local.yaml`:

```yaml
collection:
  written_authorisation_confirmed: true
  written_authorisation_ref: "YOUR-ACTUAL-PERMISSION-REFERENCE"
```

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-collect.txt
python -m playwright install chromium

# Inspect restrictions first, then run one PIN as a pilot.
python run_pipeline.py --stage live --preflight --research-use --platform blinkit --city Mumbai --pincode 400050
python run_pipeline.py --stage live --research-use --platform blinkit --city Mumbai --pincode 400050
streamlit run app/streamlit_app.py
```

Use `--platform`, `--city`, `--pincode`, and `--keyword` to scope a run, and
`python run_pipeline.py --stage collect --preflight` to inspect eligibility.
Historic 403/429 blocks are respected; resumption needs the configured access
renewal, cooldown and explicit `--resume-after-access-renewal` flag. A reviewer
without collection access can instead run `python run_pipeline.py --stage all`
from the checked-in CSV and then launch the dashboard. Website structure,
serviceability and access can change; successful live extraction is not assured.
Streamlit Cloud uses saved CSVs, not a hosted Playwright browser.

### Choose platforms and cities from the command line

By default, `--stage live` selects both enabled platforms and all five enabled
cities in `config/locations.yaml`. Supply one or more names to narrow collection:

```bash
# One platform, one city
python run_pipeline.py --stage live --research-use --platform blinkit --city Bengaluru
python run_pipeline.py --stage live --research-use --platform zepto --city Chennai

# Both platforms, selected cities
python run_pipeline.py --stage live --research-use --platform blinkit zepto --cities Hyderabad Mumbai Delhi

# One platform, all five cities
python run_pipeline.py --stage live --research-use --platform zepto --cities Bengaluru Chennai Hyderabad Mumbai Delhi

# Limit a city to one configured reference PIN and keyword
python run_pipeline.py --stage live --research-use --platform blinkit --city Mumbai --pincode 400050 --keyword "liquid detergent"
```

`--platforms` is an alias for `--platform`; `--cities` is an alias for `--city`.
Names are case-insensitive. Use `Hyderabad` as the city spelling; unknown or
disabled cities cause an error instead of being silently skipped. Run
`python run_pipeline.py --stage live --preflight --research-use --platform blinkit zepto --cities Bengaluru Chennai Hyderabad Mumbai Delhi`
to inspect targets and restrictions without making marketplace requests.

These filters select collection targets only. Processing and reports include the
full preserved dataset, and the dashboard provides filters for viewing subsets.
Collection requires `--research-use` or written authorisation and respects historical-block conditions
above; a selected target may be unavailable or blocked, and its data is never
invented.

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

# Explicit live opt-in (runs offline fallback cleanly unless a collection basis and renewed access are established):
python run_pipeline.py --stage all --collect-if-authorized
```

See [Blinkit Collection Runbook](docs/BLINKIT_COLLECTION_RUNBOOK.md) for the full preflight and post-429 access-resumption procedure. The end-to-end Playwright Chromium tests (`tests/test_blinkit_playwright_e2e.py`) verify browser startup, `about:blank` navigation, PIN selection/rejection, search response interception, HTTP 429 termination, incomplete pagination flags, JSON capture, and cleanup exclusively against a controlled local `127.0.0.1` HTTP test fixture (never contacting external marketplace servers).

## 4. Offline Pipeline & Tests

```bash
# Run full offline pipeline (Workflow A with raw JSONs, or Workflow B from committed raw_listings.csv)
python run_pipeline.py --stage all

# Individual stages (--stage parse requires saved JSON files; --stage collect requires --research-use or written authorisation)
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
2. **Blinkit Analysis** — city-wise placements, sponsored markers, source ranks, and pricing distributions.
3. **Zepto Analysis** — five-city coverage, pack-normalised pricing (`INR/L` and `INR/kg`), and search rankings.
4. **Comparison & BI** — commercial findings, decision questions, city coverage, and conservative match guards.
5. **Reverse Engineering & Reports** — API mappings, DQ & collection logs, analytics CSV downloads, and in-memory Excel (`EQREV_Analysis.xlsx`) and Word (`EQREV_Business_Insights_Report.docx`) report generation.

## 6. Dataset Summary

| Artifact | Verified Count | Location |
|---|---:|---|
| Raw observations | 684 | `data/raw/raw_listings.csv` |
| Processed observations | 659 | `data/processed/listings_clean.csv` |
| Canonical brands | 20 | `config/brand_map.yaml` |
| Analytics CSV tables | 46 | `data/processed/analytics/*.csv` |
| Data-quality checks | 36 (`21 PASS`, `5 WARN`, `0 FAIL`, `10 INFO` locally) | `data/processed/dq_report.csv` |
| Capture log entries | See the collection log for current statuses | `data/processed/collection_log.csv` |

## 7. Documentation

Detailed specifications, schemas, validation rules, and metrics definitions live in `docs/`:

- [API Mapping](docs/api_mapping.md) & [Reverse-Engineering Validation](docs/REVERSE_ENGINEERING_VALIDATION.md)
- [Data Dictionary](docs/data_dictionary.md) & [Data Quality Report](docs/dq_report.md)
- [Ranking Evidence](docs/RANKING_EVIDENCE.md), [Decision Support](docs/DECISION_SUPPORT.md) & [Business Insights Validation](docs/BUSINESS_INSIGHTS_VALIDATION.md)
- [Evidence Limitations](docs/limitations.md) & [Manual Blinkit Import Guide](docs/BLINKIT_MANUAL_IMPORT.md)

Assignment documentation with implementation screenshots is stored in `EQREV_Assignment_Documentation.docx`.

## 8. Known Limitations

- **Uneven platform coverage:** Zepto observations cover five requested cities; Blinkit also includes four partial, user-mapped manual captures with unverified PINs (`560038` was interrupted by HTTP 429).
- **Pending UI & location verification:** All `659` processed rows remain `location_verification_status='unverified'` and `rank_verification_status='pending'` (`0` eligible matched cross-platform SKU comparisons).
- **Incomplete metadata & units:** Rows without an ad marker have `sponsored_status='unknown'` (not counted as organic), and `26` ambiguous `'X or Y'` pack strings keep unit pricing `NaN`.
- **Source-data rights:** Live collection stays off during normal `--stage all` runs (`--stage collect` raises `PermissionError` without `--research-use` or configured written authorisation, and `--stage all --collect-if-authorized` falls back cleanly to offline mode); inclusion of project CSVs in this repository for offline assignment reproducibility does not grant third-party platform redistribution rights.

### Offline Blinkit captures imported 2026-11-29

Four user-supplied Blinkit search-response files were imported offline: Chennai
(600017), Mumbai (400050), Hyderabad (500034), and Delhi (110001). These are
user-supplied city mappings and reference PINs, not independently verified
delivery addresses. The captures have unknown source timestamps; their separate
import times and SHA-256 hashes are recorded in
`data/manual_imports/blinkit/import_timestamps.csv`. Source positions 13–24
are reported by the responses and have not been verified against the UI; all
four responses are partial and advertise further pagination.

The current data contains 684 raw observations and 659 clean observations:
98 Blinkit and 561 Zepto. The four files added 48 raw observations, of which
46 remain after the existing relevance rules. See
`data/manual_imports/blinkit/import_audit.csv` for per-file provenance and
`data/processed/dq_report.csv` for current quality checks. Counts describe
observations, not complete marketplace inventory or confirmed search rankings.
