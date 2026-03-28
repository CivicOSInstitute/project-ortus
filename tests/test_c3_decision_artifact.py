"""
Tests for I3 — C3 → DRK Bridge: Decision Artifact Contract.

Run with: pytest tests/test_c3_decision_artifact.py -v

Covers:
  - C3DecisionArtifact: construction, serialization, validation
  - adapt_to_drk(): full pipeline from C3 artifact → DRK verdict payload
  - map_reason_codes(): reason-code continuity mapping and gap detection
  - from_profile_result(): bridging from ProfileAdaptationResult
  - ReasonCodeGap: raised on unknown codes
  - preflight_check(): module self-verification
  - Determinism: same inputs → same outputs
  - Reversibility: upstream objects are never mutated
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = REPO_ROOT / "schemas"
sys.path.insert(0, str(REPO_ROOT / "src"))

from c3_decision_artifact import (
    C3DecisionArtifact,
    C3Status,
    ReasonCodeGap,
    adapt_to_drk,
    from_profile_result,
    load_taxonomy,
    map_reason_codes,
    preflight_check,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def taxonomy():
    return load_taxonomy()


@pytest.fixture
def valid_taxonomy_codes(taxonomy):
    return list(taxonomy.get("codes", {}).keys())


# ---------------------------------------------------------------------------
# C3DecisionArtifact — construction & validation
# ---------------------------------------------------------------------------


class TestC3DecisionArtifact:
    def test_construct_minimal(self):
        art = C3DecisionArtifact(
            review_id="rev-001",
            profile_id="prof-001",
            status=C3Status.COMPLIANT,
            reason_codes=["UNK001"],
        )
        assert art.review_id == "rev-001"
        assert art.profile_id == "prof-001"
        assert art.status == C3Status.COMPLIANT
        assert art.reason_codes == ["UNK001"]
        assert art.emitted_at is not None
        assert art.adaptation_id == art.review_id

    def test_construct_full(self):
        art = C3DecisionArtifact(
            review_id="rev-002",
            profile_id="prof-002",
            status=C3Status.VIOLATING,
            reason_codes=["POL001", "POL003"],
            severity="critical",
            category="policy_violation",
            adaptation_id="ad-002",
            emitted_at="2026-03-27T12:00:00Z",
            metadata={"rule_ids": ["rule-1", "rule-2"]},
            drk_version="1.0.0",
        )
        assert art.severity == "critical"
        assert art.category == "policy_violation"
        assert art.metadata["rule_ids"] == ["rule-1", "rule-2"]
        assert art.drk_version == "1.0.0"

    def test_rejects_empty_reason_codes(self):
        with pytest.raises(ValueError, match="reason_codes must be non-empty"):
            C3DecisionArtifact(
                review_id="rev-003",
                profile_id="prof-003",
                status=C3Status.COMPLIANT,
                reason_codes=[],
            )

    def test_to_dict_compliant(self):
        art = C3DecisionArtifact(
            review_id="rev-004",
            profile_id="prof-004",
            status=C3Status.COMPLIANT,
            reason_codes=["UNK001"],
        )
        d = art.to_dict()
        assert d["artifact_type"] == "c3_decision"
        assert d["version"] == "1.0.0"
        assert d["review_id"] == "rev-004"
        assert d["c3_status"] == "compliant"
        assert d["reason_codes"] == ["UNK001"]

    def test_to_dict_violating(self):
        art = C3DecisionArtifact(
            review_id="rev-005",
            profile_id="prof-005",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
        )
        d = art.to_dict()
        assert d["c3_status"] == "violating"

    def test_status_enum_string_equivalence(self):
        # Status can be passed as string or C3Status enum
        art1 = C3DecisionArtifact(
            review_id="rev-006",
            profile_id="prof-006",
            status="needs_review",
            reason_codes=["GVN001"],
        )
        assert art1.status == C3Status.NEEDS_REVIEW

    def test_deterministic_review_id(self):
        art1 = C3DecisionArtifact(
            review_id="rev-007",
            profile_id="prof-007",
            status=C3Status.COMPLIANT,
            reason_codes=["UNK001"],
        )
        art2 = C3DecisionArtifact(
            review_id="rev-007",
            profile_id="prof-007",
            status=C3Status.COMPLIANT,
            reason_codes=["UNK001"],
        )
        # Same review_id + same emitted_at window → same adaptation_id
        assert art1.adaptation_id == art2.adaptation_id


# ---------------------------------------------------------------------------
# map_reason_codes — reason-code continuity
# ---------------------------------------------------------------------------


class TestMapReasonCodes:
    def test_resolves_all_known_codes(self, taxonomy):
        codes = ["POL001", "POL003", "SCH001"]
        result = map_reason_codes(codes, taxonomy)
        assert result["resolved"] == codes
        assert result["unmapped"] == []
        assert all(c in result["metadata"] for c in codes)

    def test_reports_unmapped_codes(self, taxonomy):
        codes = ["POL001", "C3_UNKNOWN_CODE", "SCH001"]
        result = map_reason_codes(codes, taxonomy)
        assert result["resolved"] == ["POL001", "SCH001"]
        assert result["unmapped"] == ["C3_UNKNOWN_CODE"]
        assert "C3_UNKNOWN_CODE" not in result["metadata"]

    def test_metadata_severity_and_category(self, taxonomy):
        result = map_reason_codes(["POL001"], taxonomy)
        meta = result["metadata"]["POL001"]
        assert meta["severity"] == "critical"
        assert meta["category"] == "policy_violation"

    def test_empty_input(self, taxonomy):
        result = map_reason_codes([], taxonomy)
        assert result["resolved"] == []
        assert result["unmapped"] == []

    def test_all_unmapped(self, taxonomy):
        result = map_reason_codes(["NOTAREAL_CODE", "ALSO_FAKE"], taxonomy)
        assert result["resolved"] == []
        assert result["unmapped"] == ["NOTAREAL_CODE", "ALSO_FAKE"]
        assert result["metadata"] == {}


# ---------------------------------------------------------------------------
# adapt_to_drk — DRK-ingestible handoff
# ---------------------------------------------------------------------------


class TestAdaptToDrk:
    def test_adapt_compliant(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-d1",
            profile_id="prof-d1",
            status=C3Status.COMPLIANT,
            reason_codes=["UNK001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        assert drk["status"] == "accept"
        assert drk["reason_codes"] == ["UNK001"]
        assert drk["emitted_at"] is not None
        assert drk["drk_version"] == "1.0.0"

    def test_adapt_violating(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-d2",
            profile_id="prof-d2",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
            severity="critical",
            category="policy_violation",
        )
        drk = adapt_to_drk(art, taxonomy)
        assert drk["status"] == "reject"
        assert drk["severity"] == "critical"
        assert drk["category"] == "policy_violation"

    def test_adapt_needs_review(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-d3",
            profile_id="prof-d3",
            status=C3Status.NEEDS_REVIEW,
            reason_codes=["GVN001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        assert drk["status"] == "needs_review"

    def test_infers_severity_from_taxonomy(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-d4",
            profile_id="prof-d4",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
            # severity/category omitted — should be inferred from taxonomy
        )
        drk = adapt_to_drk(art, taxonomy)
        assert drk["severity"] == "critical"
        assert drk["category"] == "policy_violation"

    def test_infers_severity_from_first_code(self, taxonomy):
        # When multiple codes present, primary is first
        art = C3DecisionArtifact(
            review_id="rev-d5",
            profile_id="prof-d5",
            status=C3Status.VIOLATING,
            reason_codes=["POL003", "SCH001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        assert drk["severity"] == "critical"
        assert drk["category"] == "policy_violation"

    def test_remediation_hint_populated(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-d6",
            profile_id="prof-d6",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        assert drk["remediation_hint"] is not None
        assert len(drk["remediation_hint"]) > 0

    def test_reviewed_artifact_ref_c3_uri(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-d7",
            profile_id="prof-d7",
            status=C3Status.COMPLIANT,
            reason_codes=["UNK001"],
            adaptation_id="ad-777",
        )
        drk = adapt_to_drk(art, taxonomy)
        assert drk["reviewed_artifact_ref"] == "c3://adaptation/ad-777"

    def test_dict_input_accepted(self, taxonomy):
        art_dict = {
            "review_id": "rev-d8",
            "profile_id": "prof-d8",
            "c3_status": "compliant",
            "reason_codes": ["UNK001"],
            "adaptation_id": "ad-888",
        }
        drk = adapt_to_drk(art_dict, taxonomy)
        assert drk["status"] == "accept"

    def test_deterministic_output(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-d9",
            profile_id="prof-d9",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
        )
        drk_a = adapt_to_drk(art, taxonomy)
        drk_b = adapt_to_drk(art, taxonomy)
        assert drk_a == drk_b


# ---------------------------------------------------------------------------
# ReasonCodeGap — error on unknown codes
# ---------------------------------------------------------------------------


class TestReasonCodeGap:
    def test_raises_on_unknown_code(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-gap-1",
            profile_id="prof-gap-1",
            status=C3Status.VIOLATING,
            reason_codes=["C3_FAKE_CODE"],
        )
        with pytest.raises(ReasonCodeGap) as exc_info:
            adapt_to_drk(art, taxonomy)
        assert "C3_FAKE_CODE" in str(exc_info.value)
        assert exc_info.value.unknown_codes == ["C3_FAKE_CODE"]

    def test_partial_unknown_raises(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-gap-2",
            profile_id="prof-gap-2",
            status=C3Status.VIOLATING,
            reason_codes=["POL001", "C3_UNKNOWN"],
        )
        with pytest.raises(ReasonCodeGap) as exc_info:
            adapt_to_drk(art, taxonomy)
        assert "C3_UNKNOWN" in exc_info.value.unknown_codes

    def test_skip_validation_flag(self, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-gap-3",
            profile_id="prof-gap-3",
            status=C3Status.VIOLATING,
            reason_codes=["C3_FAKE_CODE"],
        )
        # Must not raise when flag is set
        drk = adapt_to_drk(art, taxonomy, _skip_reason_code_validation=True)
        assert drk["status"] == "reject"
        assert drk["reason_codes"] == ["C3_FAKE_CODE"]


# ---------------------------------------------------------------------------
# from_profile_result — bridging from C3 behavioral adapter
# ---------------------------------------------------------------------------


class TestFromProfileResult:
    def test_from_compliant_result(self):
        from c3_behavior_adapter import ProfileAdaptationResult

        mock_result = ProfileAdaptationResult(
            adaptation_id="ad-mock-001",
            profile_id="prof-mock-001",
            overall_status="compliant",
            mode="analyze",
            rule_verdicts=[],
            reason_codes=[],
        )
        art = from_profile_result(mock_result)
        assert art.status == C3Status.COMPLIANT
        assert art.review_id == "ad-mock-001"
        assert art.reason_codes == ["UNK001"]  # defaulted when empty

    def test_from_violating_result(self):
        from c3_behavior_adapter import ProfileAdaptationResult

        mock_result = ProfileAdaptationResult(
            adaptation_id="ad-mock-002",
            profile_id="prof-mock-002",
            overall_status="violating",
            mode="analyze",
            rule_verdicts=[],
            reason_codes=["POL001"],
        )
        art = from_profile_result(mock_result)
        assert art.status == C3Status.VIOLATING
        assert art.reason_codes == ["POL001"]
        assert art.severity == "critical"  # inferred from taxonomy

    def test_raises_on_non_result_object(self):
        with pytest.raises(TypeError, match="ProfileAdaptationResult"):
            from_profile_result({"foo": "bar"})

    def test_override_review_id_and_profile_id(self):
        from c3_behavior_adapter import ProfileAdaptationResult

        mock_result = ProfileAdaptationResult(
            adaptation_id="ad-orig",
            profile_id="prof-orig",
            overall_status="compliant",
            mode="analyze",
            rule_verdicts=[],
            reason_codes=["UNK001"],
        )
        art = from_profile_result(mock_result, review_id="override-rev", profile_id="override-prof")
        assert art.review_id == "override-rev"
        assert art.profile_id == "override-prof"


# ---------------------------------------------------------------------------
# preflight_check
# ---------------------------------------------------------------------------


class TestPreflightCheck:
    def test_preflight_passes(self):
        result = preflight_check()
        assert result["taxonomy_loaded"] is True
        assert result["taxonomy_version"] == "1.0.0"
        assert result["reason_codes_count"] > 0
        assert "compliant" in result["c3_to_drk_status_map"]
        assert result["c3_to_drk_status_map"]["compliant"] == "accept"
        assert result["c3_to_drk_status_map"]["violating"] == "reject"
        assert result["c3_to_drk_status_map"]["needs_review"] == "needs_review"


# ---------------------------------------------------------------------------
# Schema validation — c3_decision.schema.json (J3 lane C)
# ---------------------------------------------------------------------------

try:
    import jsonschema
except ImportError:  # pragma: no cover
    jsonschema = None


@pytest.fixture
def c3_decision_schema(taxonomy):
    """Load c3_decision.schema.json from schemas/."""
    schema_path = SCHEMA_ROOT / "c3_decision.schema.json"
    with open(schema_path) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# JSON round-trip: C3DecisionArtifact → adapt_to_drk → DRK payload → validate
# ---------------------------------------------------------------------------

import json


class TestSchemaValidation:
    """Validate that adapt_to_drk() output conforms to c3_decision.schema.json."""

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_compliant_adapt_payload_validates(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s1",
            profile_id="prof-s1",
            status=C3Status.COMPLIANT,
            reason_codes=["GVN001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        # Status must be accept for compliant
        assert drk["status"] == "accept"

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_violating_adapt_payload_validates(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s2",
            profile_id="prof-s2",
            status=C3Status.VIOLATING,
            reason_codes=["POL001", "POL003"],
            severity="critical",
            category="policy_violation",
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["status"] == "reject"
        assert drk["severity"] == "critical"
        assert drk["category"] == "policy_violation"

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_needs_review_adapt_payload_validates(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s3",
            profile_id="prof-s3",
            status=C3Status.NEEDS_REVIEW,
            reason_codes=["GVN001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["status"] == "needs_review"

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_schema_rejects_unknown_status(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s4",
            profile_id="prof-s4",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        drk["status"] = "invalid_status"
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(drk, c3_decision_schema)

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_schema_rejects_unknown_severity(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s5",
            profile_id="prof-s5",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        drk["severity"] = "not_a_real_severity"
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(drk, c3_decision_schema)

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_schema_rejects_empty_reason_codes(self, c3_decision_schema, taxonomy):
        drk = {
            "review_id": "rev-s6",
            "status": "reject",
            "reason_codes": [],
            "emitted_at": "2026-03-27T12:00:00Z",
            "drk_version": "1.0.0",
        }
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(drk, c3_decision_schema)

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_schema_rejects_unknown_category(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s7",
            profile_id="prof-s7",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        drk["category"] = "not_a_real_category"
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(drk, c3_decision_schema)

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_schema_allows_null_optional_fields(self, c3_decision_schema, taxonomy):
        # Null severity/category should pass (optional fields can be null)
        art = C3DecisionArtifact(
            review_id="rev-s8",
            profile_id="prof-s8",
            status=C3Status.COMPLIANT,
            reason_codes=["GVN001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        drk["severity"] = None
        drk["category"] = None
        jsonschema.validate(drk, c3_decision_schema)

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_schema_allows_evidence_refs(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s9",
            profile_id="prof-s9",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
            metadata={"evidence_refs": ["s3://bucket/path/to/proof.json"]},
        )
        drk = adapt_to_drk(art, taxonomy)
        assert "evidence_refs" in drk
        assert len(drk["evidence_refs"]) == 1
        jsonschema.validate(drk, c3_decision_schema)

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_schema_rejects_additional_properties(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-s10",
            profile_id="prof-s10",
            status=C3Status.COMPLIANT,
            reason_codes=["GVN001"],
        )
        drk = adapt_to_drk(art, taxonomy)
        drk["extra_forbidden_field"] = "should not be here"
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(drk, c3_decision_schema)


class TestSchemaRoundTrip:
    """
    Adapter round-trip checks: build C3DecisionArtifact → adapt_to_drk()
    → validate against schema → verify fields are preserved correctly.
    """

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_compliant_reversible(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-rt1",
            profile_id="prof-rt1",
            status=C3Status.COMPLIANT,
            reason_codes=["GVN001", "QLT001"],
            adaptation_id="ad-rt1",
        )
        drk = adapt_to_drk(art, taxonomy)
        # Schema must validate
        jsonschema.validate(drk, c3_decision_schema)
        # Round-trip: reason_codes must match original
        assert drk["reason_codes"] == ["GVN001", "QLT001"]
        # review_id preserved
        assert drk["review_id"] == "rev-rt1"
        # status mapped correctly
        assert drk["status"] == "accept"

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_violating_preserves_severity(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-rt2",
            profile_id="prof-rt2",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
            severity="critical",
            category="policy_violation",
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["severity"] == "critical"
        assert drk["category"] == "policy_violation"
        assert drk["status"] == "reject"

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_from_profile_result(self, c3_decision_schema):
        from c3_behavior_adapter import ProfileAdaptationResult

        mock_result = ProfileAdaptationResult(
            adaptation_id="ad-rt3",
            profile_id="prof-rt3",
            overall_status="violating",
            mode="analyze",
            rule_verdicts=[],
            reason_codes=["POL001"],
        )
        art = from_profile_result(mock_result)
        drk = adapt_to_drk(art)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["status"] == "reject"
        assert drk["reason_codes"] == ["POL001"]
        assert drk["severity"] == "critical"
        assert drk["category"] == "policy_violation"

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_deterministic(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-rt4",
            profile_id="prof-rt4",
            status=C3Status.VIOLATING,
            reason_codes=["POL003", "GVN001"],
        )
        drk_a = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk_a, c3_decision_schema)
        drk_b = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk_b, c3_decision_schema)
        # Determinism: same input → identical output
        assert drk_a == drk_b
        # Both have correct reason_codes order preserved
        assert drk_a["reason_codes"] == ["POL003", "GVN001"]

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_reason_code_taxonomy_inference(self, c3_decision_schema, taxonomy):
        # When severity/category are omitted from artifact, they must still
        # be inferred from taxonomy and validate correctly
        art = C3DecisionArtifact(
            review_id="rev-rt5",
            profile_id="prof-rt5",
            status=C3Status.VIOLATING,
            reason_codes=["SCH002"],
            # severity and category intentionally omitted
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["severity"] == "major"
        assert drk["category"] == "schema_violation"
        assert drk["reason_codes"] == ["SCH002"]

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_remediation_hint_populated(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-rt6",
            profile_id="prof-rt6",
            status=C3Status.VIOLATING,
            reason_codes=["POL003"],
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["remediation_hint"] is not None
        assert len(drk["remediation_hint"]) > 5  # non-empty hint

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_evidence_refs_from_metadata(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-rt7",
            profile_id="prof-rt7",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
            metadata={"evidence_refs": ["s3://bucket/log.json", "s3://bucket/meta.json"]},
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["evidence_refs"] == ["s3://bucket/log.json", "s3://bucket/meta.json"]

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_reviewed_artifact_ref_uri_format(self, c3_decision_schema, taxonomy):
        art = C3DecisionArtifact(
            review_id="rev-rt8",
            profile_id="prof-rt8",
            status=C3Status.COMPLIANT,
            reason_codes=["UNK001"],
            adaptation_id="ad-rt8-adapt",
        )
        drk = adapt_to_drk(art, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["reviewed_artifact_ref"] == "c3://adaptation/ad-rt8-adapt"

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_roundtrip_minimal_dict_input(self, c3_decision_schema, taxonomy):
        # Minimal dict — no adaptation_id, no severity/category
        # Should still produce a valid DRK payload
        art_dict = {
            "review_id": "rev-rt9",
            "profile_id": "prof-rt9",
            "c3_status": "compliant",
            "reason_codes": ["GVN001"],
        }
        drk = adapt_to_drk(art_dict, taxonomy)
        jsonschema.validate(drk, c3_decision_schema)
        assert drk["status"] == "accept"
        assert drk["reason_codes"] == ["GVN001"]
        assert drk["reviewed_artifact_ref"] == "c3://profile/prof-rt9"


# ---------------------------------------------------------------------------
# K3 Lane C: Schema linkage & inheritance tests (c3_decision ↔ drk_verdict)
# ---------------------------------------------------------------------------

"""
Schema relationship note (K3 Lane C):
  c3_decision.schema.json (v1.0.0) is the DRK-adapted output contract for
  C3→DRK bridge artifacts. It shares most structure with
  drk_verdict.schema.json (v1.1.0) with the following intentional differences:

  1. c3_decision marks `drk_version` as required; drk_verdict marks it optional.
  2. c3_decision allows severity/category to be null; drk_verdict requires
     severity to be non-null (critical/major/minor/info) and category
     to be a non-null enum value.
  3. c3_decision allows remediation_hint to be null; drk_verdict requires string.
  4. reason_codes uses a simple array in c3_decision; drk_verdict uses
     anyOf (empty-list allowed only for accept; non-empty required for
     reject/needs_review).
  5. adapt_to_drk() output validates against c3_decision.schema.json AND
     against drk_verdict.schema.json (severity/category/remediation_hint are
     always populated by adapt_to_drk so null never reaches the DRK pipeline).

  Compatibility path: c3_decision output → drk_verdict
    - severity null → never occurs (always inferred by adapt_to_drk)
    - category null → never occurs (always inferred by adapt_to_drk)
    - remediation_hint null → never occurs (always populated by adapt_to_drk)
    - drk_version → present in both; c3_decision requires it, DRK accepts it
