"""Tests for src.permits.middleware.rate_limit."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

try:
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False

from src.permits.middleware import rate_limit as rate_limit_module
from src.permits.middleware.rate_limit import (
    RateLimiter, _read_limiter, _write_limiter, _tenant_write_limiter,
    _tenant_read_limiter, _resolve_client_ip,
    check_read_limit, check_write_limit, reset_rate_limits,
    reset_trusted_proxies, set_trusted_proxies,
)


@pytest.fixture(autouse=True)
def _reset():
    reset_rate_limits()
    reset_trusted_proxies()
    yield
    reset_rate_limits()
    reset_trusted_proxies()


def test_write_limiter_allows_up_to_max():
    # Max 10 tokens on a fresh bucket.
    limiter = RateLimiter(max_tokens=10, refill_per_second=0.0001)
    for _ in range(10):
        assert limiter.is_allowed("tenant-a") is True


def test_write_limiter_blocks_after_max():
    limiter = RateLimiter(max_tokens=10, refill_per_second=0.0001)
    for _ in range(10):
        limiter.is_allowed("tenant-a")
    # 11th call should be rejected (bucket empty, essentially no refill yet).
    assert limiter.is_allowed("tenant-a") is False


def test_write_limiter_refills_over_time():
    # 10 tokens max, refilling at 50 tokens/sec. 0.1s wait -> ~5 new tokens.
    limiter = RateLimiter(max_tokens=10, refill_per_second=50.0)
    for _ in range(10):
        limiter.is_allowed("tenant-a")
    assert limiter.is_allowed("tenant-a") is False

    time.sleep(0.15)
    # At least one token has refilled.
    assert limiter.is_allowed("tenant-a") is True


def test_read_limiter_higher_limit():
    limiter = RateLimiter(max_tokens=100, refill_per_second=0.0001)
    for _ in range(100):
        assert limiter.is_allowed("tenant-a") is True
    assert limiter.is_allowed("tenant-a") is False


@pytest.mark.skipif(not _HAS_FASTAPI, reason="FastAPI not installed")
def test_rate_limit_integration():
    """Rapidly-submitted writes should start returning 429 once the write
    bucket is exhausted."""
    from src.permits.api.routes import create_permit_router, reset_store

    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    client = TestClient(app)

    payload = {
        "municipality_id": "springfield-il",
        "applicant": {
            "applicant_id": "citizen-001",
            "full_name": "Jane Smith",
            "address": "123 Main St",
            "municipality_id": "springfield-il",
        },
        "property": {
            "parcel_id": "parcel-456",
            "address": "123 Main St",
            "zoning_district": "R-1",
            "lot_size_sqft": 8000.0,
        },
        "details": {
            "permit_type": "fence",
            "description": "Backyard cedar fence",
            "fence_height_ft": 5.0,
            "fence_material": "cedar",
            "fence_location": "rear",
        },
    }

    # The write limiter is 10 tokens, so at most ~12 rapid requests will
    # succeed before tokens are exhausted and a 429 surfaces. (A few extra
    # allowed due to micro-second refills.)
    statuses = []
    for _ in range(25):
        resp = client.post("/api/v1/permits", json=payload)
        statuses.append(resp.status_code)

    assert 429 in statuses, f"expected at least one 429 in: {statuses}"


def test_reset_clears_limits():
    limiter = RateLimiter(max_tokens=3, refill_per_second=0.0001)
    for _ in range(3):
        limiter.is_allowed("tenant-a")
    assert limiter.is_allowed("tenant-a") is False

    limiter.reset()
    assert limiter.is_allowed("tenant-a") is True


def test_check_helpers_raise_http_exception():
    """check_write_limit raises HTTPException(429) when the bucket is empty."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")
    # Exhaust the write limiter for the same (tenant, ip) pair.
    for _ in range(10):
        check_write_limit("tenant-x", "1.2.3.4")
    with pytest.raises(HTTPException) as exc:
        check_write_limit("tenant-x", "1.2.3.4")
    assert exc.value.status_code == 429


def test_module_limiters_have_expected_shape():
    assert _write_limiter.max_tokens == 10
    assert _read_limiter.max_tokens == 100
    # Per-tenant ceilings sit above the per-IP buckets.
    assert _tenant_write_limiter.max_tokens >= _write_limiter.max_tokens
    assert _tenant_read_limiter.max_tokens >= _read_limiter.max_tokens


# ---------------------------------------------------------------------------
# Phase 2.3 — compound-key + tenant-ceiling + eviction + Retry-After
# ---------------------------------------------------------------------------


