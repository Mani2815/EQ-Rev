"""Regression checks against the saved offline import and dashboard."""
import pandas as pd
from pathlib import Path
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_manual_city_coverage_and_provenance():
    data = pd.read_csv(ROOT / 'data/processed/listings_clean.csv', dtype={'pincode': str})
    blinkit = data[data.platform.eq('blinkit')]
    assert set(blinkit.city) == {'Bengaluru', 'Chennai', 'Mumbai', 'Hyderabad', 'Delhi'}
    manual = blinkit[blinkit.raw_json_file.str.contains('/unknown_', regex=False)]
    assert len(manual) == 46
    assert manual.scrape_ts.isna().all()
    assert manual.import_timestamp_utc.notna().all()
    assert manual.location_verification_status.eq('unverified').all()
    assert manual.rank_verification_status.ne('verified').all()
    assert manual.capture_status.eq('partial').all()
    assert manual.raw_json_file.notna().all()
    # Raw payloads are deliberately excluded from Git; local copies remain linked.


def test_explorer_source_and_verification_filters():
    source = '''from app.streamlit_app import *
df = load_file(ROOT / "data/processed/listings_clean.csv")
out = filters(df)
st.metric("Selected rows", len(out))
'''
    app = AppTest.from_string(source, default_timeout=30).run()
    assert not app.exception
    source_filter = next(w for w in app.multiselect if w.label == 'Source type')
    source_filter.select('Manual API capture').run()
    assert not app.exception
    assert next(m for m in app.metric if m.label == 'Selected rows').value == '46'
    assert any(w.label == 'Verification status' for w in app.multiselect)
