"""End-to-end Playwright Chromium tests for BlinkitCollector using a local loopback fixture server (no external network)."""

from __future__ import annotations

from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from pathlib import Path
import threading
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest

from collectors.blinkit import BlinkitCollector
from collectors.run_collect import verify_playwright_browser
from etl.parse_raw import run_parse
from etl.process import run_process
from utils.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def _make_snippets(start_rank: int, count: int, duplicate_first: bool = False) -> list[dict]:
    items = []
    for i in range(count):
        rank = start_rank + i
        pid = "blinkit-dup" if (duplicate_first and i == 0) else f"blinkit-{rank}"
        is_ad = (i == 0)
        items.append(
            {
                "widget_type": "product_card_snippet_type_2",
                "data": {
                    "identity": {"id": pid},
                    "name": {"text": f"Surf Excel Matic Liquid {rank}"},
                    "brand_name": {"text": "Surf Excel"},
                    "variant": {"text": "1 L"},
                    "inventory": 5,
                    "is_sold_out": False,
                    "atc_action": {"add_to_cart": {"cart_item": {"price": 210, "mrp": 250}}},
                },
                "tracking": {
                    "common_attributes": {
                        "product_position": rank,
                        **({"badge": "AD", "ads_type": "monet_product_listing"} if is_ad else {}),
                    }
                },
            }
        )
    return items


class _FixtureState:
    def __init__(self, header_text: str, mode: str = "complete") -> None:
        self.header_text = header_text
        self.mode = mode  # "complete", "429_on_scroll", "incomplete_pagination"
        self.search_requests: list[str] = []


