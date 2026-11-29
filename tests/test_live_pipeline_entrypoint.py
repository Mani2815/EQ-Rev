"""Extraction-first orchestration uses fake collectors; it never accesses marketplaces."""
from types import SimpleNamespace

import pytest

import run_pipeline
from utils.config import load_settings


def test_live_refuses_missing_authorisation_without_collection(monkeypatch, tmp_path):
    monkeypatch.setattr(run_pipeline, 'evaluate_platform_authorisation', lambda *a, **k: (False, 'missing reference'))
    with pytest.raises(PermissionError, match='written platform authorisation'):
        run_pipeline.run_stage('live', {}, tmp_path)


def test_live_requests_collection_first_and_refreshes_existing_targets(monkeypatch, tmp_path):
    original = run_pipeline.run_stage
    calls = []
    monkeypatch.setattr(run_pipeline, 'evaluate_platform_authorisation', lambda *a, **k: (True, 'local-test'))
    def fake_run(stage, settings, project_root, **kwargs):
        calls.append((stage, kwargs))
        return {'execution_status': 'SUCCESS', 'new_capture_files': 2, 'collection_gaps': []}
    monkeypatch.setattr(run_pipeline, 'run_stage', fake_run)
    result = original('live', {}, tmp_path)
    assert calls[0][0] == 'all'
    assert calls[0][1]['collect_if_authorized'] is True
    assert calls[0][1]['force'] is True
    assert result['execution_status'] == 'SUCCESS'


def test_live_reports_zero_capture_as_partial(monkeypatch, tmp_path):
    original = run_pipeline.run_stage
    monkeypatch.setattr(run_pipeline, 'evaluate_platform_authorisation', lambda *a, **k: (True, 'local-test'))
    monkeypatch.setattr(run_pipeline, 'run_stage', lambda *a, **k: {'execution_status': 'SUCCESS', 'new_capture_files': 0, 'collection_gaps': []})
    result = original('live', {}, tmp_path)
    assert result['execution_status'] == 'PARTIAL'
    assert 'No new capture files' in result['collection_gaps'][0]


def test_live_pipeline_processes_both_captured_responses(monkeypatch, tmp_path):
    import json
    import shutil
    from pathlib import Path
    import pandas as pd
    import collectors.run_collect as collector
    from tests.test_manifest_import import payload

    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / 'config', tmp_path / 'config', ignore=shutil.ignore_patterns('*.local.yaml'))
    settings = load_settings(tmp_path / 'config/settings.yaml')
    monkeypatch.setattr(run_pipeline, 'evaluate_platform_authorisation', lambda *a, **k: (True, 'fixture'))
    monkeypatch.setattr(collector, 'evaluate_active_platform_blocks', lambda **k: {p: {'blocked': False, 'reason': ''} for p in k['active_platforms']})
    order = []
    def fake_collect(**kwargs):
        order.append('collect')
        blinkit = payload()
        zepto = {'currentPage': 0, 'layout': [{'widgetId': 'PRODUCT_GRID', 'data': {'resolver': {'data': {'items': [{'position': 0, 'productResponse': {'product': {'id': 'z', 'name': 'Surf Excel Liquid Detergent', 'brand': 'Surf Excel'}, 'productVariant': {'id': 'z', 'formattedPacksize': '1 L'}, 'discountedSellingPrice': 10000, 'mrp': 12000}}]}}}}]}
        for platform, body in [('blinkit', blinkit), ('zepto', zepto)]:
            path = tmp_path / f'data/raw_json/{platform}/Chennai/600017/liquid_detergent/20261129T100000Z.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(body))
        return [SimpleNamespace(raw_json_files_count=1, status='success') for _ in range(2)]
    monkeypatch.setattr(collector, 'run_collection', fake_collect)
    result = run_pipeline.run_stage('live', settings, tmp_path)
    assert order == ['collect']
    assert result['new_capture_files'] == 2
    clean = pd.read_csv(tmp_path / 'data/processed/listings_clean.csv')
    assert set(clean.platform) == {'blinkit', 'zepto'}
    assert (tmp_path / 'data/processed/reports/quickcommerce_detergent_intel.xlsx').is_file()
    assert (tmp_path / 'data/processed/reports/quickcommerce_detergent_intel.docx').is_file()
