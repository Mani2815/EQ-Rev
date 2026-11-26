# quickcommerce-detergent-intel

Offline-first competitive intelligence and search-analytics pipeline for observed **liquid laundry detergent** search listings on **Blinkit** and **Zepto**. In the current dataset, Zepto spans five requested Indian cities (Bengaluru, Chennai, Delhi, Hyderabad, and Mumbai across 10 PINs), while Blinkit coverage is limited to Bengaluru (two PINs, with PIN `560038` interrupted by `HTTP 429`).

## Non-Negotiable Data & Compliance Principles

1. **Real data only:** Zero synthetic, mock, sample, random, or hardcoded observations. Missing evidence halts or degrades conservatively with explicit status fields.
2. **Verified API mappings only:** Endpoints, query parameters, and JSON paths in [docs/api_mapping.md](docs/api_mapping.md) come strictly from real HTTP JSON payloads captured via Playwright (`page.on("response")`).
3. **Full provenance & separation of status:** Processed records retain source `raw_json_file` paths and explicitly distinguish provisional source ranks from verified UI ranks, requested locations from confirmed delivery locations, and `unknown` sponsorship markers from `organic`. Session browser uploads remain strictly in memory.
4. **Live collection disabled by default:** Collector implementations in `collectors/` are preserved for auditability, but `run_pipeline.py --stage collect` raises `PermissionError` to prevent unauthorised automated scraping. HTTP blocks (e.g., `HTTP 429`) are never bypassed.

## Architecture & Module Map

```mermaid
flowchart LR
    CFG["config/*.yaml<br/>(locations, keywords, brand_map, settings)"] --> CLI["run_pipeline.py"]
    CLI -->|"--stage collect (disabled)"| COL["collectors/ (base, blinkit, zepto, run_collect)"]
    COL -->|"raw payloads"| RAWJ["data/raw_json/{platform}/{city}/{pincode}/{keyword}/*.json"]
    RAWJ -->|"--stage parse"| PARSE["etl/parse_raw.py"]
    PARSE --> RAWCSV["data/raw/raw_listings.csv"]
    RAWCSV -->|"--stage process"| ETL["etl/ (clean, pack_size, brands, relevance, verification, validate)"]
    ETL --> CLEAN["data/processed/listings_clean.csv<br/>dq_report.csv, relevance_removed.csv"]
    CLEAN -->|"--stage analyse"| ANA["analytics/ (visibility, pricing, assortment, locations,<br/>sponsored, crossplatform, ranking, decision_support, insights)"]
    CLEAN -->|"--stage report"| REP["reports/ (excel_builder via xlsxwriter, word_builder via python-docx)"]
    CLEAN --> APP["app/streamlit_app.py + decision_views + ranking_views + data_import"]
```

- **CLI & Configuration:** `run_pipeline.py`, `config/` (`brand_map.yaml`, `keywords.yaml`, `locations.yaml`, `settings.yaml`), `utils/` (`config.py`, `logging_config.py`)
- **Collectors (disabled in CLI):** `collectors/` (`base.py`, `blinkit.py`, `zepto.py`, `run_collect.py`)
- **ETL & Importers:** `etl/` (`parse_raw.py`, `clean.py`, `pack_size.py`, `brands.py`, `relevance.py`, `verification.py`, `validate.py`, `process.py`, `import_saved.py`)
- **Analytics Engine (`46` exported tables):** `analytics/` (`visibility.py`, `pricing.py`, `assortment.py`, `locations.py`, `sponsored.py`, `crossplatform.py`, `ranking.py`, `decision_support.py`, `insights.py`, `run_analyse.py`)
- **Reporting:** `reports/` (`excel_builder.py` using `xlsxwriter`, `word_builder.py` using `python-docx`, `run_report.py`)
- **Dashboard (`5` pages):** `app/` (`streamlit_app.py`, `decision_views.py`, `ranking_views.py`, `data_import.py`), themed via `.streamlit/config.toml`

## Setup

Requires **Python 3.11+**.