class _BlinkitFixtureHandler(BaseHTTPRequestHandler):
    def __init__(self, state: _FixtureState, *args, **kwargs):
        self.state = state
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path.startswith("/prefetch"):
            body = json.dumps({"is_success": True, "response": {"snippets": _make_snippets(99, 1)}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        html = f"""<!doctype html>
<html>
<body style="min-height: 5000px; margin: 0; font-family: sans-serif;">
  <div class="LocationBar__Container" id="loc-bar">Select Location</div>
  <input name="select-locality" id="loc-input" />
  <div id="suggestions"></div>
  <div class="SearchBar__Container" style="height: 36px; padding: 6px; border: 1px solid #ccc;">Search for products</div>
  <input placeholder="Search for atta dal and more" id="search-input" style="height: 32px; width: 240px;" />
  <div id="results"></div>
  <script>
    const locInput = document.getElementById('loc-input');
    const sugBox = document.getElementById('suggestions');
    const locBar = document.getElementById('loc-bar');
    const searchInput = document.getElementById('search-input');
    const results = document.getElementById('results');
    let nextUrl = null;
    let lastLoadedUrl = null;

    locInput.addEventListener('input', () => {{
      if (locInput.value.trim().length > 0) {{
        // Trigger a non-search layout prefetch to verify pre-search capture filtering.
        fetch('/v1/layout/search?q=prefetch_ignored').catch(() => {{}});
        sugBox.innerHTML = '<div class="LocationSearchList__LocationDetailContainer" id="sug1">Suggested Location</div>';
        document.getElementById('sug1').addEventListener('click', () => {{
          locBar.innerText = {json.dumps(self.state.header_text)};
        }});
      }}
    }});

    async function loadPage(url) {{
      const resp = await fetch(url);
      if (!resp.ok) return;
      const data = await resp.json();
      nextUrl = (data.response && data.response.pagination && data.response.pagination.next_url) || null;
      results.innerHTML += '<div class="card">' + data.response.snippets.length + '</div>';
    }}

    searchInput.addEventListener('keydown', (e) => {{
      if (e.key === 'Enter') {{
        loadPage('/v1/layout/search?q=' + encodeURIComponent(searchInput.value) + '&page=0');
      }}
    }});

    window.addEventListener('scroll', () => {{
      if (nextUrl && nextUrl !== lastLoadedUrl && window.scrollY > 100) {{
        lastLoadedUrl = nextUrl;
        loadPage(nextUrl);
      }}
    }});
  </script>
</body>
</html>"""
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.do_GET()

    def _serve_search(self):
        qs = parse_qs(urlparse(self.path).query)
        q = qs.get("q", [""])[0]
        if q == "prefetch_ignored":
            payload = {"is_success": True, "response": {"snippets": _make_snippets(99, 1)}}
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        page = int(qs.get("page", ["0"])[0])
        self.state.search_requests.append(self.path)
        if page == 0:
            payload = {
                "is_success": True,
                "response": {
                    "snippets": _make_snippets(1, 12),
                    "pagination": {"next_url": "/v1/layout/search?q=liquid+detergent&page=1"},
                },
            }
            status = 200
        elif self.state.mode == "429_on_scroll":
            payload = {"error": "rate_limited"}
            status = 429
        elif self.state.mode == "incomplete_pagination":
            payload = {
                "is_success": True,
                "response": {
                    "snippets": _make_snippets(13 + (page - 1) * 5, 5),
                    "pagination": {"next_url": f"/v1/layout/search?q=liquid+detergent&page={page + 1}"},
                },
            }
            status = 200
        else:
            payload = {
                "is_success": True,
                "response": {
                    "snippets": _make_snippets(13, 10, duplicate_first=True),
                    "pagination": {"next_url": None},
                },
            }
            status = 200

        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET_or_search(self):
        pass


class _RoutingHandler(_BlinkitFixtureHandler):
    def do_GET(self):
        if self.path.startswith("/v1/layout/search"):
            self._serve_search()
        else:
            super().do_GET()


def _run_server(state: _FixtureState):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_RoutingHandler, state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _collector_settings(base_url: str, min_results: int = 20) -> dict:
    return {
        "paths": {"raw_json_dir": "data/raw_json", "raw_listings_csv": "data/raw/raw_listings.csv"},
        "collection": {
            "delay_min_seconds": 0.0,
            "delay_max_seconds": 0.0,
            "max_retries": 0,
            "retry_backoff_seconds": 0.0,
            "min_results_per_search": min_results,
            "target_results_per_search": 30,
            "max_scrolls": 2,
            "headed": False,
            "timeout_ms": 5000,
            "abort_status_codes": [403, 429],
        },
        "platforms": {"blinkit": {"enabled": True, "base_url": base_url, "search_url_pattern": "/v1/layout/search"}},
    }


def _prep_project_dir(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    for name in ("settings.yaml", "brand_map.yaml", "keywords.yaml"):
        (tmp_path / "config" / name).write_text((ROOT / "config" / name).read_text(encoding="utf-8"), encoding="utf-8")


def test_playwright_blinkit_end_to_end_local_fixture_complete_and_etl(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)
    state = _FixtureState("Delivery in 10 minutes | T Nagar, Chennai 600017", mode="complete")
    server = _run_server(state)
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                res = collector.collect(
                    browser=browser,
                    location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                    keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                )
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "success"
    assert res.raw_json_files_count == 2
    assert res.items_captured == 22
    assert res.pagination_complete is True
    assert res.confirmed_pincode == "600017"
    assert res.location_verification_status == "verified"
    assert res.location_evidence and (tmp_path / res.location_evidence).is_file()
    # Pre-search prefetch was filtered out cleanly
    assert len(state.search_requests) == 2

    raw_csv = run_parse(load_settings(tmp_path / "config/settings.yaml"), tmp_path)
    raw_df = pd.read_csv(raw_csv, dtype={"pincode": str, "product_id": str})
    assert len(raw_df) == 22
    cleaned = run_process(load_settings(tmp_path / "config/settings.yaml"), tmp_path)
    assert len(cleaned) == 22
    assert set(cleaned["source_reported_rank"].astype(int)) == set(range(1, 23))
    assert (cleaned["sponsored_status"] == "sponsored").sum() == 2
    assert (cleaned["sponsored_status"] == "unknown").sum() == 20


def test_playwright_blinkit_rejects_mismatched_location_without_writing_evidence(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)
    state = _FixtureState("Delivery in 12 minutes | Anna Nagar, Chennai 600040", mode="complete")
    server = _run_server(state)
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                res = collector.collect(
                    browser=browser,
                    location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                    keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                )
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "failed"
    assert "verification failed" in res.error_message
    assert not list((tmp_path / "data/verification").rglob("*.txt"))
    assert state.search_requests == []


def test_playwright_blinkit_stops_on_429_and_flags_incomplete_pagination(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)

    for mode, expected_status, expected_complete in [
        ("429_on_scroll", "blocked", False),
        ("incomplete_pagination", "partial", False),
    ]:
        sub = tmp_path / mode
        _prep_project_dir(sub)
        state = _FixtureState("Delivery in 10 minutes | T Nagar, Chennai 600017", mode=mode)
        server = _run_server(state)
        base_url = f"http://127.0.0.1:{server.server_port}"
        try:
            collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=sub)
            with playwright_sync.sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    res = collector.collect(
                        browser=browser,
                        location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                        keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                    )
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()

        assert res.status == expected_status
        assert res.pagination_complete is expected_complete
        assert res.raw_json_files_count >= 1


def test_playwright_chromium_launches_about_blank_cleanly() -> None:
    pytest.importorskip("playwright.sync_api")
    diag = verify_playwright_browser(headless=True)
    assert diag["installed"] is True
    assert diag["chromium_launch_ok"] is True
    assert diag["about_blank_ok"] is True
    assert diag["error"] == ""


def test_playwright_blinkit_ignores_hidden_search_trigger_and_detects_api_block_envelope(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)

    class _ChallengeHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path.startswith("/v1/layout/search"):
                body = json.dumps({"is_success": False, "message": "Too many requests - access denied"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            html = """<!doctype html>
<html>
<body>
  <div class="LocationBar__Container" id="loc-bar">Select Location</div>
  <input name="select-locality" id="loc-input" />
  <div id="suggestions"></div>
  <!-- Hidden duplicate responsive trigger earlier in DOM that previously caused viewport click errors -->
  <div class="SearchBar__Container" style="display: none;">Hidden Trigger</div>
  <input placeholder="Search for atta dal and more" id="search-input" style="height: 32px; width: 240px;" />
  <script>
    const locInput = document.getElementById('loc-input');
    const sugBox = document.getElementById('suggestions');
    const locBar = document.getElementById('loc-bar');
    const searchInput = document.getElementById('search-input');
    locInput.addEventListener('input', () => {
      sugBox.innerHTML = '<div class="LocationSearchList__LocationDetailContainer" id="sug1">Suggested</div>';
      document.getElementById('sug1').addEventListener('click', () => {
        locBar.innerText = 'Delivery in 10 minutes | T Nagar, Chennai 600017';
      });
    });
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        fetch('/v1/layout/search?q=' + encodeURIComponent(searchInput.value));
      }
    });
  </script>
</body>
</html>"""
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _ChallengeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                res = collector.collect(
                    browser=browser,
                    location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                    keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                )
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "blocked"
    assert res.raw_json_files_count == 0
    assert "API challenge/rejection" in res.error_message


def test_playwright_distinguishes_unrelated_endpoint_errors_and_parsing_errors(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")

    class _EndpointModeHandler(BaseHTTPRequestHandler):
        def __init__(self, mode: str, *args, **kwargs):
            self.mode = mode
            super().__init__(*args, **kwargs)

        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path.startswith("/v5/carts"):
                status = 429 if self.mode == "unrelated_429" else (500 if self.mode == "unrelated_500" else 200)
                body = json.dumps({"error": "carts_error"}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/v1/layout/search"):
                if self.mode == "empty_parsing":
                    payload = {"is_success": True, "response": {"snippets": []}}
                else:
                    payload = {
                        "is_success": True,
                        "response": {
                            "snippets": _make_snippets(1, 22),
                            "pagination": {"next_url": None},
                        },
                    }
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            html = """<!doctype html>
<html>
<body>
  <div class="LocationBar__Container" id="loc-bar">Select Location</div>
  <input name="select-locality" id="loc-input" />
  <div id="suggestions"></div>
  <input placeholder="Search for atta dal and more" id="search-input" style="height: 32px; width: 240px;" />
  <script>
    fetch('/v5/carts').catch(() => {});
    const locInput = document.getElementById('loc-input');
    const sugBox = document.getElementById('suggestions');
    const locBar = document.getElementById('loc-bar');
    const searchInput = document.getElementById('search-input');
    locInput.addEventListener('input', () => {
      sugBox.innerHTML = '<div class="LocationSearchList__LocationDetailContainer" id="sug1">Suggested</div>';
      document.getElementById('sug1').addEventListener('click', () => {
        locBar.innerText = 'Delivery in 10 minutes | T Nagar, Chennai 600017';
      });
    });
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        fetch('/v1/layout/search?q=' + encodeURIComponent(searchInput.value));
      }
    });
  </script>
</body>
</html>"""
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    for mode, exp_status, exp_cat in [
        ("unrelated_500", "success", ""),
        ("unrelated_429", "blocked", "unrelated_endpoint_rate_limit"),
        ("empty_parsing", "failed", "parsing_error"),
    ]:
        sub = tmp_path / mode
        _prep_project_dir(sub)
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_EndpointModeHandler, mode))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"
        try:
            collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=sub)
            with playwright_sync.sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    res = collector.collect(
                        browser=browser,
                        location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                        keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                    )
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()

        assert res.status == exp_status
        assert res.error_category == exp_cat


def test_playwright_respects_retry_after_header_on_429(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)

    class _RetryAfterHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path.startswith("/v1/layout/search"):
                body = json.dumps({"error": "rate_limited"}).encode()
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "120")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            html = """<!doctype html>
<html>
<body>
  <div class="LocationBar__Container" id="loc-bar">Select Location</div>
  <input name="select-locality" id="loc-input" />
  <div id="suggestions"></div>
  <input placeholder="Search for atta dal and more" id="search-input" style="height: 32px; width: 240px;" />
  <script>
    const locInput = document.getElementById('loc-input');
    const sugBox = document.getElementById('suggestions');
    const locBar = document.getElementById('loc-bar');
    const searchInput = document.getElementById('search-input');
    locInput.addEventListener('input', () => {
      sugBox.innerHTML = '<div class="LocationSearchList__LocationDetailContainer" id="sug1">Suggested</div>';
      document.getElementById('sug1').addEventListener('click', () => {
        locBar.innerText = 'Delivery in 10 minutes | T Nagar, Chennai 600017';
      });
    });
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        fetch('/v1/layout/search?q=' + encodeURIComponent(searchInput.value));
      }
    });
  </script>
</body>
</html>"""
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _RetryAfterHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                res = collector.collect(
                    browser=browser,
                    location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                    keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                )
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "blocked"
    assert res.error_category == "search_api_rate_limit"
    assert res.endpoint_kind == "search_api"
    assert res.retry_after_seconds == 120.0
    assert "retry-after=120s" in res.error_message
    assert "search API" in res.error_message


def test_playwright_cart_429_before_search_inspects_headers_body_and_stops_immediately(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)

    requests_seen: list[str] = []

    class _CartRateLimitHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            requests_seen.append(self.path)
            if self.path.startswith("/v5/carts"):
                body = json.dumps({"message": "Cart quota exhausted for session"}).encode("utf-8")
                self.send_response_only(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "45")
                self.send_header("Server", "cloudflare")
                self.send_header("CF-Ray", "mockray123-BOM")
                self.send_header("X-RateLimit-Remaining", "0")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            html = """<!doctype html>
<html>
<body>
  <div class="LocationBar__Container" id="loc-bar">Select Location</div>
  <input name="select-locality" id="loc-input" />
  <input placeholder="Search for atta dal and more" id="search-input" />
  <script>
    fetch('/v5/carts').catch(() => {});
  </script>
</body>
</html>"""
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _CartRateLimitHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with caplog.at_level("INFO"):
            with playwright_sync.sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    res = collector.collect(
                        browser=browser,
                        location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                        keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                    )
                finally:
                    browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "blocked"
    assert res.error_category == "unrelated_endpoint_rate_limit"
    assert res.endpoint_kind == "cart_api"
    assert res.status_code == 429
    assert res.retry_after_seconds == 45.0
    assert res.response_headers.get("retry-after") == "45"
    assert res.response_headers.get("x-ratelimit-remaining") == "0"
    assert "Cart quota exhausted" in res.response_error
    assert f"{base_url}/v5/carts" in res.error_message
    assert "retry-after=45s" in res.error_message
    assert "session=blinkit/Chennai/600017/liquid_detergent" in res.error_message
    assert re.search(r"blocked_at=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", res.error_message)
    assert "endpoint_kind=cart_api" in res.error_message
    assert "Cart quota exhausted" in res.error_message
    assert not any(p.startswith("/v1/layout/search") for p in requests_seen)
    assert res.raw_json_files_count == 0
    for required_field in (
        "platform=blinkit",
        "city=Chennai",
        "pincode=600017",
        "keyword=liquid detergent",
        f"endpoint={base_url}/v5/carts",
        "endpoint_kind=cart_api",
        "status_code=429",
        "timestamp=",
        "retry_after=45s",
        "server=cloudflare",
        "cf_ray=mockray123-BOM",
        "response_error=Cart quota exhausted for session",
        "items_captured_before_block=0",
    ):
        assert required_field in caplog.text


def test_playwright_cart_429_after_search_preserves_partial_json_and_logs_none_retry_after(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)

    class _LateCart429Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path.startswith("/v5/carts"):
                body = json.dumps({"error": "rate_limited"}).encode("utf-8")
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Server", "cloudflare")
                self.send_header("CF-Ray", "lateray999-BOM")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/v1/layout/search"):
                payload = {
                    "is_success": True,
                    "response": {
                        "snippets": _make_snippets(1, 12),
                        "pagination": {"next_url": "/v1/layout/search?q=liquid+detergent&page=1"},
                    },
                }
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            html = """<!doctype html>
<html>
<body style="min-height: 4000px;">
  <div class="LocationBar__Container" id="loc-bar">Select Location</div>
  <input name="select-locality" id="loc-input" />
  <div id="suggestions"></div>
  <input placeholder="Search for atta dal and more" id="search-input" />
  <script>
    const locInput = document.getElementById('loc-input');
    const sugBox = document.getElementById('suggestions');
    const locBar = document.getElementById('loc-bar');
    const searchInput = document.getElementById('search-input');
    locInput.addEventListener('input', () => {
      sugBox.innerHTML = '<div class="LocationSearchList__LocationDetailContainer" id="sug1">Pali Hill, Bandra West, Mumbai 400050</div>';
      document.getElementById('sug1').addEventListener('click', () => {
        locBar.innerText = 'Delivery in 10 minutes | Bandra West, Mumbai 400050';
      });
    });
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        fetch('/v1/layout/search?q=' + encodeURIComponent(searchInput.value) + '&page=0')
          .then(() => fetch('/v5/carts').catch(() => {}));
      }
    });
  </script>
</body>
</html>"""
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _LateCart429Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with caplog.at_level("INFO"):
            with playwright_sync.sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    res = collector.collect(
                        browser=browser,
                        location={"city": "Mumbai", "pincode": "400050", "area": "Bandra West"},
                        keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                    )
                finally:
                    browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "blocked"
    assert res.endpoint_kind == "cart_api"
    assert res.raw_json_files_count == 1 and len(res.saved_files) == 1
    assert res.items_captured == 12
    assert res.retry_after_seconds is None
    assert "retry-after=none" in res.error_message
    assert "retry_after=none" in caplog.text
    assert "items_captured_before_block=12" in caplog.text


def test_playwright_selects_matching_pin_suggestion_normalises_locality_and_waits_for_update(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)

    class _BandraDelayedHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path.startswith("/v1/layout/search"):
                qs = parse_qs(urlparse(self.path).query)
                q = qs.get("q", [""])[0]
                payload = {
                    "is_success": True,
                    "response": {
                        "snippets": _make_snippets(1, 22 if q != "prefetch_ignored" else 1),
                        "pagination": {"next_url": None},
                    },
                }
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            html = """<!doctype html>
<html>
<body>
  <div class="LocationBar__Container" id="loc-bar">Select Location</div>
  <input name="select-locality" id="loc-input" />
  <div id="suggestions"></div>
  <input placeholder="Search for atta dal and more" id="search-input" style="height: 32px; width: 240px;" />
  <script>
    const locInput = document.getElementById('loc-input');
    const sugBox = document.getElementById('suggestions');
    const locBar = document.getElementById('loc-bar');
    const searchInput = document.getElementById('search-input');

    locInput.addEventListener('input', () => {
      // Put a wrong PIN/area FIRST to verify the collector does not blindly click index 0.
      sugBox.innerHTML =
        '<div class="LocationSearchList__LocationDetailContainer" data-target="wrong">Bandra East, Mumbai 400051</div>' +
        '<div class="LocationSearchList__LocationDetailContainer" data-target="right">Pali Hill, Bandra West, Mumbai 400050</div>';
      sugBox.querySelectorAll('.LocationSearchList__LocationDetailContainer').forEach((el) => {
        el.addEventListener('click', () => {
          const target = el.getAttribute('data-target');
          // Transitional state that previously caused premature bar_text != before_bar break
          locBar.innerText = 'Updating delivery location...';
          setTimeout(() => {
            locBar.innerText = target === 'right'
              ? 'Delivery in 10 minutes | Bandra (W), Mumbai 400050'
              : 'Delivery in 10 minutes | Bandra East, Mumbai 400051';
          }, 450);
        });
      });
    });

    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        fetch('/v1/layout/search?q=' + encodeURIComponent(searchInput.value));
      }
    });
  </script>
</body>
</html>"""
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _BandraDelayedHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                res = collector.collect(
                    browser=browser,
                    location={"city": "Mumbai", "pincode": "400050", "area": "Bandra West"},
                    keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                )
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "success"
    assert res.confirmed_pincode == "400050"
    assert res.location_verification_status == "verified"
    assert "Bandra (W), Mumbai 400050" in res.resolved_location
    assert res.items_captured == 22
    assert not list((tmp_path / "logs/screenshots").rglob("*.png")) if (tmp_path / "logs/screenshots").exists() else True


def test_playwright_location_mismatch_saves_diagnostic_screenshot(tmp_path: Path) -> None:
    playwright_sync = pytest.importorskip("playwright.sync_api")
    _prep_project_dir(tmp_path)
    state = _FixtureState("Delivery in 12 minutes | Anna Nagar, Chennai 600040", mode="complete")
    server = _run_server(state)
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        collector = BlinkitCollector(settings=_collector_settings(base_url), project_root=tmp_path)
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                res = collector.collect(
                    browser=browser,
                    location={"city": "Chennai", "pincode": "600017", "area": "T Nagar"},
                    keyword_cfg={"term": "liquid detergent", "slug": "liquid_detergent"},
                )
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert res.status == "failed"
    assert res.error_category == "location_selection_failure"
    assert "requested=Chennai / T Nagar (600017)" in res.error_message
    assert "Anna Nagar, Chennai 600040" in res.error_message
    shots = list((tmp_path / "logs/screenshots").glob("blinkit_location_mismatch_600017_*.png"))
    assert len(shots) == 1 and shots[0].stat().st_size > 0
    assert str(shots[0].relative_to(tmp_path)) in res.error_message
    assert not list((tmp_path / "data/verification").rglob("*.txt"))
