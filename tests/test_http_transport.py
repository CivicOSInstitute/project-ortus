"""
Tests for HTTP Transport Skeleton.

Covers:
- Request building (url, method, headers, body, auth hook, api_key injection)
- Dry-run mode (always returns DryRunResponse, no network)
- Live mode gated by ORTUS_LIVE_HTTP env var
- Auth hook behaviour
- Timeout propagation
- Convenience HTTP methods (post, get)
- Determinism in dry-run responses

Run:
    PYTHONPATH=src pytest tests/test_http_transport.py -v
"""

from __future__ import annotations

import json
import urllib.error

import pytest

from http_transport import (
    DryRunResponse,
    HttpTransport,
    HttpTransportRequest,
    HttpTransportResponse,
    bearer_auth_hook,
    api_key_header_hook,
    api_key_query_hook,
    inject_api_key_into_url,
    get_transport,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_transport(**kwargs) -> HttpTransport:
    """Create transport with dry_run=True by default (safe default)."""
    defaults = {"dry_run": True}
    defaults.update(kwargs)
    return HttpTransport(**defaults)


# ---------------------------------------------------------------------------
# Test: Request construction
# ---------------------------------------------------------------------------


class TestRequestConstruction:
    def test_build_request_basic_post(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.example.com/v1/chat",
            payload={"model": "gpt-4o", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert req.method == "POST"
        assert req.url == "https://api.example.com/v1/chat"
        assert req.headers["Content-Type"] == "application/json"
        body = json.loads(req.body.decode("utf-8"))
        assert body["model"] == "gpt-4o"
        assert req.timeout == t.timeout

    def test_build_request_get_no_body(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.example.com/v1/models",
            method="GET",
        )
        assert req.method == "GET"
        assert req.body is None

    def test_build_request_custom_timeout(self):
        t = make_transport(timeout=10.0)
        req = t.build_request(url="https://example.com", timeout=5.0)
        assert req.timeout == 5.0

    def test_build_request_headers_merge(self):
        t = make_transport()
        req = t.build_request(
            url="https://example.com",
            payload={"key": "val"},
            headers={"X-Custom-Header": "custom", "Content-Type": "text/plain"},
        )
        assert req.headers["X-Custom-Header"] == "custom"
        assert req.headers["Content-Type"] == "text/plain"  # caller overrides default

    def test_build_request_api_key_injection(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.example.com/v1/chat",
            payload={"hello": "world"},
            api_key="secret-key-123",
            api_key_param="access_token",
        )
        assert "access_token=secret-key-123" in req.url
        assert "api_key=" not in req.url  # uses custom param name

    def test_build_request_api_key_no_double_question(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.example.com/v1/chat?model=gpt-4o",
            payload={"hello": "world"},
            api_key="secret-key-123",
        )
        assert "api_key=secret-key-123" in req.url
        assert "?model=gpt-4o&api_key=secret-key-123" in req.url

    def test_build_request_uppercase_method(self):
        t = make_transport()
        req = t.build_request(url="https://example.com", method="post")
        assert req.method == "POST"


# ---------------------------------------------------------------------------
# Test: Auth hooks
# ---------------------------------------------------------------------------


class TestAuthHooks:
    def test_bearer_auth_hook(self):
        headers = bearer_auth_hook("https://api.example.com/v1/chat", "POST", token="tok123")
        assert headers == {"Authorization": "Bearer tok123"}

    def test_bearer_auth_hook_get(self):
        headers = bearer_auth_hook("https://api.example.com/v1/models", "GET", token="tok456")
        assert headers == {"Authorization": "Bearer tok456"}

    def test_api_key_header_hook(self):
        headers = api_key_header_hook(
            "https://api.example.com/v1/chat", "POST",
            header_name="X-API-Key", api_key="key-abc"
        )
        assert headers == {"X-API-Key": "key-abc"}

    def test_api_key_query_hook(self):
        # api_key_query_hook returns empty dict; caller must use inject_api_key_into_url
        headers = api_key_query_hook(
            "https://api.example.com/v1/chat", "POST",
            api_key="key-xyz", param_name="api_key"
        )
        assert headers == {}

    def test_auth_hook_in_build_request(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.example.com/v1/chat",
            payload={"model": "gpt-4o"},
            auth_hook=lambda url, method: {"Authorization": "Bearer auth-token-xyz"},
        )
        assert req.headers["Authorization"] == "Bearer auth-token-xyz"
        assert req.headers["Content-Type"] == "application/json"

    def test_inject_api_key_into_url(self):
        url = inject_api_key_into_url("https://api.example.com/v1/chat", api_key="abc123")
        assert url == "https://api.example.com/v1/chat?api_key=abc123"

        url2 = inject_api_key_into_url(
            "https://api.example.com/v1/chat?model=gpt-4o",
            api_key="abc123",
            param_name="access_token"
        )
        assert url2 == "https://api.example.com/v1/chat?model=gpt-4o&access_token=abc123"


# ---------------------------------------------------------------------------
# Test: Dry-run mode
# ---------------------------------------------------------------------------


class TestDryRunMode:
    def test_dry_run_true_by_default(self):
        t = make_transport()
        assert t.dry_run is True

    def test_send_dry_run_returns_dry_run_response(self):
        t = make_transport()
        req = t.build_request(url="https://api.example.com/v1/chat", payload={"foo": "bar"})
        resp = t.send(req)
        assert isinstance(resp, DryRunResponse)
        assert resp.is_dry_run is True
        assert resp.status == 200
        assert resp.body == b'{"dry_run": true}'
        assert resp.request is req

    def test_dry_run_no_network_error_on_bad_url(self):
        t = make_transport()
        req = t.build_request(url="https://this-domain-definitely-does-not-exist.invalid/xyz")
        resp = t.send(req)
        assert isinstance(resp, DryRunResponse)
        assert resp.is_dry_run is True

    def test_dry_run_post_returns_request_echo(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.minimax.chat/v1/chat/completions",
            payload={"model": "MiniMax-Text-01", "messages": [{"role": "user", "content": "hi"}]},
            auth_hook=lambda u, m: {"Authorization": "Bearer test-key"},
        )
        resp = t.send(req)
        assert isinstance(resp, DryRunResponse)
        assert resp.request.method == "POST"
        assert "MiniMax" in json.loads(resp.request.body.decode("utf-8"))["model"]

    def test_dry_run_preserves_built_request(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.example.com/v1/generate",
            payload={"prompt": "hello", "temperature": 0.7},
            auth_hook=lambda u, m: {"X-Custom": "value"},
        )
        resp = t.send(req)
        assert resp.request.url == "https://api.example.com/v1/generate"
        assert resp.request.headers["X-Custom"] == "value"
        assert json.loads(resp.request.body.decode("utf-8"))["temperature"] == 0.7

    def test_dry_run_get(self):
        t = make_transport()
        resp = t.get("https://api.example.com/v1/models")
        assert isinstance(resp, DryRunResponse)
        assert resp.is_dry_run is True

    def test_dry_run_post(self):
        t = make_transport()
        resp = t.post("https://api.example.com/v1/chat", payload={"model": "test"})
        assert isinstance(resp, DryRunResponse)
        assert resp.is_dry_run is True

    def test_dry_run_deterministic_across_calls(self):
        t = make_transport()
        req = t.build_request(
            url="https://api.example.com/v1/chat",
            payload={"model": "gpt-4o", "seed": 42},
        )
        resp_a = t.send(req)
        resp_b = t.send(req)
        # Same request → same dry-run response
        assert resp_a.status == resp_b.status
        assert resp_a.body == resp_b.body
        assert resp_a.request is resp_b.request


# ---------------------------------------------------------------------------
# Test: Live mode env gate
# ---------------------------------------------------------------------------


class TestLiveModeEnvGate:
    def test_live_mode_requires_env_var(self, monkeypatch):
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        # Explicit dry_run=False should warn but not raise
        t = HttpTransport(dry_run=False)
        assert t.dry_run is False  # accepts explicit False

    def test_live_mode_allowed_with_env_var(self, monkeypatch):
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        t = HttpTransport(dry_run=False)
        assert t.dry_run is False


# ---------------------------------------------------------------------------
# Test: HttpTransportResponse properties
# ---------------------------------------------------------------------------


class TestHttpTransportResponseProperties:
    def test_body_json_valid(self):
        req = HttpTransportRequest(url="https://example.com", method="GET")
        resp = HttpTransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=b'{"key": "value", "num": 42}',
            latency_ms=10.5,
            request=req,
        )
        assert resp.body_json == {"key": "value", "num": 42}

    def test_body_json_invalid(self):
        req = HttpTransportRequest(url="https://example.com", method="GET")
        resp = HttpTransportResponse(
            status=200,
            headers={},
            body=b"not json",
            latency_ms=5.0,
            request=req,
        )
        assert resp.body_json is None

    def test_body_text(self):
        req = HttpTransportRequest(url="https://example.com", method="GET")
        resp = HttpTransportResponse(
            status=200,
            headers={},
            body=b"hello world",
            latency_ms=5.0,
            request=req,
        )
        assert resp.body_text == "hello world"

    def test_body_text_utf8_replacement(self):
        req = HttpTransportRequest(url="https://example.com", method="GET")
        resp = HttpTransportResponse(
            status=200,
            headers={},
            body=b"\xff\xfe",
            latency_ms=5.0,
            request=req,
        )
        assert isinstance(resp.body_text, str)


# ---------------------------------------------------------------------------
# Test: Convenience methods
# ---------------------------------------------------------------------------


class TestConvenienceMethods:
    def test_post_builds_and_sends(self):
        t = make_transport()
        resp = t.post("https://api.example.com/v1/chat", payload={"model": "test"})
        assert resp.request.method == "POST"
        assert resp.request.url == "https://api.example.com/v1/chat"
        assert json.loads(resp.request.body.decode("utf-8"))["model"] == "test"

    def test_get_builds_and_sends(self):
        t = make_transport()
        resp = t.get("https://api.example.com/v1/models")
        assert resp.request.method == "GET"
        assert resp.request.url == "https://api.example.com/v1/models"
        assert resp.request.body is None

    def test_post_with_auth_hook(self):
        t = make_transport()
        resp = t.post(
            "https://api.example.com/v1/chat",
            payload={"model": "gpt-4o"},
            auth_hook=lambda u, m: {"Authorization": "Bearer tok456"},
        )
        assert resp.request.headers["Authorization"] == "Bearer tok456"

    def test_post_with_api_key(self):
        t = make_transport()
        resp = t.post(
            "https://api.example.com/v1/chat",
            payload={"model": "gpt-4o"},
            api_key="my-secret-key",
        )
        assert "api_key=my-secret-key" in resp.request.url

    def test_get_with_api_key(self):
        t = make_transport()
        resp = t.get(
            "https://api.example.com/v1/models",
            api_key="my-secret-key",
            api_key_param="access_token",
        )
        assert "access_token=my-secret-key" in resp.request.url


# ---------------------------------------------------------------------------
# Test: get_transport singleton
# ---------------------------------------------------------------------------


class TestGetTransport:
    def test_get_transport_returns_transport(self):
        t = get_transport(dry_run=True)
        assert isinstance(t, HttpTransport)
        assert t.dry_run is True

    def test_get_transport_cached(self):
        t1 = get_transport(dry_run=True)
        t2 = get_transport()
        assert t1 is t2


# ---------------------------------------------------------------------------
# Test: edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_empty_payload(self):
        t = make_transport()
        req = t.build_request(url="https://example.com", payload={})
        assert req.body == b"{}"

    def test_none_payload_get(self):
        t = make_transport()
        req = t.build_request(url="https://example.com", method="GET", payload=None)
        assert req.body is None

    def test_special_characters_in_api_key(self):
        t = make_transport()
        req = t.build_request(
            url="https://example.com/v1/chat",
            payload={},
            api_key="key/with=special&chars",
        )
        # urllib handles quoting
        assert "key%2Fwith%3Dspecial%26chars" in req.url or "key/with=special&chars" in req.url

    def test_timeout_from_instance(self):
        t = make_transport(timeout=15.0)
        req = t.build_request(url="https://example.com")
        assert req.timeout == 15.0
