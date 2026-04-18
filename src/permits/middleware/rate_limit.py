"""
In-memory token-bucket rate limiter for permit API endpoints.

Three module-level limiters are exposed:

* ``_write_limiter`` — per-(tenant, client_ip) bucket for state-changing
  POST paths (submissions, admin mutations).
* ``_read_limiter`` — per-(tenant, client_ip) bucket for GETs.
* ``_tenant_write_limiter`` — per-tenant ceiling that caps aggregate write
  volume across every IP hitting a single tenant, so a coordinated
  many-IP attack can't bypass the per-IP bucket.

Keys are compound ``f"{tenant}:{client_ip}"`` — an IP only ever shares a
bucket with itself within the same tenant. Missing values fall back to
``__anonymous__`` so the limiter still does useful work for un-IP'd
callers (tests, health checks).

Buckets are evicted after one hour of inactivity to keep memory bounded
when keying on IP. This is pilot-grade (process-local, no Redis); the
public surface (``is_allowed``, ``reset``) is shaped so a Redis-backed
store can drop in later without rewriting callers.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Optional

try:
    from fastapi import HTTPException
    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


_EVICTION_TTL_SECONDS = 3600.0
_ANONYMOUS = "__anonymous__"


# ---------------------------------------------------------------------------
# Trusted proxy registry
#
# When the service sits behind a reverse proxy, ``request.client.host`` is the
# proxy IP — keying the limiter on it collapses every downstream client into a
# single bucket. Registering the proxy as trusted tells the limiter to read
# the leftmost entry of ``X-Forwarded-For`` instead. Untrusted sources are
# never allowed to inject a forwarded IP: that would let a caller forge any
# bucket they want.
# ---------------------------------------------------------------------------

_TRUSTED_PROXIES: set[str] = set()


def set_trusted_proxies(proxies: set[str]) -> None:
    """Replace the trusted-proxy set for this process."""
    global _TRUSTED_PROXIES
    _TRUSTED_PROXIES = set(proxies) if proxies else set()


def reset_trusted_proxies() -> None:
    """Clear the trusted-proxy set — for test fixtures."""
    global _TRUSTED_PROXIES
    _TRUSTED_PROXIES = set()


def _resolve_client_ip(request) -> str:
    """Best-effort client IP, honoring X-Forwarded-For from trusted proxies only.

    If the direct peer is registered in ``_TRUSTED_PROXIES``, the leftmost
    (oldest, original-client) entry of ``X-Forwarded-For`` is used. Callers
    that are not trusted proxies always get their direct peer IP, so an
    attacker cannot forge a forwarded IP to escape rate limiting.
    """
    client = getattr(request, "client", None)
    direct_ip = None
    if client is not None and getattr(client, "host", None):
        direct_ip = client.host

    if direct_ip and direct_ip in _TRUSTED_PROXIES:
        headers = getattr(request, "headers", None)
        xff: Optional[str] = None
        if headers is not None and hasattr(headers, "get"):
            xff = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first

    return direct_ip or "unknown"


class RateLimiter:
    """Token-bucket rate limiter.

    Each key gets its own bucket that starts full (``max_tokens``) and
    refills at ``refill_per_second`` tokens/sec up to the max. ``is_allowed``
    atomically refills, checks for a token, and consumes one if present.
    """

    def __init__(self, max_tokens: int = 100, refill_per_second: float = 1.0) -> None:
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        if refill_per_second <= 0:
            raise ValueError("refill_per_second must be positive")
        self.max_tokens = float(max_tokens)
        self.refill_per_second = float(refill_per_second)
        self._buckets: dict[str, dict[str, float]] = {}
        self._lock = threading.Lock()

    def _evict_expired(self, now: float) -> None:
        """Drop buckets whose last_refill is older than the TTL."""
        cutoff = now - _EVICTION_TTL_SECONDS
        stale = [k for k, b in self._buckets.items() if b["last_refill"] < cutoff]
        for k in stale:
            del self._buckets[k]

    def is_allowed(self, key: str) -> bool:
        """Return True iff a token is available for ``key`` (and consume it)."""
        now = time.monotonic()
        with self._lock:
            self._evict_expired(now)

            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = {"tokens": self.max_tokens, "last_refill": now}
                self._buckets[key] = bucket

            elapsed = now - bucket["last_refill"]
            if elapsed > 0:
                bucket["tokens"] = min(
                    self.max_tokens,
                    bucket["tokens"] + elapsed * self.refill_per_second,
                )
                bucket["last_refill"] = now

            if bucket["tokens"] >= 1.0:
                bucket["tokens"] -= 1.0
                return True
            return False

    def retry_after_seconds(self) -> int:
        """Seconds a caller should wait before retrying once exhausted.

        Uses the refill rate — one full token takes ``1 / refill_per_second``
        seconds, rounded up so a reply never undercounts.
        """
        return max(1, math.ceil(1.0 / self.refill_per_second))

    def reset(self) -> None:
        """Clear every bucket — for testing."""
        with self._lock:
            self._buckets.clear()


# Module-level limiters.
#
# Per-(tenant, ip) buckets are the primary gate — each IP gets its own
# small quota so a single client can't starve a whole tenant. The
# per-tenant ceiling then caps aggregate volume across *all* IPs on the
# same tenant, so a many-IP attack can't walk around the per-IP bucket.
_write_limiter = RateLimiter(max_tokens=10, refill_per_second=0.5)
_read_limiter = RateLimiter(max_tokens=100, refill_per_second=10.0)
_tenant_write_limiter = RateLimiter(max_tokens=100, refill_per_second=10.0)
_tenant_read_limiter = RateLimiter(max_tokens=1000, refill_per_second=100.0)


def _compound_key(tenant: Optional[str], client_ip: Optional[str]) -> str:
    t = tenant if tenant and str(tenant).strip() else _ANONYMOUS
    ip = client_ip if client_ip and str(client_ip).strip() else _ANONYMOUS
    return f"{t}:{ip}"


def _tenant_key(tenant: Optional[str]) -> str:
    return tenant if tenant and str(tenant).strip() else _ANONYMOUS


def _raise_429(scope: str, retry_after: int) -> None:
    message = f"Rate limit exceeded for {scope} endpoint. Please retry shortly."
    headers = {"Retry-After": str(retry_after)}
    if _HAS_FASTAPI:
        raise HTTPException(status_code=429, detail=message, headers=headers)
    raise RuntimeError(message)


def check_write_limit(tenant: Optional[str], client_ip: Optional[str] = None) -> None:
    """Consume one write token for ``(tenant, client_ip)``.

    Both the per-(tenant, ip) bucket and the per-tenant ceiling must have
    a token available; either one failing raises HTTP 429 with a
    ``Retry-After`` header.
    """
    per_ip_key = _compound_key(tenant, client_ip)
    if not _write_limiter.is_allowed(per_ip_key):
        _raise_429("write", _write_limiter.retry_after_seconds())
    if not _tenant_write_limiter.is_allowed(_tenant_key(tenant)):
        _raise_429("write", _tenant_write_limiter.retry_after_seconds())


def check_read_limit(tenant: Optional[str], client_ip: Optional[str] = None) -> None:
    """Consume one read token for ``(tenant, client_ip)`` + tenant ceiling."""
    per_ip_key = _compound_key(tenant, client_ip)
    if not _read_limiter.is_allowed(per_ip_key):
        _raise_429("read", _read_limiter.retry_after_seconds())
    if not _tenant_read_limiter.is_allowed(_tenant_key(tenant)):
        _raise_429("read", _tenant_read_limiter.retry_after_seconds())


def reset_rate_limits() -> None:
    """Clear every limiter — called from test fixtures and ``reset_store``."""
    _write_limiter.reset()
    _read_limiter.reset()
    _tenant_write_limiter.reset()
    _tenant_read_limiter.reset()
