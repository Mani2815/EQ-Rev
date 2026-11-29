"""Business findings must be specific, filter-dependent and shared with reports."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from analytics.decision_support import comparable_assortment, decision_tables
from analytics.insights import generate_insights
from analytics.run_analyse import compute_all_analytics
from reports.excel_builder import build_excel_bytes
from reports.word_builder import build_word_bytes
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def data():
    return pd.read_csv(ROOT / "data/processed/listings_clean.csv", dtype={"pincode": str, "product_id": str})


def test_real_findings_are_specific_and_supported():
    df = data()
    insights = generate_insights(df, {})
    assert 3 <= len(insights) <= 5
    assert insights[["finding", "supporting_metric", "scope", "implication", "recommendation", "confidence", "limitation"]].notna().all().all()
    ad = insights[insights.category.eq("Sponsored search")].iloc[0]
    assert "sponsored" in ad.finding.lower() and "markers" in ad.supporting_metric.lower()
    assert not insights.category.eq("Competitive pricing").any()
    assert "Provisional" in insights[insights.category.eq("Provisional search placement")].iloc[0].confidence


def test_filter_changes_findings_and_recommendations_use_same_rows():
    df = data()
    tables = compute_all_analytics(df[df.platform.eq("zepto")], {})
    assert not tables["insights"].finding.str.contains("Blinkit").any()
    assert tables["commercial_opportunities"].supporting_evidence.tolist() == tables["insights"].supporting_metric.tolist()
    assert tables["commercial_opportunities"].recommended_action.tolist() == tables["insights"].recommendation.tolist()


def test_unverified_locations_and_partial_sessions_do_not_make_assortment_claims():
    df = data()
    assert comparable_assortment(df).empty
    assert not generate_insights(df, {}).title.str.contains("Investigate .* listing").any()
    assert decision_tables(df)["city_brand_verified"].empty


def test_reports_include_the_same_insight_evidence():
    df = data()
    tables = compute_all_analytics(df, load_settings(ROOT / "config/settings.yaml"))
    evidence = tables["insights"].iloc[1].supporting_metric
    excel = build_excel_bytes(df, None, tables, None)
    word = build_word_bytes(df, None, tables, None)
    with ZipFile(BytesIO(excel)) as archive:
        strings = archive.read("xl/sharedStrings.xml").decode("utf-8")
        assert evidence in strings
    with ZipFile(BytesIO(word)) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
        assert evidence in document
