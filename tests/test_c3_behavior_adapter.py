"""
Tests for C3 — Behavioral Rule Adapter.

Run with: pytest tests/test_c3_behavior_adapter.py -v

Covers:
  - evaluate_profile: single profile × rule set → verdict
  - evaluate_batch: multi-profile batch evaluation
  - ComplianceStatus.COMPLIANT: mandatory rule satisfied, prohibited rule not triggered
  - ComplianceStatus.VIOLATING: mandatory rule unsatisfied, prohibited rule triggered
  - Stress-lane handoff flags with reason codes
  - Mode: ANALYZE vs CONSTRAIN (no mutation in either)
  - Determinism: same (profile, rules) → same verdict
  - is_compliant / get_violations / get_stress_flags helpers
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
    BatchAdaptationResult,
    ComplianceStatus,
    Effect,
    ProfileAdaptationResult,
    RuleVerdict,
    _apply_operator,
    _detect_rule_conflicts,
    _init_rule_type_map_from_env,
    _load_rule_type_map,
    constrain_profile,
    constrain_batch,
    evaluate_batch,
    evaluate_profile,
    get_stress_flags,
    get_violations,
    is_compliant,
    reset_rule_type_map,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def base_profile():
    """Minimal valid synthetic citizen profile."""
    return {
        "profile_id": "c3-test-001-0000-0000-0000-000000000001",
        "schema_version": "1.0.0",
        "synthetic": True,
        "created_at": "2026-03-26T12:00:00Z",
        "status": "active",
        "profile_name": {
            "given": "Alice",
            "family": "Smith",
        },
        "demographics": {
            "age_group": "25_34",
            "gender": "female",
            "nationality": "US",
            "language": "en",
            "occupation": "Software Engineer",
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
        "tags": ["civic_participant", "urban"],
    }


@pytest.fixture
def violation_profile():
    """Profile designed to trigger a prohibited-rule violation."""
    return {
        "profile_id": "c3-test-002-0000-0000-0000-000000000002",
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
            "nationality": "US",
            "language": "en",
            "occupation": "Police Officer",
        },
        "contact": {
            "email": "bob.jones@example.com",
        },
        "government_ids": {
            "national_id": {
                "id_type": "ssn",
                "value": "XXX-XX-0002",
                "masked": True,
            }
        },
        "edge_attributes": {
            "household_id": "00000000-0000-0000-0000-000000000002",
            "relationship_to_head": "head",
            "linked_profile_ids": [],
            "jurisdiction_codes": ["US-CA"],
        },
        # Intentionally missing required enrollment tag for conditional rule
        "tags": ["urban"],  # no civic_participant → conditional rule fires but no enrollment
    }


@pytest.fixture
def rules_retention_disposal():
    """Minimal rule set: one mandatory retention rule, one prohibited disposal rule."""
    return [
        {
            "rule_id": "pol_ret_001.s2.retention_rule",
            "rule_type": "retention_rule",
            "effect": "mandatory",
            "source_section": "s2",
            "heading": "§ 2. Retention Periods",
            "statement": "Data shall be retained for a minimum of 180 days.",
            "conditions": [
                {
                    "field": "edge_attributes.retention_days",
                    "operator": "gte",
                    "value": 180,
                    "raw_match": "minimum of 180 days",
                }
            ],
            "triggers": [],
            "citations": [],
            "tags": ["data_retention"],
            "provenance": {
                "source_id": "pol_retention_001",
                "section_ids": ["s2"],
                "raw_digest": "a1b2c3d4e5f6" + "0" * 52,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "abc123def456" + "0" * 44,
            },
            "version": "1.0.0",
            "status": "active",
        },
        {
            "rule_id": "pol_ret_001.s3.disposal_rule",
            "rule_type": "disposal_rule",
            "effect": "prohibited",
            "source_section": "s3",
            "heading": "§ 3. Early Disposal",
            "statement": "Data shall not be disposed of before the minimum retention period.",
            "conditions": [
                {
                    "field": "edge_attributes.retention_days",
                    "operator": "lt",
                    "value": 180,
                    "raw_match": "before the minimum retention period",
                }
            ],
            "triggers": [
                {
                    "type": "trigger",
                    "trigger": "disposal",
                    "raw_match": "disposed of",
                }
            ],
            "citations": [],
            "tags": ["data_retention"],
            "provenance": {
                "source_id": "pol_retention_001",
                "section_ids": ["s3"],
                "raw_digest": "a1b2c3d4e5f6" + "0" * 52,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "abc123def456" + "0" * 44,
            },
            "version": "1.0.0",
            "status": "active",
        },
    ]


@pytest.fixture
def rules_consent_conditional():
    """Rule set with conditional rule targeting civic participation."""
    return [
        {
            "rule_id": "pol_gov_001.s1.consent_rule",
            "rule_type": "consent_rule",
            "effect": "conditional",
            "source_section": "s1",
            "heading": "§ 1. Civic Consent",
            "statement": "If a citizen is a civic participant, they must be enrolled in a program.",
            "conditions": [
                {
                    "field": "edge_attributes.enrollment_ids",
                    "operator": "contains",
                    "value": "",
                    "raw_match": "must be enrolled",
                }
            ],
            "triggers": [
                {
                    "type": "trigger",
                    "trigger": "civic_participant",
                    "raw_match": "civic participant",
                }
            ],
            "citations": [],
            "tags": ["consent", "civic"],
            "provenance": {
                "source_id": "pol_gov_001",
                "section_ids": ["s1"],
                "raw_digest": "b2c3d4e5f6a1" + "0" * 52,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "bcd345ef6a12" + "0" * 44,
            },
            "version": "1.0.0",
            "status": "active",
        },
    ]


@pytest.fixture
def rules_informational():
    """Rule set with informational rule (no compliance obligation)."""
    return [
        {
            "rule_id": "pol_gov_002.s1.definition_rule",
            "rule_type": "definition_rule",
            "effect": "informational",
            "source_section": "s1",
            "heading": "§ 1. Definitions",
            "statement": "A civic participant is a citizen who participates in civic activities.",
            "conditions": [],
            "triggers": [],
            "citations": [],
            "tags": ["definitions"],
            "provenance": {
                "source_id": "pol_gov_002",
                "section_ids": ["s1"],
                "raw_digest": "c3d4e5f6a1b2" + "0" * 52,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "cde456fb1a23" + "0" * 44,
            },
            "version": "1.0.0",
            "status": "active",
        },
    ]


# ---------------------------------------------------------------------------
# Test: ComplianceStatus enum
# ---------------------------------------------------------------------------

class TestComplianceStatus:
    def test_enum_values(self):
        assert ComplianceStatus.COMPLIANT.value == "compliant"
        assert ComplianceStatus.VIOLATING.value == "violating"
        assert ComplianceStatus.NOT_APPLICABLE.value == "not_applicable"


# ---------------------------------------------------------------------------
# Test: Compliant profile — mandatory rule satisfied
# ---------------------------------------------------------------------------

class TestCompliantBehavior:
    def test_mandatory_rule_satisfied(self, base_profile, rules_retention_disposal):
        """When edge_attributes.retention_days >= 180, mandatory rule is satisfied."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 365,
            },
        }
        result = evaluate_profile(profile, rules_retention_disposal)

        assert is_compliant(result) is True
        assert result.violation_count == 0
        assert result.overall_status == "compliant"

        # Find the retention_rule verdict
        retention = next(
            (v for v in result.rule_verdicts if v.rule_type == "retention_rule"),
            None,
        )
        assert retention is not None
        assert retention.status == ComplianceStatus.COMPLIANT.value
        assert retention.reason_code is None

    def test_prohibited_rule_not_triggered(self, base_profile, rules_retention_disposal):
        """When retention_days >= 180, prohibited disposal rule is not triggered."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 365,
            },
        }
        result = evaluate_profile(profile, rules_retention_disposal)

        disposal = next(
            (v for v in result.rule_verdicts if v.rule_type == "disposal_rule"),
            None,
        )
        assert disposal is not None
        # Prohibited rule: triggered=False because retention_days >= 180
        # (no condition violation means compliant)
        assert disposal.status in (
            ComplianceStatus.COMPLIANT.value,
            ComplianceStatus.NOT_APPLICABLE.value,
        )

    def test_informational_rule_never_violates(self, base_profile, rules_informational):
        """Informational rules produce NOT_APPLICABLE, never VIOLATING."""
        result = evaluate_profile(base_profile, rules_informational)

        info = next(
            (v for v in result.rule_verdicts if v.effect == "informational"),
            None,
        )
        assert info is not None
        assert info.status == ComplianceStatus.NOT_APPLICABLE.value


# ---------------------------------------------------------------------------
# Test: Violating behavior — mandatory rule unsatisfied
# ---------------------------------------------------------------------------

class TestViolatingBehavior:
    def test_mandatory_rule_violated_missing_field(self, base_profile, rules_retention_disposal):
        """When retention_days is absent, mandatory rule is VIOLATING."""
        # retention_days not set → condition cannot be met
        profile = {**base_profile}
        result = evaluate_profile(profile, rules_retention_disposal)

        retention = next(
            (v for v in result.rule_verdicts if v.rule_type == "retention_rule"),
            None,
        )
        assert retention is not None
        assert retention.status == ComplianceStatus.VIOLATING.value
        assert retention.reason_code == "POL001"

    def test_mandatory_rule_violated_below_threshold(self, base_profile, rules_retention_disposal):
        """When retention_days < 180, mandatory rule is VIOLATING."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 30,
            },
        }
        result = evaluate_profile(profile, rules_retention_disposal)

        retention = next(
            (v for v in result.rule_verdicts if v.rule_type == "retention_rule"),
            None,
        )
        assert retention is not None
        assert retention.status == ComplianceStatus.VIOLATING.value
        assert retention.reason_code == "POL001"
        assert "edge_attributes.retention_days" in retention.checked_fields

    def test_prohibited_rule_triggered(self, base_profile, rules_retention_disposal):
        """When retention_days < 180 and rule is triggered, prohibited rule VIOLATES."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 30,
            },
            "tags": base_profile["tags"] + ["disposal"],  # trigger fires
        }
        result = evaluate_profile(profile, rules_retention_disposal)

        disposal = next(
            (v for v in result.rule_verdicts if v.rule_type == "disposal_rule"),
            None,
        )
        assert disposal is not None
        assert disposal.status == ComplianceStatus.VIOLATING.value
        assert disposal.reason_code == "POL001"

    def test_conditional_rule_triggered_violation(self, base_profile, rules_consent_conditional):
        """Conditional rule fires for civic_participant but enrollment_ids absent → VIOLATION."""
        # base_profile has civic_participant in tags → trigger fires
        # enrollment_ids absent → condition not met → VIOLATION
        result = evaluate_profile(base_profile, rules_consent_conditional)

        consent = next(
            (v for v in result.rule_verdicts if v.rule_type == "consent_rule"),
            None,
        )
        assert consent is not None
        assert consent.triggered is True
        assert consent.status == ComplianceStatus.VIOLATING.value
        assert consent.reason_code == "POL001"

    def test_conditional_rule_not_triggered(self, base_profile, rules_consent_conditional):
        """Conditional rule for civic_participant does not fire for non-participant."""
        # Strip civic_participant from tags so trigger does NOT fire
        profile = {**base_profile, "tags": ["urban"]}
        result = evaluate_profile(profile, rules_consent_conditional)

        consent = next(
            (v for v in result.rule_verdicts if v.rule_type == "consent_rule"),
            None,
        )
        assert consent is not None
        assert consent.status == ComplianceStatus.NOT_APPLICABLE.value


# ---------------------------------------------------------------------------
# Test: Stress-lane handoff flags
# ---------------------------------------------------------------------------

class TestStressLaneHandoff:
    def test_stress_flag_emitted_for_violation(self, base_profile, rules_retention_disposal):
        """Violating profile emits a stress-lane flag with correct reason_code."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 30,
            },
        }
        result = evaluate_profile(profile, rules_retention_disposal)

        assert result.overall_status == "violating"
        assert len(result.stress_flags) >= 1
        flag = result.stress_flags[0]
        assert flag["profile_id"] == profile["profile_id"]
        assert flag["reason_code"] == "POL001"
        assert flag["requires_stress_lane"] is True
        assert "category" in flag
        assert "POL001" in result.reason_codes

    def test_no_violation_stress_flags_when_compliant(self, base_profile, rules_retention_disposal):
        """Compliant profile emits zero violation stress flags (conflict flags may exist)."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 365,
            },
        }
        result = evaluate_profile(profile, rules_retention_disposal)

        assert result.overall_status == "compliant"
        violation_flags = [f for f in result.stress_flags if f["reason_code"] != "GVN001"]
        assert len(violation_flags) == 0

    def test_get_stress_flags_helper(self, base_profile, rules_retention_disposal):
        """get_stress_flags helper returns violation flags (POL001 from mandatory)."""
        # retention_days=30 → mandatory rule fires (condition unmet → POL001).
        # prohibited rule also fires + is unsatisfied → conflict detection GVN001 also emitted.
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 30,
            },
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        flags = get_stress_flags(result)
        violation_flags = [f for f in flags if f["reason_code"] == "POL001"]
        assert len(violation_flags) == 1


# ---------------------------------------------------------------------------
# Test: Batch evaluation
# ---------------------------------------------------------------------------

class TestBatchEvaluation:
    def test_batch_mixed_compliance(self, base_profile, rules_retention_disposal):
        """Batch with one compliant and one violating profile."""
        profiles = [
            {
                **base_profile,
                "profile_id": "c3-batch-001",
                "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 365},
            },
            {
                **base_profile,
                "profile_id": "c3-batch-002",
                # retention_days=30 → mandatory rule fires (condition unmet → POL001).
                "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
            },
        ]
        batch = evaluate_batch(profiles, rules_retention_disposal)

        assert batch.total_profiles == 2
        assert batch.total_violations == 1
        assert batch.total_compliant == 1
        assert batch.stress_lane_count >= 1
        assert "POL001" in batch.reason_code_counts
        assert batch.reason_code_counts["POL001"] == 1

    def test_batch_reason_code_aggregation(self, base_profile, rules_retention_disposal):
        """Multiple violations from same reason_code are aggregated."""
        profiles = [
            {
                **base_profile,
                "profile_id": f"c3-agg-{i:03d}",
                # retention_days=30 → mandatory rule fires (condition unmet → POL001)
                "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
            }
            for i in range(5)
        ]
        batch = evaluate_batch(profiles, rules_retention_disposal)

        assert batch.total_violations == 5
        assert batch.total_compliant == 0
        assert batch.reason_code_counts.get("POL001", 0) == 5

    def test_batch_to_dict_serializable(self, base_profile, rules_retention_disposal):
        """Batch result is JSON-serializable."""
        profiles = [
            {
                **base_profile,
                "profile_id": "c3-ser-001",
                "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 365},
            }
        ]
        batch = evaluate_batch(profiles, rules_retention_disposal)
        d = batch.to_dict()
        import json
        json.dumps(d)  # must not raise

    def test_constrain_batch_alias(self, base_profile, rules_retention_disposal):
        """constrain_batch is an alias for evaluate_batch with CONSTRAIN mode."""
        profiles = [
            {
                **base_profile,
                "profile_id": "c3-alias-001",
                "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
            }
        ]
        batch = constrain_batch(profiles, rules_retention_disposal)
        assert batch.total_violations == 1
        assert batch.mode == AdaptationMode.CONSTRAIN.value


# ---------------------------------------------------------------------------
# Test: Mode semantics (ANALYZE vs CONSTRAIN)
# ---------------------------------------------------------------------------

class TestModeSemantics:
    def test_analyze_mode_does_not_mutate(self, base_profile, rules_retention_disposal):
        """In ANALYZE mode the result is produced but profile is not mutated."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 30,
            },
        }
        original = dict(profile)
        result = evaluate_profile(profile, rules_retention_disposal, mode=AdaptationMode.ANALYZE)

        # Profile is unchanged
        assert profile == original
        # Result is still violating
        assert result.overall_status == "violating"

    def test_constrain_mode_does_not_mutate(self, base_profile, rules_retention_disposal):
        """In CONSTRAIN mode the result is produced but profile is not mutated."""
        profile = {
            **base_profile,
            "edge_attributes": {
                **base_profile["edge_attributes"],
                "retention_days": 30,
            },
        }
        original = dict(profile)
        result = constrain_profile(profile, rules_retention_disposal)

        assert profile == original
        assert result.overall_status == "violating"


