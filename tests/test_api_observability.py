"""
Tests for api_observability — structured event logging, request-id propagation,
and in-memory rate limiting.

Run with:
    PYTHONPATH=src pytest tests/test_api_observability.py -v
"""

from __future__ import annotations

import json
import logging
import time
from io import StringIO

import pytest

from src.api_observability import (
    ApiEvent,
    RateLimiter,
    StructuredLogger,
)

# ---------------------------------------------------------------------------
# Starlette availability check
# ---------------------------------------------------------------------------

try:
    from src.api_observability import (
        RequestIdMiddleware,
        RateLimitMiddleware,
        observability_middleware,
    )
    _STARLETTE_AVAILABLE = RequestIdMiddleware is not None
except ImportError:
    _STARLETTE_AVAILABLE = False


# ---------------------------------------------------------------------------
# ApiEvent dataclass
# ---------------------------------------------------------------------------

class TestApiEventSchema:
    def test_to_dict_contains_all_fields(self):
        ev = ApiEvent(
            timestamp="2026-03-28T12:00:00.000000Z",
            request_id="req-001",
            event="request_start",
            method="POST",
            path="/reason",
            status_code=None,
            client_ip="192.168.1.1",
            api_key_prefix="ortus-op",
            role="operator",
            endpoint="/reason",
            duration_ms=None,
            error="",
            rate_limited=False,
        )
        d = ev.to_dict()
        assert d["request_id"] == "req-001"
        assert d["event"] == "request_start"
        assert d["rate_limited"] is False
        assert d["status_code"] is None

    def test_to_dict_is_json_serializable(self):
        ev = ApiEvent(
            timestamp="2026-03-28T12:00:00.000000Z",
            request_id="req-002",
            event="request_end",
            method="GET",
            path="/health",
            status_code=200,
            client_ip="10.0.0.1",
            api_key_prefix="ortus-rv",
            role="reviewer",
            endpoint="/health",
            duration_ms=4.5,
            error="",
            rate_limited=False,
        )
        s = json.dumps(ev.to_dict())
        assert "request_end" in s


# ---------------------------------------------------------------------------
# StructuredLogger
# ---------------------------------------------------------------------------

class TestStructuredLogger:
    def _caplog(self, logger_name: str) -> StringIO:
        sio = StringIO()
        log = logging.getLogger(logger_name)
        log.handlers.clear()
        handler = logging.StreamHandler(sio)
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
        return sio

    def test_event_emits_json_line(self):
        out = self._caplog("ortus.test1")
        logger = StructuredLogger("ortus.test1")
        ev = ApiEvent(
            timestamp="2026-03-28T12:00:00.000000Z",
            request_id="req-003",
            event="request_start",
            method="POST",
            path="/reason",
        )
        logger.event(ev)
        line = out.getvalue().strip()
        d = json.loads(line)
        assert d["request_id"] == "req-003"
        assert d["event"] == "request_start"

    def test_request_start_returns_event(self):
        out = self._caplog("ortus.test2")
        logger = StructuredLogger("ortus.test2")
        ev = logger.request_start(
            request_id="req-004",
            method="POST",
            path="/review",
            client_ip="1.2.3.4",
            api_key_prefix="ortus-rv",
            role="reviewer",
            endpoint="/review",
        )
        assert ev.event == "request_start"
        assert ev.request_id == "req-004"
        line = out.getvalue().strip()
        assert "request_start" in line

    def test_request_end_mutates_and_emits(self):
        out = self._caplog("ortus.test3")
        logger = StructuredLogger("ortus.test3")
        ev = logger.request_start(request_id="req-005", method="GET", path="/scopes")
        time.sleep(0.01)
        logger.request_end(ev, status_code=200, duration_ms=12.3)
        lines = out.getvalue().strip().splitlines()
        assert len(lines) == 2
        d = json.loads(lines[1])
        assert d["event"] == "request_end"
        assert d["status_code"] == 200
        assert d["duration_ms"] == pytest.approx(12.3, rel=10)

    def test_rate_limited_emits_correct_event(self):
        out = self._caplog("ortus.test4")
        logger = StructuredLogger("ortus.test4")
        ev = ApiEvent(
            timestamp=logger._iso(),
            request_id="req-006",
            event="rate_limited",
            method="POST",
            path="/reason",
            api_key_prefix="ortus-op",
            endpoint="/reason",
        )
        logger.rate_limited(ev, retry_after=30)
        line = out.getvalue().strip()
        d = json.loads(line)
        assert d["event"] == "rate_limited"
        assert d["rate_limited"] is True
        assert "retry_after=30" in d["error"]


# ---------------------------------------------------------------------------
# RateLimiter
# ---------------------------------------------------------------------------

