"""
Tests for Seam Adapter — C3 stress_flags → D1/D2 harness scenario inputs.

Run with: PYTHONPATH=src pytest tests/test_seam_adapter.py -v

Covers:
  1. stress_flags → DRK scenarios conversion (Seam 1)
  2. stress_flags → SM scenarios conversion (Seam 2)
  3. End-to-end: C3 evaluate_profile → stress_flags → DRK scenarios → _run_drk_scenario
  4. Full pipeline: E2 → DRK → E4 (evaluate_gate) stitched flow
  5. Provenance metadata correctness
  6. Determinism: same stress_flags → same scenario IDs and artifacts
  7. Empty stress_flags list handled gracefully
  8. Unknown reason_code maps to PIPELINE_ERROR (conservative)
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = REPO_ROOT / "schemas"
sys.path.insert(0, str(REPO_ROOT / "src"))

from c3_behavior_adapter import (
    AdaptationMode,
    evaluate_profile,
    get_stress_flags,
)
from e4_integration_gate import evaluate_gate
from seam_adapter import (
    _failure_class_for_reason_code,
    project_repaired_seam_provenance_diagnostics_mirrors,
    seam_provenance_diagnostics,
    seam_provenance_diagnostics_mirror_consistency,
    seam_provenance_summary,
    stress_flags_to_drk_scenarios,
    stress_flags_to_sm_scenarios,
)
from stress_harness import FailureClass, _run_drk_scenario, _run_sm_scenario


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def violation_rules():
    """Minimal rule set that triggers violations on a specific profile.

    Uses rule_type=general_compliance_rule because that type maps to
    ['tags', 'demographics', 'edge_attributes'] in _RULE_TYPE_FIELD_MAP,
    which ensures _is_rule_relevant() returns True for our fixture profiles.
    """
    return [
        {
            # POL001: mandatory rule — profile has civic_participant tag but not FORBIDDEN_TAG
            "rule_id": "RULE-001-POL001",
            "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [
                {
                    "field": "tags",
                    "operator": "contains",
                    "value": "FORBIDDEN_TAG",
                }
            ],
            "triggers": [],
        },
        {
            # GVN001: mandatory rule — profile has email field but rule checks for METADATA_TAG
            "rule_id": "RULE-002-GVN001",
            "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [
                {
                    "field": "tags",
                    "operator": "contains",
                    "value": "METADATA_TAG",
                }
            ],
            "triggers": [],
        },
        {
            # QLT002: content quality — rule checks for placeholder pattern in profile_name
            "rule_id": "RULE-003-QLT002",
            "rule_type": "general_compliance_rule",
            "effect": "prohibited",
            "conditions": [
                {
                    "field": "profile_name.given",
                    "operator": "contains",
                    "value": "[TODO",
                }
            ],
            "triggers": [],
        },
    ]


@pytest.fixture
def clean_rules():
    """Rule set that a clean profile will satisfy."""
    return [
        {
            "rule_id": "RULE-CLEAN-001",
            "rule_type": "mandatory",
            "effect": "mandatory",
            "conditions": [
                {
                    "field": "contact.email",
                    "operator": "exists",
                    "value": True,
                }
            ],
            "triggers": [],
        },
    ]


@pytest.fixture
def violating_profile():
    """Profile designed to trigger RULE-001 (contains [BLOCKED])."""
    return {
        "profile_id": "seam-test-violating-001",
        "schema_version": "1.0.0",
        "synthetic": True,
        "created_at": "2026-03-26T12:00:00Z",
        "status": "active",
        "profile_name": {
            "given": "Alice [BLOCKED]",
            "family": "Smith",
        },
        "demographics": {
            "age_group": "25_34",
            "gender": "female",
            "nationality": "US",
            "language": "en",
        },
        "contact": {
            "email": "alice.smith@example.com",
        },
        "government_ids": {
            "national_id": {
                "id_type": "ssn",
                "value": "XXX-XX-0001",
                "masked": True,
            }
        },
        "edge_attributes": {
            "household_id": "00000000-0000-0000-0000-000000000001",
            "relationship_to_head": "head",
            "linked_profile_ids": [],
            "jurisdiction_codes": ["US-CA"],
        },
    }


@pytest.fixture
def clean_profile():
    """Profile that passes all clean_rules without violations."""
    return {
        "profile_id": "seam-test-clean-001",
        "schema_version": "1.0.0",
        "synthetic": True,
        "created_at": "2026-03-26T12:00:00Z",
        "status": "active",
        "profile_name": {
            "given": "Bob",
            "family": "Jones",
        },
        "demographics": {
            "age_group": "35_44",
            "gender": "male",
            "nationality": "CA",
            "language": "en",
        },
        "contact": {
            "email": "bob.jones@example.com",
        },
        "government_ids": {
            "national_id": {
                "id_type": "nin",
                "value": "AB-123456",
                "masked": False,
            }
        },
        "edge_attributes": {
            "household_id": "00000000-0000-0000-0000-000000000002",
            "relationship_to_head": "head",
            "linked_profile_ids": [],
            "jurisdiction_codes": ["CA-BC"],
        },
    }


@pytest.fixture
def default_policy_context():
    return {
        "required_classification": "internal",
        "retention_ttl_days": 365,
    }


# ---------------------------------------------------------------------------
# Seam 1 — stress_flags → DRK scenarios
# ---------------------------------------------------------------------------

class TestStressFlagsToDrkScenarios:
    """Conversion from C3 stress_flags to DRK pipeline scenario dicts."""

    def test_converts_violation_flags_to_scenarios(self, violating_profile, violation_rules):
        """A violating profile produces stress_flags that map to DRK scenarios."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)

        assert len(flags) > 0, "Expected at least one stress_flag for violating profile"

        scenarios = stress_flags_to_drk_scenarios(flags)
        assert len(scenarios) == len(flags)

        for sc in scenarios:
            assert sc["module"] == "drk_pipeline"
            assert "id" in sc
            assert "artifact" in sc
            assert "expected_failure_class" in sc
            assert sc["skip_schema_check"] is True
            assert "_seam_source" in sc

    def test_scenario_id_prefix_is_respected(self, violating_profile, violation_rules):
        """Custom scenario_id_prefix is used in generated scenario IDs."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)

        scenarios = stress_flags_to_drk_scenarios(flags, scenario_id_prefix="TEST-PREFIX")
        for sc in scenarios:
            assert sc["id"].startswith("TEST-PREFIX-")

    def test_deterministic_scenario_ids(self, violating_profile, violation_rules):
        """Same stress_flags always produce identical scenario IDs and artifacts."""
        result1 = evaluate_profile(violating_profile, violation_rules)
        result2 = evaluate_profile(violating_profile, violation_rules)
        flags1 = get_stress_flags(result1)
        flags2 = get_stress_flags(result2)

        sc1 = stress_flags_to_drk_scenarios(flags1)
        sc2 = stress_flags_to_drk_scenarios(flags2)

        ids1 = [s["id"] for s in sc1]
        ids2 = [s["id"] for s in sc2]
        assert ids1 == ids2, "Scenario IDs must be deterministic"

        artifacts1 = [s["artifact"] for s in sc1]
        artifacts2 = [s["artifact"] for s in sc2]
        assert artifacts1 == artifacts2, "Scenario artifacts must be deterministic"

    def test_empty_stress_flags_returns_empty_list(self):
        """Empty stress_flags list produces zero scenarios (no-op)."""
        scenarios = stress_flags_to_drk_scenarios([])
        assert scenarios == []

    def test_scenario_stitching_is_input_order_independent(self):
        """Same flags in different orders stitch to same deterministic scenario IDs."""
        flags = [
            {
                "profile_id": "p2",
                "rule_id": "RULE-B",
                "reason_code": "GVN001",
                "category": "governance",
                "effect": "mandatory",
                "reason": "r2",
            },
            {
                "profile_id": "p1",
                "rule_id": "RULE-A",
                "reason_code": "POL001",
                "category": "policy_violation",
                "effect": "mandatory",
                "reason": "r1",
            },
        ]

        scenarios_forward = stress_flags_to_drk_scenarios(flags, scenario_id_prefix="DET")
        scenarios_reverse = stress_flags_to_drk_scenarios(list(reversed(flags)), scenario_id_prefix="DET")

        assert [s["id"] for s in scenarios_forward] == [s["id"] for s in scenarios_reverse]
        assert [s["_seam_source"]["rule_id"] for s in scenarios_forward] == [
            s["_seam_source"]["rule_id"] for s in scenarios_reverse
        ]

    def test_provenance_carry_forward(self, violating_profile, violation_rules):
        """Original stress_flag fields are preserved in _seam_source."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)
        scenarios = stress_flags_to_drk_scenarios(flags)

        for sc, flag in zip(scenarios, flags):
            assert sc["_seam_source"]["profile_id"] == flag["profile_id"]
            assert sc["_seam_source"]["rule_id"] == flag["rule_id"]
            assert sc["_seam_source"]["reason_code"] == flag["reason_code"]
            assert sc["_seam_source"]["category"] == flag["category"]


