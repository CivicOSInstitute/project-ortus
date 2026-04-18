"""
Tests for src.permits.api.routes — permit API endpoints.

Verifies public submission/query paths and admin decision flows, including
that IR linkage fields (rule_ir_id, rule_ir_hash) propagate through to the
precheck body and to the final PermitDecision.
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


ADMIN_KEY = "ortus-admin-test-001"


@pytest.fixture
def client():
    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    return TestClient(app)


def _fence_payload(
    height_ft: float = 5.0,
    municipality_id: str | None = "springfield-il",
    material: str = "cedar",
    location: str = "rear",
) -> dict:
    payload: dict = {
        "applicant": {
            "applicant_id": "citizen-001",
            "full_name": "Jane Smith",
            "address": "123 Main St",
            "municipality_id": municipality_id or "",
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
            "fence_height_ft": height_ft,
            "fence_material": material,
            "fence_location": location,
        },
    }
    if municipality_id is not None:
        payload["municipality_id"] = municipality_id
    return payload


def test_submit_fence_compliant(client):
    resp = client.post("/api/v1/permits", json=_fence_payload(height_ft=5.0))
    assert resp.status_code in (200, 201)
    body = resp.json()
    assert "case_id" in body
    assert body["status"] == "new"
    precheck = body["precheck"]
    assert "verdict" in precheck
    assert precheck["verdict"] in ("pass", "flag")
    assert precheck["rule_ir_id"]
    assert precheck["rule_ir_hash"]


def test_submit_missing_municipality(client):
    resp = client.post("/api/v1/permits", json=_fence_payload(municipality_id=None))
    assert resp.status_code == 400
    assert "municipality_id" in resp.json()["detail"]


def test_submit_fence_violation(client):
    resp = client.post("/api/v1/permits", json=_fence_payload(height_ft=8.0))
    assert resp.status_code in (200, 201)
    precheck = resp.json()["precheck"]
    assert precheck["verdict"] == "fail"


def test_get_application(client):
    submit = client.post("/api/v1/permits", json=_fence_payload(height_ft=5.0))
    case_id = submit.json()["case_id"]

    resp = client.get(f"/api/v1/permits/{case_id}?municipality_id=springfield-il")
    assert resp.status_code == 200
    body = resp.json()
    assert body["case_id"] == case_id
    assert body["ir_evaluation"] is not None
    assert body["ir_evaluation"]["rule_ir_id"]


def test_admin_decide(client):
    submit = client.post("/api/v1/permits", json=_fence_payload(height_ft=5.0))
    case_id = submit.json()["case_id"]

    review = client.post(
        f"/api/v1/admin/permits/{case_id}/review",
        headers={"x-api-key": ADMIN_KEY},
        json={"staff_id": "staff-001"},
    )
    assert review.status_code == 200

    decide = client.post(
        f"/api/v1/admin/permits/{case_id}/decide",
        headers={"x-api-key": ADMIN_KEY},
        json={"decision": "approve", "rationale": "Meets all requirements", "staff_id": "staff-001"},
    )
    assert decide.status_code == 200
    decision = decide.json()["decision"]
    assert decision["decision"] == "approved"
    assert "rule_ir_hash" in decision
    assert decision["rule_ir_hash"]


def test_admin_no_key(client):
    submit = client.post("/api/v1/permits", json=_fence_payload(height_ft=5.0))
    case_id = submit.json()["case_id"]

    decide = client.post(
        f"/api/v1/admin/permits/{case_id}/decide",
        json={"decision": "approve", "rationale": "x", "staff_id": "staff-001"},
    )
    assert decide.status_code in (401, 403)


# ---------------------------------------------------------------------------
# Attribute enum validation on the canonical API surface
#
# The Open311 adapter validates singlevaluelist attributes against the
# published service catalog; without equivalent checks on /api/v1/permits,
# a caller could persist values that the Open311 route would reject.
# ---------------------------------------------------------------------------

def test_canonical_invalid_fence_material_rejected(client):
    resp = client.post(
        "/api/v1/permits",
        json=_fence_payload(material="titanium"),
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "fence_material" in detail
    assert "titanium" in detail


def test_canonical_valid_fence_material_accepted(client):
    resp = client.post(
        "/api/v1/permits",
        json=_fence_payload(material="cedar"),
    )
    assert resp.status_code in (200, 201)


def test_canonical_invalid_fence_location_rejected(client):
    resp = client.post(
        "/api/v1/permits",
        json=_fence_payload(location="rooftop"),
    )
    assert resp.status_code == 400
    assert "fence_location" in resp.json()["detail"]


def _garage_door_payload(facing_street: object | None, is_historic: bool = False) -> dict:
    payload: dict = {
        "municipality_id": "springfield-il",
        "applicant": {
            "applicant_id": "citizen-003",
            "full_name": "Sam Casey",
            "address": "789 Oak Ave",
            "municipality_id": "springfield-il",
        },
        "property": {
            "parcel_id": "parcel-777",
            "address": "789 Oak Ave",
            "zoning_district": "R-1",
            "lot_size_sqft": 5000.0,
            "is_historic_district": is_historic,
        },
        "details": {
            "permit_type": "garage_door_replacement",
            "description": "Replace single-bay garage door",
        },
    }
    if facing_street is not None:
        payload["details"]["garage_door_facing_street"] = facing_street
    return payload


def test_canonical_garage_door_bool_accepted(client):
    # JSON booleans must not get str()'d into "True"/"False" and then rejected.
    resp = client.post(
        "/api/v1/permits",
        json=_garage_door_payload(facing_street=True),
    )
    assert resp.status_code in (200, 201), resp.json()


def test_canonical_garage_door_bool_false_accepted(client):
    resp = client.post(
        "/api/v1/permits",
        json=_garage_door_payload(facing_street=False),
    )
    assert resp.status_code in (200, 201), resp.json()


def test_canonical_property_site_context_bool_accepted(client):
    # PropertyInfo bools (is_historic_district, is_corner_lot) are validated
    # against the service map's singlevaluelist attributes via
    # validate_property_info — valid bool values must pass.
    resp = client.post(
        "/api/v1/permits",
        json=_garage_door_payload(facing_street=True, is_historic=True),
    )
    assert resp.status_code in (200, 201), resp.json()


def test_canonical_window_no_enum_validation(client):
    payload = {
        "municipality_id": "springfield-il",
        "applicant": {
            "applicant_id": "citizen-002",
            "full_name": "John Doe",
            "address": "456 Elm St",
            "municipality_id": "springfield-il",
        },
        "property": {
            "parcel_id": "parcel-999",
            "address": "456 Elm St",
            "zoning_district": "R-1",
            "lot_size_sqft": 6000.0,
        },
        "details": {
            "permit_type": "window_replacement",
            "description": "Replace 5 rear windows",
            "window_count": 5,
        },
    }
    resp = client.post("/api/v1/permits", json=payload)
    assert resp.status_code in (200, 201)


def test_admin_list_pagination(client):
    for i in range(7):
        client.post(
            "/api/v1/permits",
            json=_fence_payload(height_ft=5.0 + (i * 0.1)),
        )

    # page_size=3 → exactly 3 per page, total reflects the unpaginated count.
    page1 = client.get(
        "/api/v1/admin/permits?municipality_id=springfield-il&page=1&page_size=3",
        headers={"x-api-key": ADMIN_KEY},
    )
    assert page1.status_code == 200
    body = page1.json()
    assert body["total"] == 7
    assert body["page"] == 1
    assert body["page_size"] == 3
    assert len(body["applications"]) == 3

    page3 = client.get(
        "/api/v1/admin/permits?municipality_id=springfield-il&page=3&page_size=3",
        headers={"x-api-key": ADMIN_KEY},
    )
    assert page3.status_code == 200
    assert len(page3.json()["applications"]) == 1  # 7 items, page 3 of 3 → 1 left


def test_admin_list_search(client):
    # Two applicants with different names — search should filter to one.
    a = _fence_payload(height_ft=5.0)
    a["applicant"]["full_name"] = "Alice Example"
    client.post("/api/v1/permits", json=a)
    b = _fence_payload(height_ft=5.0)
    b["applicant"]["full_name"] = "Bob Other"
    client.post("/api/v1/permits", json=b)

    resp = client.get(
        "/api/v1/admin/permits?municipality_id=springfield-il&search=alice",
        headers={"x-api-key": ADMIN_KEY},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["applications"][0]["applicant"]["full_name"] == "Alice Example"