class TestRateLimiterConstruction:
    def test_default_limit_from_constant(self):
        limiter = RateLimiter()
        assert limiter.limit == 60
        assert limiter.window_s == 60

    def test_custom_limit_and_window(self):
        limiter = RateLimiter(requests=10, window_s=30)
        assert limiter.limit == 10
        assert limiter.window_s == 30

    def test_clear_resets_state(self):
        limiter = RateLimiter(requests=2, window_s=60)
        allowed, _ = limiter.check("key00001", "/reason")
        assert allowed is True
        limiter.clear()
        allowed, _ = limiter.check("key00001", "/reason")
        assert allowed is True


class TestRateLimiterAllow:
    def test_first_request_allowed(self):
        limiter = RateLimiter(requests=5, window_s=60)
        allowed, retry_after = limiter.check("key00001", "/reason")
        assert allowed is True
        assert retry_after == 0

    def test_allows_up_to_limit(self):
        limiter = RateLimiter(requests=3, window_s=60)
        for i in range(3):
            allowed, _ = limiter.check("key00002", "/reason")
            assert allowed is True, f"request {i+1} should be allowed"

    def test_blocks_once_limit_exceeded(self):
        limiter = RateLimiter(requests=2, window_s=60)
        limiter.check("key00003", "/reason")
        limiter.check("key00003", "/reason")
        allowed, retry_after = limiter.check("key00003", "/reason")
        assert allowed is False
        assert retry_after >= 1

    def test_different_endpoints_independent(self):
        limiter = RateLimiter(requests=1, window_s=60)
        limiter.check("key00004", "/reason")
        allowed, _ = limiter.check("key00004", "/review")
        assert allowed is True

    def test_different_keys_independent(self):
        limiter = RateLimiter(requests=1, window_s=60)
        limiter.check("key00005", "/reason")
        allowed, _ = limiter.check("key00006", "/reason")
        assert allowed is True


class TestRateLimiterWindowRefill:
    def test_state_clears_after_window(self):
        limiter = RateLimiter(requests=2, window_s=1)
        limiter.check("key00007", "/reason")
        limiter.check("key00007", "/reason")
        allowed, _ = limiter.check("key00007", "/reason")
        assert allowed is False
        time.sleep(1.1)
        allowed, _ = limiter.check("key00007", "/reason")
        assert allowed is True

    def test_get_state_returns_none_for_unknown(self):
        limiter = RateLimiter()
        assert limiter.get_state("nonsense", "/reason") is None

    def test_get_state_returns_state_after_check(self):
        limiter = RateLimiter(requests=5, window_s=60)
        limiter.check("key00008", "/reason")
        state = limiter.get_state("key00008", "/reason")
        assert state is not None
        assert state.count == 1


class TestRateLimiterRetryAfter:
    def test_retry_after_is_positive_integer(self):
        limiter = RateLimiter(requests=1, window_s=60)
        limiter.check("key00009", "/reason")
        _, retry_after = limiter.check("key00009", "/reason")
        assert isinstance(retry_after, int)
        assert retry_after >= 1

    def test_retry_after_with_short_window(self):
        limiter = RateLimiter(requests=1, window_s=2)
        limiter.check("key00010", "/reason")
        _, retry_after = limiter.check("key00010", "/reason")
        assert 1 <= retry_after <= 3


# ---------------------------------------------------------------------------
# RequestIdMiddleware — skipped when Starlette is unavailable
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _STARLETTE_AVAILABLE, reason="starlette not installed")
class TestRequestIdMiddleware:
    def _make_scope(self, method="GET", path="/health", headers=None):
        h = [(k.lower().encode(), v.encode()) for k, v in (headers or [])]
        return {
            "type": "http",
            "method": method,
            "path": path,
            "headers": h,
            "client": ("127.0.0.1", 8000),
            "state": {},
        }

    @pytest.mark.anyio
    async def test_generates_uuid_when_header_absent(self):
        from src.api_observability import RequestIdMiddleware as RMW
        inner_called = {}

        async def inner(inner_scope, receive, send):
            inner_called["request_id"] = inner_scope["state"].get("request_id")

        mw = RMW(inner)
        scope = self._make_scope()
        await mw(scope, None, lambda m: None)
        assert inner_called["request_id"] is not None
        assert len(inner_called["request_id"]) == 36

    @pytest.mark.anyio
    async def test_uses_existing_header(self):
        from src.api_observability import RequestIdMiddleware as RMW
        inner_called = {}

        async def inner(inner_scope, receive, send):
            inner_called["request_id"] = inner_scope["state"].get("request_id")

        mw = RMW(inner)
        scope = self._make_scope(headers=[("X-Request-ID", "my-fixed-id-123")])
        await mw(scope, None, lambda m: None)
        assert inner_called["request_id"] == "my-fixed-id-123"

    @pytest.mark.anyio
    async def test_non_http_passthrough(self):
        from src.api_observability import RequestIdMiddleware as RMW
        invoked = False

        async def inner(scope, receive, send):
            nonlocal invoked
            invoked = True

        mw = RMW(inner)
        scope = {"type": "websocket", "path": "/ws", "headers": [], "client": None}
        await mw(scope, None, lambda m: None)
        assert invoked is True


