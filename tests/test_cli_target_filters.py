"""Exercise collection target flags without accessing either marketplace."""
from pathlib import Path

import pytest

from collectors.run_collect import _select_targets
from run_pipeline import build_parser
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def test_default_targets_cover_both_platforms_and_five_cities():
    args = build_parser().parse_args(['--stage', 'live'])
    locations, _, platforms = _select_targets(load_settings(ROOT / 'config/settings.yaml'), ROOT, args.platform, city_filter=args.city)
    assert platforms == ['blinkit', 'zepto']
    assert {loc['city'] for loc in locations} == {'Bengaluru', 'Chennai', 'Hyderabad', 'Mumbai', 'Delhi'}


@pytest.mark.parametrize('city', ['Bengaluru', 'Chennai', 'Hyderabad', 'Mumbai', 'Delhi'])
@pytest.mark.parametrize('platform', ['blinkit', 'zepto'])
def test_each_platform_city_combination(city, platform):
    args = build_parser().parse_args(['--stage', 'live', '--platform', platform.upper(), '--cities', city.lower()])
    locations, _, platforms = _select_targets(load_settings(ROOT / 'config/settings.yaml'), ROOT, args.platform, city_filter=args.city)
    assert platforms == [platform]
    assert {loc['city'] for loc in locations} == {city}
    assert locations


def test_multiple_city_and_platform_aliases_and_pin_filter():
    args = build_parser().parse_args(['--stage', 'live', '--platforms', 'blinkit', 'zepto', '--city', 'Chennai', 'Mumbai'])
    settings = load_settings(ROOT / 'config/settings.yaml')
    locations, _, platforms = _select_targets(settings, ROOT, args.platform, city_filter=args.city)
    assert platforms == ['blinkit', 'zepto']
    assert {loc['city'] for loc in locations} == {'Chennai', 'Mumbai'}
    locations, _, _ = _select_targets(settings, ROOT, args.platform, pincode_filter='600017', city_filter=args.city)
    assert {loc['pincode'] for loc in locations} == {'600017'}


def test_invalid_city_cannot_be_silently_ignored():
    with pytest.raises(ValueError, match='Unknown or disabled city.*hyderbad'):
        _select_targets(load_settings(ROOT / 'config/settings.yaml'), ROOT, city_filter=['Chennai', 'hyderbad'])


def test_live_dispatch_passes_selected_platforms_and_cities(monkeypatch, tmp_path):
    import run_pipeline
    original = run_pipeline.run_stage
    seen = {}
    monkeypatch.setattr(run_pipeline, 'evaluate_platform_authorisation', lambda *a, **k: (True, 'fixture'))
    def delegated(stage, settings, project_root, **kwargs):
        seen.update(kwargs)
        return {'execution_status': 'SUCCESS', 'new_capture_files': 1, 'collection_gaps': []}
    monkeypatch.setattr(run_pipeline, 'run_stage', delegated)
    original('live', {}, tmp_path, platform_filter=['zepto'], city_filter=['Delhi', 'Mumbai'])
    assert seen['platform_filter'] == ['zepto']
    assert seen['city_filter'] == ['Delhi', 'Mumbai']
