"""
Tests for rules pre-check integration.
"""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.models.permit import (
    ApplicantInfo, PermitApplication, PermitDetails, PermitType, PropertyInfo,
)
from src.permits.rules_precheck import extract_facts, run_precheck, PreCheckResult


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_app(permit_type, **detail_overrides):
    applicant = ApplicantInfo(
        applicant_id="citizen-001", full_name="Jane Smith",
        address="123 Main St", municipality_id="springfield-il",
    )
    prop = PropertyInfo(
        parcel_id="parcel-456", address="123 Main St",
        zoning_district="R-1", lot_size_sqft=8000.0,
    )
    base = {"permit_type": permit_type, "description": "Test permit"}
    base.update(detail_overrides)
    details = PermitDetails(**base)
    return PermitApplication.create_new(permit_type, applicant, prop, details, "springfield-il")


# ===========================================================================
# Fact Extraction
# ===========================================================================

class TestFactExtraction:
    def test_fence_facts(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=5.0, fence_material="cedar", fence_location="rear")
        facts = extract_facts(app)
        assert facts["fence_height_ft"] == 5.0
        assert facts["fence_material"] == "cedar"
        assert facts["permit_type"] == "fence"

    def test_shed_facts(self):
        app = _make_app(PermitType.SHED, shed_size_sqft=120.0, shed_distance_from_property_line_ft=8.0)
        facts = extract_facts(app)
        assert facts["shed_size_sqft"] == 120.0

    def test_window_facts(self):
        app = _make_app(PermitType.WINDOW_REPLACEMENT, window_count=3, window_location="rear", is_historic_window_style=False)
        facts = extract_facts(app)
        assert facts["window_count"] == 3

    def test_garage_door_facts(self):
        app = _make_app(PermitType.GARAGE_DOOR_REPLACEMENT, garage_door_facing_street=True, garage_door_material="steel")
        facts = extract_facts(app)
        assert facts["garage_door_facing_street"] is True

    def test_property_fields_included(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=4.0)
        facts = extract_facts(app)
        assert "zoning_district" in facts
        assert "is_corner_lot" in facts
        assert "is_historic_district" in facts


# ===========================================================================
# Fence Rules
# ===========================================================================

class TestFencePreCheck:
    def test_compliant_fence_passes(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=6.0, fence_material="cedar", fence_location="rear")
        result = run_precheck(app)
        assert result.verdict == "pass"
        assert all(c["passed"] for c in result.checks)

    def test_over_height_fence_fails(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=8.0, fence_material="cedar", fence_location="rear")
        result = run_precheck(app)
        assert result.verdict == "fail"
        blocking = [c for c in result.checks if not c["passed"] and c["blocking"]]
        assert any(c["rule_id"] == "R:fence:height_limit" for c in blocking)

    def test_barbed_wire_blocked(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=4.0, fence_material="barbed_wire", fence_location="rear")
        result = run_precheck(app)
        assert result.verdict == "fail"
        assert any(c["rule_id"] == "R:fence:material_restriction" and not c["passed"] for c in result.checks)

    def test_corner_lot_front_fence_blocked(self):
        applicant = ApplicantInfo(applicant_id="citizen-001", full_name="Jane", address="123 Main", municipality_id="sp")
        prop = PropertyInfo(parcel_id="p1", address="123 Main", is_corner_lot=True)
        details = PermitDetails(permit_type=PermitType.FENCE, description="t", fence_height_ft=4.0, fence_material="cedar", fence_location="front")
        app = PermitApplication.create_new(PermitType.FENCE, applicant, prop, details, "springfield-il")
        result = run_precheck(app)
        assert result.verdict == "fail"

    def test_historic_district_flags(self):
        applicant = ApplicantInfo(applicant_id="citizen-001", full_name="Jane", address="123 Main", municipality_id="sp")
        prop = PropertyInfo(parcel_id="p1", address="123 Main", is_historic_district=True)
        details = PermitDetails(permit_type=PermitType.FENCE, description="t", fence_height_ft=4.0, fence_material="cedar", fence_location="rear")
        app = PermitApplication.create_new(PermitType.FENCE, applicant, prop, details, "springfield-il")
        result = run_precheck(app)
        assert result.verdict == "flag"  # advisory, not blocking
        assert any("historic" in c["rule_id"] and not c["passed"] for c in result.checks)


# ===========================================================================
# Shed Rules
# ===========================================================================