# ---------------------------------------------------------------------------
# RateLimitMiddleware — skipped when Starlette is unavailable
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _STARLETTE_AVAILABLE, reason="starlette not installed")
class TestRateLimitMiddlewareAsgi:
    def _make_scope(self, method="GET", path="/health", api_key=None):
        headers = []
        if api_key:
            headers.append(("ORTUS_API_KEY", api_key))
        return {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
            "client": ("127.0.0.1", 8000),
            "state": {"request_id": "test-req-id"},
        }

    @pytest.fixture
    def limiter(self):
        return RateLimiter(requests=2, window_s=60)

    @pytest.mark.anyio
    async def test_public_path_bypasses(self, limiter):
        from src.api_observability import RateLimitMiddleware as RLM
        invoked = False

        async def inner(scope, receive, send):
            nonlocal invoked
            invoked = True

        mw = RLM(inner, limiter)
        scope = self._make_scope(path="/health")
        await mw(scope, None, lambda m: None)
        assert invoked is True

    @pytest.mark.anyio
    async def test_no_api_key_bypasses(self, limiter):
        from src.api_observability import RateLimitMiddleware as RLM
        invoked = False

        async def inner(scope, receive, send):
            nonlocal invoked
            invoked = True

        mw = RLM(inner, limiter)
        scope = self._make_scope(path="/reason")
        await mw(scope, None, lambda m: None)
        assert invoked is True

    @pytest.mark.anyio
    async def test_allowed_request_passes_through(self, limiter):
        from src.api_observability import RateLimitMiddleware as RLM
        invoked = False

        async def inner(scope, receive, send):
            nonlocal invoked
            invoked = True

        mw = RLM(inner, limiter)
        scope = self._make_scope(path="/reason", api_key="ortus-operator-key-001")
        await mw(scope, None, lambda m: None)
        assert invoked is True

    @pytest.mark.anyio
    async def test_rate_limited_returns_429(self):
        from src.api_observability import RateLimitMiddleware as RLM
        invoked = 0

        async def inner(scope, receive, send):
            nonlocal invoked
            invoked += 1

        mw = RLM(inner, RateLimiter(requests=2, window_s=60))

        for _ in range(2):
            await mw(
                self._make_scope(path="/reason", api_key="ortus-op-key-002"),
                None, lambda m: None,
            )
        assert invoked == 2

        messages = []

        async def send(msg):
            messages.append(msg)

        await mw(
            self._make_scope(path="/reason", api_key="ortus-op-key-002"),
            None, send,
        )
        assert messages[0]["status"] == 429

    @pytest.mark.anyio
    async def test_retry_after_header_present(self):
        from src.api_observability import RateLimitMiddleware as RLM
        invoked = False

        async def inner(scope, receive, send):
            nonlocal invoked
            invoked = True

        mw = RLM(inner, RateLimiter(requests=1, window_s=60))

        await mw(self._make_scope(path="/review", api_key="ortus-rv-key-003"), None, lambda m: None)
        messages = []

        async def send(msg):
            messages.append(msg)

        await mw(self._make_scope(path="/review", api_key="ortus-rv-key-003"), None, send)
        start_msg = messages[0]
        headers_dict = dict(start_msg.get("headers", []))
        assert b"retry-after" in headers_dict

    @pytest.mark.anyio
    async def test_different_endpoint_resets_count(self):
        from src.api_observability import RateLimitMiddleware as RLM
        limiter = RateLimiter(requests=1, window_s=60)
        inner_call_count = 0

        async def inner(scope, receive, send):
            nonlocal inner_call_count
            inner_call_count += 1

        mw = RLM(inner, limiter)

        await mw(self._make_scope(path="/reason", api_key="ortus-op-key-004"), None, lambda m: None)
        await mw(self._make_scope(path="/review", api_key="ortus-op-key-004"), None, lambda m: None)
        assert inner_call_count == 2


# ---------------------------------------------------------------------------
# observability_middleware integration — skipped when Starlette is unavailable
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _STARLETTE_AVAILABLE, reason="starlette not installed")
class TestObservabilityMiddlewareComposition:
    @pytest.mark.anyio
    async def test_composed_middleware_runs(self):
        from src.api_observability import observability_middleware
        results = {}

        async def inner(scope, receive, send):
            results["request_id"] = scope["state"].get("request_id")
            results["path"] = scope.get("path")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b'{"ok":true}'})

        limiter = RateLimiter(requests=10, window_s=60)
        composed = observability_middleware(inner, limiter=limiter)

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/reason",
            "headers": [(b"ortus_api_key", b"ortus-operator-key-001")],
            "client": ("127.0.0.1", 9000),
            "state": {},
        }
        async def noop_send(m):
            pass

        await composed(scope, None, noop_send)

        assert results.get("request_id") is not None
        assert results["path"] == "/reason"
