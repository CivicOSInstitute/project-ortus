"""
Tenant isolation and security tests for the permit API.

Pins the Phase 0.1 audit fixes (P0-01..P0-07, P0-11) so regressions cannot
silently re-introduce the legacy-prefix bypass, cross-tenant reads, the
case_id predictability issue, or the admin existence oracle.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False

if not _HAS_FASTAPI:
    pytestmark = pytest.mark.skip(reason="FastAPI not installed")
else:
    from src.permits.api.routes import create_permit_router, reset_store
    from src.permits.models.permit import set_permit_clock, reset_permit_clock


SPRINGFIELD_KEY = "ortus-admin-springfield"
JUPITER_KEY = "ortus-admin-jupiter"
SUPER_ADMIN_KEY = "ortus-admin-pilot"


@pytest.fixture
def client():
    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    return TestClient(app)


def _payload(municipality_id: str, applicant_id: str = "citizen-001") -> dict:
    return {
        "municipality_id": municipality_id,
        "applicant": {
            "applicant_id": applicant_id,
            "full_name": "Jane Smith",
            "address": "123 Main St",
            "municipality_id": municipality_id,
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


def _submit(client, municipality_id: str, applicant_id: str = "citizen-001") -> str:
    resp = client.post("/api/v1/permits", json=_payload(municipality_id, applicant_id))
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["case_id"]


# ---------------------------------------------------------------------------
# P0-02, P0-03: tenant-scoped admin access and cross-tenant isolation
# ---------------------------------------------------------------------------

def test_tenant_key_denied_for_other_muni(client):
    case_id = _submit(client, "springfield-il")

    # Jupiter key cannot see a Springfield case — the lookup is scoped to the
    # authorized tenant, so the case appears to not exist.
    review = client.post(
        f"/api/v1/admin/permits/{case_id}/review",
        headers={"x-api-key": JUPITER_KEY},
        json={"staff_id": "staff-001"},
    )
    assert review.status_code == 404

    decide = client.post(
        f"/api/v1/admin/permits/{case_id}/decide",
        headers={"x-api-key": JUPITER_KEY},
        json={"decision": "approve", "rationale": "x", "staff_id": "s"},
    )
    assert decide.status_code == 404


def test_super_admin_reads_both(client):
    spring_case = _submit(client, "springfield-il", applicant_id="citizen-spring")
    jup_case = _submit(client, "jupiter-fl", applicant_id="citizen-jup")

    list_resp = client.get(
        "/api/v1/admin/permits",
        headers={"x-api-key": SUPER_ADMIN_KEY},
    )
    assert list_resp.status_code == 200
    case_ids = {a["case_id"] for a in list_resp.json()["applications"]}
    assert spring_case in case_ids
    assert jup_case in case_ids


def test_admin_404_not_403_for_other_tenant(client):
    """Tenant-scoped keys must not learn whether a case exists in another
    tenant — returning 403 when the case is absent from the authorized scope
    would act as an oracle. 404 covers both missing and other-tenant cases."""
    case_id = _submit(client, "springfield-il")

    resp = client.post(
        f"/api/v1/admin/permits/{case_id}/review",
        headers={"x-api-key": JUPITER_KEY},
        json={"staff_id": "staff-001"},
    )
    assert resp.status_code == 404
    assert resp.status_code != 403


# ---------------------------------------------------------------------------
# P0-02: public GETs require and enforce municipality_id
# ---------------------------------------------------------------------------

def test_public_get_requires_municipality_id(client):
    case_id = _submit(client, "springfield-il")

    resp = client.get(f"/api/v1/permits/{case_id}")
    assert resp.status_code == 400
    assert "municipality_id" in resp.json()["detail"]


def test_public_get_scoped_to_tenant(client):
    case_id = _submit(client, "springfield-il")

    ok = client.get(f"/api/v1/permits/{case_id}?municipality_id=springfield-il")
    assert ok.status_code == 200
    assert ok.json()["case_id"] == case_id

    wrong = client.get(f"/api/v1/permits/{case_id}?municipality_id=jupiter-fl")
    assert wrong.status_code == 404


# ---------------------------------------------------------------------------
# P0-04, P0-05: opaque, collision-free case ids
# ---------------------------------------------------------------------------

def test_case_id_opaque_and_unique(client):
    ids = [_submit(client, "springfield-il", applicant_id=f"citizen-{i}") for i in range(5)]
    for cid in ids:
        assert cid.startswith("permit:")
    assert len(set(ids)) == 5


# ---------------------------------------------------------------------------
# Clock seam — permit timestamps flow through the injected clock
# ---------------------------------------------------------------------------

def test_clock_seam(client):
    set_permit_clock(lambda: "2099-01-01T00:00:00Z")
    try:
        case_id = _submit(client, "springfield-il")
        resp = client.get(f"/api/v1/permits/{case_id}?municipality_id=springfield-il")
        assert resp.status_code == 200
        body = resp.json()
        assert body["created_at"] == "2099-01-01T00:00:00Z"
    finally:
        reset_permit_clock()


# ---------------------------------------------------------------------------
# P0-06, P0-07: tenant registry validation at submission
# ---------------------------------------------------------------------------

def test_unknown_municipality_rejected(client):
    resp = client.post("/api/v1/permits", json=_payload("evil-muni"))
    assert resp.status_code == 400
    assert "municipality" in resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# P0-01: legacy prefix bypass is gone
# ---------------------------------------------------------------------------

def test_legacy_prefix_bypass_removed(client):
    case_id = _submit(client, "springfield-il")

    resp = client.post(
        f"/api/v1/admin/permits/{case_id}/review",
        headers={"x-api-key": "ortus-admin-evil"},
        json={"staff_id": "staff-001"},
    )
    assert resp.status_code in (401, 403)

    list_resp = client.get(
        "/api/v1/admin/permits",
        headers={"x-api-key": "ortus-admin-evil"},
    )
    assert list_resp.status_code in (401, 403)
