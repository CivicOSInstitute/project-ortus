"""
Tests for DRK verdict validation and reason code taxonomy.

Run with:  pytest tests/test_drk_validator.py -v
"""

import json
import textwrap
from pathlib import Path

import pytest

from drk_validator import (
    ReasonCodeNotFound,
    VerdictValidationError,
    derive_category,
    derive_severity,
    load_taxonomy,
    validate_reason_codes,
    validate_verdict,
)

# ---------------------------------------------------------------------------
# Paths (relative to repo root)
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "drk_verdict.schema.json"
TAXONOMY_PATH = REPO_ROOT / "artifacts" / "reason_code_taxonomy.json"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def taxonomy():
    return load_taxonomy(TAXONOMY_PATH)


@pytest.fixture
def valid_verdict():
    return {
        "review_id": "rev_abc123",
        "status": "accept",
        "reason_codes": ["SCH001"],
        "severity": "critical",
        "category": "schema_violation",
        "drk_version": "1.0.0",
        "emitted_at": "2026-03-26T12:00:00Z",
    }


# ---------------------------------------------------------------------------
# Schema: drk_verdict.schema.json
# ---------------------------------------------------------------------------

class TestSchemaExists:
    def test_schema_file_exists(self):
        assert SCHEMA_PATH.exists(), f"Schema not found at {SCHEMA_PATH}"

    def test_schema_is_valid_json(self):
        with open(SCHEMA_PATH) as f:
            data = json.load(f)
        assert "$schema" in data
        assert "title" in data
        assert "properties" in data


# ---------------------------------------------------------------------------
# Taxonomy: reason_code_taxonomy.json
# ---------------------------------------------------------------------------

class TestTaxonomy:
    def test_taxonomy_file_exists(self):
        assert TAXONOMY_PATH.exists(), f"Taxonomy not found at {TAXONOMY_PATH}"

    def test_taxonomy_loads(self, taxonomy):
        assert "codes" in taxonomy
        assert "taxonomy_version" in taxonomy

    def test_all_codes_have_required_fields(self, taxonomy):
        required = {"code", "description", "severity", "category"}
        for code, info in taxonomy["codes"].items():
            missing = required - set(info.keys())
            assert not missing, f"Code {code} missing fields: {missing}"

    def test_all_severity_values_are_valid(self, taxonomy):
        valid = {"critical", "major", "minor", "info"}
        for code, info in taxonomy["codes"].items():
            assert info["severity"] in valid, f"Code {code} has invalid severity {info['severity']!r}"

    def test_all_category_values_are_valid(self, taxonomy):
        valid = {"schema_violation", "policy_violation", "provenance_gap",
                 "content_quality", "governance", "unknown"}
        for code, info in taxonomy["codes"].items():
            assert info["category"] in valid, f"Code {code} has invalid category {info['category']!r}"

    def test_code_key_matches_code_field(self, taxonomy):
        for code, info in taxonomy["codes"].items():
            assert info["code"] == code, f"Key {code!r} != info.code {info['code']!r}"

    def test_reason_code_pattern(self, taxonomy):
        import re
        pattern = re.compile(r"^[A-Z][A-Z0-9]{2,6}$")
        for code in taxonomy["codes"]:
            assert pattern.match(code), f"Code {code!r} does not match pattern"


# ---------------------------------------------------------------------------
# validate_reason_codes
# ---------------------------------------------------------------------------

class TestValidateReasonCodes:
    def test_single_valid_code(self, taxonomy):
        invalid = validate_reason_codes(["SCH001"], taxonomy)
        assert invalid == []

    def test_multiple_valid_codes(self, taxonomy):
        invalid = validate_reason_codes(["SCH001", "POL003", "PRV001", "OVR001"], taxonomy)
        assert invalid == []

    def test_invalid_code_raises(self, taxonomy):
        with pytest.raises(ReasonCodeNotFound) as exc_info:
            validate_reason_codes(["SCH999"], taxonomy)
        assert exc_info.value.code == "SCH999"

    def test_partial_invalid_raises_first(self, taxonomy):
        with pytest.raises(ReasonCodeNotFound) as exc_info:
            validate_reason_codes(["SCH001", "BAD_CODE"], taxonomy)
        assert exc_info.value.code == "BAD_CODE"

    def test_empty_list_does_not_raise(self, taxonomy):
        # Empty list is valid per taxonomy (schema enforces minItems:1 separately)
        invalid = validate_reason_codes([], taxonomy)
        assert invalid == []


# ---------------------------------------------------------------------------
# derive_severity
# ---------------------------------------------------------------------------

class TestDeriveSeverity:
    def test_highest_severity_returned(self, taxonomy):
        # SCH001=critical, SCH002=major — should return critical
        assert derive_severity(["SCH002", "SCH001"], taxonomy) == "critical"

    def test_info_when_no_matches(self, taxonomy):
        assert derive_severity([], taxonomy) == "info"
        assert derive_severity(["UNKNOWN_CODE"], taxonomy) == "info"

    def test_single_code(self, taxonomy):
        assert derive_severity(["POL003"], taxonomy) == "critical"  # policy_violation
        assert derive_severity(["PRV003"], taxonomy) == "minor"


