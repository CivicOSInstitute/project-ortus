"""
Tests for the Open311 GeoReport v2 FastAPI router.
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
    from src.permits.open311.routes import create_open311_router
    from src.permits.open311.service_map import reset_registry


@pytest.fixture
def client():
    reset_store()
    reset_registry()
    app = FastAPI()
    app.include_router(create_permit_router())
    app.include_router(create_open311_router())
    yield TestClient(app)
    reset_store()
    reset_registry()


def _fence_payload(**overrides) -> dict:
    payload = {
        "jurisdiction_id": "springfield-il",
        "service_code": "fence-permit",
        "lat": "39.7817",
        "long": "-89.6501",
        "address_string": "123 Main St",
        "address_id": "parcel-456",
        "email": "jane@example.com",
        "phone": "555-0123",
        "first_name": "Jane",
        "last_name": "Smith",
        "description": "Backyard cedar fence",
        "account_id": "citizen-001",
        "fence_height_ft": "5.0",
        "fence_material": "cedar",
        "fence_location": "rear",
        "api_key": "ortus-open311-public",
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# GET /discovery.json
# ---------------------------------------------------------------------------

def test_service_discovery(client):
    resp = client.get("/open311/v2/discovery.json")
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == "v2"
    assert body["changeset"] == "2026-04-18"
    endpoints = body["endpoints"]
    assert isinstance(endpoints, list)
    assert len(endpoints) == 4
    urls = {e["url"] for e in endpoints}
    assert any("services.json" in u for u in urls)
    assert any("requests.json" in u for u in urls)
    assert any("requests/{service_request_id}.json" in u for u in urls)
    for entry in endpoints:
        assert "json" in entry["formats"]


def test_service_discovery_requires_no_jurisdiction(client):
    # Unlike every other Open311 endpoint, discovery returns 200 with no
    # jurisdiction_id — per spec, discovery is per-deployment.
    resp = client.get("/open311/v2/discovery.json")
    assert resp.status_code == 200


def test_discovery_spec_compliance(client):
    """Every field the GeoReport v2 discovery spec requires is present.

    Asserts top-level ``contact`` / ``key_service`` and that each endpoint
    carries ``specification``, ``type``, ``formats`` (as an array), and
    ``changeset`` so client libraries can drive from this alone.
    """
    resp = client.get("/open311/v2/discovery.json")
    assert resp.status_code == 200
    body = resp.json()
    for required in ("version", "changeset", "contact", "key_service", "endpoints"):
        assert required in body, f"missing top-level field {required!r}"
    assert body["contact"] == "ortus-pilot@civicos-institute.org"
    assert body["key_service"] == "fence-permit"

    endpoints = body["endpoints"]
    assert isinstance(endpoints, list) and len(endpoints) == 4
    for entry in endpoints:
        for required in ("specification", "url", "type", "formats", "changeset"):
            assert required in entry, f"missing endpoint field {required!r}"
        assert isinstance(entry["formats"], list)
        assert entry["formats"] == ["json"]
        assert entry["specification"] == "https://wiki.open311.org/GeoReport_v2"
        assert entry["type"] == "production"
        assert entry["changeset"] == body["changeset"]


# ---------------------------------------------------------------------------
# GET /services.json
# ---------------------------------------------------------------------------

def test_get_services(client):
    resp = client.get(
        "/open311/v2/services.json?jurisdiction_id=springfield-il",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body, list)
    assert len(body) == 4
    codes = {s["service_code"] for s in body}
    assert "fence-permit" in codes


def test_get_services_missing_jurisdiction(client):
    resp = client.get("/open311/v2/services.json")
    assert resp.status_code == 400


def test_get_services_unknown_jurisdiction(client):
    resp = client.get(
        "/open311/v2/services.json?jurisdiction_id=evil",
    )
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# GET /services/{code}.json
# ---------------------------------------------------------------------------

def test_get_service_definition(client):
    resp = client.get(
        "/open311/v2/services/fence-permit.json?jurisdiction_id=springfield-il",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["service_code"] == "fence-permit"
    assert isinstance(body["attributes"], list)


def test_get_service_definition_unknown(client):
    resp = client.get(
        "/open311/v2/services/nonexistent.json?jurisdiction_id=springfield-il",
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# POST /requests.json
# ---------------------------------------------------------------------------

def test_post_request(client):
    resp = client.post("/open311/v2/requests.json", json=_fence_payload())
    assert resp.status_code in (200, 201)
    body = resp.json()
    service_requests = body["service_requests"]
    assert len(service_requests) == 1
    assert service_requests[0]["service_request_id"].startswith("permit:")


def test_post_request_unknown_jurisdiction(client):
    payload = _fence_payload(jurisdiction_id="evil")
    resp = client.post("/open311/v2/requests.json", json=payload)
    assert resp.status_code == 400


def test_post_request_missing_jurisdiction(client):
    payload = _fence_payload()
    del payload["jurisdiction_id"]
    resp = client.post("/open311/v2/requests.json", json=payload)
    assert resp.status_code == 400


def test_post_request_unknown_service_code(client):
    payload = _fence_payload(service_code="nonexistent")
    resp = client.post("/open311/v2/requests.json", json=payload)
    assert resp.status_code == 400


def test_post_request_form_encoded(client):
    pytest.importorskip("multipart")
    resp = client.post("/open311/v2/requests.json", data=_fence_payload())
    assert resp.status_code in (200, 201)
    body = resp.json()
    assert body["service_requests"][0]["service_request_id"].startswith("permit:")


def test_post_request_no_api_key(client):
    payload = _fence_payload()
    del payload["api_key"]
    resp = client.post("/open311/v2/requests.json", json=payload)
    assert resp.status_code == 401


def test_post_request_invalid_api_key(client):
    payload = _fence_payload(api_key="not-a-real-key")
    resp = client.post("/open311/v2/requests.json", json=payload)
    assert resp.status_code == 401


def test_post_request_valid_api_key(client):
    payload = _fence_payload(api_key="ortus-open311-public")
    resp = client.post("/open311/v2/requests.json", json=payload)
    assert resp.status_code in (200, 201)


# ---------------------------------------------------------------------------
# GET /requests.json
# ---------------------------------------------------------------------------

def test_get_requests(client):
    post = client.post("/open311/v2/requests.json", json=_fence_payload())
    service_request_id = post.json()["service_requests"][0]["service_request_id"]

    resp = client.get(
        "/open311/v2/requests.json?jurisdiction_id=springfield-il",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body, dict)
    returned_ids = {r["service_request_id"] for r in body["service_requests"]}
    assert service_request_id in returned_ids
    assert body["total_count"] == 1
    assert body["page"] == 1


def test_get_requests_filter_by_id(client):
    post = client.post("/open311/v2/requests.json", json=_fence_payload())
    service_request_id = post.json()["service_requests"][0]["service_request_id"]

    resp = client.get(
        "/open311/v2/requests.json"
        f"?jurisdiction_id=springfield-il&service_request_id={service_request_id}",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["service_requests"]) == 1
    assert body["service_requests"][0]["service_request_id"] == service_request_id


def test_requests_pagination(client):
    for i in range(5):
        payload = _fence_payload(description=f"fence #{i}")
        client.post("/open311/v2/requests.json", json=payload)

    resp = client.get(
        "/open311/v2/requests.json"
        "?jurisdiction_id=springfield-il&page_size=2&page=1",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["service_requests"]) == 2
    assert body["total_count"] == 5
    assert body["page"] == 1
    assert body["page_size"] == 2


def test_requests_service_code_filter(client):
    client.post("/open311/v2/requests.json", json=_fence_payload())
    shed_payload = _fence_payload(
        service_code="shed-permit",
        shed_size_sqft="80",
        shed_distance_from_property_line_ft="5",
    )
    client.post("/open311/v2/requests.json", json=shed_payload)

    resp = client.get(
        "/open311/v2/requests.json"
        "?jurisdiction_id=springfield-il&service_code=fence-permit",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_count"] == 1
    assert body["service_requests"][0]["service_code"] == "fence-permit"


def test_get_requests_unknown_jurisdiction(client):
    resp = client.get("/open311/v2/requests.json?jurisdiction_id=evil")
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# GET /requests/{id}.json
# ---------------------------------------------------------------------------

def test_get_request_by_id(client):
    post = client.post("/open311/v2/requests.json", json=_fence_payload())
    service_request_id = post.json()["service_requests"][0]["service_request_id"]

    resp = client.get(
        f"/open311/v2/requests/{service_request_id}.json"
        "?jurisdiction_id=springfield-il",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body, list)
    assert len(body) == 1
    entry = body[0]
    assert entry["service_request_id"] == service_request_id
    assert entry["service_code"] == "fence-permit"
    assert entry["jurisdiction_id"] == "springfield-il"
    assert entry["status"] == "open"
    assert entry["lat"] == pytest.approx(39.7817)


def test_get_request_by_id_wrong_jurisdiction(client):
    post = client.post("/open311/v2/requests.json", json=_fence_payload())
    service_request_id = post.json()["service_requests"][0]["service_request_id"]

    resp = client.get(
        f"/open311/v2/requests/{service_request_id}.json"
        "?jurisdiction_id=jupiter-fl",
    )
    assert resp.status_code == 404


def test_get_request_by_id_not_found(client):
    resp = client.get(
        "/open311/v2/requests/permit:nonexistent.json"
        "?jurisdiction_id=springfield-il",
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Cross-surface consistency — Open311 submissions visible through canonical API
# ---------------------------------------------------------------------------

def test_open311_submission_visible_to_canonical_api(client):
    post = client.post("/open311/v2/requests.json", json=_fence_payload())
    service_request_id = post.json()["service_requests"][0]["service_request_id"]

    resp = client.get(
        f"/api/v1/permits/{service_request_id}?municipality_id=springfield-il",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["case_id"] == service_request_id
    assert body["permit_type"] == "fence"
