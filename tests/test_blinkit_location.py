"""Address verification is tested offline; no browser or marketplace is used."""
from unittest.mock import Mock

import pytest

from collectors.blinkit import BlinkitCollector, _verify_delivery_address
import collectors.run_collect as orchestration


def test_matching_city_and_area_pass_without_claiming_pin_verification():
    assert _verify_delivery_address("Delivery in 12 minutes | T Nagar, Chennai, Tamil Nadu", "Chennai", "T Nagar", "600017") is None


@pytest.mark.parametrize("address", ["", "Indiranagar, Bengaluru, Karnataka 560038", "T Nagar, Chennai 600040", "Not serviceable in T Nagar, Chennai", "T Nagar, Chennai, Bengaluru 600017"])
def test_missing_wrong_or_unserviceable_location_rejected(address):
    with pytest.raises(ValueError, match="verification failed"):
        _verify_delivery_address(address, "Chennai", "T Nagar", "600017")


def test_location_error_prevents_search_before_any_browser_navigation():
    # The check is invoked inside _set_location; a failed check raises before
    # _run_once can advance to the search action.
    page = Mock()
    loc_input = Mock(); loc_input.count.return_value = 1; loc_input.is_visible.return_value = True
    suggestion = Mock(); suggestion.count.return_value = 1
    header = Mock(); header.count.return_value = 1; header.inner_text.return_value = "Indiranagar, Bengaluru"
    def locator(selector):
        result = Mock()
        result.first = loc_input if "select-locality" in selector else suggestion if "LocationDetailContainer" in selector else header
        return result
    page.locator.side_effect = locator
    collector = object.__new__(BlinkitCollector); collector.timeout_ms = 1000; collector.logger = Mock()
    with pytest.raises(ValueError, match="verification failed"):
        collector._set_location(page, {"city": "Chennai", "area": "T Nagar", "pincode": "600017"}, {"reason": None})
    page.locator.assert_any_call("input[name='select-locality']")


def test_force_does_not_override_blinkit_block(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestration, "load_locations", lambda root: [{"city": "Chennai", "pincode": "600017", "area": "T Nagar", "lat": 1, "lon": 1, "enabled": True}])
    monkeypatch.setattr(orchestration, "load_keywords", lambda root: [{"term": "liquid detergent", "enabled": True}])
    monkeypatch.setattr(orchestration, "load_blocked_platforms", lambda path: {"blinkit"})
    monkeypatch.setattr(orchestration, "BlinkitCollector", Mock())
    monkeypatch.setattr(orchestration, "ZeptoCollector", Mock())
    browser = Mock()
    monkeypatch.setattr(orchestration, "sync_playwright", browser)
    result = orchestration.run_collection({"platforms": {"blinkit": {"enabled": True}}}, tmp_path, platforms_filter=["blinkit"], force=True)
    assert result == []
    browser.assert_not_called()