# ---------------------------------------------------------------------------
# derive_category
# ---------------------------------------------------------------------------

class TestDeriveCategory:
    def test_primary_code_category(self, taxonomy):
        assert derive_category(["SCH001"], taxonomy) == "schema_violation"
        assert derive_category(["POL003"], taxonomy) == "policy_violation"

    def test_unknown_when_empty(self, taxonomy):
        assert derive_category([], taxonomy) == "unknown"
        assert derive_category(["UNKNOWN"], taxonomy) == "unknown"


# ---------------------------------------------------------------------------
# validate_verdict
# ---------------------------------------------------------------------------

class TestValidateVerdict:
    def test_valid_accept_verdict(self, valid_verdict):
        result = validate_verdict(valid_verdict)
        assert result["valid"] is True
        assert result["verdict"]["status"] == "accept"

    def test_valid_reject_verdict(self, taxonomy):
        verdict = {
            "review_id": "rev_reject_001",
            "status": "reject",
            "reason_codes": ["SCH001", "POL003"],
            "severity": "critical",
            "category": "schema_violation",
            "remediation_hint": "Fix schema violations and remove PII.",
            "evidence_refs": ["evidence/artifact_001/scan.log"],
            "drk_version": "1.0.0",
            "emitted_at": "2026-03-26T12:00:00Z",
        }
        result = validate_verdict(verdict)
        assert result["valid"] is True

    def test_valid_needs_review_verdict(self):
        verdict = {
            "review_id": "rev_review_001",
            "status": "needs_review",
            "reason_codes": ["GVN001"],
            "severity": "major",
            "category": "governance",
            "remediation_hint": "Obtain governance approval.",
            "drk_version": "1.0.0",
            "emitted_at": "2026-03-26T12:00:00Z",
        }
        result = validate_verdict(verdict)
        assert result["valid"] is True

    def test_missing_required_field(self, valid_verdict):
        # Remove required field 'review_id'
        del valid_verdict["review_id"]
        with pytest.raises(VerdictValidationError) as exc_info:
            validate_verdict(valid_verdict)
        assert any("review_id" in e for e in exc_info.value.errors)

    def test_invalid_status_value(self, valid_verdict):
        valid_verdict["status"] = "maybe"
        with pytest.raises(VerdictValidationError) as exc_info:
            validate_verdict(valid_verdict)
        assert any("status" in e for e in exc_info.value.errors)

    def test_reason_code_not_in_taxonomy(self, valid_verdict):
        valid_verdict["reason_codes"] = ["SCH999"]
        with pytest.raises(ReasonCodeNotFound):
            validate_verdict(valid_verdict)

    def test_reason_code_empty_array_raises_for_reject(self, valid_verdict):
        """Empty reason_codes is valid for accept (clean pass) but invalid for reject."""
        valid_verdict["reason_codes"] = []
        # accept + empty → valid (clean pass, per v1.1.0 spec)
        result = validate_verdict(valid_verdict)
        assert result["valid"] is True
        # reject + empty → raises (core gate rule)
        valid_verdict["status"] = "reject"
        with pytest.raises(VerdictValidationError):
            validate_verdict(valid_verdict)

    def test_reason_code_pattern_invalid(self, valid_verdict):
        valid_verdict["reason_codes"] = ["lowercase"]
        with pytest.raises(VerdictValidationError):
            validate_verdict(valid_verdict)

    def test_skip_reason_code_check(self, valid_verdict):
        valid_verdict["reason_codes"] = ["SCH999"]
        result = validate_verdict(valid_verdict, skip_reason_code_check=True)
        assert result["valid"] is True

    def test_unknown_additional_property_rejected(self, valid_verdict):
        valid_verdict["extra_field"] = "not allowed"
        with pytest.raises(VerdictValidationError) as exc_info:
            validate_verdict(valid_verdict)
        assert any("extra_field" in e for e in exc_info.value.errors)

    def test_review_id_pattern_rejected(self, valid_verdict):
        valid_verdict["review_id"] = "ab"  # too short, min 8 chars
        with pytest.raises(VerdictValidationError) as exc_info:
            validate_verdict(valid_verdict)
        assert any("review_id" in e for e in exc_info.value.errors)


# ---------------------------------------------------------------------------
# Integration: round-trip via schema and taxonomy
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_taxonomy_codes_all_pass_schema_pattern(self, taxonomy):
        import re
        pattern = re.compile(r"^[A-Z][A-Z0-9]{2,6}$")
        for code in taxonomy["codes"]:
            assert pattern.match(code), f"Taxonomy code {code!r} fails verdict schema pattern"

    def test_all_taxonomy_severities_resolve_in_derive(self, taxonomy):
        for code in taxonomy["codes"]:
            sev = taxonomy["codes"][code]["severity"]
            derived = derive_severity([code], taxonomy)
            assert derived == sev, f"derive_severity({code!r}) = {derived!r}, expected {sev!r}"
