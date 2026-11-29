"""Address verification is tested offline; no browser or marketplace is used."""
from unittest.mock import Mock

import pytest

from collectors.blinkit import (
    BlinkitCollector,
    _verify_delivery_address,
    select_best_location_suggestion,
)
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


def test_locality_normalisation_allows_legitimate_variations_without_weakening_pin_checks():
    # Accepted legitimate variations
    assert _verify_delivery_address("Delivery in 10 minutes | Bandra (W), Mumbai 400050", "Mumbai", "Bandra West", "400050") is None
    assert _verify_delivery_address("Pali Hill, Bandra W, Mumbai", "Mumbai", "Bandra West", "400050") is None
    assert _verify_delivery_address("Delivery in 10 mins | Bandra West, 400050", "Mumbai", "Bandra West", "400050") is None
    assert _verify_delivery_address("Thyagaraya Nagar, Chennai 600017", "Chennai", "T Nagar", "600017") is None
    assert _verify_delivery_address("T. Nagar, Chennai", "Chennai", "T Nagar", "600017") is None
    assert _verify_delivery_address("Annanagar, Chennai 600040", "Chennai", "Anna Nagar", "600040") is None

    # Rejected mismatches / missing city-or-PIN evidence
    for bad in (
        "Bandra East, Mumbai 400051",
        "Bandra (E), Mumbai 400050",
        "Bandra West, Mumbai 400051",
        "Pali Hill, Bandra West",  # neither city nor matching PIN present
        "Bandra (W), Bengaluru 400050",
    ):
        with pytest.raises(ValueError, match="verification failed"):
            _verify_delivery_address(bad, "Mumbai", "Bandra West", "400050")


def test_select_best_location_suggestion_prefers_matching_pin_and_locality():
    idx, meta = select_best_location_suggestion(
        [
            "Bandra East, Mumbai 400051",
            "Khar West, Mumbai 400052",
            "Pali Hill, Bandra West, Mumbai 400050",
        ],
        city="Mumbai",
        area="Bandra West",
        pincode="400050",
    )
    assert idx == 2
    assert meta["pin_match"] is True
    assert meta["area_match"] is True
    assert meta["has_conflict"] is False
