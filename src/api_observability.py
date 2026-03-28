"""
API Observability — Structured event logging, request-id propagation,
and in-memory rate-limiting middleware for ORTUS api_server.

Components
----------
- RequestIdMiddleware  : extracts or generates X-Request-ID, writes to response header
- StructuredLogger    : emits one JSON log line per event with a fixed schema
- RateLimiter         : in-memory token-bucket per API key + endpoint
- observability_middleware : ASGI middleware composing all three

Run with ORTUS_RATE_LIMIT_REQUESTS and ORTUS_RATE_LIMIT_WINDOW to configure
the default limit (requests per window).  Defaults: 60 req / 60 s.

Abort (429) with Retry-After header when limit is exceeded.

Usage in api_server.py::

    from api_observability import observability_middleware

    app = FastAPI(...)
    app.add_middleware(observability_middleware)
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

# ---------------------------------------------------------------------------
# Starlette / ASGI types (optional)
# ---------------------------------------------------------------------------

try:
    from starlette.datastructures import Headers
    from starlette.types import ASGIApp, Receive, Scope, Send
    _STARLETTE = True
except ImportError:  # pragma: no cover
    _STARLETTE = False
    ASGIApp = None  # type: ignore[assignment, misc]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LOGGER_NAME = "ortus.observability"
_DEFAULT_REQUESTS = 60
_DEFAULT_WINDOW_S = 60

# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class RateLimitConfig:
    """Rate-limit configuration for one endpoint bucket."""
    requests: int = _DEFAULT_REQUESTS
    window_s: int = _DEFAULT_WINDOW_S


@dataclass
class RateLimitState:
    """Token-bucket state for one (key, endpoint) bucket."""
    tokens: float
    last_refill: float
    count: int  # requests in current window


@dataclass
class ApiEvent:
    """
    Structured event schema for one API transaction.

    Fields
    ------
    timestamp      : ISO-8601 wall-clock time
    request_id     : global request id (X-Request-ID header or generated)
    event          : event name (e.g. request_start, rate_limited, request_end)
    method         : HTTP method
    path           : URL path
    status_code    : HTTP status code (null before response is sent)
    client_ip      : originating IP (from ASGI scope)
    api_key_prefix : first 8 chars of API key (null if unauthenticated)
    role           : caller role if authenticated
    endpoint       : matched route name or path
    duration_ms    : elapsed wall-clock time (null until request_end)
    error          : error message if any
    rate_limited   : whether the request was rate-limited
    """
    timestamp: str
    request_id: str
    event: str
    method: str = ""
    path: str = ""
    status_code: int | None = None
    client_ip: str = ""
    api_key_prefix: str = ""
    role: str = ""
    endpoint: str = ""
    duration_ms: float | None = None
    error: str = ""
    rate_limited: bool = False

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "request_id": self.request_id,
            "event": self.event,
            "method": self.method,
            "path": self.path,
            "status_code": self.status_code,
            "client_ip": self.client_ip,
            "api_key_prefix": self.api_key_prefix,
            "role": self.role,
            "endpoint": self.endpoint,
            "duration_ms": self.duration_ms,
            "error": self.error,
            "rate_limited": self.rate_limited,
        }


# ---------------------------------------------------------------------------
# StructuredLogger
# ---------------------------------------------------------------------------

class StructuredLogger:
    """
    JSON logger with a fixed ApiEvent schema.

    Emits one JSON line per event so logs are trivially parseable and
    pipeline-friendly (jq, Splunk, Datadog, etc.).
    """

    def __init__(self, name: str = _LOGGER_NAME):
        self._log = logging.getLogger(name)
        # Avoid propagating to root handler (JSON on stdout/stderr is cleaner)
        self._log.propagate = False
        if not self._log.handlers:
            _handler = logging.StreamHandler()
            _handler.setFormatter(logging.Formatter("%(message)s"))
            self._log.addHandler(_handler)
        self._log.setLevel(logging.INFO)

    def _iso(self) -> str:
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + ".000Z"

    def event(self, ev: ApiEvent) -> None:
        import json
        self._log.info(json.dumps(ev.to_dict()))

    def request_start(self, **kwargs) -> ApiEvent:
        ev = ApiEvent(timestamp=self._iso(), event="request_start", **kwargs)
        self.event(ev)
        return ev

    def request_end(self, ev: ApiEvent, status_code: int, duration_ms: float, error: str = "") -> None:
        ev.status_code = status_code
        ev.duration_ms = duration_ms
        ev.error = error
        ev.event = "request_end"
        self.event(ev)

    def rate_limited(self, ev: ApiEvent, retry_after: int) -> None:
        ev.rate_limited = True
        ev.status_code = 429
        ev.event = "rate_limited"
        ev.error = f"rate limit exceeded, retry_after={retry_after}s"
        self.event(ev)


# ---------------------------------------------------------------------------
# RateLimiter
# ---------------------------------------------------------------------------

class RateLimiter:
    """
    In-memory token-bucket rate limiter scoped to (api_key, endpoint).

    Uses a fixed window (sliding window approximation) — each window is
    refilled entirely at the start of the window period.

    Thread-safe for single-process use (FastAPI/uvicorn workers each
    maintain their own instance; use a shared Redis backend for
    multi-process deployments).

    Usage::

        limiter = RateLimiter()
        allowed, retry_after = limiter.check("key-001", "/reason")
        if not allowed:
            raise HTTPException(429, headers={"Retry-After": str(retry_after)})
    """

    def __init__(
        self,
        requests: int | None = None,
        window_s: int | None = None,
    ) -> None:
        self._limit = requests if requests is not None else int(
            os.environ.get("ORTUS_RATE_LIMIT_REQUESTS", _DEFAULT_REQUESTS)
        )
        self._window = window_s if window_s is not None else int(
            os.environ.get("ORTUS_RATE_LIMIT_WINDOW", _DEFAULT_WINDOW_S)
        )
        # (api_key_prefix, endpoint) -> RateLimitState
        self._state: dict[tuple[str, str], RateLimitState] = {}
        self._lock = __import__("threading").Lock()

    def _now(self) -> float:
        return time.time()

    def _bucket_key(self, api_key_prefix: str, endpoint: str) -> tuple[str, str]:
        return (api_key_prefix, endpoint)

    def check(
        self,
        api_key_prefix: str,
        endpoint: str,
    ) -> tuple[bool, int]:
        """
        Check whether a request is within rate limits.

        Parameters
        ----------
        api_key_prefix : first 8 chars of the caller's API key
        endpoint       : route path (e.g. "/reason")

        Returns
        -------
        (allowed: bool, retry_after: int)
            allowed      — True if the request may proceed
            retry_after  — seconds the caller should wait (meaningful only when allowed=False)
        """
        k = self._bucket_key(api_key_prefix, endpoint)
        now = self._now()

        with self._lock:
            state = self._state.get(k)
            if state is None:
                state = RateLimitState(
                    tokens=float(self._limit),
                    last_refill=now,
                    count=0,
                )
                self._state[k] = state

            # Refill if window has rolled over
            elapsed = now - state.last_refill
            if elapsed >= self._window:
                state.tokens = float(self._limit)
                state.last_refill = now
                state.count = 0
                elapsed = 0.0

            if state.count < int(state.tokens):
                state.count += 1
                return True, 0

            # Exhausted — compute how long until the window refills
            retry_after = int(self._window - elapsed) + 1
            return False, max(1, retry_after)

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def window_s(self) -> int:
        return self._window

    def clear(self) -> None:
        """Clear all rate-limit state. Intended for testing."""
        with self._lock:
            self._state.clear()

    def get_state(self, api_key_prefix: str, endpoint: str) -> RateLimitState | None:
        """Return current state for a bucket. Intended for testing / introspection."""
        return self._state.get(self._bucket_key(api_key_prefix, endpoint))


# ---------------------------------------------------------------------------
# Singleton logger (module-level convenience)
# ---------------------------------------------------------------------------

_event_logger = StructuredLogger()


# ---------------------------------------------------------------------------
# ASGI Middleware (only when Starlette is available)
# ---------------------------------------------------------------------------

if _STARLETTE:

    class RequestIdMiddleware:
        """
        ASGI middleware that extracts or generates X-Request-ID and
        propagates it through the request lifecycle.

        - On incoming request: reads X-Request-ID header (case-insensitive);
          if absent, generates a new UUID4 and sets it on the response.
        - Stores request_id in scope["state"]["request_id"] for downstream use.
        """

        def __init__(self, app: ASGIApp):
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return

            headers = Headers(scope=scope)
            raw_id = headers.get("x-request-id", "").strip()
            request_id = raw_id if raw_id else str(uuid.uuid4())
            if "state" not in scope:
                scope["state"] = {}
            scope["state"]["request_id"] = request_id

            async def wrapped_send(message: dict) -> None:
                if message["type"] == "http.response.start":
                    message.setdefault("headers", [])
                    existing = dict(headers).get("x-request-id", b"").decode()
                    if not existing:
                        message["headers"].append((b"x-request-id", request_id.encode()))
                await send(message)

            await self.app(scope, receive, wrapped_send)

    # ---------------------------------------------------------------------------

    class RateLimitMiddleware:
        """
        ASGI middleware that enforces per-(API key, endpoint) rate limits
        in-memory using the RateLimiter class.

        Skips rate-limiting when:
        - No API key is present (unauthenticated; gate handles that concern)
        - The path is a public health/status probe

        On 429: sends a bare HTTP response with Retry-After header and
        emits a structured rate_limited event.
        """

        # Paths that bypass rate limiting
        _PUBLIC_PATHS = frozenset({"/health", "/gate/status", "/docs", "/openapi.json", "/"})

        def __init__(self, app: ASGIApp, limiter: RateLimiter | None = None):
            self.app = app
            self.limiter = limiter if limiter is not None else RateLimiter()

        def _api_key_prefix(self, scope: Scope) -> str:
            """Extract first 8 chars of API key from ORTUS_API_KEY header."""
            headers = Headers(scope=scope)
            raw = headers.get("ortus_api_key", "")
            return raw[:8]

        def _is_public(self, path: str) -> bool:
            return path in self._PUBLIC_PATHS

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return

            path = scope.get("path", "")
            if self._is_public(path):
                await self.app(scope, receive, send)
                return

            api_key_prefix = self._api_key_prefix(scope)
            if not api_key_prefix:
                # No API key — let auth gate handle; don't rate-limit unauthenticated
                await self.app(scope, receive, send)
                return

            allowed, retry_after = self.limiter.check(api_key_prefix, path)

            if not allowed:
                event = ApiEvent(
                    timestamp=_event_logger._iso(),
                    request_id=scope.get("state", {}).get("request_id", ""),
                    event="rate_limited",
                    method=scope.get("method", ""),
                    path=path,
                    client_ip=scope.get("client", (None, None))[0] or "",
                    api_key_prefix=api_key_prefix,
                    endpoint=path,
                    status_code=429,
                    rate_limited=True,
                    error=f"rate limit exceeded, retry_after={retry_after}s",
                )
                _event_logger.rate_limited(event, retry_after)

                async def rate_limit_send(message: dict) -> None:
                    if message["type"] == "http.response.start":
                        message.setdefault("headers", [])
                        message["headers"].append(
                            (b"retry-after", str(retry_after).encode())
                        )
                        message["headers"].append(
                            (b"x-request-id", event.request_id.encode())
                        )
                        message["status"] = 429
                    await send(message)

                await rate_limit_send(
                    {"type": "http.response.start", "status": 429, "headers": []}
                )
                await rate_limit_send(
                    {
                        "type": "http.response.body",
                        "body": b'{"error":"rate_limit_exceeded","detail":"too many requests"}',
                    }
                )
                return

            await self.app(scope, receive, send)

    # ---------------------------------------------------------------------------

    def observability_middleware(
        app: ASGIApp,
        limiter: RateLimiter | None = None,
    ) -> ASGIApp:
        """
        Composes RequestIdMiddleware and RateLimitMiddleware into a single
        ASGI app, outermost (first in chain) being RequestIdMiddleware
        so request_id is available to all downstream middleware.

        Parameters
        ----------
        app     : the next ASGI app in the chain (typically the FastAPI app)
        limiter : optional RateLimiter instance (creates a default if None)

        Returns
        -------
        composed ASGI app

        Usage::

            from api_observability import observability_middleware, RateLimiter

            limiter = RateLimiter(requests=30, window_s=60)
            app.add_middleware(observability_middleware, limiter=limiter)
        """
        limiter = limiter if limiter is not None else RateLimiter()
        inner = RateLimitMiddleware(app, limiter)
        outer = RequestIdMiddleware(inner)
        return outer

else:
    # Starlette unavailable — no-op stub so the module still imports
    RequestIdMiddleware = None  # type: ignore[assignment, misc]
    RateLimitMiddleware = None  # type: ignore[assignment, misc]

    def observability_middleware(app, limiter=None):  # type: ignore
        return app
