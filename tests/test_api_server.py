"""Unit tests for api_server routing and response shapes."""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api_server import (
    Err,
    OrtusApiHandler,
    ROUTES,
    error_resp,
    ok_resp,
    parse_json_body,
    require_fields,
)


# ── helpers ────────────────────────────────────────────────────────────────

class FakeSocket:
    def __init__(self):
        self.data = b""

    def send(self, data: bytes) -> int:
        self.data += data
        return len(data)


class FakeHandler(OrtusApiHandler):
    """RequestHandler wired to in-memory buffers for unit testing."""

    def __init__(self, method: str, path: str, body: bytes | None = None):
        self.command = method
        self.path = path
        self._body = body or b""
        self._sent_status = None
        self._sent_headers = {}
        self._out = b""

        # mock the socket
        self.connection = FakeSocket()
        self.rfile = MagicMock()
        self.rfile.read = MagicMock(return_value=self._body)
        self.wfile = MagicMock()
        self.wfile.write = lambda d: setattr(self, "_out", self._out + d)
        self.wfile.flush = lambda: None

        # capture send_response / send_header
        self._header_lines = []

    def send_response(self, code: int) -> None:
        self._sent_status = code

    def send_header(self, key: str, val: str | int) -> None:
        self._headers_sent = getattr(self, "_headers_sent", {})
        self._headers_sent[key] = val

    def end_headers(self) -> None:
        pass

    @property
    def headers(self):
        h = MagicMock()
        if self._body:
            h.get = lambda k: str(len(self._body)) if k == "Content-Length" else None
        else:
            h.get = lambda k: None
        return h

    def parse_json_body(self):
        return parse_json_body(self)

    def reply(self) -> None:
        """Route and call the appropriate handler method."""
        method = self.command.upper()
        handler = ROUTES.get((method, self.path))
        if handler is None:
            error_resp(self, Err.UNKNOWN_ENDPOINT, f"no endpoint: {self.path}", 404)
        else:
            body = self.parse_json_body()
            if method == "GET":
                handler(self)
            else:
                handler(self, body)


def parse_response(handler: FakeHandler) -> dict:
    """Decode the JSON written to wfile."""
    raw = handler._out
    # strip headers (Content-Type / Content-Length lines + blank line)
    parts = raw.split(b"\r\n\r\n", 1)
    if len(parts) == 2:
        body_bytes = parts[1]
    else:
        body_bytes = raw
    return json.loads(body_bytes.decode())


# ── require_fields tests ───────────────────────────────────────────────────

class TestRequireFields:
    def test_all_present(self):
        ok, missing = require_fields({"a": 1, "b": 2}, ["a", "b"])
        assert ok is True
        assert missing is None

    def test_missing_one(self):
        ok, missing = require_fields({"a": 1}, ["a", "b"])
        assert ok is False
        assert missing == "b"

    def test_missing_multiple_reports_first(self):
        ok, missing = require_fields({}, ["a", "b", "c"])
        assert ok is False
        assert missing == "a"


# ── parse_json_body tests ──────────────────────────────────────────────────

class TestParseJsonBody:
    def test_valid_json(self):
        h = FakeHandler("POST", "/v1/diagnostics/run", b'{"suite":"smoke"}')
        result = h.parse_json_body()
        assert result == {"suite": "smoke"}

    def test_malformed_json(self):
        h = FakeHandler("POST", "/v1/diagnostics/run", b"not json")
        result = h.parse_json_body()
        assert result is None

    def test_empty_body(self):
        h = FakeHandler("POST", "/v1/diagnostics/run", b"")
        result = h.parse_json_body()
        assert result is None


# ── routing tests ───────────────────────────────────────────────────────────

class TestRouting:
    @pytest.mark.parametrize("method,path,body,expected_status", [
        ("GET",  "/health",              None,              200),
        ("POST", "/v1/diagnostics/run",  b'{"suite":"x"}',  200),
        ("POST", "/v1/drk/review",       b'{"artifact":{}}', 200),
        ("POST", "/v1/praesidium/run",   b'{"scenario":"x"}', 200),
        ("GET",  "/v1/diagnostics/run",  None,              404),
        ("POST", "/health",              b"{}",             404),
        ("POST", "/v1/unknown",          b"{}",             404),
        ("GET",  "/v1/unknown",          None,              404),
    ])
    def test_route_status_codes(self, method, path, body, expected_status):
        h = FakeHandler(method, path, body if body else b"")
        h.reply()
        assert h._sent_status == expected_status

    def test_health_response_shape(self):
        h = FakeHandler("GET", "/health")
        h.reply()
        body = parse_response(h)
        assert body["code"] == Err.OK
        assert body["data"]["status"] == "ok"
        assert body["data"]["service"] == "ortus-api"
        assert "timestamp" in body["data"]

    def test_diagnostics_run_ok(self):
        h = FakeHandler("POST", "/v1/diagnostics/run", b'{"suite":"smoke"}')
        h.reply()
        body = parse_response(h)
        assert body["code"] == Err.OK
        assert body["data"]["suite"] == "smoke"
        assert "run_id" in body["data"]
        assert body["data"]["status"] == "complete"

    def test_diagnostics_run_missing_suite(self):
        h = FakeHandler("POST", "/v1/diagnostics/run", b"{}")
        h.reply()
        body = parse_response(h)
        assert body["error"]["code"] == Err.MISSING_FIELD
        assert "suite" in body["error"]["message"]

    def test_diagnostics_run_no_body(self):
        h = FakeHandler("POST", "/v1/diagnostics/run", b"")
        h.reply()
        body = parse_response(h)
        assert body["error"]["code"] == Err.INVALID_REQUEST

    def test_drk_review_ok(self):
        h = FakeHandler("POST", "/v1/drk/review", b'{"artifact":{"day":1,"name":"t"}}')
        h.reply()
        body = parse_response(h)
        assert body["code"] == Err.OK
        assert body["data"]["verdict"] == "accept"
        assert "review_id" in body["data"]

    def test_drk_review_missing_artifact(self):
        h = FakeHandler("POST", "/v1/drk/review", b"{}")
        h.reply()
        body = parse_response(h)
        assert body["error"]["code"] == Err.MISSING_FIELD

    def test_praesidium_run_ok(self):
        h = FakeHandler("POST", "/v1/praesidium/run", b'{"scenario":"k13-basic"}')
        h.reply()
        body = parse_response(h)
        assert body["code"] == Err.OK
        assert body["data"]["scenario"] == "k13-basic"
        assert "run_id" in body["data"]

    def test_praesidium_run_missing_scenario(self):
        h = FakeHandler("POST", "/v1/praesidium/run", b"{}")
        h.reply()
        body = parse_response(h)
        assert body["error"]["code"] == Err.MISSING_FIELD


# ── error_resp / ok_resp tests ─────────────────────────────────────────────

class TestResponseHelpers:
    def test_ok_resp_shape(self):
        h = FakeHandler("GET", "/health")
        ok_resp(h, {"foo": "bar"})
        body = parse_response(h)
        assert body["code"] == Err.OK
        assert body["data"] == {"foo": "bar"}

    def test_error_resp_shape(self):
        h = FakeHandler("POST", "/v1/unknown", b"")
        error_resp(h, Err.UNKNOWN_ENDPOINT, "nope", 404)
        body = parse_response(h)
        assert body["error"]["code"] == Err.UNKNOWN_ENDPOINT
        assert body["error"]["message"] == "nope"
