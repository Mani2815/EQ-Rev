"""Regression tests for clean-clone reproducibility, Word summary, docs sync, and BI invariants."""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
import shutil
from zipfile import ZipFile

from docx import Document
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from analytics.run_analyse import compute_all_analytics
from reports.excel_builder import build_excel_bytes
from reports.word_builder import build_word_bytes
from run_pipeline import run_stage
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def _setup_clean_clone_workspace(tmp_path: Path) -> Path:
    for folder in ("config", "data/raw", "data/raw_json", "data/processed"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    for cfg in ("settings.yaml", "brand_map.yaml", "keywords.yaml", "locations.yaml"):
        shutil.copy2(ROOT / "config" / cfg, tmp_path / "config" / cfg)
    shutil.copy2(ROOT / "data/raw/raw_listings.csv", tmp_path / "data/raw/raw_listings.csv")
    shutil.copy2(ROOT / "data/processed/collection_log.csv", tmp_path / "data/processed/collection_log.csv")
    return tmp_path


def test_clean_clone_all_stage_runs_from_raw_csv_and_preserves_it(tmp_path: Path) -> None:
    ws = _setup_clean_clone_workspace(tmp_path)
    raw_path = ws / "data/raw/raw_listings.csv"
    before_sha = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    settings = load_settings(ws / "config/settings.yaml")

    with pytest.raises(RuntimeError, match="No raw JSON files"):
        run_stage("parse", settings=settings, project_root=ws)

    run_stage("all", settings=settings, project_root=ws)

    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == before_sha
    clean_df = pd.read_csv(ws / "data/processed/listings_clean.csv", dtype={"pincode": str, "product_id": str})
    assert len(clean_df) == 613
    dq_df = pd.read_csv(ws / "data/processed/dq_report.csv")
    assert len(dq_df) == 32
    assert int((dq_df["status"] == "FAIL").sum()) == 0
    trace_row = dq_df[dq_df["check_name"] == "raw_json_file_exists_on_disk"].iloc[0]
    assert trace_row["status"] == "WARN"
    assert len(list((ws / "data/processed/analytics").glob("*.csv"))) == 46
    assert (ws / "data/processed/reports/quickcommerce_detergent_intel.xlsx").is_file()
    assert (ws / "data/processed/reports/quickcommerce_detergent_intel.docx").is_file()


def test_all_stage_fails_clearly_when_neither_json_nor_raw_csv_exist(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    shutil.copy2(ROOT / "config/settings.yaml", tmp_path / "config/settings.yaml")
    settings = load_settings(tmp_path / "config/settings.yaml")
    with pytest.raises(FileNotFoundError, match="Cannot run '--stage all'"):
        run_stage("all", settings=settings, project_root=tmp_path)


def test_word_executive_summary_dynamic_and_sequential_numbering() -> None:
    df = pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "confirmed_pincode": str, "product_id": str})
    dq = pd.read_csv(ROOT / "data/processed/dq_report.csv")
    log = pd.read_csv(ROOT / "data/processed/collection_log.csv", dtype={"pincode": str})
    settings = load_settings(ROOT / "config/settings.yaml")
    tables = compute_all_analytics(df, settings)

    raw_bytes = build_word_bytes(df, dq, tables, log)
    doc = Document(BytesIO(raw_bytes))
    full_text = "\n".join(p.text for p in doc.paragraphs)

    assert "Describe captured search observations" not in full_text
    assert "613 processed liquid laundry detergent search observations" in full_text
    assert "20 canonical brands" in full_text
    assert "Blinkit (52 observations" in full_text
    assert "Zepto (561 observations" in full_text
    assert "0/613 observations carry independently verified UI ranks" in full_text

    h1 = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert h1 == [
        "1. Executive Summary",
        "2. Data Coverage",
        "3. Data Quality Summary",
        "4. Brand Visibility",
        "5. Search Ranking Evidence",
        "6. Pricing and Discounts",
        "7. Unit Pricing (L and kg kept separate)",
        "8. Sponsored Search Analysis",
        "9. Product Assortment",
        "10. Requested-City Coverage",
        "11. Competitive Comparison",
        "12. Key Business Findings",
        "13. Sales and Category Opportunities",
        "14. Prioritised Recommendations",
        "15. Data Limitations and Methodology",
    ]


def test_dq_markdown_matches_dq_report_csv() -> None:
    dq = pd.read_csv(ROOT / "data/processed/dq_report.csv")
    counts = dq["status"].value_counts().to_dict()
    doc_text = (ROOT / "docs/dq_report.md").read_text(encoding="utf-8")

    assert f"**{len(dq)} checks total**" in doc_text
    assert f"**{counts.get('PASS', 0)} PASS**" in doc_text
    assert f"**{counts.get('WARN', 0)} WARN**" in doc_text
    assert f"**{counts.get('FAIL', 0)} FAIL**" in doc_text
    assert f"**{counts.get('INFO', 0)} INFO**" in doc_text
    assert "26" in doc_text and "602" in doc_text and "unverified" in doc_text


def test_bi_evidence_safeguards_and_report_exports() -> None:
    df = pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "confirmed_pincode": str, "product_id": str})
    settings = load_settings(ROOT / "config/settings.yaml")
    tables = compute_all_analytics(df, settings)

    assert df.loc[df["standard_unit"].eq("kg"), "price_per_litre"].isna().all()
    assert df.loc[df["standard_unit"].eq("L"), "price_per_kg"].isna().all()
    assert (df["is_organic"] == False).all()  # noqa: E712
    assert tables["crossplatform_matched_city"].empty
    assert tables["crossplatform_rankings"].empty
    assert tables["decision_verified_visibility"].empty

    excel_bytes = build_excel_bytes(df, None, tables, None)
    with ZipFile(BytesIO(excel_bytes)) as zf:
        sheets = [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet")]
        assert len(sheets) == 22


def test_streamlit_five_page_navigation_loads_committed_data() -> None:
    app = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=30).run()
    assert not app.error and not app.exception
    captions = [c.value for c in app.sidebar.caption]
    assert any("613 processed rows" in c for c in captions)
