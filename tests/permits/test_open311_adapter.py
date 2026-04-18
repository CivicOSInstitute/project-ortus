"""
Tests for the Open311 <-> ORTUS bidirectional adapter.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.models.permit import (
    DecisionReason, PermitApplication, PermitDecision, PermitStatus,
    PermitType,
)
from src.permits.open311.adapter import (
    application_to_open311, open311_to_application,
)
from src.permits.open311.service_map import reset_registry
from src.permits.workflow.engine import PermitWorkflow


@pytest.fixture(autouse=True)
def clean_registry():
    reset_registry()
    yield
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
    }
    payload.update(overrides)
    return payload


def test_open311_to_application_fence():
    app, muni = open311_to_application(_fence_payload())
    assert muni == "springfield-il"
    assert app.permit_type == PermitType.FENCE
    assert app.status == PermitStatus.NEW
    assert app.applicant.applicant_id == "citizen-001"
    assert app.applicant.full_name == "Jane Smith"
    assert app.applicant.email == "jane@example.com"
    assert app.applicant.phone == "555-0123"
    assert app.property.address == "123 Main St"
    assert app.property.parcel_id == "parcel-456"
    assert app.property.latitude == pytest.approx(39.7817)
    assert app.property.longitude == pytest.approx(-89.6501)
    assert app.details.description == "Backyard cedar fence"
    assert app.details.fence_height_ft == pytest.approx(5.0)
    assert app.details.fence_material == "cedar"
    assert app.details.fence_location == "rear"
    assert app.metadata["open311_service_code"] == "fence-permit"


def test_open311_to_application_anonymous():
    payload = _fence_payload(first_name="", last_name="", account_id="")
    app, _ = open311_to_application(payload)
    assert app.applicant.full_name == "Anonymous"
    assert app.applicant.applicant_id.startswith("anon:")


def test_open311_to_application_missing_lat_long():
    payload = _fence_payload()
    del payload["lat"]
    del payload["long"]
    app, _ = open311_to_application(payload)
    assert app.property.latitude is None
    assert app.property.longitude is None


def test_open311_to_application_missing_email_phone():
    payload = _fence_payload()
    del payload["email"]
    del payload["phone"]
    app, _ = open311_to_application(payload)
    assert app.applicant.email is None
    assert app.applicant.phone is None


def test_open311_to_application_missing_jurisdiction():
    payload = _fence_payload()
    del payload["jurisdiction_id"]
    with pytest.raises(ValueError, match="jurisdiction_id"):
        open311_to_application(payload)


def test_open311_to_application_missing_service_code():
    payload = _fence_payload()
    del payload["service_code"]
    with pytest.raises(ValueError, match="service_code"):
        open311_to_application(payload)


def test_open311_to_application_unknown_service_code():
    payload = _fence_payload(service_code="nonexistent")
    with pytest.raises(ValueError, match="Unknown service_code"):
        open311_to_application(payload)


def test_open311_to_application_media_url_preserved():
    payload = _fence_payload(media_url="https://example.com/photo.jpg")
    app, _ = open311_to_application(payload)
    assert app.metadata["media_url"] == "https://example.com/photo.jpg"


def test_application_to_open311_status_open():
    app, _ = open311_to_application(_fence_payload())
    result = application_to_open311(app)
    assert result["status"] == "open"
    assert result["service_code"] == "fence-permit"
    assert result["service_name"] == "Fence Permit"
    assert result["jurisdiction_id"] == "springfield-il"


def test_application_to_open311_status_closed():
    app, _ = open311_to_application(_fence_payload())
    approved = PermitWorkflow.submit_for_review(app, actor="staff-001")
    approved = PermitWorkflow.approve(
        approved, staff_id="staff-001", rationale="Meets requirements",
    )
    result = application_to_open311(approved)
    assert result["status"] == "closed"
    assert result["status_notes"] == "approved"


def test_status_notes_scrubbed():
    app, _ = open311_to_application(_fence_payload())
    approved = PermitWorkflow.submit_for_review(app, actor="staff-001")
    long_rationale = (
        "Internal review note: applicant spoke with staff member Dave on "
        "Tuesday about lot-line dispute. Approved pending neighbor signoff. "
        * 20
    )
    approved = PermitWorkflow.approve(
        approved, staff_id="staff-001", rationale=long_rationale,
    )
    result = application_to_open311(approved)
    assert result["status_notes"] == "approved"
    assert "Internal review note" not in result["status_notes"]


def test_application_to_open311_includes_extensions():
    app, _ = open311_to_application(_fence_payload())
    app.ir_evaluation = {
        "rule_ir_id": "rule-ir-1",
        "rule_ir_hash": "abc123",
        "legal_ir_hash": "def456",
    }
    result = application_to_open311(app)
    ext = result["extensions"]
    assert ext["rule_ir_id"] == "rule-ir-1"
    assert ext["rule_ir_hash"] == "abc123"
    assert ext["legal_ir_hash"] == "def456"


def test_application_to_open311_extensions_from_decision():
    app, _ = open311_to_application(_fence_payload())
    app.decision = PermitDecision(
        decision_id="dec:1",
        case_id=app.case_id,
        decision=PermitStatus.APPROVED,
        reason=DecisionReason.COMPLIANT,
        rationale="ok",
        rule_ir_id="rule-ir-7",
        rule_ir_hash="h1",
        legal_ir_hash="h2",
        evidence_bundle_id="ev:99",
    )
    result = application_to_open311(app)
    ext = result["extensions"]
    assert ext["rule_ir_id"] == "rule-ir-7"
    assert ext["evidence_bundle_id"] == "ev:99"


def test_bool_coercion_string_true():
    payload = _fence_payload(
        service_code="window-replacement-permit",
        is_historic_window_style="true",
        window_count="3",
        window_location="front_facade",
    )
    app, _ = open311_to_application(payload)
    assert app.details.is_historic_window_style is True


def test_bool_coercion_string_false():
    payload = _fence_payload(
        service_code="garage-door-replacement-permit",
        garage_door_facing_street="false",
        garage_door_material="steel",
    )
    app, _ = open311_to_application(payload)
    assert app.details.garage_door_facing_street is False


def test_bool_coercion_missing():
    payload = _fence_payload()
    app, _ = open311_to_application(payload)
    assert app.details.is_historic_window_style is None
    assert app.details.garage_door_facing_street is None


def test_site_context_fields_populated():
    payload = _fence_payload(
        is_historic_district="true",
        is_corner_lot="true",
        zoning_district="R-1",
    )
    app, _ = open311_to_application(payload)
    assert app.property.is_historic_district is True
    assert app.property.is_corner_lot is True
    assert app.property.zoning_district == "R-1"


def test_lat_long_bounds_rejected():
    payload = _fence_payload(lat="999")
    with pytest.raises(ValueError, match="latitude"):
        open311_to_application(payload)

    payload = _fence_payload(long="-500")
    with pytest.raises(ValueError, match="longitude"):
        open311_to_application(payload)


def test_description_truncated():
    payload = _fence_payload(description="x" * 5000)
    app, _ = open311_to_application(payload)
    assert len(app.details.description) == 4003
    assert app.details.description.endswith("...")


def test_roundtrip_preserves_key_fields():
    payload = _fence_payload()
    app, _ = open311_to_application(payload)
    response = application_to_open311(app)

    assert response["service_code"] == payload["service_code"]
    assert response["jurisdiction_id"] == payload["jurisdiction_id"]
    assert response["address"] == payload["address_string"]
    assert response["address_id"] == payload["address_id"]
    assert response["lat"] == pytest.approx(float(payload["lat"]))
    assert response["long"] == pytest.approx(float(payload["long"]))
    assert response["description"] == payload["description"]


# --- Attribute enum validation (alpha build) ---

class TestAttributeValidation:
    """Validate singlevaluelist attribute values against service definition."""

    def _base_payload(self, **overrides):
        payload = {
            "jurisdiction_id": "springfield-il",
            "service_code": "fence-permit",
            "lat": "39.7817",
            "long": "-89.6501",
            "fence_height_ft": "5.0",
            "fence_material": "cedar",
            "fence_location": "rear",
        }
        payload.update(overrides)
        return payload

    def test_valid_attribute_value_accepted(self):
        from src.permits.open311.adapter import open311_to_application
        app, muni = open311_to_application(self._base_payload(fence_material="cedar"))
        assert app.details.fence_material == "cedar"

    def test_invalid_attribute_value_rejected(self):
        from src.permits.open311.adapter import open311_to_application
        import pytest
        with pytest.raises(ValueError, match="Invalid value.*fence_material"):
            open311_to_application(self._base_payload(fence_material="gold_plated"))

    def test_invalid_fence_location_rejected(self):
        from src.permits.open311.adapter import open311_to_application
        import pytest
        with pytest.raises(ValueError, match="Invalid value.*fence_location"):
            open311_to_application(self._base_payload(fence_location="rooftop"))

    def test_free_text_attribute_not_validated(self):
        from src.permits.open311.adapter import open311_to_application
        # garage_door_material is datatype "string", not singlevaluelist
        app, muni = open311_to_application(self._base_payload(
            service_code="garage-door-replacement-permit",
            garage_door_material="titanium",
        ))
        assert app.details.garage_door_material == "titanium"

    def test_empty_optional_attribute_passes(self):
        from src.permits.open311.adapter import open311_to_application
        # is_historic_district is optional singlevaluelist, empty should pass
        app, muni = open311_to_application(self._base_payload())
        assert app.property.is_historic_district is False