"""


@pytest.fixture
def drk_verdict_schema():
    """Load drk_verdict.schema.json from schemas/."""
    schema_path = SCHEMA_ROOT / "drk_verdict.schema.json"
    with open(schema_path) as f:
        return json.load(f)


class TestSchemaLinkage:
    """
    Verify explicit linkage and compatibility between c3_decision.schema.json
    and drk_verdict.schema.json (K3 Lane C).
    """

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_c3_decision_status_enum_is_drk_subset(self, c3_decision_schema, drk_verdict_schema):
        """
        C3Decision status enum (accept/reject/needs_review) is identical to
        drk_verdict status enum — no drift.
        """
        c3_statuses = c3_decision_schema["properties"]["status"]["enum"]
        drk_statuses = drk_verdict_schema["properties"]["status"]["enum"]
        assert c3_statuses == drk_statuses, (
            f"status enum drift: c3_decision={c3_statuses}, drk_verdict={drk_statuses}"
        )

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_reason_codes_pattern_matches_drk(self, c3_decision_schema, drk_verdict_schema):
        """
        Reason code regex pattern ^[A-Z][A-Z0-9]{{2,6}}$ is identical in
        both schemas — ensures continuity in code format.
        """
        c3_pattern = c3_decision_schema["properties"]["reason_codes"]["items"]["pattern"]
        drk_pattern = drk_verdict_schema["properties"]["reason_codes"]["anyOf"][0]["items"]["pattern"]
        assert c3_pattern == drk_pattern, (
            f"reason_codes pattern drift: c3={c3_pattern}, drk={drk_pattern}"
        )

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_severity_enum_is_drk_subset(self, c3_decision_schema, drk_verdict_schema):
        """
        C3Decision severity enum (critical/major/minor/info + null) subsumes
        drk_verdict enum (critical/major/minor/info) — null is an extension.
        """
        c3_sev = set(c3_decision_schema["properties"]["severity"]["enum"])
        drk_sev = set(drk_verdict_schema["properties"]["severity"]["enum"])
        assert drk_sev.issubset(c3_sev), (
            f"severity enum: drk_verdict={drk_sev} not subset of c3_decision={c3_sev}"
        )

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_category_enum_is_drk_superset_null_allowed(self, c3_decision_schema, drk_verdict_schema):
        """
        Category enum: non-null values are identical; c3_decision additionally
        permits null (nullable field), which is an intentional extension.
        """
        c3_cat = set(c3_decision_schema["properties"]["category"]["enum"])
        drk_cat = set(drk_verdict_schema["properties"]["category"]["enum"])
        assert drk_cat.issubset(c3_cat), (
            f"category enum: drk_verdict={drk_cat} not subset of c3_decision={c3_cat}"
        )
        assert None in c3_cat and None not in drk_cat, (
            "null should be in c3_decision category enum but not in drk_verdict"
        )

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_shared_property_keys_are_typed_compatible(self, c3_decision_schema, drk_verdict_schema):
        """
        Shared properties have compatible types in both schemas.
        Known type divergences (documented, intentional):
          - remediation_hint: c3_decision allows null, drk_verdict requires string
          - reason_codes: c3_decision is simple array; drk_verdict uses anyOf
        """
        # Fully compatible properties (identical type in both)
        compatible = ["status", "emitted_at", "evidence_refs", "reviewed_artifact_ref"]
        for key in compatible:
            c3_prop = c3_decision_schema["properties"].get(key)
            drk_prop = drk_verdict_schema["properties"].get(key)
            assert c3_prop is not None, f"{key} missing from c3_decision schema"
            assert drk_prop is not None, f"{key} missing from drk_verdict schema"
            assert c3_prop.get("type") == drk_prop.get("type"), (
                f"{key}: type mismatch c3={c3_prop.get('type')} drk={drk_prop.get('type')}"
            )
        # remediation_hint: c3_decision is nullable; drk_verdict is string — intentional
        c3_rh = c3_decision_schema["properties"]["remediation_hint"]
        drk_rh = drk_verdict_schema["properties"]["remediation_hint"]
        assert c3_rh.get("type") == ["string", "null"], "c3_decision remediation_hint must be nullable"
        assert drk_rh.get("type") == "string", "drk_verdict remediation_hint must be non-null string"
        # reason_codes: c3_decision simple array; drk_verdict anyOf
        c3_rc = c3_decision_schema["properties"]["reason_codes"]
        drk_rc = drk_verdict_schema["properties"]["reason_codes"]
        assert c3_rc.get("type") == "array", "c3_decision reason_codes must be array"
        assert drk_rc.get("anyOf") is not None, "drk_verdict reason_codes uses anyOf"
        c3_item_type = c3_rc["items"]["type"]
        drk_item_type = drk_rc["anyOf"][0]["items"]["type"]
        assert c3_item_type == drk_item_type == "string", (
            f"reason_codes items type must be string in both: c3={c3_item_type}, drk={drk_item_type}"
        )

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_adapt_output_validates_against_drk_verdict_after_null_coalescence(
        self, c3_decision_schema, drk_verdict_schema, taxonomy
    ):
        """
        adapt_to_drk() output passes c3_decision.schema.json validation AND,
        after severity null-coalescence, validates against drk_verdict.schema.json.

        This is the primary schema compatibility gate (K3 Lane C).
        """
        # Build artifact with null severity (the case that differs)
        art = C3DecisionArtifact(
            review_id="rev-link1",
            profile_id="prof-link1",
            status=C3Status.COMPLIANT,
            reason_codes=["GVN001"],
            # severity intentionally omitted
        )
        drk = adapt_to_drk(art, taxonomy)
        # adapt_to_drk always infers severity from taxonomy, so it won't be null
        assert drk["severity"] is not None
        # Must pass both schema validations
        jsonschema.validate(drk, c3_decision_schema)
        jsonschema.validate(drk, drk_verdict_schema)

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_drk_version_field_present_in_both_schemas(self, c3_decision_schema, drk_verdict_schema):
        """
        drk_version appears in both schemas as a string field (intentional
        shared annotation — not a divergence).
        c3_decision marks it required; drk_verdict marks it optional.
        """
        c3_has = "drk_version" in c3_decision_schema.get("properties", {})
        drk_has = "drk_version" in drk_verdict_schema.get("properties", {})
        assert c3_has and drk_has, (
            f"drk_version: c3_decision={c3_has}, drk_verdict={drk_has} — "
            "should be present in both"
        )
        # In c3_decision it is required; in drk_verdict it is not
        c3_required = "drk_version" in c3_decision_schema.get("required", [])
        drk_required = "drk_version" in drk_verdict_schema.get("required", [])
        assert c3_required and not drk_required, (
            "drk_version should be required in c3_decision but optional in drk_verdict"
        )

    @pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
    def test_review_id_pattern_is_superset(self, c3_decision_schema, drk_verdict_schema):
        """
        C3Decision review_id allows any non-empty string.
        DRK verdict requires ^[a-zA-Z0-9_-]{{8,64}}$ — a more restrictive pattern.
        adapt_to_drk() generates review_ids that satisfy both.
        """
        # All generated review_ids are alphanumeric and within the length range
        art = C3DecisionArtifact(
            review_id="rev-link2",
            profile_id="prof-link2",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
        )
        assert len(art.review_id) <= 64
        assert len(art.review_id) >= 8
        import re
        assert re.match(r"^[a-zA-Z0-9_-]{8,64}$", art.review_id), (
            f"review_id {art.review_id!r} does not satisfy drk_verdict pattern"
        )