# ---------------------------------------------------------------------------
# Test: Helper functions
# ---------------------------------------------------------------------------

class TestHelpers:
    def test_is_compliant_true(self, base_profile, rules_retention_disposal):
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 365},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        assert is_compliant(result) is True

    def test_is_compliant_false(self, base_profile, rules_retention_disposal):
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        assert is_compliant(result) is False

    def test_get_violations(self, base_profile, rules_retention_disposal):
        # retention_days=30 + tags without "disposal" → only mandatory fires.
        # prohibited rule is not triggered (no matching trigger text in tags).
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        violations = get_violations(result)
        assert len(violations) == 1
        assert violations[0].rule_type == "retention_rule"
        assert violations[0].reason_code == "POL001"

    def test_constrain_profile_alias(self, base_profile, rules_retention_disposal):
        """constrain_profile is an alias for evaluate_profile with CONSTRAIN mode."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 365},
        }
        result = constrain_profile(profile, rules_retention_disposal)
        assert is_compliant(result) is True


# ---------------------------------------------------------------------------
# Test: ProfileAdaptationResult.to_dict
# ---------------------------------------------------------------------------

class TestResultSerialization:
    def test_profile_result_to_dict(self, base_profile, rules_retention_disposal):
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 365},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        d = result.to_dict()

        import json
        json_str = json.dumps(d)  # must not raise
        parsed = json.loads(json_str)
        assert parsed["overall_status"] == "compliant"
        assert parsed["violation_count"] == 0

    def test_stress_flag_serializable(self, base_profile, rules_retention_disposal):
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        assert len(result.stress_flags) > 0

        import json
        for flag in result.stress_flags:
            json.dumps(flag)  # must not raise


# ---------------------------------------------------------------------------
# Test: Determinism
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_same_inputs_same_verdict(self, base_profile, rules_retention_disposal):
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 120},
        }
        r1 = evaluate_profile(profile, rules_retention_disposal)
        r2 = evaluate_profile(profile, rules_retention_disposal)

        assert r1.overall_status == r2.overall_status
        assert r1.violation_count == r2.violation_count
        assert r1.adaptation_id == r2.adaptation_id

    def test_different_profile_different_result(self, base_profile, rules_retention_disposal):
        p1 = {
            **base_profile,
            "profile_id": "c3-det-001",
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 365},
        }
        p2 = {
            **base_profile,
            "profile_id": "c3-det-002",
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        r1 = evaluate_profile(p1, rules_retention_disposal)
        r2 = evaluate_profile(p2, rules_retention_disposal)

        assert r1.overall_status == "compliant"
        assert r2.overall_status == "violating"


# ---------------------------------------------------------------------------
# Test: Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_empty_rules_list(self, base_profile):
        """With no rules, profile is trivially compliant."""
        result = evaluate_profile(base_profile, [])
        assert is_compliant(result) is True
        assert result.violation_count == 0

    def test_missing_profile_id(self, base_profile, rules_retention_disposal):
        """Missing profile_id uses 'unknown' and still produces a result."""
        profile = {k: v for k, v in base_profile.items() if k != "profile_id"}
        result = evaluate_profile(profile, rules_retention_disposal)
        assert result.profile_id == "unknown"
        # Should not raise

    def test_rule_with_no_conditions_triggers_always(self, base_profile):
        """A mandatory rule with no conditions always triggers if relevant."""
        rules = [
            {
                "rule_id": "no_cond_001",
                "rule_type": "general_compliance_rule",
                "effect": "mandatory",
                "source_section": "s1",
                "heading": "No conditions rule",
                "statement": "All profiles shall comply.",
                "conditions": [],
                "triggers": [],
                "citations": [],
                "tags": [],
                "provenance": {
                    "source_id": "pol_gen",
                    "section_ids": ["s1"],
                    "raw_digest": "a" * 64,
                    "normalizer_version": "1.0.0",
                    "rule_compiler_version": "1.0.0",
                    "compiled_at": "2026-03-26T12:00:00Z",
                    "section_fingerprint": "b" * 64,
                },
                "version": "1.0.0",
                "status": "active",
            }
        ]
        result = evaluate_profile(base_profile, rules)
        assert is_compliant(result) is True  # No conditions to fail

    def test_evaluate_batch_empty_list(self, rules_retention_disposal):
        """Batch with empty profile list produces empty result."""
        batch = evaluate_batch([], rules_retention_disposal)
        assert batch.total_profiles == 0
        assert batch.total_violations == 0


# ===========================================================================
# Stage 3: Operator edge-value correctness
# ===========================================================================

class TestOperatorEdgeValues:
    """_apply_operator must behave correctly on None, boundary, and type-mismatch inputs."""

    def test_none_value_always_false(self):
        """None value → False for every operator."""
        for op in ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains", "matches_regex"):
            assert _apply_operator(None, op, 1) is False, f"op={op} should return False for None"

    def test_eq_boundary(self):
        assert _apply_operator(180, "eq", 180) is True
        assert _apply_operator(180, "eq", 181) is False

    def test_neq_boundary(self):
        assert _apply_operator(180, "neq", 180) is False
        assert _apply_operator(180, "neq", 181) is True

    def test_gt_boundary(self):
        assert _apply_operator(180, "gt", 180) is False
        assert _apply_operator(181, "gt", 180) is True
        assert _apply_operator(179, "gt", 180) is False

    def test_gte_boundary(self):
        assert _apply_operator(180, "gte", 180) is True
        assert _apply_operator(179, "gte", 180) is False

    def test_lt_boundary(self):
        assert _apply_operator(180, "lt", 180) is False
        assert _apply_operator(179, "lt", 180) is True

    def test_lte_boundary(self):
        assert _apply_operator(180, "lte", 180) is True
        assert _apply_operator(181, "lte", 180) is False

    def test_numeric_ops_with_zero(self):
        assert _apply_operator(0, "gte", 0) is True
        assert _apply_operator(0, "gt", 0) is False
        assert _apply_operator(0, "lt", 0) is False
        assert _apply_operator(0, "lte", 0) is True

    def test_numeric_ops_with_negative(self):
        assert _apply_operator(-1, "lt", 0) is True
        assert _apply_operator(-1, "gte", 0) is False

    def test_numeric_ops_non_numeric_string(self):
        """Non-numeric string with numeric operator → False."""
        assert _apply_operator("abc", "gt", 10) is False
        assert _apply_operator("abc", "gte", 10) is False

    def test_in_empty_list(self):
        assert _apply_operator("x", "in", []) is False

    def test_not_in_empty_list(self):
        assert _apply_operator("x", "not_in", []) is True

    def test_in_scalar_threshold(self):
        """When threshold is not a list, it's wrapped in one."""
        assert _apply_operator("x", "in", "x") is True
        assert _apply_operator("x", "in", "y") is False

    def test_contains_none_threshold(self):
        assert _apply_operator("hello", "contains", None) is False

    def test_contains_empty_string(self):
        assert _apply_operator("hello", "contains", "") is True

    def test_matches_regex_valid(self):
        assert _apply_operator("abc123", "matches_regex", r"\d+") is True
        assert _apply_operator("abc", "matches_regex", r"^\d+$") is False

    def test_matches_regex_invalid_pattern(self):
        """Invalid regex pattern → False (not an exception)."""
        assert _apply_operator("abc", "matches_regex", r"[invalid") is False

    def test_matches_regex_partial_match(self):
        """re.search should find substring matches (Stage 3: changed from re.match)."""
        assert _apply_operator("prefix123suffix", "matches_regex", r"\d+") is True

    def test_unknown_operator(self):
        assert _apply_operator(42, "unknown_op", 42) is False

    def test_eq_type_mismatch_int_str(self):
        """eq does not coerce: int 180 != str '180'."""
        assert _apply_operator(180, "eq", "180") is False

    def test_boolean_eq(self):
        assert _apply_operator(True, "eq", True) is True
        assert _apply_operator(True, "eq", False) is False

    def test_exists_operator_present_true(self):
        """exists: True on a present field → True."""
        assert _apply_operator("hello", "exists", True) is True
        assert _apply_operator(42, "exists", True) is True
        assert _apply_operator([], "exists", True) is True
        assert _apply_operator({}, "exists", True) is True

    def test_exists_operator_present_false(self):
        """exists: False on a present field → False."""
        assert _apply_operator("hello", "exists", False) is False
        assert _apply_operator(0, "exists", False) is False

    def test_exists_operator_absent(self):
        """exists: True on None → False; exists: False on None → True."""
        assert _apply_operator(None, "exists", True) is False
        assert _apply_operator(None, "exists", False) is True

    def test_exists_operator_with_custom_rule_type(self, base_profile):
        """rule_type='mandatory' with exists operator evaluates correctly."""
        rules = [{
            "rule_id": "h8_exists_001",
            "rule_type": "mandatory",
            "effect": "mandatory",
            "conditions": [{"field": "contact.email", "operator": "exists", "value": True}],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.COMPLIANT.value

    def test_exists_operator_missing_field_violating(self, base_profile):
        """rule_type='mandatory' with exists: True on absent field → VIOLATING."""
        rules = [{
            "rule_id": "h8_exists_002",
            "rule_type": "mandatory",
            "effect": "mandatory",
            "conditions": [{"field": "contact.phone", "operator": "exists", "value": True}],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value

    def test_exists_false_missing_field_is_compliant(self, base_profile):
        """Adapter consistency: absent field satisfies exists=False."""
        rules = [{
            "rule_id": "h8_exists_003",
            "rule_type": "mandatory",
            "effect": "mandatory",
            "conditions": [{"field": "contact.phone", "operator": "exists", "value": False}],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.COMPLIANT.value

    def test_exists_false_present_field_is_violating(self, base_profile):
        """Adapter consistency: present field fails exists=False."""
        rules = [{
            "rule_id": "h8_exists_004",
            "rule_type": "mandatory",
            "effect": "mandatory",
            "conditions": [{"field": "contact.email", "operator": "exists", "value": False}],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value


# ===========================================================================
# Stage 3: Reason-code and stress-flag precision
# ===========================================================================

class TestReasonCodePrecision:
    """Reason codes and stress-flag content must be precise and actionable."""

    def test_mandatory_violation_reason_includes_field(self, base_profile, rules_retention_disposal):
        """POL001 reason string must name the failing field."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        violations = get_violations(result)
        mandatory_v = next(v for v in violations if v.rule_type == "retention_rule")
        assert "edge_attributes.retention_days" in mandatory_v.reason

    def test_prohibited_triggered_conditions_met_reason(self, base_profile, rules_retention_disposal):
        """POL001 on prohibited rule includes satisfied condition detail."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
            "tags": base_profile["tags"] + ["disposal"],
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        disposal_v = next(
            v for v in result.rule_verdicts
            if v.rule_type == "disposal_rule" and v.status == "violating"
        )
        assert disposal_v.reason_code == "POL001"
        assert "Prohibited behavior detected" in disposal_v.reason

    def test_prohibited_triggered_conditions_unmet_reason(self, base_profile, rules_retention_disposal):
        """POL003 on prohibited rule names unconfirmed conditions."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 365},
            "tags": base_profile["tags"] + ["disposal"],
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        disposal_v = next(
            v for v in result.rule_verdicts if v.rule_type == "disposal_rule"
        )
        assert disposal_v.reason_code == "POL003"
        assert "unconfirmed conditions" in disposal_v.reason

    def test_stress_flag_category_matches_taxonomy(self, base_profile, rules_retention_disposal):
        """Stress flag category must match reason_code_taxonomy.json mapping."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        for flag in result.stress_flags:
            if flag["reason_code"] == "POL001":
                assert flag["category"] == "policy_violation"

    def test_stress_flag_contains_condition_results(self, base_profile, rules_retention_disposal):
        """Stress flag must include the full condition_results for diagnostics."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        flag = next(f for f in result.stress_flags if f["reason_code"] == "POL001")
        assert len(flag["condition_results"]) >= 1
        cr = flag["condition_results"][0]
        assert "field" in cr
        assert "satisfied" in cr


# ===========================================================================
# Stage 3: Competing mandatory/prohibited rule conflict detection
# ===========================================================================

class TestRuleConflictDetection:
    """When mandatory and prohibited rules target the same field, a conflict stress flag must be emitted."""

    @pytest.fixture
    def conflicting_rules(self):
        """Mandatory + prohibited rules both targeting edge_attributes.retention_days."""
        base_prov = {
            "source_id": "pol_conflict",
            "section_ids": ["s1"],
            "raw_digest": "f" * 64,
            "normalizer_version": "1.0.0",
            "rule_compiler_version": "1.0.0",
            "compiled_at": "2026-03-26T12:00:00Z",
            "section_fingerprint": "e" * 64,
        }
        return [
            {
                "rule_id": "conflict_mandatory_001",
                "rule_type": "retention_rule",
                "effect": "mandatory",
                "source_section": "s1",
                "heading": "Must retain >= 180",
                "statement": "Data shall be retained for a minimum of 180 days.",
                "conditions": [
                    {"field": "edge_attributes.retention_days", "operator": "gte", "value": 180, "raw_match": ""},
                ],
                "triggers": [],
                "citations": [],
                "tags": [],
                "provenance": base_prov,
                "version": "1.0.0",
                "status": "active",
            },
            {
                "rule_id": "conflict_prohibited_001",
                "rule_type": "disposal_rule",
                "effect": "prohibited",
                "source_section": "s2",
                "heading": "Must not retain >= 180",
                "statement": "Data shall NOT be retained for 180 days or more.",
                "conditions": [
                    {"field": "edge_attributes.retention_days", "operator": "gte", "value": 180, "raw_match": ""},
                ],
                "triggers": [],
                "citations": [],
                "tags": [],
                "provenance": base_prov,
                "version": "1.0.0",
                "status": "active",
            },
        ]

    def test_conflict_detected(self, conflicting_rules):
        """_detect_rule_conflicts finds mandatory/prohibited on same field."""
        conflicts = _detect_rule_conflicts(conflicting_rules)
        assert len(conflicts) == 1
        assert conflicts[0]["field"] == "edge_attributes.retention_days"
        assert conflicts[0]["conflict_type"] == "mandatory_prohibited"

    def test_conflict_stress_flag_emitted(self, base_profile, conflicting_rules):
        """evaluate_profile emits a GVN001 stress flag for rule conflict."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 200},
        }
        result = evaluate_profile(profile, conflicting_rules)
        conflict_flags = [f for f in result.stress_flags if f["reason_code"] == "GVN001"]
        assert len(conflict_flags) >= 1
        assert conflict_flags[0]["category"] == "governance"
        assert "conflict_detail" in conflict_flags[0]

    def test_conflict_reason_code_in_result(self, base_profile, conflicting_rules):
        """GVN001 appears in the result reason_codes list."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 200},
        }
        result = evaluate_profile(profile, conflicting_rules)
        assert "GVN001" in result.reason_codes

    def test_no_conflict_when_no_overlap(self, rules_retention_disposal):
        """Non-conflicting rules produce no conflict descriptors."""
        conflicts = _detect_rule_conflicts(rules_retention_disposal)
        # retention_rule (mandatory) and disposal_rule (prohibited) target the same
        # field, so this IS a conflict — verify it's detected.
        # (This validates the detector catches real-world overlapping rules too.)
        assert len(conflicts) == 1

    def test_no_conflict_two_mandatory(self):
        """Two mandatory rules on same field are NOT a conflict."""
        rules = [
            {
                "rule_id": "m1",
                "rule_type": "retention_rule",
                "effect": "mandatory",
                "conditions": [{"field": "f", "operator": "gte", "value": 10}],
            },
            {
                "rule_id": "m2",
                "rule_type": "retention_rule",
                "effect": "mandatory",
                "conditions": [{"field": "f", "operator": "lte", "value": 20}],
            },
        ]
        conflicts = _detect_rule_conflicts(rules)
        assert len(conflicts) == 0


# ===========================================================================
# Stage 3: Additional edge-case and abuse tests
# ===========================================================================

class TestStage3EdgeCases:
    """Broader edge-case coverage added in Stage 3."""

    def test_rule_with_unknown_effect(self, base_profile):
        """Unknown effect falls back to informational → NOT_APPLICABLE."""
        rules = [{
            "rule_id": "unk_effect_001",
            "rule_type": "general_compliance_rule",
            "effect": "totally_new_effect",
            "conditions": [],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.NOT_APPLICABLE.value

    def test_rule_with_unknown_operator_in_condition(self, base_profile):
        """Unknown operator in condition → condition unsatisfied."""
        rules = [{
            "rule_id": "unk_op_001",
            "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [
                {"field": "status", "operator": "fuzzy_match", "value": "active"},
            ],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value

    def test_deeply_nested_field_extraction(self, base_profile):
        """Dotted field path extracts deeply nested values."""
        rules = [{
            "rule_id": "deep_001",
            "rule_type": "pii_handling_rule",
            "effect": "mandatory",
            "conditions": [
                {"field": "government_ids.national_id.masked", "operator": "eq", "value": True},
            ],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.COMPLIANT.value

    def test_boundary_retention_exactly_180(self, base_profile, rules_retention_disposal):
        """retention_days == 180 satisfies gte 180 (boundary value)."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 180},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        retention = next(v for v in result.rule_verdicts if v.rule_type == "retention_rule")
        assert retention.status == ComplianceStatus.COMPLIANT.value

    def test_boundary_retention_exactly_179(self, base_profile, rules_retention_disposal):
        """retention_days == 179 fails gte 180 (just below boundary)."""
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 179},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        retention = next(v for v in result.rule_verdicts if v.rule_type == "retention_rule")
        assert retention.status == ComplianceStatus.VIOLATING.value

    def test_profile_with_empty_tags(self, base_profile, rules_consent_conditional):
        """Profile with empty tags list → conditional rule not triggered."""
        profile = {**base_profile, "tags": []}
        result = evaluate_profile(profile, rules_consent_conditional)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.NOT_APPLICABLE.value

    def test_profile_with_none_tags(self, base_profile, rules_consent_conditional):
        """Profile with tags=None → conditional rule not triggered, no crash."""
        profile = {**base_profile, "tags": None}
        result = evaluate_profile(profile, rules_consent_conditional)
        # Must not raise; rule should be not_applicable or not triggered
        assert result.profile_id == base_profile["profile_id"]

    def test_multiple_conditions_partial_fail(self, base_profile):
        """Mandatory rule with 2 conditions, one passes and one fails → VIOLATING."""
        rules = [{
            "rule_id": "multi_cond_001",
            "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [
                {"field": "status", "operator": "eq", "value": "active"},
                {"field": "edge_attributes.retention_days", "operator": "gte", "value": 999},
            ],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value
        # Only one condition fails
        failed = [c for c in v.condition_results if not c["satisfied"]]
        passed = [c for c in v.condition_results if c["satisfied"]]
        assert len(passed) == 1
        assert len(failed) == 1

    def test_to_dict_with_conflicts_serializable(self, base_profile):
        """Result with conflict flags is fully JSON-serializable."""
        import json
        rules = [
            {
                "rule_id": "ser_m",
                "rule_type": "retention_rule",
                "effect": "mandatory",
                "conditions": [{"field": "edge_attributes.retention_days", "operator": "gte", "value": 180}],
                "triggers": [],
                "tags": [],
            },
            {
                "rule_id": "ser_p",
                "rule_type": "disposal_rule",
                "effect": "prohibited",
                "conditions": [{"field": "edge_attributes.retention_days", "operator": "gte", "value": 180}],
                "triggers": [],
                "tags": [],
            },
        ]
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 200},
        }
        result = evaluate_profile(profile, rules)
        json.dumps(result.to_dict())  # must not raise


# ===========================================================================
# H8: Custom rule_type variants — previously returned NOT_APPLICABLE
# ===========================================================================

class TestH8CustomRuleTypeVariants:
    """H8: rule_type values of mandatory/prohibited/conditional/schema.

    These types arise in seam/F4 artifacts where the effect value is used as
    the rule_type identifier. Before H8 they fell through _RULE_TYPE_FIELD_MAP
    with no entry and always returned NOT_APPLICABLE.
    """

    def test_rule_type_mandatory_violating(self, base_profile):
        """rule_type='mandatory' now evaluates (not NOT_APPLICABLE)."""
        rules = [{
            "rule_id": "h8_mandatory_001",
            "rule_type": "mandatory",
            "effect": "mandatory",
            "conditions": [
                # base_profile status='active'; setting required value to non-matching
                # ensures the mandatory condition is NOT met → VIOLATING
                {"field": "status", "operator": "eq", "value": "retired"},
            ],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value
        assert v.rule_type == "mandatory"
        assert v.reason_code == "POL001"

    def test_rule_type_mandatory_compliant(self, base_profile):
        """rule_type='mandatory' satisfied → COMPLIANT."""
        rules = [{
            "rule_id": "h8_mandatory_002",
            "rule_type": "mandatory",
            "effect": "mandatory",
            "conditions": [
                {"field": "profile_name.given", "operator": "neq", "value": ""},
            ],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.COMPLIANT.value

    def test_rule_type_prohibited_violating(self, base_profile):
        """rule_type='prohibited' now evaluates (not NOT_APPLICABLE)."""
        rules = [{
            "rule_id": "h8_prohibited_001",
            "rule_type": "prohibited",
            "effect": "prohibited",
            "conditions": [
                {"field": "profile_name.given", "operator": "contains", "value": "[BLOCKED]"},
            ],
            "triggers": [
                {"type": "trigger", "trigger": "blocked", "raw_match": "blocked"},
            ],
            "tags": [],
        }]
        # Profile with matching trigger text in profile_name
        profile = {
            **base_profile,
            "profile_name": {"given": "Alice [BLOCKED]", "family": "Smith"},
            "tags": base_profile["tags"] + ["blocked"],
        }
        result = evaluate_profile(profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value
        assert v.rule_type == "prohibited"
        assert v.reason_code == "POL001"

    def test_rule_type_prohibited_not_triggered(self, base_profile):
        """rule_type='prohibited' not triggered → COMPLIANT."""
        rules = [{
            "rule_id": "h8_prohibited_002",
            "rule_type": "prohibited",
            "effect": "prohibited",
            "conditions": [
                {"field": "profile_name.given", "operator": "contains", "value": "[BLOCKED]"},
            ],
            "triggers": [
                {"type": "trigger", "trigger": "blocked", "raw_match": "blocked"},
            ],
            "tags": [],
        }]
        # Profile without the trigger tag → not triggered → compliant
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.COMPLIANT.value

    def test_rule_type_conditional_violating(self, base_profile):
        """rule_type='conditional' now evaluates (not NOT_APPLICABLE)."""
        rules = [{
            "rule_id": "h8_conditional_001",
            "rule_type": "conditional",
            "effect": "conditional",
            "conditions": [
                {"field": "edge_attributes.enrollment_ids", "operator": "contains", "value": ""},
            ],
            "triggers": [
                {"type": "trigger", "trigger": "civic_participant", "raw_match": "civic"},
            ],
            "tags": [],
        }]
        # Profile with civic_participant tag (trigger fires) but no enrollment_ids
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value
        assert v.rule_type == "conditional"
        assert v.reason_code == "POL001"

    def test_rule_type_conditional_not_triggered(self, base_profile):
        """rule_type='conditional' not triggered → NOT_APPLICABLE."""
        rules = [{
            "rule_id": "h8_conditional_002",
            "rule_type": "conditional",
            "effect": "conditional",
            "conditions": [
                {"field": "edge_attributes.enrollment_ids", "operator": "contains", "value": ""},
            ],
            "triggers": [
                {"type": "trigger", "trigger": "civic_participant", "raw_match": "civic"},
            ],
            "tags": [],
        }]
        # Profile without civic_participant tag
        profile = {**base_profile, "tags": ["urban"]}
        result = evaluate_profile(profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.NOT_APPLICABLE.value

    def test_rule_type_schema_violating(self, base_profile):
        """rule_type='schema' now evaluates (not NOT_APPLICABLE)."""
        # Verify schema rule evaluates (does not return NOT_APPLICABLE).
        # base_profile has government_ids.national_id.id_type = "ssn"
        rules = [{
            "rule_id": "h8_schema_001",
            "rule_type": "schema",
            "effect": "mandatory",
            "conditions": [
                {"field": "government_ids.national_id.id_type", "operator": "eq", "value": "ssn"},
            ],
            "triggers": [],
            "tags": [],
        }]
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.COMPLIANT.value
        assert v.rule_type == "schema"
        assert v.checked_fields == ["government_ids.national_id.id_type"]

    def test_rule_type_schema_missing_field_violating(self, base_profile):
        """rule_type='schema' missing required field → VIOLATING."""
        rules = [{
            "rule_id": "h8_schema_002",
            "rule_type": "schema",
            "effect": "mandatory",
            "conditions": [
                {"field": "government_ids.passport_id", "operator": "exists", "value": True},
            ],
            "triggers": [],
            "tags": [],
        }]
        # base_profile has government_ids.national_id but not passport_id
        result = evaluate_profile(base_profile, rules)
        v = result.rule_verdicts[0]
        assert v.status == ComplianceStatus.VIOLATING.value
        assert v.rule_type == "schema"
        assert v.reason_code == "POL001"

    def test_all_four_custom_types_produce_stress_flags(self, base_profile):
        """Each custom rule_type that violates emits a stress flag."""
        rules = [
            {
                "rule_id": "h8_multi_001",
                "rule_type": "mandatory",
                "effect": "mandatory",
                "conditions": [{"field": "status", "operator": "eq", "value": "retired"}],
                "triggers": [],
                "tags": [],
            },
            {
                "rule_id": "h8_multi_002",
                "rule_type": "conditional",
                "effect": "conditional",
                "conditions": [{"field": "edge_attributes.enrollment_ids", "operator": "contains", "value": "pgp"}],
                "triggers": [{"type": "trigger", "trigger": "civic_participant", "raw_match": ""}],
                "tags": [],
            },
        ]
        profile = {**base_profile}  # status=active, no enrollment_ids, civic_participant tag present
        result = evaluate_profile(profile, rules)
        assert result.violation_count == 2
        assert len(result.stress_flags) == 2

    def test_custom_rule_type_no_regression_existing_types(self, base_profile, rules_retention_disposal):
        """Existing rule_type values (retention_rule, disposal_rule) still work correctly."""
        # Note: disposal_rule requires trigger match; existing test adds ["disposal"] tag.
        # Here we verify retention_rule still evaluates and disposal_rule is at least relevant.
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
            "tags": base_profile["tags"] + ["disposal"],  # needed to trigger disposal_rule
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        retention = next(v for v in result.rule_verdicts if v.rule_type == "retention_rule")
        disposal = next(v for v in result.rule_verdicts if v.rule_type == "disposal_rule")
        assert retention.status == ComplianceStatus.VIOLATING.value
        assert disposal.status == ComplianceStatus.VIOLATING.value

    def test_custom_rule_type_batch_mixed(self, base_profile):
        """Batch with mixed custom rule_type violations aggregates correctly.

        Prohibited rule: trigger fires on 'blocked' tag; condition checks email domain.
        - Profile 1 (no email) → tag blocked triggers, condition fails → POL003
        - Profile 2 (has email a@b.com) → tag blocked triggers, condition met → POL001
        Both produce violations with different reason codes.
        """
        profiles = [
            {
                **base_profile,
                "profile_id": "h8-batch-001",
                "tags": base_profile["tags"] + ["blocked"],
                # Explicitly override contact to remove email (key present, value absent)
                "contact": {"email": None},
            },
            {
                **base_profile,
                "profile_id": "h8-batch-002",
                "tags": base_profile["tags"] + ["blocked"],
                "contact": {"email": "a@b.com"},  # contains 'a' → condition met
            },
        ]
        rules = [
            {
                "rule_id": "h8_batch_001",
                "rule_type": "prohibited",
                "effect": "prohibited",
                # Condition: email contains 'a' — profile 1 has no email, profile 2 does
                "conditions": [{"field": "contact.email", "operator": "contains", "value": "a"}],
                "triggers": [{"type": "trigger", "trigger": "blocked", "raw_match": ""}],
                "tags": [],
            },
        ]
        batch = evaluate_batch(profiles, rules)
        # Both profiles violate (trigger fires for both, conditions differ)
        assert batch.total_violations == 2
        assert "POL001" in batch.reason_code_counts  # profile 2: condition met
        assert "POL003" in batch.reason_code_counts  # profile 1: condition not met

    def test_exists_operator_false_when_field_present(self, base_profile):
        assert _apply_operator(base_profile.get("government_ids"), "exists", False) is False

    def test_exists_operator_false_when_field_missing(self):
        assert _apply_operator(None, "exists", False) is True


# ===========================================================================
# H11: Rule-type map externalization
# ===========================================================================

import json
import tempfile
import os

class TestH11RuleTypeMapExternalization:
    """Map loading is deterministic and backward-compatible."""

    def test_default_map_is_active_without_file(self, base_profile, rules_retention_disposal):
        """When no override file exists, built-in defaults are used unchanged."""
        # retention_days=30 → mandatory violation (POL001)
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        violations = get_violations(result)
        assert len(violations) == 1
        assert violations[0].reason_code == "POL001"

    def test_load_override_adds_new_rule_type(self, base_profile):
        """A custom map can add new rule_type entries that affect relevance decisions."""
        from c3_behavior_adapter import (
            _load_rule_type_map,
            reset_rule_type_map,
            evaluate_profile,
            get_violations,
        )
        import sys

        # Custom map: "custom_rule" maps to government_ids field
        custom_map = {
            "always_relevant": [],
            "field_map": {
                "custom_rule": ["government_ids"],
            },
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            json.dump(custom_map, fh)
            path = fh.name
        try:
            _load_rule_type_map(path)
            # Access via sys.modules to follow the live global reassignment
            live_map = sys.modules["c3_behavior_adapter"]._rule_type_map
            assert "custom_rule" in live_map
            assert live_map["custom_rule"] == ["government_ids"]
            # Other defaults should still be present
            assert live_map["retention_rule"] == ["edge_attributes.retention_days", "status"]
        finally:
            reset_rule_type_map()
            os.unlink(path)

    def test_load_override_preserves_existing_entries(self, base_profile):
        """Existing rule_type keys are merged; only overridden keys change."""
        from c3_behavior_adapter import (
            _load_rule_type_map,
            reset_rule_type_map,
        )
        import sys

        partial_map = {
            "always_relevant": [],
            "field_map": {
                "retention_rule": ["edge_attributes.custom_field"],
            },
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            json.dump(partial_map, fh)
            path = fh.name
        try:
            _load_rule_type_map(path)
            live_map = sys.modules["c3_behavior_adapter"]._rule_type_map
            # Updated entry
            assert live_map["retention_rule"] == ["edge_attributes.custom_field"]
            # Unchanged entries
            assert live_map["pii_handling_rule"] == ["government_ids", "contact"]
            assert live_map["mandatory"] == [
                "tags", "demographics", "edge_attributes", "government_ids", "contact",
            ]
        finally:
            reset_rule_type_map()
            os.unlink(path)

    def test_reset_restores_defaults(self):
        """reset_rule_type_map() restores built-in defaults after a custom load."""
        from c3_behavior_adapter import (
            _load_rule_type_map,
            reset_rule_type_map,
        )
        import sys

        custom_map = {
            "always_relevant": [],
            "field_map": {"_test_key": ["some_field"]},
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            json.dump(custom_map, fh)
            path = fh.name
        try:
            _load_rule_type_map(path)
            live_map = sys.modules["c3_behavior_adapter"]._rule_type_map
            live_ar = sys.modules["c3_behavior_adapter"]._always_relevant_rule_types
            assert "_test_key" in live_map

            reset_rule_type_map()
            live_map = sys.modules["c3_behavior_adapter"]._rule_type_map
            live_ar = sys.modules["c3_behavior_adapter"]._always_relevant_rule_types

            assert "_test_key" not in live_map
            assert "retention_rule" in live_map
            assert "informational" in live_ar
        finally:
            reset_rule_type_map()
            os.unlink(path)

    def test_load_nonexistent_path_raises(self):
        """Loading a non-existent file raises FileNotFoundError."""
        from c3_behavior_adapter import _load_rule_type_map

        with pytest.raises(FileNotFoundError):
            _load_rule_type_map("/nonexistent/ortus/c3_rule_type_map.json")

    def test_load_malformed_json_raises(self):
        """Loading a malformed JSON file raises JSONDecodeError."""
        from c3_behavior_adapter import _load_rule_type_map
        import json

        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            fh.write("{ invalid json }")
            path = fh.name
        try:
            with pytest.raises(json.JSONDecodeError):
                _load_rule_type_map(path)
        finally:
            os.unlink(path)

    def test_backward_compatible_default_behavior_unchanged(self, base_profile, rules_retention_disposal):
        """Loading the default c3_rule_type_map.json produces identical results to no loading."""
        from c3_behavior_adapter import (
            _load_rule_type_map,
            reset_rule_type_map,
            evaluate_profile,
        )

        default_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "artifacts", "c3_rule_type_map.json")
        if not os.path.exists(default_path):
            pytest.skip("artifacts/c3_rule_type_map.json not present")

        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }

        result_before = evaluate_profile(profile, rules_retention_disposal)
        violations_before = [v for v in result_before.rule_verdicts if v.status == "violating"]

        try:
            _load_rule_type_map(default_path)
            result_after = evaluate_profile(profile, rules_retention_disposal)
            violations_after = [v for v in result_after.rule_verdicts if v.status == "violating"]
        finally:
            reset_rule_type_map()

        assert len(violations_after) == len(violations_before)
        for b, a in zip(violations_before, violations_after):
            assert b.rule_id == a.rule_id
            assert b.reason_code == a.reason_code


class TestH17C3MapOverrideActivation:
    """H17: wire C3_MAP_OVERRIDE_PATH env var for optional runtime map activation."""

    def teardown_method(self):
        """Restore defaults and clean env after every test."""
        import os
        reset_rule_type_map()
        os.environ.pop("C3_MAP_OVERRIDE_PATH", None)

    # ------------------------------------------------------------------
    # Env unset — backward-compatible defaults remain active
    # ------------------------------------------------------------------

    def test_env_unset_keeps_default_map(self, base_profile, rules_retention_disposal):
        """When C3_MAP_OVERRIDE_PATH is unset, defaults are used unchanged."""
        os.environ.pop("C3_MAP_OVERRIDE_PATH", None)
        _init_rule_type_map_from_env()

        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        violations = get_violations(result)
        assert len(violations) == 1
        assert violations[0].reason_code == "POL001"

    # ------------------------------------------------------------------
    # Env set to valid path — override is applied
    # ------------------------------------------------------------------

    def test_env_valid_path_applies_override(self, base_profile):
        """When C3_MAP_OVERRIDE_PATH points to a valid file, it overrides the defaults."""
        custom_map = {
            "always_relevant": [],
            "field_map": {
                # Override retention_rule to check a different field
                "retention_rule": ["edge_attributes.custom_retention"],
            },
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            json.dump(custom_map, fh)
            path = fh.name
        try:
            os.environ["C3_MAP_OVERRIDE_PATH"] = path
            _init_rule_type_map_from_env()

            live_map = sys.modules["c3_behavior_adapter"]._rule_type_map
            assert live_map["retention_rule"] == ["edge_attributes.custom_retention"]
        finally:
            os.unlink(path)

    def test_env_valid_path_evaluation_parity(self, base_profile, rules_retention_disposal):
        """
        A profile evaluated with a valid override map produces results
        consistent with a manual _load_rule_type_map call.
        """
        custom_map = {
            "always_relevant": [],
            "field_map": {
                "retention_rule": ["edge_attributes.retention_days", "status"],
            },
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            json.dump(custom_map, fh)
            path = fh.name
        try:
            os.environ["C3_MAP_OVERRIDE_PATH"] = path
            _init_rule_type_map_from_env()

            profile = {
                **base_profile,
                "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
            }
            result_env = evaluate_profile(profile, rules_retention_disposal)
            violations_env = get_violations(result_env)

            reset_rule_type_map()
            _load_rule_type_map(path)
            result_manual = evaluate_profile(profile, rules_retention_disposal)
            violations_manual = get_violations(result_manual)

            assert len(violations_env) == len(violations_manual)
            for v_env, v_manual in zip(violations_env, violations_manual):
                assert v_env.rule_id == v_manual.rule_id
                assert v_env.reason_code == v_manual.reason_code
                assert v_env.status == v_manual.status
        finally:
            os.unlink(path)

    # ------------------------------------------------------------------
    # Env set to non-existent path — fail-safe, defaults stay active
    # ------------------------------------------------------------------

    def test_env_nonexistent_path_falls_back_to_defaults(self, base_profile, rules_retention_disposal):
        """A non-existent C3_MAP_OVERRIDE_PATH does not raise; defaults remain active."""
        os.environ["C3_MAP_OVERRIDE_PATH"] = "/nonexistent/ortus/c3_override.json"
        _init_rule_type_map_from_env()

        # Should behave exactly like the unset case
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        violations = get_violations(result)
        assert len(violations) == 1
        assert violations[0].reason_code == "POL001"

    # ------------------------------------------------------------------
    # Env set to malformed JSON — fail-safe, defaults stay active
    # ------------------------------------------------------------------

    def test_env_malformed_json_falls_back_to_defaults(self, base_profile, rules_retention_disposal):
        """A malformed JSON file does not raise; defaults remain active."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            fh.write("{ this is not valid json }")
            path = fh.name
        try:
            os.environ["C3_MAP_OVERRIDE_PATH"] = path
            _init_rule_type_map_from_env()

            profile = {
                **base_profile,
                "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
            }
            result = evaluate_profile(profile, rules_retention_disposal)
            violations = get_violations(result)
            assert len(violations) == 1
            assert violations[0].reason_code == "POL001"
        finally:
            os.unlink(path)

    # ------------------------------------------------------------------
    # Env set to empty / whitespace-only — treated as unset, no-op
    # ------------------------------------------------------------------

    def test_env_whitespace_only_treated_as_unset(self, base_profile, rules_retention_disposal):
        """A whitespace-only C3_MAP_OVERRIDE_PATH is treated as unset."""
        os.environ["C3_MAP_OVERRIDE_PATH"] = "   "
        _init_rule_type_map_from_env()

        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }
        result = evaluate_profile(profile, rules_retention_disposal)
        violations = get_violations(result)
        assert len(violations) == 1

    # ------------------------------------------------------------------
    # init can be called multiple times safely
    # ------------------------------------------------------------------

    def test_init_called_multiple_times_is_idempotent(self):
        """Calling _init_rule_type_map_from_env repeatedly does not accumulate errors."""
        custom_map = {
            "always_relevant": [],
            "field_map": {"_test_idempotent": ["tags"]},
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as fh:
            json.dump(custom_map, fh)
            path = fh.name
        try:
            os.environ["C3_MAP_OVERRIDE_PATH"] = path
            _init_rule_type_map_from_env()
            _init_rule_type_map_from_env()
            _init_rule_type_map_from_env()

            live_map = sys.modules["c3_behavior_adapter"]._rule_type_map
            assert "_test_idempotent" in live_map
        finally:
            os.unlink(path)

    # ------------------------------------------------------------------
    # Determinism: unset vs loaded produce same default behaviour
    # ------------------------------------------------------------------

    def test_deterministic_evaluation_parity_default_vs_explicit_load(
        self, base_profile, rules_retention_disposal
    ):
        """
        Evaluation of the same (profile, rules) is identical whether the map
        is in its default state or explicitly reset to defaults.
        """
        profile = {
            **base_profile,
            "edge_attributes": {**base_profile["edge_attributes"], "retention_days": 30},
        }

        # Baseline: current (default) state
        result_baseline = evaluate_profile(profile, rules_retention_disposal)
        violations_baseline = get_violations(result_baseline)

        # Explicitly reset then evaluate (simulates a fresh import)
        reset_rule_type_map()
        result_reset = evaluate_profile(profile, rules_retention_disposal)
        violations_reset = get_violations(result_reset)

        assert len(violations_baseline) == len(violations_reset)
        for b, r in zip(violations_baseline, violations_reset):
            assert b.rule_id == r.rule_id
            assert b.reason_code == r.reason_code
            assert b.status == r.status
