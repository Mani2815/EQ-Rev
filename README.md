# Quick-Commerce Detergent Intelligence

A Python pipeline and Streamlit dashboard for exploring liquid detergent listings from Blinkit and Zepto across Bengaluru, Chennai, Hyderabad, Mumbai and Delhi.

The repository includes a saved dataset, so you can run the dashboard without collecting new data. Live collection is optional and uses Playwright in a visible browser.

[Open the hosted dashboard](https://eqrev-deintern-assignment.streamlit.app/)

## 1. Set up the project

Requires Python 3.11 or later.

```bash
git clone https://github.com/Mani2815/EQ-Rev.git
cd EQ-Rev
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Windows, activate the environment with `.venv\Scripts\activate` instead.

## 2. Run with the saved data

Use these two commands for a reliable local demo:

```bash
python run_pipeline.py --stage all
streamlit run app/streamlit_app.py
```

The first command cleans the saved observations, checks data quality, builds analytics, and generates Excel and Word reports. The second starts the dashboard and prints its local URL. Stop the dashboard with `Ctrl+C`.

## 3. Optional: collect live data

Install Playwright and its browser once:

```bash
pip install -r requirements-collect.txt
python -m playwright install chromium
```

The following flag records that you accept responsibility for low-volume research-use collection. **It does not mean Blinkit or Zepto has granted permission.** The browser is visible so you can observe the run.

Start with a preflight check, then a single platform and PIN:

```bash
python run_pipeline.py --stage live --preflight --research-use --platform blinkit --city Mumbai --pincode 400050
python run_pipeline.py --stage live --research-use --platform blinkit --city Mumbai --pincode 400050
```

Preflight checks setup, target eligibility and recorded blocks without sending marketplace requests. A historical block can prevent the pilot. Do not bypass a 403, 429 or captcha: stop, retain the log, and follow the cooldown and explicit approval requirements in [limitations](docs/limitations.md). Site changes or serviceability can also prevent collection.

If collection succeeds, the same command processes the new saved responses, updates analytics and generates reports. It keeps existing observations. A blocked, failed or empty live run reports `PARTIAL`; it does not claim that fresh data was collected.

If you have written platform authorization, you can use its real reference in the gitignored `config/authorisation.local.yaml` instead of `--research-use`:

```yaml
collection:
  written_authorisation_confirmed: true
  written_authorisation_ref: "YOUR-ACTUAL-PERMISSION-REFERENCE"
```

## 4. Choose platforms and cities

`--platform` accepts `blinkit`, `zepto`, or both. `--city` accepts one or more of `Bengaluru`, `Chennai`, `Hyderabad`, `Mumbai` and `Delhi`. Names are case-insensitive. `--platforms` and `--cities` are aliases.

```bash
# Zepto in Chennai
python run_pipeline.py --stage live --research-use --platform zepto --city Chennai

# Both platforms in three cities
python run_pipeline.py --stage live --research-use --platform blinkit zepto --cities Hyderabad Mumbai Delhi

# Both platforms in all configured cities
python run_pipeline.py --stage live --research-use --platform blinkit zepto --cities Bengaluru Chennai Hyderabad Mumbai Delhi
```

Omitting the filters selects all enabled platforms and cities. Add `--pincode 400050` to select one configured PIN, or `--keyword "liquid detergent"` to select a keyword. The filters choose **collection targets**; processing and reports use the full preserved dataset. Use dashboard filters to inspect a subset.

## 5. Dashboard and output files

The dashboard has five pages: Data Explorer, Blinkit Analysis, Zepto Analysis, Comparison & BI, and Reverse Engineering & Reports. It provides filters, charts, CSV downloads and report downloads.

| Output | Location |
|---|---|
| Raw observations | `data/raw/raw_listings.csv` |
| Clean observations | `data/processed/listings_clean.csv` |
| Blinkit city CSVs | `data/processed/blinkit/` |
| Data quality and collection log | `data/processed/dq_report.csv`, `data/processed/collection_log.csv` |
| Analytics tables | `data/processed/analytics/` |
| Excel and Word reports | `data/processed/reports/` |
| Manual import audit | `data/manual_imports/blinkit/import_audit.csv` |

Run the tests with:

```bash
python -m pytest -q
```

## Data limitations

The saved dataset contains 684 raw and 659 clean observations: 98 Blinkit and 561 Zepto. Four Blinkit city captures were supplied manually; their city mappings and reference PINs are unverified, their original capture times are unknown, and their pagination is incomplete. Source-reported positions are not verified UI rankings. These counts describe captured observations, not complete platform inventory or sales.

Raw response JSON and local authorization files are excluded from Git. A fresh clone can process the included CSVs, but links to excluded source files will not resolve unless those files are supplied locally. See [data limitations](docs/limitations.md), the [API mapping](docs/api_mapping.md), and the [manual import guide](docs/BLINKIT_MANUAL_IMPORT.md) for details.