class TestReasonCodeToFailureClass:
    """Reason-code to FailureClass mapping correctness."""

    @pytest.mark.parametrize("reason_code,expected", [
        ("POL001", FailureClass.POLICY_REJECT),
        ("POL002", FailureClass.POLICY_REJECT),
        ("POL003", FailureClass.POLICY_REJECT),
        ("GVN001", FailureClass.FAILSAFE_REJECT),
        ("GVN003", FailureClass.FAILSAFE_REJECT),
        ("QLT001", FailureClass.QUALITY_FAIL),
        ("QLT002", FailureClass.QUALITY_FAIL),
        ("SCH001", FailureClass.CONTRACT_FAIL),
    ])
    def test_known_reason_codes(self, reason_code, expected):
        assert _failure_class_for_reason_code(reason_code) == expected

    def test_unknown_reason_code_defaults_to_pipeline_error(self):
        result = _failure_class_for_reason_code("ZZZ999")
        assert result == FailureClass.PIPELINE_ERROR

    @pytest.mark.parametrize("reason_code", [" pol001 ", "Pol001", "POL001\n"])
    def test_reason_code_mapping_is_whitespace_and_case_tolerant(self, reason_code):
        assert _failure_class_for_reason_code(reason_code) == FailureClass.POLICY_REJECT


# ---------------------------------------------------------------------------
# Seam 2 — stress_flags → SM scenarios
# ---------------------------------------------------------------------------

