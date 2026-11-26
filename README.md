# 🧺 Quick-Commerce Detergent Intelligence

**Data Engineering | Search Ranking Analytics | Business Intelligence**

An offline-first data analytics project that explores **liquid laundry detergent search results on Blinkit and Zepto** using Python, ETL processing, and an interactive Streamlit dashboard.

The project transforms saved marketplace observations into structured datasets, search-ranking analytics, pricing intelligence, and actionable business insights.

**Platforms:** Blinkit & Zepto  
**Target cities:** Bengaluru, Chennai, Delhi, Hyderabad, Mumbai  
**Search keyword:** `liquid detergent`

---

## 🔗 Quick Navigation

[Overview](#-project-overview) • [Dashboard](#-dashboard) • [Getting Started](#-getting-started) • [Results](#-project-results) • [Documentation](#-documentation) • [Limitations](#-important-limitations)

## 📌 Project Overview

The goal is to understand **how detergent products appear in quick-commerce search results** and identify patterns in:

- Product and brand search rankings.
- Brand visibility and sponsored listings.
- Selling prices, discounts, and pack-size economics.
- Product assortment across platforms.
- Available location-based observations.
- Competitive business opportunities.

### How It Works

```mermaid
flowchart TD
    A["Blinkit & Zepto Saved Responses"] --> B["Raw Product CSV"]
    B --> C["Python ETL & Data Validation"]
    C --> D["Processed Dataset"]
    D --> E["Ranking & Business Analytics"]
    E --> F["Streamlit Dashboard"]
    E --> G["CSV, Excel & Word Reports"]
```

The application analyses saved observations offline. Live marketplace collection is disabled in the standard pipeline.

---

## 📊 Dashboard

The Streamlit application contains **five pages**.

| Page | What You Can Explore |
|---|---|
| **Data Explorer** | Search, filter, inspect, and export product records |
| **Blinkit Analysis** | Blinkit product rankings, brand presence, pricing, and sponsored results |
| **Zepto Analysis** | Zepto rankings, brand visibility, and pricing intelligence |
| **Comparison & BI** | Supported competitive comparisons and business insights |
| **Reverse Engineering & Reports** | API response mapping, data quality, methodology, and downloads |

### Key Analytics

**Search Ranking Intelligence**

Identify prominent search placements, compare brand rank distributions, and investigate sponsored search positions.

**Pricing Intelligence**

Explore selling prices, discounts, and unit prices. Weight-based (`₹/kg`) and volume-based (`₹/L`) products are analysed separately.

**Brand & Assortment Analysis**

Explore observed brand representation, product variants, and assortment overlap.

**Business Insights**

Turn supported observations into business findings with evidence, implications, recommendations, and limitations.

---

## 🚀 Getting Started

### 1. Clone and install

Requires **Python 3.11+**.

```bash
git clone <your-repository-url>
cd quickcommerce-detergent-intel

python3.11 -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt
```

Replace `<your-repository-url>` with the actual GitHub repository URL.

### 2. Run the offline pipeline

```bash
python run_pipeline.py --stage all
```

This executes:

`Parse → Process → Analyse → Report`

The pipeline uses saved local source observations. The `collect` stage is disabled by default.

### 3. Launch Streamlit

```bash
streamlit run app/streamlit_app.py
```

### 4. Run tests

```bash
pytest -v
```

**Latest reported validation:** 101 tests passed across nine test modules.

<details>
<summary><strong>▶ Run individual processing stages</strong></summary>

```bash
python run_pipeline.py --stage parse
python run_pipeline.py --stage process
python run_pipeline.py --stage analyse
python run_pipeline.py --stage report
```

Playwright and Chromium are not required for normal offline processing, analytics, or dashboard execution.

</details>

---

## 📈 Project Results

### Dataset Summary

| Metric | Result |
|---|---:|
| Saved JSON responses | 25 |
| Raw product observations | 636 |
| Cleaned product observations | 613 |
| Distinct brands | 20 |
| Generated analytics CSVs | 46 |
| Excel worksheets | 22 |
| Automated tests passed | 101 |

### Data Quality

| Status | Checks |
|---|---:|
| PASS | 22 |
| WARN | 4 |
| FAIL | 0 |
| INFO | 6 |
| **Total** | **32** |

The data-processing pipeline removed 15 pagination-key duplicates and eight records excluded by product relevance checks.

### Marketplace Coverage

| Platform | Available observations |
|---|---|
| Blinkit | Bengaluru |
| Zepto | Bengaluru, Chennai, Delhi, Hyderabad, Mumbai |

**Note:** These represent requested locations. Actual delivery-location verification remains pending.

---

## 📂 Project Structure

<details>
<summary><strong>▶ View folder structure</strong></summary>

```text
quickcommerce-detergent-intel/
│
├── app/                 # Streamlit dashboard
├── collectors/          # Source collection implementations
├── etl/                 # Data extraction, cleaning and validation
├── analytics/           # Ranking and business intelligence
├── reports/             # Excel and Word report generators
├── data/                # Saved observations and generated datasets
├── docs/                # Technical documentation
├── tests/               # Automated tests
├── config/              # Application settings
│
├── run_pipeline.py      # Offline pipeline entry point
├── requirements.txt
└── README.md
```

</details>

---

## 📑 Generated Outputs

| Output | Location |
|---|---|
| Raw dataset | `data/raw/raw_listings.csv` |
| Processed dataset | `data/processed/listings_clean.csv` |
| Data-quality report | `data/processed/dq_report.csv` |
| Analytics CSV files | `data/processed/analytics/` |
| Excel report | `data/processed/reports/quickcommerce_detergent_intel.xlsx` |
| Word report | `data/processed/reports/quickcommerce_detergent_intel.docx` |
| Assignment documentation | `EQREV_Assignment_Documentation.docx` |

The assignment documentation includes the implementation workflow and screenshots of project outputs.

---

## 📚 Documentation

<details>
<summary><strong>▶ Explore technical documentation</strong></summary>

| Document | Description |
|---|---|
| [API Mapping](docs/api_mapping.md) | Observed marketplace response structures |
| [Reverse Engineering](docs/REVERSE_ENGINEERING_VALIDATION.md) | Response mappings and validation |
| [Ranking Evidence](docs/RANKING_EVIDENCE.md) | Rank verification methodology |
| [Data Dictionary](docs/data_dictionary.md) | Dataset columns and definitions |
| [Business Insights](docs/BUSINESS_INSIGHTS_VALIDATION.md) | Analytics and metric validation |
| [Decision Support](docs/DECISION_SUPPORT.md) | Business insight methodology |
| [Data Quality](docs/dq_report.md) | Validation summary |
| [Limitations](docs/limitations.md) | Data coverage and evidence limitations |

</details>

---

## ⚠️ Important Limitations

This project follows an evidence-first approach.

- **Location:** Requested PIN codes are not automatically treated as confirmed delivery locations.
- **Rankings:** Original source-reported positions are preserved, but independent customer-visible ranking verification is pending.
- **Partial captures:** Existing search captures are marked partial. Blinkit PIN `560038` encountered HTTP 429.
- **Sponsored listings:** Missing advertisement metadata remains `unknown`, not automatically `organic`.
- **Comparisons:** Confirmed cross-platform ranking and matched-SKU comparisons require sufficient equivalent location, time, and product evidence.
- **Compliance:** Automated marketplace collection is disabled by default. Reuse and publication of marketplace data require appropriate authorisation.

The dashboard distinguishes observed patterns from conclusions that need additional evidence.

---

## ☁️ Deployment

The Streamlit application is designed to run locally and on Streamlit Community Cloud.

**Important:** Generated processed CSVs are excluded from Git by the original `.gitignore`. A clean cloud deployment needs one of the following:

- Approved, sanitised datasets included in the repository.
- A working dataset-upload flow that is accessible even when no local CSV exists.

Never publish private session information, unsanitised responses, or restricted data.

---

## ✅ Conclusion

This project demonstrates a complete Data Engineering workflow:

**Saved Marketplace Data → Python ETL → Data Validation → Search Ranking Analytics → Business Intelligence → Streamlit Dashboard → Reports**

It focuses on converting observed quick-commerce search results into understandable, evidence-backed business insights.

**Built with Python, Pandas, Streamlit, Plotly, and automated testing.**
