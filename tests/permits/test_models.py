"""
Tests for permit data models.
"""

import sys
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.models.permit import (
    ApplicantInfo, CaseEvent, DecisionReason, PermitApplication,
    PermitDecision, PermitDetails, PermitStatus, PermitType,
    PropertyInfo, _deterministic_id,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def applicant():
    return ApplicantInfo(
        applicant_id="citizen-001",
        full_name="Jane Smith",
        address="123 Main St, Springfield, IL",
        email="jane@example.com",
        phone="555-0123",
        municipality_id="springfield-il",
    )


@pytest.fixture
def property_info():
    return PropertyInfo(
        parcel_id="parcel-456",
        address="123 Main St, Springfield, IL",
        zoning_district="R-1",
        lot_size_sqft=8000.0,
        is_corner_lot=False,
        is_historic_district=False,
    )


@pytest.fixture
def fence_details():
    return PermitDetails(
        permit_type=PermitType.FENCE,
        description="6ft cedar privacy fence in rear yard",
        fence_height_ft=6.0,
        fence_material="cedar",
        fence_location="rear",
    )


@pytest.fixture
def shed_details():
    return PermitDetails(
        permit_type=PermitType.SHED,
        description="10x12 storage shed",
        shed_size_sqft=120.0,
        shed_distance_from_property_line_ft=8.0,
    )


@pytest.fixture
def window_details():
    return PermitDetails(
        permit_type=PermitType.WINDOW_REPLACEMENT,
        description="Replace 3 double-hung windows",
        window_count=3,
        window_location="rear",
        is_historic_window_style=False,
    )


@pytest.fixture
def garage_door_details():
    return PermitDetails(
        permit_type=PermitType.GARAGE_DOOR_REPLACEMENT,
        description="Replace garage door with steel insulated door",
        garage_door_facing_street=True,
        garage_door_material="steel",
    )


@pytest.fixture
def fence_app(applicant, property_info, fence_details):
    return PermitApplication.create_new(
        permit_type=PermitType.FENCE,
        applicant=applicant,
        property=property_info,
        details=fence_details,
        municipality_id="springfield-il",
    )


# ===========================================================================
# Model Tests
# ===========================================================================

class TestDeterministicID:
    def test_same_input_same_id(self):
        id1 = _deterministic_id("permit", {"a": 1, "b": 2})
        id2 = _deterministic_id("permit", {"a": 1, "b": 2})
        assert id1 == id2

    def test_different_input_different_id(self):
        id1 = _deterministic_id("permit", {"a": 1})
        id2 = _deterministic_id("permit", {"a": 2})
        assert id1 != id2

    def test_prefix(self):
        id1 = _deterministic_id("permit", {"a": 1})
        assert id1.startswith("permit:")

    def test_key_order_irrelevant(self):
        id1 = _deterministic_id("p", {"a": 1, "b": 2})
        id2 = _deterministic_id("p", {"b": 2, "a": 1})
        assert id1 == id2  # canonical JSON sorts keys


class TestPermitApplication:
    def test_create_new_has_correct_status(self, fence_app):
        assert fence_app.status == PermitStatus.NEW

    def test_create_new_has_case_id(self, fence_app):
        assert fence_app.case_id.startswith("permit:")

    def test_create_new_has_initial_event(self, fence_app):
        assert len(fence_app.events) == 1
        assert fence_app.events[0].event_type == "status_change"
        assert fence_app.events[0].details["to"] == "new"

    def test_create_new_case_id_format(self, applicant, property_info, fence_details):
        # case_id is an opaque CSPRNG token prefixed with "permit:" — it must
        # not be derivable from submission content, so identical inputs still
        # yield distinct ids.
        app1 = PermitApplication.create_new(PermitType.FENCE, applicant, property_info, fence_details, "springfield-il")
        app2 = PermitApplication.create_new(PermitType.FENCE, applicant, property_info, fence_details, "springfield-il")
        assert app1.case_id.startswith("permit:")
        assert app2.case_id.startswith("permit:")
        assert app1.case_id != app2.case_id

    def test_create_new_reapplication_distinct_id(self, applicant, property_info, fence_details):
        # Sequential submissions with identical inputs must NOT collide —
        # opaque CSPRNG tokens prevent reapplications from silently
        # overwriting the prior case.
        app1 = PermitApplication.create_new(PermitType.FENCE, applicant, property_info, fence_details, "springfield-il")
        app2 = PermitApplication.create_new(PermitType.FENCE, applicant, property_info, fence_details, "springfield-il")
        assert app1.case_id != app2.case_id

    def test_create_new_different_applicant_different_id(self, applicant, property_info, fence_details):
        app1 = PermitApplication.create_new(PermitType.FENCE, applicant, property_info, fence_details, "springfield-il")
        other = ApplicantInfo(
            applicant_id="citizen-002", full_name="Bob Jones",
            address="456 Oak Ave", municipality_id="springfield-il",
        )
        app2 = PermitApplication.create_new(PermitType.FENCE, other, property_info, fence_details, "springfield-il")
        assert app1.case_id != app2.case_id

    def test_to_dict_and_back(self, fence_app):
        d = fence_app.to_dict()
        restored = PermitApplication.from_dict(d)
        assert restored.case_id == fence_app.case_id
        assert restored.status == fence_app.status
        assert restored.permit_type == fence_app.permit_type
        assert restored.applicant.applicant_id == fence_app.applicant.applicant_id

    def test_roundtrip_preserves_events(self, fence_app):
        d = fence_app.to_dict()
        restored = PermitApplication.from_dict(d)
        assert len(restored.events) == len(fence_app.events)
        assert restored.events[0].event_id == fence_app.events[0].event_id


class TestPermitTypes:
    def test_all_types_present(self):
        assert PermitType.FENCE.value == "fence"
        assert PermitType.SHED.value == "shed"
        assert PermitType.WINDOW_REPLACEMENT.value == "window_replacement"
        assert PermitType.GARAGE_DOOR_REPLACEMENT.value == "garage_door_replacement"

    def test_shed_application(self, applicant, property_info, shed_details):
        app = PermitApplication.create_new(PermitType.SHED, applicant, property_info, shed_details, "springfield-il")
        assert app.permit_type == PermitType.SHED
        d = app.to_dict()
        assert d["details"]["shed_size_sqft"] == 120.0

    def test_window_application(self, applicant, property_info, window_details):
        app = PermitApplication.create_new(PermitType.WINDOW_REPLACEMENT, applicant, property_info, window_details, "springfield-il")
        assert app.permit_type == PermitType.WINDOW_REPLACEMENT
        d = app.to_dict()
        assert d["details"]["window_count"] == 3

    def test_garage_door_application(self, applicant, property_info, garage_door_details):
        app = PermitApplication.create_new(PermitType.GARAGE_DOOR_REPLACEMENT, applicant, property_info, garage_door_details, "springfield-il")
        assert app.permit_type == PermitType.GARAGE_DOOR_REPLACEMENT
        d = app.to_dict()
        assert d["details"]["garage_door_facing_street"] is True


class TestPermitDecision:
    def test_decision_to_dict(self, fence_app):
        decision = PermitDecision(
            decision_id="dec:abc123",
            case_id=fence_app.case_id,
            decision=PermitStatus.APPROVED,
            reason=DecisionReason.COMPLIANT,
            rationale="Meets all requirements",
            conditions=["Must maintain 3ft setback"],
            decided_by="staff-001",
            decided_at="2024-01-01T00:00:00.000000Z",
        )
        d = decision.to_dict()
        assert d["decision"] == "approved"
        assert d["reason"] == "compliant"
        assert len(d["conditions"]) == 1


class TestSerializationRoundtrip:
    """Every permit type survives a full to_dict/from_dict roundtrip."""

    @pytest.mark.parametrize("details_fixture", [
        "fence_details", "shed_details", "window_details", "garage_door_details",
    ])
    def test_roundtrip(self, request, applicant, property_info, details_fixture):
        details = request.getfixturevalue(details_fixture)
        permit_type = details.permit_type
        app = PermitApplication.create_new(permit_type, applicant, property_info, details, "springfield-il")
        d = app.to_dict()
        json_str = json.dumps(d)
        parsed = json.loads(json_str)
        restored = PermitApplication.from_dict(parsed)
        assert restored.case_id == app.case_id
        assert restored.permit_type == app.permit_type
        assert restored.status == app.status
        assert len(restored.events) == len(app.events)