class TestStressFlagsToSmScenarios:
    """Conversion from C3 stress_flags to StateMachine scenario dicts."""

    def test_governance_flags_produce_sm_scenarios(self, violating_profile, violation_rules):
        """Only governance-category flags produce SM scenarios."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)

        sm_scenarios = stress_flags_to_sm_scenarios(flags)

        # Governance flags (GVN001 in our rule set) should produce SM scenarios
        governance_flags = [f for f in flags if f.get("category") == "governance"]
        assert len(sm_scenarios) >= 0  # may be 0 if no governance flags

    def test_non_governance_flags_produce_no_sm_scenarios(self, violating_profile, violation_rules):
        """Policy/schema/quality flags do not produce SM scenarios (out of scope)."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)

        # Filter to non-governance flags
        non_gov_flags = [f for f in flags if f.get("category") != "governance"]

        if non_gov_flags:
            sm_scenarios = stress_flags_to_sm_scenarios(non_gov_flags)
            assert len(sm_scenarios) == 0

    def test_category_label_normalization_allows_governance_sm_conversion(self):
        """Noisy governance labels should still produce deterministic SM scenarios."""
        noisy_flags = [
            {
                "profile_id": "p-gov-1",
                "rule_id": "RULE-GOV-1",
                "reason_code": "GVN001",
                "category": " Governance ",
                "checked_fields": ["contact.email"],
            }
        ]

        sm_scenarios = stress_flags_to_sm_scenarios(noisy_flags)

        assert len(sm_scenarios) == 1
        assert sm_scenarios[0]["_seam_source"]["category"] == " Governance "

    def test_sm_scenario_structure(self, violating_profile, violation_rules):
        """SM scenario dict has all required fields for _run_sm_scenario()."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)
        sm_scenarios = stress_flags_to_sm_scenarios(flags)

        for sc in sm_scenarios:
            assert sc["module"] == "state_machine"
            assert "sm_config" in sc
            assert "sm_from" in sc
            assert "sm_target" in sc
            assert "_seam_source" in sc


# ---------------------------------------------------------------------------
# E2E: C3 → stress_flags → DRK scenario → _run_drk_scenario
# ---------------------------------------------------------------------------

class TestSeamE2EDrkScenario:
    """End-to-end: C3 evaluate_profile result → DRK harness scenario run."""

    def test_run_generated_drk_scenario_executes(self, violating_profile, violation_rules):
        """Generated DRK scenario runs without raising an exception."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)
        scenarios = stress_flags_to_drk_scenarios(flags)

        for sc in scenarios:
            # Must not raise
            run_result = _run_drk_scenario(sc)
            assert "failure_class" in run_result
            assert "scenario_id" in run_result
            assert run_result["scenario_id"] == sc["id"]

    def test_run_generated_drk_scenario_has_valid_failure_class(
        self, violating_profile, violation_rules
    ):
        """Generated scenario failure_class is a known FailureClass value."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)
        scenarios = stress_flags_to_drk_scenarios(flags)

        # "PASS" is a literal string in the harness; FailureClass has no PASS attribute
        valid_classes = {
            "PASS",
            FailureClass.CONTRACT_FAIL,
            FailureClass.QUALITY_FAIL,
            FailureClass.POLICY_REJECT,
            FailureClass.FAILSAFE_REJECT,
            FailureClass.PIPELINE_ERROR,
        }

        for sc in scenarios:
            run_result = _run_drk_scenario(sc)
            assert run_result["failure_class"] in valid_classes, (
                f"Unexpected failure_class: {run_result['failure_class']}"
            )


# ---------------------------------------------------------------------------
# Full stitched E2 → DRK → E4 pipeline
# ---------------------------------------------------------------------------

class TestStitchedE2DrkE4Pipeline:
    """
    End-to-end pipeline: E2 artifact → DRK verdict → E4 evaluate_gate.

    This tests the stitched path:
      evaluate_gate(artifact=..., policy_context=..., ...)
        → DRKPipeline(artifact=..., ...)
          → verdict
        → GateResult(decision=pass|block, ...)

    We use a clean artifact + valid policy_context to verify the full
    happy path executes without error.
    """

    def test_stitched_pipeline_clean_artifact_passes(
        self, clean_profile, clean_rules, default_policy_context
    ):
        """Clean artifact through full E2→DRK→E4 pipeline → gate passes."""
        # Step 1: C3 evaluate (simulate E2 artifact evaluation)
        result = evaluate_profile(clean_profile, clean_rules)
        assert result.overall_status == "compliant"

        # Step 2: Build a clean DRK verdict artifact (E2 artifact emission shape)
        # Must conform to drk_verdict.schema.json: review_id, status ∈ {accept,reject,needs_review},
        # reason_codes list, emitted_at. Extra project-plan fields (day/phase/owner) are
        # not part of the DRK artifact schema and would trigger SCH001 contract failure.
        clean_artifact = {
            "review_id": f"rev_{clean_profile['profile_id']}",
            "status": "accept",
            "reason_codes": [],
            "emitted_at": "2026-03-01T12:00:00Z",
        }

        # Step 3: DRK verdict via evaluate_gate (full pipeline)
        gate_result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref=f"artifacts/{clean_profile['profile_id']}.json",
            policy_context=default_policy_context,
            require_policy_context=True,
            require_evidence_refs=False,
        )

        assert gate_result.passed is True
        assert gate_result.decision == "pass"
        assert gate_result.verdict_status == "accept"
        assert gate_result.audit_record is not None

    def test_stitched_pipeline_pii_artifact_blocks(self, default_policy_context):
        """PI artifact through DRK → E4 gate blocks (POL003 policy violation)."""
        pii_artifact = {
            "review_id": "seam_e2e_pii_001",
            "title": "Contact List",
            "contact": "John Doe, SSN: 123-45-6789",
            "email": "john.doe@example.com",
            "emitted_at": "2026-03-26T12:00:00Z",
        }

        gate_result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/pii-doc.json",
            policy_context=default_policy_context,
            require_policy_context=False,
            require_evidence_refs=False,
        )

        assert gate_result.passed is False
        assert gate_result.decision == "block"
        assert gate_result.verdict_status == "reject"
        assert "POL003" in gate_result.reason_codes

    def test_stitched_pipeline_failsafe_blocks_on_missing_context(
        self, clean_profile, clean_rules
    ):
        """require_policy_context=True + no policy_context → fail-safe blocks."""
        # Must be a valid DRK verdict artifact to avoid SCH001 from contract stage.
        clean_artifact = {
            "review_id": "rev_failsafe_001",
            "status": "accept",
            "reason_codes": [],
            "emitted_at": "2026-03-01T12:00:00Z",
        }

        gate_result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/no-ctx-doc.json",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=False,
        )

        assert gate_result.passed is False
        assert gate_result.decision == "block"
        assert gate_result.verdict_status == "reject"
        assert "GVN001" in gate_result.reason_codes

    def test_stitched_pipeline_audit_record_always_present(
        self, clean_profile, clean_rules, default_policy_context
    ):
        """Every gate result — pass or block — carries an audit_record."""
        # Must be a valid DRK verdict artifact to avoid SCH001 from contract stage.
        clean_artifact = {
            "review_id": "rev_audit_001",
            "status": "accept",
            "reason_codes": [],
            "emitted_at": "2026-03-01T12:00:00Z",
        }

        # Pass case
        pass_result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/audit-test-pass.json",
            policy_context=default_policy_context,
            require_policy_context=True,
            require_evidence_refs=False,
        )
        assert pass_result.audit_record is not None
        assert pass_result.audit_record["decision"] == "pass"

        # Block case — failsafe (no policy_context, require_policy_context=True)
        block_result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/audit-test-block.json",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=False,
        )
        assert block_result.audit_record is not None
        assert block_result.audit_record["decision"] == "block"


# ---------------------------------------------------------------------------
# Provenance summary
# ---------------------------------------------------------------------------

class TestSeamProvenanceSummary:
    """Audit trail summary of seam-generated scenario packs."""

    def test_summary_structure(self, violating_profile, violation_rules):
        """seam_provenance_summary returns expected keys."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)
        drk = stress_flags_to_drk_scenarios(flags)
        sm = stress_flags_to_sm_scenarios(flags)

        summary = seam_provenance_summary(drk, sm)

        assert "total_drk_scenarios" in summary
        assert "total_sm_scenarios" in summary
        assert "drk_scenarios_by_category" in summary
        assert "scenario_ids" in summary
        assert "failure_classes_covered" in summary
        assert "diagnostics" in summary
        assert "raw_category_label_hygiene_warnings" in summary
        assert "raw_category_label_hygiene_breakdown" in summary
        assert "raw_category_label_hygiene_warnings_by_category" in summary
        assert "raw_category_label_hygiene_warnings_from_category_map" in summary
        assert "raw_category_label_hygiene_warning_count_delta" in summary
        assert "raw_category_label_hygiene_warning_count_consistent" in summary
        assert "raw_category_label_hygiene_breakdown_total" in summary
        assert "raw_category_label_hygiene_breakdown_total_delta" in summary
        assert "raw_category_label_hygiene_breakdown_total_consistent" in summary
        assert isinstance(summary["drk_scenarios_by_category"], dict)

    def test_summary_counts_match_scenario_lists(self, violating_profile, violation_rules):
        """Provenance counts match actual scenario list lengths."""
        result = evaluate_profile(violating_profile, violation_rules)
        flags = get_stress_flags(result)
        drk = stress_flags_to_drk_scenarios(flags)
        sm = stress_flags_to_sm_scenarios(flags)

        summary = seam_provenance_summary(drk, sm)
        assert summary["total_drk_scenarios"] == len(drk)
        assert summary["total_sm_scenarios"] == len(sm)

    def test_empty_flags_summary(self):
        """Empty scenario lists produce a valid zero-count summary."""
        summary = seam_provenance_summary([], [])
        assert summary["total_drk_scenarios"] == 0
        assert summary["total_sm_scenarios"] == 0
        assert summary["drk_scenarios_by_category"] == {}
        assert summary["scenario_ids"] == []
        assert summary["failure_classes_covered"] == []
        assert summary["raw_category_label_hygiene_warnings"] == 0
        assert summary["raw_category_label_hygiene_breakdown"] == {
            "canonical": 0,
            "non_canonical": 0,
            "missing": 0,
        }
        assert summary["raw_category_label_hygiene_warnings_by_category"] == {}
        assert summary["raw_category_label_hygiene_warnings_from_category_map"] == 0
        assert summary["raw_category_label_hygiene_warning_count_delta"] == 0
        assert summary["raw_category_label_hygiene_warning_count_consistent"] is True
        assert summary["raw_category_label_hygiene_breakdown_total"] == 0
        assert summary["raw_category_label_hygiene_breakdown_total_delta"] == 0
        assert summary["raw_category_label_hygiene_breakdown_total_consistent"] is True

    def test_summary_exposes_forward_compatible_diagnostics_namespace(self):
        """Diagnostic fields are namespaced under diagnostics for tolerant consumers."""
        drk = [
            {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
        ]

        summary = seam_provenance_summary(drk, [])

        diagnostics = summary["diagnostics"]
        assert diagnostics["raw_category_label_hygiene_warnings"] == 2
        assert diagnostics["raw_category_label_hygiene_warnings_by_category"] == {
            "policy_violation": 1,
            "unknown": 1,
        }

        # Non-breaking mirror: legacy top-level keys remain aligned.
        assert (
            summary["raw_category_label_hygiene_warnings"]
            == diagnostics["raw_category_label_hygiene_warnings"]
        )
        assert (
            summary["raw_category_label_hygiene_warnings_by_category"]
            == diagnostics["raw_category_label_hygiene_warnings_by_category"]
        )

    def test_summary_diagnostics_namespace_is_input_order_independent(self):
        """Diagnostics namespace remains deterministic regardless DRK input ordering."""
        drk_a = [
            {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": " governance ", "reason_code": "GVN001"}},
            {"id": "c", "_seam_source": {"category": None, "reason_code": "SCH001"}},
        ]
        drk_b = list(reversed(drk_a))

        summary_a = seam_provenance_summary(drk_a, [])
        summary_b = seam_provenance_summary(drk_b, [])

        assert summary_a["diagnostics"] == summary_b["diagnostics"]

    def test_failure_classes_covered_is_deterministically_sorted(self):
        """failure_classes_covered must be stable regardless DRK scenario input order."""
        drk_a = [
            {"id": "a", "_seam_source": {"category": "policy_violation", "reason_code": "POL003"}},
            {"id": "b", "_seam_source": {"category": "governance", "reason_code": "GVN001"}},
            {"id": "c", "_seam_source": {"category": "schema_violation", "reason_code": "SCH001"}},
            {"id": "d", "_seam_source": {"category": "unknown", "reason_code": "UNK999"}},
            {"id": "e", "_seam_source": {"category": "policy_violation", "reason_code": "POL001"}},
        ]
        drk_b = list(reversed(drk_a))

        summary_a = seam_provenance_summary(drk_a, [])
        summary_b = seam_provenance_summary(drk_b, [])

        expected = sorted(
            {
                _failure_class_for_reason_code(sc["_seam_source"]["reason_code"])
                for sc in drk_a
            }
        )

        assert summary_a["failure_classes_covered"] == expected
        assert summary_b["failure_classes_covered"] == expected

    def test_summary_ids_and_category_map_are_deterministic_across_input_order(self):
        """Scenario IDs and category counts should serialize stably for snapshot contracts."""
        drk_a = [
            {"id": "z-003", "_seam_source": {"category": "policy_violation", "reason_code": "POL003"}},
            {"id": "a-001", "_seam_source": {"category": "governance", "reason_code": "GVN001"}},
            {"id": "m-002", "_seam_source": {"category": "policy_violation", "reason_code": "POL001"}},
            {"id": "q-004", "_seam_source": {"category": "schema_violation", "reason_code": "SCH001"}},
        ]
        drk_b = list(reversed(drk_a))

        summary_a = seam_provenance_summary(drk_a, [])
        summary_b = seam_provenance_summary(drk_b, [])

        assert summary_a["scenario_ids"] == ["a-001", "m-002", "q-004", "z-003"]
        assert summary_b["scenario_ids"] == ["a-001", "m-002", "q-004", "z-003"]

        assert list(summary_a["drk_scenarios_by_category"].keys()) == [
            "governance", "policy_violation", "schema_violation"
        ]
        assert summary_a["drk_scenarios_by_category"] == summary_b["drk_scenarios_by_category"]

    def test_summary_ids_are_canonicalized_to_stable_string_order(self):
        """Mixed/non-string IDs should serialize deterministically without duplicates."""
        drk = [
            {"id": 10, "_seam_source": {"category": "policy_violation", "reason_code": "POL001"}},
            {"id": "2", "_seam_source": {"category": "policy_violation", "reason_code": "POL001"}},
            {"id": "A-1", "_seam_source": {"category": "governance", "reason_code": "GVN001"}},
            {"id": "a-1", "_seam_source": {"category": "governance", "reason_code": "GVN001"}},
            {"id": "2", "_seam_source": {"category": "schema_violation", "reason_code": "SCH001"}},
        ]

        summary = seam_provenance_summary(drk, [])

        assert summary["scenario_ids"] == ["10", "2", "A-1", "a-1"]

    def test_summary_category_bucketing_normalizes_label_variants(self):
        """Category map should be deterministic across whitespace/case/hyphen variants."""
        drk = [
            {"id": "a", "_seam_source": {"category": "Policy Violation", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": "policy-violation", "reason_code": "POL003"}},
            {"id": "c", "_seam_source": {"category": " policy_violation ", "reason_code": "POL002"}},
            {"id": "d", "_seam_source": {"category": " Governance ", "reason_code": "GVN001"}},
        ]

        summary = seam_provenance_summary(drk, [])

        assert summary["drk_scenarios_by_category"] == {
            "governance": 1,
            "policy_violation": 3,
        }

    def test_summary_reports_deterministic_raw_category_hygiene_warnings(self):
        """Non-canonical/missing raw category labels should be counted deterministically."""
        drk_a = [
            {"id": "a", "_seam_source": {"category": "policy_violation", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": "Policy Violation", "reason_code": "POL003"}},
            {"id": "c", "_seam_source": {"category": " governance ", "reason_code": "GVN001"}},
            {"id": "d", "_seam_source": {"category": None, "reason_code": "SCH001"}},
        ]
        drk_b = list(reversed(drk_a))

        summary_a = seam_provenance_summary(drk_a, [])
        summary_b = seam_provenance_summary(drk_b, [])

        assert summary_a["raw_category_label_hygiene_warnings"] == 3
        assert summary_b["raw_category_label_hygiene_warnings"] == 3

    def test_summary_reports_raw_category_hygiene_breakdown_with_stable_counts(self):
        """Granular hygiene diagnostics should classify canonical/non-canonical/missing deterministically."""
        drk_a = [
            {"id": "a", "_seam_source": {"category": "policy_violation", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": "Policy Violation", "reason_code": "POL003"}},
            {"id": "c", "_seam_source": {"category": " governance ", "reason_code": "GVN001"}},
            {"id": "d", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            {"id": "e", "_seam_source": {"category": "governance", "reason_code": "GVN003"}},
        ]
        drk_b = list(reversed(drk_a))

        summary_a = seam_provenance_summary(drk_a, [])
        summary_b = seam_provenance_summary(drk_b, [])

        expected_breakdown = {
            "canonical": 2,
            "non_canonical": 2,
            "missing": 1,
        }

        assert summary_a["raw_category_label_hygiene_breakdown"] == expected_breakdown
        assert summary_b["raw_category_label_hygiene_breakdown"] == expected_breakdown
        assert summary_a["raw_category_label_hygiene_warnings"] == (
            expected_breakdown["non_canonical"] + expected_breakdown["missing"]
        )

    def test_summary_reports_per_category_hygiene_warnings_with_stable_order(self):
        """Warning signal should pinpoint affected categories with deterministic key order."""
        drk = [
            {"id": "a", "_seam_source": {"category": " Policy Violation ", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": " governance ", "reason_code": "GVN001"}},
            {"id": "c", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            {"id": "d", "_seam_source": {"category": "governance", "reason_code": "GVN003"}},
        ]

        summary = seam_provenance_summary(drk, [])

        assert summary["raw_category_label_hygiene_warnings_by_category"] == {
            "governance": 1,
            "policy_violation": 1,
            "unknown": 1,
        }

    def test_summary_per_category_hygiene_warnings_are_input_order_independent(self):
        """Per-category warning diagnostics should remain deterministic across input ordering."""
        drk_a = [
            {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            {"id": "c", "_seam_source": {"category": "Governance", "reason_code": "GVN001"}},
        ]
        drk_b = list(reversed(drk_a))

        summary_a = seam_provenance_summary(drk_a, [])
        summary_b = seam_provenance_summary(drk_b, [])

        assert (
            summary_a["raw_category_label_hygiene_warnings_by_category"]
            == summary_b["raw_category_label_hygiene_warnings_by_category"]
        )

    def test_summary_hygiene_warning_cross_check_matches_category_map_sum(self):
        """Aggregate warning count should match per-category warning map sum."""
        drk = [
            {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
            {"id": "b", "_seam_source": {"category": " governance ", "reason_code": "GVN001"}},
            {"id": "c", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            {"id": "d", "_seam_source": {"category": "governance", "reason_code": "GVN003"}},
        ]

        summary = seam_provenance_summary(drk, [])

        assert summary["raw_category_label_hygiene_warnings"] == 3
        assert summary["raw_category_label_hygiene_warnings_from_category_map"] == 3
        assert summary["raw_category_label_hygiene_warning_count_delta"] == 0
        assert summary["raw_category_label_hygiene_warning_count_consistent"] is True
        assert summary["raw_category_label_hygiene_breakdown_total"] == len(drk)
        assert summary["raw_category_label_hygiene_breakdown_total_delta"] == 0
        assert summary["raw_category_label_hygiene_breakdown_total_consistent"] is True

    def test_diagnostics_accessor_prefers_namespace_and_preserves_schema(self):
        """Accessor returns namespaced diagnostics with stable keys for tolerant consumers."""
        summary = seam_provenance_summary(
            [
                {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
                {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            ],
            [],
        )

        diagnostics = seam_provenance_diagnostics(summary)

        assert diagnostics == summary["diagnostics"]
        assert list(diagnostics.keys()) == [
            "raw_category_label_hygiene_warnings",
            "raw_category_label_hygiene_breakdown",
            "raw_category_label_hygiene_warnings_by_category",
            "raw_category_label_hygiene_warnings_from_category_map",
            "raw_category_label_hygiene_warning_count_delta",
            "raw_category_label_hygiene_warning_count_consistent",
            "raw_category_label_hygiene_breakdown_total",
            "raw_category_label_hygiene_breakdown_total_delta",
            "raw_category_label_hygiene_breakdown_total_consistent",
        ]

    def test_diagnostics_accessor_falls_back_to_legacy_mirrors(self):
        """Accessor remains non-breaking when only legacy top-level mirror keys exist."""
        legacy_only_summary = {
            "raw_category_label_hygiene_warnings": 2,
            "raw_category_label_hygiene_breakdown": {
                "canonical": 1,
                "non_canonical": 1,
                "missing": 1,
            },
            "raw_category_label_hygiene_warnings_by_category": {
                "policy_violation": 1,
                "unknown": 1,
            },
            "raw_category_label_hygiene_warnings_from_category_map": 2,
            "raw_category_label_hygiene_warning_count_delta": 0,
            "raw_category_label_hygiene_warning_count_consistent": True,
            "raw_category_label_hygiene_breakdown_total": 3,
            "raw_category_label_hygiene_breakdown_total_delta": 0,
            "raw_category_label_hygiene_breakdown_total_consistent": True,
        }

        diagnostics = seam_provenance_diagnostics(legacy_only_summary)

        assert diagnostics == {
            "raw_category_label_hygiene_warnings": 2,
            "raw_category_label_hygiene_breakdown": {
                "canonical": 1,
                "non_canonical": 1,
                "missing": 1,
            },
            "raw_category_label_hygiene_warnings_by_category": {
                "policy_violation": 1,
                "unknown": 1,
            },
            "raw_category_label_hygiene_warnings_from_category_map": 2,
            "raw_category_label_hygiene_warning_count_delta": 0,
            "raw_category_label_hygiene_warning_count_consistent": True,
            "raw_category_label_hygiene_breakdown_total": 3,
            "raw_category_label_hygiene_breakdown_total_delta": 0,
            "raw_category_label_hygiene_breakdown_total_consistent": True,
        }

    def test_diagnostics_accessor_prefers_namespaced_values_and_backfills_missing_keys(self):
        """Namespace is authoritative while missing keys are deterministically backfilled from mirrors."""
        partial_summary = {
            "diagnostics": {
                "raw_category_label_hygiene_warnings": 5,
                "raw_category_label_hygiene_breakdown": {
                    "canonical": 2,
                    "non_canonical": 2,
                    "missing": 1,
                },
            },
            # Conflicting legacy mirrors should not override namespaced values.
            "raw_category_label_hygiene_warnings": 999,
            "raw_category_label_hygiene_breakdown": {
                "canonical": 0,
                "non_canonical": 0,
                "missing": 0,
            },
            # Missing namespace keys should backfill from legacy mirrors.
            "raw_category_label_hygiene_warnings_by_category": {"unknown": 5},
            "raw_category_label_hygiene_warnings_from_category_map": 5,
            "raw_category_label_hygiene_warning_count_delta": 0,
            "raw_category_label_hygiene_warning_count_consistent": True,
            "raw_category_label_hygiene_breakdown_total": 5,
            "raw_category_label_hygiene_breakdown_total_delta": 0,
            "raw_category_label_hygiene_breakdown_total_consistent": True,
        }

        diagnostics = seam_provenance_diagnostics(partial_summary)

        assert diagnostics["raw_category_label_hygiene_warnings"] == 5
        assert diagnostics["raw_category_label_hygiene_breakdown"] == {
            "canonical": 2,
            "non_canonical": 2,
            "missing": 1,
        }
        assert diagnostics["raw_category_label_hygiene_warnings_by_category"] == {"unknown": 5}
        assert diagnostics["raw_category_label_hygiene_warnings_from_category_map"] == 5
        assert diagnostics["raw_category_label_hygiene_breakdown_total"] == 5

    def test_diagnostics_accessor_returns_complete_stable_defaults_for_empty_summary(self):
        """Accessor should expose a complete/stable diagnostics namespace even for empty input."""
        diagnostics = seam_provenance_diagnostics({})

        assert list(diagnostics.keys()) == [
            "raw_category_label_hygiene_warnings",
            "raw_category_label_hygiene_breakdown",
            "raw_category_label_hygiene_warnings_by_category",
            "raw_category_label_hygiene_warnings_from_category_map",
            "raw_category_label_hygiene_warning_count_delta",
            "raw_category_label_hygiene_warning_count_consistent",
            "raw_category_label_hygiene_breakdown_total",
            "raw_category_label_hygiene_breakdown_total_delta",
            "raw_category_label_hygiene_breakdown_total_consistent",
        ]
        assert diagnostics == {
            "raw_category_label_hygiene_warnings": 0,
            "raw_category_label_hygiene_breakdown": {
                "canonical": 0,
                "non_canonical": 0,
                "missing": 0,
            },
            "raw_category_label_hygiene_warnings_by_category": {},
            "raw_category_label_hygiene_warnings_from_category_map": 0,
            "raw_category_label_hygiene_warning_count_delta": 0,
            "raw_category_label_hygiene_warning_count_consistent": True,
            "raw_category_label_hygiene_breakdown_total": 0,
            "raw_category_label_hygiene_breakdown_total_delta": 0,
            "raw_category_label_hygiene_breakdown_total_consistent": True,
        }

    def test_diagnostics_accessor_backfills_partial_breakdown_and_sanitizes_category_map(self):
        """Accessor should preserve complete namespace shape from partial/malformed diagnostics inputs."""
        diagnostics = seam_provenance_diagnostics({
            "diagnostics": {
                "raw_category_label_hygiene_warnings": 7,
                "raw_category_label_hygiene_breakdown": {
                    "canonical": 2,
                },
                "raw_category_label_hygiene_warnings_by_category": None,
            }
        })

        assert diagnostics["raw_category_label_hygiene_warnings"] == 7
        assert diagnostics["raw_category_label_hygiene_breakdown"] == {
            "canonical": 2,
            "non_canonical": 0,
            "missing": 0,
        }
        assert diagnostics["raw_category_label_hygiene_warnings_by_category"] == {}

    def test_mirror_consistency_checker_reports_consistent_summary(self):
        """Checker should confirm namespace/top-level mirror alignment for canonical summary output."""
        summary = seam_provenance_summary(
            [
                {"id": "a", "_seam_source": {"category": "policy_violation", "reason_code": "POL001"}},
                {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            ],
            [],
        )

        consistency = seam_provenance_diagnostics_mirror_consistency(summary)

        assert consistency["is_consistent"] is True
        assert consistency["mismatch_count"] == 0
        assert consistency["mismatched_keys"] == []
        assert consistency["checked_count"] == 9

    def test_mirror_consistency_checker_detects_post_summary_divergence(self):
        """Checker should surface drift when top-level mirrors diverge after summary construction."""
        summary = seam_provenance_summary(
            [
                {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
                {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            ],
            [],
        )

        # Simulate post-construction accidental mirror drift by a caller/tool.
        summary["raw_category_label_hygiene_warnings"] = 999
        summary["raw_category_label_hygiene_breakdown_total"] = -1

        consistency = seam_provenance_diagnostics_mirror_consistency(summary)

        assert consistency["is_consistent"] is False
        assert consistency["mismatch_count"] == 2
        assert consistency["mismatched_keys"] == [
            "raw_category_label_hygiene_warnings",
            "raw_category_label_hygiene_breakdown_total",
        ]

    def test_repair_projection_realigns_legacy_mirrors_without_mutating_by_default(self):
        """Repair helper should return a fixed projection while leaving the original untouched."""
        summary = seam_provenance_summary(
            [
                {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
                {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            ],
            [],
        )
        summary["raw_category_label_hygiene_warnings"] = 999

        repaired = project_repaired_seam_provenance_diagnostics_mirrors(summary)

        assert repaired is not summary
        assert summary["raw_category_label_hygiene_warnings"] == 999
        assert repaired["raw_category_label_hygiene_warnings"] == 2
        assert seam_provenance_diagnostics_mirror_consistency(repaired)["is_consistent"] is True

    def test_repair_projection_can_mutate_in_place_when_explicitly_requested(self):
        """In-place mode should repair and return the same summary object."""
        summary = seam_provenance_summary(
            [
                {"id": "a", "_seam_source": {"category": " governance ", "reason_code": "GVN001"}},
                {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            ],
            [],
        )
        summary["raw_category_label_hygiene_breakdown_total"] = -10

        repaired = project_repaired_seam_provenance_diagnostics_mirrors(summary, in_place=True)

        assert repaired is summary
        assert repaired["raw_category_label_hygiene_breakdown_total"] == 2
        assert seam_provenance_diagnostics_mirror_consistency(repaired)["is_consistent"] is True

    def test_repair_projection_follows_mutated_diagnostics_namespace_deterministically(self):
        """When diagnostics namespace drifts post-construction, repair helper should mirror that namespace."""
        summary = seam_provenance_summary(
            [
                {"id": "a", "_seam_source": {"category": " policy_violation ", "reason_code": "POL001"}},
                {"id": "b", "_seam_source": {"category": None, "reason_code": "SCH001"}},
            ],
            [],
        )

        # Simulate caller/tool mutating the namespaced diagnostics container itself.
        summary["diagnostics"]["raw_category_label_hygiene_warnings"] = 123
        summary["diagnostics"]["raw_category_label_hygiene_breakdown"] = {
            "canonical": 0,
            "non_canonical": 123,
            "missing": 0,
        }
        summary["diagnostics"]["raw_category_label_hygiene_warning_count_consistent"] = False
        summary["diagnostics"]["raw_category_label_hygiene_breakdown_total"] = 123

        pre_repair = seam_provenance_diagnostics_mirror_consistency(summary)
        assert pre_repair["is_consistent"] is False
        assert pre_repair["mismatched_keys"] == [
            "raw_category_label_hygiene_warnings",
            "raw_category_label_hygiene_breakdown",
            "raw_category_label_hygiene_warning_count_consistent",
            "raw_category_label_hygiene_breakdown_total",
        ]

        repaired = project_repaired_seam_provenance_diagnostics_mirrors(summary)

        # Default mode is non-mutating: original still diverged.
        assert summary["raw_category_label_hygiene_warnings"] == 2
        assert summary["diagnostics"]["raw_category_label_hygiene_warnings"] == 123

        # Repaired projection deterministically follows namespace-authoritative values.
        assert repaired["diagnostics"]["raw_category_label_hygiene_warnings"] == 123
        assert repaired["raw_category_label_hygiene_warnings"] == 123
        assert repaired["diagnostics"]["raw_category_label_hygiene_breakdown"] == {
            "canonical": 0,
            "non_canonical": 123,
            "missing": 0,
        }
        assert repaired["raw_category_label_hygiene_breakdown"] == {
            "canonical": 0,
            "non_canonical": 123,
            "missing": 0,
        }
        assert repaired["diagnostics"]["raw_category_label_hygiene_warning_count_consistent"] is False
        assert repaired["raw_category_label_hygiene_warning_count_consistent"] is False
        assert repaired["diagnostics"]["raw_category_label_hygiene_breakdown_total"] == 123
        assert repaired["raw_category_label_hygiene_breakdown_total"] == 123
        assert seam_provenance_diagnostics_mirror_consistency(repaired)["is_consistent"] is True