```bash
cd quickcommerce-detergent-intel
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> **Note:** `playwright install chromium` is **not needed** to run the offline pipeline (`--stage all`), analytics, reports, tests, or the Streamlit dashboard. Browser installation is only needed if invoking archived collector scripts directly or running browser screenshot helpers.

## Run Guide

### 1. Run the Offline Pipeline End-to-End
```bash
.venv/bin/python run_pipeline.py --stage all
```
Executes `parse` → `process` → `analyse` → `report` strictly offline from local saved JSON/CSV inputs (`--stage collect` intentionally raises `PermissionError`).

### 2. Run Individual Pipeline Stages
```bash
.venv/bin/python run_pipeline.py --stage parse
.venv/bin/python run_pipeline.py --stage process
.venv/bin/python run_pipeline.py --stage analyse
.venv/bin/python run_pipeline.py --stage report
```

### 3. Launch the Streamlit Dashboard Locally
```bash
.venv/bin/streamlit run app/streamlit_app.py
```

### 4. Run Automated Tests
```bash
.venv/bin/pytest -v
```
Runs **`101` tests across `9` test modules** (`test_blinkit_location.py`, `test_dashboard.py`, `test_decision_support.py`, `test_etl.py`, `test_evidence_regression.py`, `test_insights_business.py`, `test_manifest_import.py`, `test_ranking_intelligence.py`, `test_scaffold.py`).

## Verified Outputs & Repository Artefacts

- **Raw JSON & Audit CSV:** `25` raw JSON files (`5` Blinkit Bengaluru, `20` Zepto 5-city) → `data/raw/raw_listings.csv` (`636` rows × `15` columns)
- **Processed Data & Quality:** `data/processed/listings_clean.csv` (`613` liquid detergent rows × `47` columns after removing `15` key duplicates and `8` non-liquid items in `data/processed/relevance_removed.csv`), `data/processed/dq_report.csv` (`32` checks: `22 PASS`, `4 WARN`, `0 FAIL`, `6 INFO`), `data/processed/collection_log.csv` (`12` rows), `data/processed/unmapped_brands.csv` (`0` unmapped rows)
- **Analytics Tables:** `46` CSV files under `data/processed/analytics/*.csv`
- **Excel Report:** `data/processed/reports/quickcommerce_detergent_intel.xlsx` (`22` worksheets via `XlsxWriter`)
- **Word Business Report:** `data/processed/reports/quickcommerce_detergent_intel.docx` (`15` numbered sections, `23` headings, `13` tables via `python-docx`; `word_builder.py` builds tables and narrative in-app without calling Kaleido)
- **Assignment Documentation:** [EQREV_Assignment_Documentation.docx](EQREV_Assignment_Documentation.docx) and [docs/screenshots/](docs/screenshots/)
- **Technical Docs:** [api_mapping.md](docs/api_mapping.md), [data_dictionary.md](docs/data_dictionary.md), [dq_report.md](docs/dq_report.md), [limitations.md](docs/limitations.md), [DECISION_SUPPORT.md](docs/DECISION_SUPPORT.md), [BUSINESS_INSIGHTS_VALIDATION.md](docs/BUSINESS_INSIGHTS_VALIDATION.md), [RANKING_EVIDENCE.md](docs/RANKING_EVIDENCE.md), [REVERSE_ENGINEERING_VALIDATION.md](docs/REVERSE_ENGINEERING_VALIDATION.md), [BLINKIT_MANUAL_IMPORT.md](docs/BLINKIT_MANUAL_IMPORT.md)

## Streamlit Deployment Readiness

- **Local Deployment:** **Ready.** Running `streamlit run app/streamlit_app.py` from the project directory loads `.streamlit/config.toml` (`primaryColor="#C2410C"` white-and-orange theme), adds the repo root to `sys.path`, resolves relative paths via `utils/config.resolve_path()`, serves all five pages cleanly, and generates in-memory CSV/Excel/Word downloads without external network calls.
- **Hosted / Streamlit Community Cloud Readiness:** **Not yet ready directly from a clean Git clone (`origin/main`)** due to two repository-level gaps:
  1. **Processed CSVs are gitignored:** `.gitignore` excludes `data/raw/*`, `data/processed/*`, and `data/raw_json/*` (leaving only `.gitkeep` placeholders in Git), whereas `app/streamlit_app.py` (`main()`) exits immediately with `st.error("No processed dataset was found. Run the offline pipeline first.")` if `data/processed/listings_clean.csv` is missing—before rendering navigation or the Data Explorer session uploader. To deploy cleanly to Streamlit Community Cloud, either commit the generated processed/raw CSV datasets (`listings_clean.csv`, `raw_listings.csv`, `dq_report.csv`, `collection_log.csv`) or update `main()` to still expose Data Explorer's session uploader on empty startup.
  2. **Heavy optional dependencies in `requirements.txt`:** `playwright>=1.40.0` (used only by disabled collectors) and `kaleido>=0.2.1` are listed in `requirements.txt` even though the Streamlit runtime does not import either package; keeping only runtime dependencies in cloud deploys speeds up container builds.

## Dashboard & Evidence Guardrails

- **Five Pages (`st.navigation`):** `Data Explorer` (`explorer`), `Blinkit Analysis` (`blinkit`), `Zepto Analysis` (`zepto`), `Comparison & BI` (`comparison`), and `Reverse Engineering & Reports` (`methodology`).
- **Strict Evidence Separation:** Pack-normalised unit prices never mix `INR/L` (`price_per_litre`) and `INR/kg` (`price_per_kg`), while ambiguous `"X or Y"` packs stay `NaN`. Missing sponsorship markers stay `unknown` (never counted as `organic`). Source ranks (`rank_verification_status='pending'`) and requested locations (`location_verification_status='unverified'`) are kept strictly provisional unless backed by verified local evidence sidecars in `data/verification/` ([docs/RANKING_EVIDENCE.md](docs/RANKING_EVIDENCE.md)).
- **Safe Cross-Platform Comparisons & In-Memory Imports:** Matched-SKU cross-platform comparisons require verified locations, matching capture dates, exact product identity, and normalised unit/pack size (`0` eligible matches in the current unverified dataset). `Data Explorer` accepts CSV, saved response JSON, and sanitised HAR uploads up to `10 MB` purely in session memory (`Restore saved dataset` returns to on-disk CSVs). For persistent CLI imports of saved Blinkit JSON payloads, see [docs/BLINKIT_MANUAL_IMPORT.md](docs/BLINKIT_MANUAL_IMPORT.md).