class TestShedPreCheck:
    def test_compliant_shed_passes(self):
        app = _make_app(PermitType.SHED, shed_size_sqft=120.0, shed_distance_from_property_line_ft=8.0)
        result = run_precheck(app)
        assert result.verdict == "pass"

    def test_oversized_shed_fails(self):
        app = _make_app(PermitType.SHED, shed_size_sqft=250.0, shed_distance_from_property_line_ft=8.0)
        result = run_precheck(app)
        assert result.verdict == "fail"
        assert any(c["rule_id"] == "R:shed:size_limit" and not c["passed"] for c in result.checks)

    def test_too_close_to_property_line(self):
        app = _make_app(PermitType.SHED, shed_size_sqft=100.0, shed_distance_from_property_line_ft=3.0)
        result = run_precheck(app)
        assert result.verdict == "fail"
        assert any(c["rule_id"] == "R:shed:setback" and not c["passed"] for c in result.checks)


# ===========================================================================
# Window Rules
# ===========================================================================

class TestWindowPreCheck:
    def test_non_historic_window_passes(self):
        app = _make_app(PermitType.WINDOW_REPLACEMENT, window_count=3, window_location="rear", is_historic_window_style=False)
        result = run_precheck(app)
        assert result.verdict == "pass"

    def test_historic_wrong_style_fails(self):
        applicant = ApplicantInfo(applicant_id="citizen-001", full_name="Jane", address="123 Main", municipality_id="sp")
        prop = PropertyInfo(parcel_id="p1", address="123 Main", is_historic_district=True)
        details = PermitDetails(permit_type=PermitType.WINDOW_REPLACEMENT, description="t", window_count=2, window_location="front_facade", is_historic_window_style=False)
        app = PermitApplication.create_new(PermitType.WINDOW_REPLACEMENT, applicant, prop, details, "springfield-il")
        result = run_precheck(app)
        assert result.verdict == "fail"

    def test_historic_matching_style_passes(self):
        applicant = ApplicantInfo(applicant_id="citizen-001", full_name="Jane", address="123 Main", municipality_id="sp")
        prop = PropertyInfo(parcel_id="p1", address="123 Main", is_historic_district=True)
        details = PermitDetails(permit_type=PermitType.WINDOW_REPLACEMENT, description="t", window_count=2, window_location="front_facade", is_historic_window_style=True)
        app = PermitApplication.create_new(PermitType.WINDOW_REPLACEMENT, applicant, prop, details, "springfield-il")
        result = run_precheck(app)
        assert result.verdict == "pass"


# ===========================================================================
# Garage Door Rules
# ===========================================================================

class TestGarageDoorPreCheck:
    def test_basic_garage_door_passes(self):
        app = _make_app(PermitType.GARAGE_DOOR_REPLACEMENT, garage_door_facing_street=False, garage_door_material="steel")
        result = run_precheck(app)
        assert result.verdict == "pass"

    def test_street_facing_flagged(self):
        applicant = ApplicantInfo(applicant_id="citizen-001", full_name="Jane", address="123 Main", municipality_id="sp")
        prop = PropertyInfo(parcel_id="p1", address="123 Main", is_historic_district=True)
        details = PermitDetails(permit_type=PermitType.GARAGE_DOOR_REPLACEMENT, description="t", garage_door_facing_street=True, garage_door_material="steel")
        app = PermitApplication.create_new(PermitType.GARAGE_DOOR_REPLACEMENT, applicant, prop, details, "springfield-il")
        result = run_precheck(app)
        # Street facing + historic = advisory flags, not blocking
        assert result.verdict == "flag"


# ===========================================================================
# PreCheck Result Structure
# ===========================================================================

class TestPreCheckResult:
    def test_never_auto_decision(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=4.0, fence_material="cedar", fence_location="rear")
        result = run_precheck(app)
        d = result.to_dict()
        assert d["auto_decision"] is False

    def test_includes_facts_evaluated(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=4.0, fence_material="cedar", fence_location="rear")
        result = run_precheck(app)
        assert "fence_height_ft" in result.facts_evaluated

    def test_check_structure(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=4.0, fence_material="cedar", fence_location="rear")
        result = run_precheck(app)
        for check in result.checks:
            assert "rule_id" in check
            assert "description" in check
            assert "passed" in check
            assert "blocking" in check

    def test_summary_text(self):
        app = _make_app(PermitType.FENCE, fence_height_ft=8.0, fence_material="cedar", fence_location="rear")
        result = run_precheck(app)
        assert "Blocked" in result.summary
