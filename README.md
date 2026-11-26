# quickcommerce-detergent-intel

Real-data competitive intelligence pipeline analyzing observed **liquid laundry detergent** search listings on **Blinkit** and **Zepto**. Current evidence is uneven: Zepto is observed across Bengaluru, Chennai, Mumbai, Hyderabad and Delhi; Blinkit observations are concentrated in Bengaluru.

## Non-Negotiable Data & Compliance Principles

1. **Real data only:** Zero synthetic, mock, sample, random, or hardcoded data. Missing data halts the pipeline with an explicit error.
2. **Verified API mappings only:** Endpoints, query params, and JSON paths in [docs/api_mapping.md](docs/api_mapping.md) are derived exclusively from real HTTP JSON payloads captured via Playwright (`page.on("response")`).
3. **Traceability:** Local processed observations retain source-file references where available. A distributable archive can exclude raw responses; session imports are marked as uploads and retained only in memory.
4. **Collection disabled:** The existing Playwright collectors are preserved, but the CLI refuses live collection until an appropriately authorised workflow is established. HTTP restrictions must not be bypassed.

## Architecture

```mermaid
flowchart LR
    CFG["config/*.yaml<br/>(locations, keywords, brand_map, settings)"] --> CLI["run_pipeline.py"]
    CLI -->|"--stage collect"| COL["collectors/ (Playwright sync)<br/>page.on('response')"]
    COL -->|"untouched payloads"| RAWJ["data/raw_json/{platform}/{city}/{pincode}/{keyword}/*.json"]
    COL --> LOG["data/processed/collection_log.csv"]
    RAWJ -->|"--stage parse"| PARSE["etl/parse_raw.py"]
    PARSE --> RAWCSV["data/raw/raw_listings.csv"]
    RAWCSV -->|"--stage process"| ETL["etl/ (clean, pack_size, brands, relevance, validate)"]
    ETL --> CLEAN["data/processed/listings_clean.csv<br/>dq_report.csv, relevance_removed.csv"]
    CLEAN -->|"--stage analyse"| ANA["analytics/ (visibility, pricing, assortment,<br/>locations, sponsored, crossplatform, insights)"]
    CLEAN -->|"--stage report"| REP["reports/ (xlsxwriter & python-docx + kaleido)"]
    CLEAN --> APP["app/streamlit_app.py (five accessible pages + exports)"]
```

## Setup

Requires **Python 3.11+**.

```bash
cd quickcommerce-detergent-intel
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## Run Guide

### 1. Run the Full Pipeline End-to-End
```bash
.venv/bin/python run_pipeline.py --stage all
```
The `all` stage is offline and runs `parse`, `process`, `analyse`, and `report` in sequence. It requires locally available authorised saved JSON responses. If those responses are omitted from the delivery archive, use the included processed data or supply authorised saved data before running `parse`.

### 2. Run Individual Stages
```bash
.venv/bin/python run_pipeline.py --stage parse
.venv/bin/python run_pipeline.py --stage process
.venv/bin/python run_pipeline.py --stage analyse
.venv/bin/python run_pipeline.py --stage report
```

### 3. Launch the Streamlit Dashboard
```bash
.venv/bin/streamlit run app/streamlit_app.py
```

### 4. Run Tests
```bash
.venv/bin/pytest -v
```

## Key Outputs

- **Raw Audit Trail:** `data/raw_json/` and `data/raw/raw_listings.csv`
- **Processed Data & DQ:** `data/processed/listings_clean.csv`, `data/processed/dq_report.csv`, `data/processed/collection_log.csv`, `data/processed/relevance_removed.csv`, `data/processed/unmapped_brands.csv`
- **Analytics Tables:** `data/processed/analytics/*.csv`
- **Excel Report:** `data/processed/reports/quickcommerce_detergent_intel.xlsx`
- **Word Report:** `data/processed/reports/quickcommerce_detergent_intel.docx` (tables and narrative do not require a chart renderer)
- **Documentation:** [docs/api_mapping.md](docs/api_mapping.md), [docs/data_dictionary.md](docs/data_dictionary.md), [docs/dq_report.md](docs/dq_report.md), [docs/limitations.md](docs/limitations.md)

## Dashboard and metric guardrails

Launch from the project directory with `streamlit run app/streamlit_app.py` so Streamlit loads the white-and-orange theme from `.streamlit/config.toml`. Use the filter expander to select requested cities, PIN codes, brands and sponsorship status; Reset filters clears those selections. The report centre labels active-dataset and filtered downloads separately.

Data Explorer accepts permitted raw observation CSV, saved response JSON, and sanitised HAR files up to 10 MB. JSON and HAR imports require capture metadata; uploads are validated and previewed before confirmation, processed with the existing ETL, and held only in the current Streamlit session. Restore saved dataset returns to the on-disk data. The dashboard never overwrites source files or initiates collection.

For persistent ingestion of manually supplied Blinkit JSON responses, use the preview-first [manifest-based importer](docs/BLINKIT_MANUAL_IMPORT.md). Imported source files stay ignored by Git and retain raw-file links; requested locations remain unverified.

The Streamlit navigation has exactly five pages: Data Explorer, Blinkit Analysis, Zepto Analysis, Comparison & BI, and Reverse Engineering & Reports. Comparison & BI provides one business-question-led view with ranked findings and a recommendations table. Pack-normalised prices are separated into INR/L and INR/kg. Verified top-three and top-ten session rates require a complete session and independently verified UI positions covering every position in the band. Cross-platform SKU comparisons require exact normalised identity, unit, quantity, independently confirmed location and capture date. See [decision metrics](docs/DECISION_SUPPORT.md) and [business-insight validation](docs/BUSINESS_INSIGHTS_VALIDATION.md).

Search Ranking Intelligence is available within each platform page and Comparison & BI. Product positions, source-rank bands and ranking insights are provisional unless UI evidence is present. Top-3/5/10 verified visibility requires complete sessions and full independently verified rank coverage. The report centre exports product, brand, city, platform and sponsored ranking CSVs; Excel and Word use the same calculations. The current evidence does not support verified city or cross-platform ranking comparisons. Optional user-reviewed evidence sidecars and their validation limits are documented in [ranking evidence](docs/RANKING_EVIDENCE.md).
