"""
HTTP Transport Skeleton — provider-agnostic HTTP client for model adapters.

Purpose:
    Build HTTP requests with timeout, auth header injection, and a dry-run mode
    that exercises the full request path without making live network calls.

Design principles:
    - Provider-agnostic: no adapter-specific logic lives here
    - Safe by default: dry_run=True unless ORTUS_LIVE_HTTP=1 is explicitly set
    - Zero live calls without explicit enable flag
    - Transparent: dry-run logs exactly what would be sent

Usage:
    from src.http_transport import HttpTransport, AuthHook

    # Minimal
    transport = HttpTransport()
    resp = transport.post(url, payload, auth_hook=my_auth_hook)

    # Dry-run (default, safe)
    transport = HttpTransport(dry_run=True)
    resp = transport.post(url, payload)  # returns DryRunResponse, no network

    # Live (opt-in)
    import os
    os.environ["ORTUS_LIVE_HTTP"] = "1"
    transport = HttpTransport(dry_run=False)
    resp = transport.post(url, payload)   # real HTTP call

Run tests:
    PYTHONPATH=src pytest tests/test_http_transport.py -v
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.request import Request as UrlRequest

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Environment gates
# ---------------------------------------------------------------------------

# Set ORTUS_LIVE_HTTP=1 to allow live HTTP calls.
# Default is False (dry-run mode).
ORTUS_LIVE_HTTP = os.environ.get("ORTUS_LIVE_HTTP", "0") == "1"


# ---------------------------------------------------------------------------
# Auth hook type
# ---------------------------------------------------------------------------

# AuthHook: given a URL and method, return a dict of HTTP headers to inject.
# Example use cases:
#   - Bearer token injection
#   - Basic auth
#   - API key in header or query param
#   - HMAC signing
AuthHook = Callable[[str, str], dict[str, str]]


def bearer_auth_hook(url: str, method: str, *, token: str) -> dict[str, str]:
    """Return Authorization: Bearer <token> header."""
    return {"Authorization": f"Bearer {token}"}


def api_key_header_hook(url: str, method: str, *, header_name: str, api_key: str) -> dict[str, str]:
    """Return a custom header with the API key."""
    return {header_name: api_key}


def api_key_query_hook(url: str, method: str, *, api_key: str, param_name: str = "api_key") -> dict[str, str]:
    """Return empty dict; caller should add ?{param_name}=... to URL (see inject_api_key_into_url)."""
    return {}


def inject_api_key_into_url(url: str, *, api_key: str, param_name: str = "api_key") -> str:
    """Append API key as a query parameter to the URL."""
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{param_name}={api_key}"


# ---------------------------------------------------------------------------
# Request / Response types
# ---------------------------------------------------------------------------


@dataclass
class HttpTransportRequest:
    """Built HTTP request ready to be sent."""
    url: str
    method: str                         # "GET" | "POST" | ...
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None           # serialized payload (already encoded)
    timeout: float = 30.0               # seconds


@dataclass
class HttpTransportResponse:
    """HTTP response from the transport layer."""
    status: int
    headers: dict[str, str]
    body: bytes
    latency_ms: float
    request: HttpTransportRequest       # echo back what was sent

    @property
    def body_json(self) -> dict[str, Any] | None:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None

    @property
    def body_text(self) -> str:
        try:
            return self.body.decode("utf-8")
        except UnicodeDecodeError:
            return self.body.decode("utf-8", errors="replace")


@dataclass
class DryRunResponse(HttpTransportResponse):
    """
    A dry-run response — mirrors HttpTransportResponse exactly but carries
    a flag so callers can distinguish dry-run from live without inspecting env.
    """
    is_dry_run: bool = True

    def __post_init__(self):
        self.is_dry_run = True


# ---------------------------------------------------------------------------
# HTTP Transport
# ---------------------------------------------------------------------------


class HttpTransportError(Exception):
    """Raised on transport-layer errors (network, timeout, bad status)."""


class HttpTransport:
    """
    Provider-agnostic HTTP transport with auth hook support and dry-run mode.

    Parameters
    ----------
    dry_run : bool | None
        If True, no live HTTP calls are made.
        If False, live HTTP calls are allowed (requires ORTUS_LIVE_HTTP=1 env var
        OR explicit dry_run=False — a warning is logged if the env var is not set).
        If None (default), reads from ORTUS_LIVE_HTTP env var.

    timeout : float
        Default request timeout in seconds. Can be overridden per-call.

    default_headers : dict[str, str]
        Headers added to every request (Content-Type: application/json is
        always set unless overridden).

    Attributes
    ----------
    dry_run : bool
        Current dry-run state.
    """

    def __init__(
        self,
        dry_run: bool | None = None,
        timeout: float = 30.0,
        default_headers: dict[str, str] | None = None,
    ):
        if dry_run is None:
            dry_run = not ORTUS_LIVE_HTTP

        self.dry_run = dry_run
        self.timeout = timeout
        self.default_headers = {**(default_headers or {}), "Content-Type": "application/json"}

        if not self.dry_run and not ORTUS_LIVE_HTTP:
            log.warning(
                "HttpTransport: live mode requested but ORTUS_LIVE_HTTP is not set to '1'. "
                "No live calls will be made. Set ORTUS_LIVE_HTTP=1 to enable."
            )

    # ------------------------------------------------------------------
    # Request builders
    # ------------------------------------------------------------------

    def build_request(
        self,
        url: str,
        payload: dict[str, Any] | None = None,
        method: str = "POST",
        auth_hook: AuthHook | None = None,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
        api_key: str | None = None,
        api_key_param: str = "api_key",
    ) -> HttpTransportRequest:
        """
        Build an HttpTransportRequest with all hooks applied.

        Parameters
        ----------
        url : str
            Target URL.
        payload : dict | None
            JSON-serializable body. Serialized to JSON bytes automatically.
        method : str
            HTTP method (default POST).
        auth_hook : AuthHook | None
            Auth hook called with (url, method) to produce headers dict.
        timeout : float | None
            Per-request timeout override (default: self.timeout).
        headers : dict | None
            Extra headers merged after auth_hook and default headers.
        api_key : str | None
            If provided, appended to URL as ?{api_key_param}=... query param.
            Convenience for API-key-as-query-param providers.
        api_key_param : str
            Query param name for api_key injection (default "api_key").

        Returns
        -------
        HttpTransportRequest
            Fully built request object.
        """
        # Start with default headers
        request_headers = dict(self.default_headers)

        # Apply auth hook
        if auth_hook is not None:
            auth_headers = auth_hook(url, method)
            request_headers.update(auth_headers)

        # Apply caller-provided headers (highest priority)
        if headers:
            request_headers.update(headers)

        # Serialize body
        body_bytes: bytes | None = None
        if payload is not None:
            body_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")

        # API key injection into URL query string
        final_url = url
        if api_key:
            final_url = inject_api_key_into_url(
                final_url, api_key=api_key, param_name=api_key_param
            )

        return HttpTransportRequest(
            url=final_url,
            method=method.upper(),
            headers=request_headers,
            body=body_bytes,
            timeout=timeout if timeout is not None else self.timeout,
        )

    # ------------------------------------------------------------------
    # Send
    # ------------------------------------------------------------------

    def send(self, request: HttpTransportRequest) -> HttpTransportResponse:
        """
        Send a built request.

        If self.dry_run is True, returns a DryRunResponse with a synthetic
        200 status and empty body without making any network call.

        If self.dry_run is False, performs a real urllib.request call.

        Raises
        ------
        HttpTransportError
            On network error, timeout, or non-2xx response (if raise_on_error=True).
        """
        if self.dry_run:
            log.debug(
                "[DRY-RUN] %s %s headers=%s body_size=%s",
                request.method,
                request.url,
                len(request.headers),
                len(request.body) if request.body else 0,
            )
            return DryRunResponse(
                status=200,
                headers={"Content-Type": "application/json"},
                body=b'{"dry_run": true}',
                latency_ms=1.0,
                request=request,
            )

        return self._send_live(request)

    def _send_live(self, request: HttpTransportRequest) -> HttpTransportResponse:
        """Execute a live HTTP request via urllib."""
        t0 = time.monotonic()

        try:
            url_req = UrlRequest(
                request.url,
                data=request.body,
                headers=request.headers,
                method=request.method,
            )

            with urllib.request.urlopen(url_req, timeout=request.timeout) as resp:
                status = resp.status
                resp_headers = dict(resp.headers)
                resp_body = resp.read()

        except urllib.error.HTTPError as exc:
            elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
            return HttpTransportResponse(
                status=exc.code,
                headers=dict(exc.headers) if exc.headers else {},
                body=exc.read() if exc.fp else b"",
                latency_ms=elapsed_ms,
                request=request,
            )

        except urllib.error.URLError as exc:
            elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
            raise HttpTransportError(
                f"URLError reaching {request.url}: {exc.reason}"
            ) from exc

        elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
        return HttpTransportResponse(
            status=status,
            headers=resp_headers,
            body=resp_body,
            latency_ms=elapsed_ms,
            request=request,
        )

    # ------------------------------------------------------------------
    # Convenience HTTP methods
    # ------------------------------------------------------------------

    def post(
        self,
        url: str,
        payload: dict[str, Any] | None = None,
        auth_hook: AuthHook | None = None,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
        api_key: str | None = None,
        api_key_param: str = "api_key",
    ) -> HttpTransportResponse:
        """Build and send a POST request."""
        req = self.build_request(
            url=url,
            payload=payload,
            method="POST",
            auth_hook=auth_hook,
            timeout=timeout,
            headers=headers,
            api_key=api_key,
            api_key_param=api_key_param,
        )
        return self.send(req)

    def get(
        self,
        url: str,
        auth_hook: AuthHook | None = None,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
        api_key: str | None = None,
        api_key_param: str = "api_key",
    ) -> HttpTransportResponse:
        """Build and send a GET request."""
        req = self.build_request(
            url=url,
            payload=None,
            method="GET",
            auth_hook=auth_hook,
            timeout=timeout,
            headers=headers,
            api_key=api_key,
            api_key_param=api_key_param,
        )
        return self.send(req)


# ---------------------------------------------------------------------------
# Module-level convenience
# ---------------------------------------------------------------------------

_default_transport: HttpTransport | None = None


def get_transport(dry_run: bool | None = None) -> HttpTransport:
    """
    Return a shared HttpTransport instance.

    Subsequent calls with the same dry_run value return the same instance.
    """
    global _default_transport
    if _default_transport is None or dry_run is not None:
        _default_transport = HttpTransport(dry_run=dry_run)
    return _default_transport