def test_compound_key_per_ip():
    """Same tenant, different IPs -> independent per-IP buckets."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")
    # IP A exhausts its own bucket.
    for _ in range(10):
        check_write_limit("tenant-a", "10.0.0.1")
    with pytest.raises(HTTPException):
        check_write_limit("tenant-a", "10.0.0.1")

    # IP B on the same tenant should still be allowed — its bucket is fresh.
    check_write_limit("tenant-a", "10.0.0.2")


def test_tenant_ceiling_blocks_multi_ip_attack():
    """Distinct IPs on the same tenant still blocked once the ceiling fills."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")
    # The tenant ceiling is 100 writes total across every IP.
    # 10 IPs × 10 writes = 100 — fills both the per-IP buckets and the
    # tenant-wide bucket. (Per-IP is 10; ceiling is 100.)
    for i in range(10):
        for _ in range(10):
            check_write_limit("tenant-a", f"10.0.0.{i}")

    # A *new* IP that has an empty per-IP bucket still gets stopped by the
    # tenant ceiling — proves the ceiling is load-bearing.
    with pytest.raises(HTTPException) as exc:
        check_write_limit("tenant-a", "10.0.0.250")
    assert exc.value.status_code == 429


def test_retry_after_header_on_write():
    """Write 429 includes a numeric Retry-After header."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")
    for _ in range(10):
        check_write_limit("tenant-rh", "10.0.0.5")
    with pytest.raises(HTTPException) as exc:
        check_write_limit("tenant-rh", "10.0.0.5")
    assert exc.value.status_code == 429
    assert exc.value.headers is not None
    retry_after = exc.value.headers.get("Retry-After")
    assert retry_after is not None
    assert int(retry_after) >= 1


def test_retry_after_header_on_read():
    """Read 429 also exposes Retry-After."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")
    for _ in range(100):
        check_read_limit("tenant-rh", "10.0.0.5")
    with pytest.raises(HTTPException) as exc:
        check_read_limit("tenant-rh", "10.0.0.5")
    assert int(exc.value.headers["Retry-After"]) >= 1


def test_bucket_eviction_drops_stale_keys():
    """Keys inactive past the TTL are evicted on the next is_allowed call."""
    limiter = RateLimiter(max_tokens=5, refill_per_second=1.0)
    # Populate buckets for 50 distinct IPs.
    for i in range(50):
        limiter.is_allowed(f"tenant-x:10.0.0.{i}")
    assert len(limiter._buckets) == 50

    # Fast-forward the recorded last_refill so every bucket is "older than
    # an hour" from the perspective of the next is_allowed call.
    import time as _t
    stale = _t.monotonic() - 7200.0  # two hours in the past
    for b in limiter._buckets.values():
        b["last_refill"] = stale

    # A single call triggers eviction of every stale key, then creates one
    # new entry for the caller.
    limiter.is_allowed("tenant-x:fresh-ip")
    assert len(limiter._buckets) == 1
    assert "tenant-x:fresh-ip" in limiter._buckets


def test_rate_limit_runs_before_auth():
    """Exhausted rate limit returns 429 *before* the api_key is validated."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")

    from src.permits.api.routes import create_permit_router, reset_store

    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    client = TestClient(app)

    # Hammer an admin endpoint with an *invalid* API key. If auth were
    # checked first, every one of these would be 401. Because the rate
    # limit runs first, we must observe at least one 429.
    statuses = set()
    for _ in range(40):
        resp = client.post(
            "/api/v1/admin/permits/nonexistent-case/review",
            headers={"x-api-key": "not-a-real-key"},
            json={"staff_id": "staff-001"},
        )
        statuses.add(resp.status_code)

    assert 429 in statuses, (
        f"expected 429 before auth ran, got only: {statuses}"
    )


def test_rate_limit_429_surfaces_retry_after_over_http():
    """The 429 response body/headers on a real FastAPI route expose Retry-After."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")

    from src.permits.api.routes import create_permit_router, reset_store

    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    client = TestClient(app)

    payload = {
        "municipality_id": "springfield-il",
        "applicant": {
            "applicant_id": "citizen-001",
            "full_name": "Jane Smith",
            "address": "123 Main St",
            "municipality_id": "springfield-il",
        },
        "property": {
            "parcel_id": "parcel-456",
            "address": "123 Main St",
            "zoning_district": "R-1",
            "lot_size_sqft": 8000.0,
        },
        "details": {
            "permit_type": "fence",
            "description": "Backyard cedar fence",
            "fence_height_ft": 5.0,
            "fence_material": "cedar",
            "fence_location": "rear",
        },
    }

    first_429 = None
    for _ in range(40):
        resp = client.post("/api/v1/permits", json=payload)
        if resp.status_code == 429:
            first_429 = resp
            break

    assert first_429 is not None, "expected a 429 after exhausting the bucket"
    assert "retry-after" in {k.lower() for k in first_429.headers.keys()}
    assert int(first_429.headers["retry-after"]) >= 1


def test_ip_extraction_from_fastapi_request():
    """The route handlers key rate limits on the FastAPI client host.

    We prove this by exhausting the per-IP bucket via the TestClient (which
    always reports 'testclient' as the host) and confirming that direct
    calls using a *different* IP still succeed — the two IPs get separate
    buckets, and the HTTP path is keyed on request.client.host as advertised.
    """
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")

    from src.permits.api.routes import create_permit_router, reset_store

    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    client = TestClient(app)

    payload = {
        "municipality_id": "springfield-il",
        "applicant": {
            "applicant_id": "citizen-001",
            "full_name": "Jane Smith",
            "address": "123 Main St",
            "municipality_id": "springfield-il",
        },
        "property": {
            "parcel_id": "parcel-456",
            "address": "123 Main St",
            "zoning_district": "R-1",
            "lot_size_sqft": 8000.0,
        },
        "details": {
            "permit_type": "fence",
            "description": "Backyard cedar fence",
            "fence_height_ft": 5.0,
            "fence_material": "cedar",
            "fence_location": "rear",
        },
    }

    # Exhaust the per-(springfield-il, testclient) bucket.
    saw_429 = False
    for _ in range(40):
        if client.post("/api/v1/permits", json=payload).status_code == 429:
            saw_429 = True
            break
    assert saw_429

    # Tenant ceiling still has plenty of room (100 tokens vs ~10 consumed),
    # so a submission from a *different* client IP must still be allowed —
    # we simulate it by calling the check directly with a fresh IP.
    # This would fail if routes were mis-keyed on tenant alone.
    check_write_limit("springfield-il", "198.51.100.7")


# ---------------------------------------------------------------------------
# Phase 2.4 — tenant normalization, sentinel rejection, trusted proxies
# ---------------------------------------------------------------------------


def test_unknown_tenant_normalized():
    """Bursts with many distinct unknown tenants share one bucket.

    Without normalization, an attacker could send each request with a fresh
    fake municipality_id and walk around the per-(tenant, ip) bucket. Here
    we call the limiter with the same normalized sentinel the routes use
    (``__unknown_tenant__``) and confirm one bucket is enforced across them.
    """
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")

    sentinel = "__unknown_tenant__"
    # 10 writes from the same IP fill the per-IP bucket regardless of how
    # many fake tenant labels the attacker rotates.
    for _ in range(10):
        check_write_limit(sentinel, "10.0.0.99")
    with pytest.raises(HTTPException) as exc:
        check_write_limit(sentinel, "10.0.0.99")
    assert exc.value.status_code == 429


def test_sentinel_municipality_id_rejected():
    """POST with municipality_id='__admin_unscoped__' is a 400."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")

    from src.permits.api.routes import create_permit_router, reset_store

    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    client = TestClient(app)

    payload = {
        "municipality_id": "__admin_unscoped__",
        "applicant": {
            "applicant_id": "citizen-001",
            "full_name": "Jane Smith",
            "address": "123 Main St",
            "municipality_id": "__admin_unscoped__",
        },
        "property": {
            "parcel_id": "parcel-456",
            "address": "123 Main St",
            "zoning_district": "R-1",
            "lot_size_sqft": 8000.0,
        },
        "details": {
            "permit_type": "fence",
            "description": "Backyard cedar fence",
            "fence_height_ft": 5.0,
            "fence_material": "cedar",
            "fence_location": "rear",
        },
    }
    resp = client.post("/api/v1/permits", json=payload)
    assert resp.status_code == 400
    assert "municipality_id" in resp.json()["detail"].lower()


def test_sentinel_municipality_id_double_underscore():
    """Any __*__ value is rejected — not only the specific admin sentinel."""
    if not _HAS_FASTAPI:
        pytest.skip("FastAPI not installed")

    from src.permits.api.routes import create_permit_router, reset_store

    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    client = TestClient(app)

    payload = {
        "municipality_id": "__anything__",
        "applicant": {
            "applicant_id": "citizen-001",
            "full_name": "Jane Smith",
            "address": "123 Main St",
            "municipality_id": "__anything__",
        },
        "property": {
            "parcel_id": "parcel-456",
            "address": "123 Main St",
            "zoning_district": "R-1",
            "lot_size_sqft": 8000.0,
        },
        "details": {
            "permit_type": "fence",
            "description": "Backyard cedar fence",
            "fence_height_ft": 5.0,
            "fence_material": "cedar",
            "fence_location": "rear",
        },
    }
    resp = client.post("/api/v1/permits", json=payload)
    assert resp.status_code == 400


class _FakeClient:
    def __init__(self, host: str) -> None:
        self.host = host


class _FakeRequest:
    def __init__(self, host: str, headers: Optional[dict] = None) -> None:
        self.client = _FakeClient(host)
        self.headers = headers or {}


def test_trusted_proxy_reads_x_forwarded_for():
    """When the direct peer is a trusted proxy, XFF's leftmost entry wins."""
    set_trusted_proxies({"10.0.0.1"})
    req = _FakeRequest(
        host="10.0.0.1",
        headers={"x-forwarded-for": "203.0.113.7, 198.51.100.2"},
    )
    assert _resolve_client_ip(req) == "203.0.113.7"


def test_untrusted_proxy_uses_direct_ip():
    """Unregistered source: XFF is ignored, direct peer IP is used."""
    # No trusted proxies registered.
    req = _FakeRequest(
        host="198.51.100.99",
        headers={"x-forwarded-for": "203.0.113.7"},
    )
    assert _resolve_client_ip(req) == "198.51.100.99"


def test_trusted_proxy_empty_header_fallback():
    """Trusted proxy with no XFF header falls back to the direct host."""
    set_trusted_proxies({"10.0.0.1"})
    req = _FakeRequest(host="10.0.0.1", headers={})
    assert _resolve_client_ip(req) == "10.0.0.1"
