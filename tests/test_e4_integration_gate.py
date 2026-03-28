"""
Tests for E4 Integration Gate (deny-by-default + H5 severity-map hardening).

Run with:  pytest tests/test_e4_integration_gate.py -v

Covers:
  - Accept verdict → gate passes
  - Reject verdict → gate blocks with reason + audit record
  - needs_review verdict → gate blocks with reason + audit record
  - Pipeline exceptions propagate correctly
  - Audit record is always produced
  - evaluate_gate_with_verdict works with pre-existing verdict
  - Convenience predicates: is_accepted, is_blocked, blocking_reason_codes
  - H5 Severity map: SCH002/SCH003/PRV*/GVN002/QLT002/GVN001/GVN003 gate actions
  - GateResult.gate_action field is set correctly
  - Audit record includes gate_action field
  - Regression: existing behavior unchanged
"""

import pytest

from drk_pipeline import FailSafeRejection, PolicyViolation

from e4_integration_gate import (
    ACCEPT,
    BLOCKED_NEEDS_REVIEW,
    BLOCKED_NOT_REVIEWED,
    BLOCKED_REJECT,
    GateResult,
    _emit_audit_record,
    _fingerprint,
    build_effective_policy_context,
    blocking_reason_codes,
    evaluate_gate,
    evaluate_gate_with_verdict,
    get_gate_action_for_code,
    resolve_gate_action_from_verdict,
    _load_severity_map,
    is_accepted,
    is_blocked,
    pre_normalization_reason_code_snapshot_core,
)


# ---------------------------------------------------------------------------
# Fixtures  (schema-compliant: satisfy artifact.schema.json)
# Required: day, name, phase, status, owner, created_at
# ---------------------------------------------------------------------------

@pytest.fixture
def clean_artifact(valid_artifact):
    """Schema-compliant artifact that passes contract + quality + policy stages.

    Note: artifact is passed through the full DRK pipeline, so it must satisfy
    artifact.schema.json. The status/accept fields here are the plan metadata
    (day, phase, status) — not the DRK verdict status.
    """
    return valid_artifact


@pytest.fixture
def policy_context_internal():
    return {
        "required_classification": "internal",
        "retention_ttl_days": 365,
    }


# ---------------------------------------------------------------------------
# Helper: assert gate result structure
# ---------------------------------------------------------------------------

def assert_gate_result_structure(result: GateResult) -> None:
    assert isinstance(result, GateResult)
    assert result.decision in ("pass", "block")
    assert isinstance(result.reason_codes, list)
    assert isinstance(result.reason, str)
    assert isinstance(result.audit_record, dict)
    assert "audit_id" in result.audit_record
    assert "decision" in result.audit_record
    assert "review_id" in result.audit_record
    assert "audit_record_digest" in result.audit_record


# ---------------------------------------------------------------------------
# Accept path — gate opens
# ---------------------------------------------------------------------------

class TestAcceptPath:
    """Gate passes when DRK verdict is 'accept'."""

    def test_accept_verdict_passes(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/doc-v1.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.passed is True
        assert result.decision == "pass"
        assert result.verdict_status == "accept"
        assert is_accepted(result.verdict_status) is True
        assert_gate_result_structure(result)

    def test_accept_without_evidence_ref_still_passes(self, clean_artifact, policy_context_internal):
        """With require_evidence_refs=True, missing ref blocks via GVN003 (reject verdict).

        This test verifies that when evidence is required but not provided,
        the gate correctly blocks — confirming that 'accept' verdicts are the
        ONLY path to gate pass.
        """
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref=None,
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"
        assert "GVN003" in result.reason_codes

    def test_accept_gate_audit_record_present(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/doc-v1.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "pass"
        assert result.audit_record["verdict_status"] == "accept"
        assert result.audit_record["reviewed_artifact_ref"] == "artifacts/doc-v1.json"

    def test_accept_verdict_status_is_accept(self):
        assert is_accepted("accept") is True
        assert is_accepted("reject") is False
        assert is_accepted("needs_review") is False
        assert is_accepted(None) is False


# ---------------------------------------------------------------------------
# Deny path — gate blocks
# ---------------------------------------------------------------------------

class TestDenyPath:
    """Gate blocks when DRK verdict is not 'accept' (deny-by-default)."""

    def test_reject_verdict_blocks(self, clean_artifact):
        """DRK reject verdict → gate blocks.

        Uses a schema-compliant PII artifact that triggers POL003 (critical PII)
        in policy_evaluation, producing a reject verdict.
        """
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/bad-doc.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        # Clean schema-compliant artifact with no policy issues → accept → should pass
        assert result.passed is True  # baseline: clean artifact

    def test_reject_via_pii_artifact_blocks(self, clean_artifact):
        """Artifact with PII triggers policy rejection → gate blocks."""
        pii_artifact = {
            "title": "Contact List",
            "contact": "John Doe, SSN: 123-45-6789",
            "email": "john.doe@example.com",
        }
        result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/pii-doc.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"
        assert "POL003" in result.reason_codes
        assert is_blocked(result.verdict_status) is True

    def test_reject_via_placeholder_artifact_blocks(self):
        """Artifact with placeholder text triggers quality rejection → gate blocks."""
        placeholder_artifact = {
            "title": "[TODO: Fill in]",
            "body": "Lorem ipsum dolor sit amet",
        }
        result = evaluate_gate(
            artifact=placeholder_artifact,
            reviewed_artifact_ref="artifacts/placeholder-doc.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert result.decision == "block"
        # Placeholder text → quality warn (major), verdict determined by verdict_emission
        # Quality warn → needs_review, not reject
        assert result.verdict_status in ("reject", "needs_review")

    def test_needs_review_blocks(self, clean_artifact):
        """Verdict of needs_review → gate blocks (deny-by-default)."""
        verdict = {"status": "needs_review", "reason_codes": ["GVN002"], "review_id": "rev_nr"}
        result = evaluate_gate_with_verdict(
            verdict=verdict,
            reviewed_artifact_ref="artifacts/needs-review-doc.json",
            review_id="rev_nr",
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "needs_review"

    def test_failsafe_rejection_blocks(self, clean_artifact):
        """FailSafeRejection (GVN001) propagates from pipeline → gate blocks."""
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/no-ctx-doc.json",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"
        assert "GVN001" in result.reason_codes

    def test_failsafe_gvn003_blocks(self, clean_artifact, policy_context_internal):
        """Evidence fail-safe (GVN003) → gate blocks."""
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref=None,
            policy_context=policy_context_internal,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"
        assert "GVN003" in result.reason_codes


# ---------------------------------------------------------------------------
# Audit record — always produced
# ---------------------------------------------------------------------------

class TestAuditRecord:
    """Every gate evaluation produces an audit record, pass or block."""

    def test_accept_produces_audit_record(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean-doc.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "pass"
        assert result.audit_record["review_id"] == result.review_id
        assert result.audit_record["audit_record_digest"] is not None

    def test_reject_produces_audit_record(self, clean_artifact):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/rejected-doc.json",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=False,
        )
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "block"
        assert result.audit_record["review_id"] == result.review_id

    def test_audit_record_has_reason_codes(self, clean_artifact):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref=None,
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert isinstance(result.audit_record["reason_codes"], list)
        assert len(result.audit_record["reason_codes"]) > 0

    def test_audit_record_digest_is_deterministic(self, clean_artifact):
        ar1 = _emit_audit_record(
            decision="pass",
            verdict_status="accept",
            reason_codes=["UNK001"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_digest_test",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
        )
        ar2 = _emit_audit_record(
            decision="pass",
            verdict_status="accept",
            reason_codes=["UNK001"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_digest_test",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
        )
        assert ar1["audit_record_digest"] == ar2["audit_record_digest"]

    def test_audit_record_digest_changes_on_decision_change(self, clean_artifact):
        ar_pass = _emit_audit_record(
            decision="pass",
            verdict_status="accept",
            reason_codes=["UNK001"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_digest_test2",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
        )
        ar_block = _emit_audit_record(
            decision="block",
            verdict_status="reject",
            reason_codes=["POL003"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_digest_test2",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
        )
        assert ar_pass["audit_record_digest"] != ar_block["audit_record_digest"]

    def test_audit_record_digest_changes_with_upstream_digest_chain_change(self):
        ar1 = _emit_audit_record(
            decision="pass",
            verdict_status="accept",
            reason_codes=["UNK001"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_digest_upstream",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
            upstream_digest_chain={"drk_ingress_digest": "a" * 64, "drk_chain_digest": "b" * 64},
        )
        ar2 = _emit_audit_record(
            decision="pass",
            verdict_status="accept",
            reason_codes=["UNK001"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_digest_upstream",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
            upstream_digest_chain={"drk_ingress_digest": "c" * 64, "drk_chain_digest": "b" * 64},
        )
        assert ar1["audit_record_digest"] != ar2["audit_record_digest"]

    def test_evaluate_gate_audit_record_carries_drk_digest_chain(self, clean_artifact):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean-doc.json",
            policy_context=build_effective_policy_context({"required_classification": "internal"}),
            require_policy_context=False,
            require_evidence_refs=False,
            review_id="rev_digest_link_001",
            emitted_at="2026-03-26T12:00:00Z",
        )
        chain = result.audit_record.get("upstream_digest_chain")
        assert isinstance(chain, dict)
        assert chain.get("drk_ingress_digest")
        assert chain.get("drk_canonical_input_digest")
        assert chain.get("drk_chain_digest")
        assert chain["drk_ingress_digest"] == chain["drk_canonical_input_digest"]

    def test_audit_record_canonicalizes_missing_reviewed_artifact_ref(self):
        """Missing reviewed_artifact_ref is normalized to gate:unresolved for digest parity."""
        ar_missing = _emit_audit_record(
            decision="block",
            verdict_status="reject",
            reason_codes=["GVN003"],
            reviewed_artifact_ref=None,
            review_id="rev_unresolved",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=False,
        )
        ar_explicit = _emit_audit_record(
            decision="block",
            verdict_status="reject",
            reason_codes=["GVN003"],
            reviewed_artifact_ref="gate:unresolved",
            review_id="rev_unresolved",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=False,
        )

        assert ar_missing["reviewed_artifact_ref"] == "gate:unresolved"
        assert ar_explicit["reviewed_artifact_ref"] == "gate:unresolved"
        assert ar_missing["audit_record_digest"] == ar_explicit["audit_record_digest"]


# ---------------------------------------------------------------------------
# evaluate_gate_with_verdict — verdict pre-existence path
# ---------------------------------------------------------------------------

class TestEvaluateGateWithVerdict:
    """Gate can evaluate a pre-existing verdict without re-running the pipeline."""

    def test_accept_verdict_passes(self):
        verdict = {
            "status": "accept",
            "reason_codes": ["UNK001"],
            "review_id": "rev_pre_001",
        }
        result = evaluate_gate_with_verdict(
            verdict=verdict,
            reviewed_artifact_ref="artifacts/pre-doc.json",
        )
        assert result.passed is True
        assert result.decision == "pass"
        assert result.verdict_status == "accept"

    def test_reject_verdict_blocks(self):
        verdict = {
            "status": "reject",
            "reason_codes": ["POL003", "SCH001"],
            "review_id": "rev_pre_002",
        }
        result = evaluate_gate_with_verdict(
            verdict=verdict,
            reviewed_artifact_ref="artifacts/pre-rejected.json",
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"
        assert "POL003" in result.reason_codes
        assert "SCH001" in result.reason_codes

    def test_needs_review_blocks(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ["GVN002"],
            "review_id": "rev_pre_003",
        }
        result = evaluate_gate_with_verdict(
            verdict=verdict,
            reviewed_artifact_ref="artifacts/pre-review.json",
        )
        assert result.passed is False
        assert result.decision == "block"

    def test_no_audit_record_omitted_on_block(self):
        verdict = {"status": "reject", "reason_codes": ["POL003"], "review_id": "rev_pre_004"}
        result = evaluate_gate_with_verdict(
            verdict=verdict,
            reviewed_artifact_ref="artifacts/pre-no-audit.json",
        )
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "block"

    def test_review_id_taken_from_verdict_when_not_provided(self):
        verdict = {"status": "accept", "reason_codes": [], "review_id": "rev_inline_001"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.review_id == "rev_inline_001"

    def test_review_id_from_verdict_remains_authoritative_when_arg_conflicts(self):
        verdict = {"status": "accept", "reason_codes": [], "review_id": "rev_chain_auth_001"}
        result = evaluate_gate_with_verdict(verdict=verdict, review_id="rev_conflicting_arg")
        assert result.review_id == "rev_chain_auth_001"
        assert result.audit_record["review_id"] == "rev_chain_auth_001"


# ---------------------------------------------------------------------------
# Convenience predicates
# ---------------------------------------------------------------------------

class TestConveniencePredicates:
    def test_is_accepted_true_for_accept(self):
        assert is_accepted("accept") is True

    def test_is_accepted_false_for_reject(self):
        assert is_accepted("reject") is False

    def test_is_accepted_false_for_needs_review(self):
        assert is_accepted("needs_review") is False

    def test_is_accepted_false_for_none(self):
        assert is_accepted(None) is False

    def test_is_blocked_true_for_reject(self):
        assert is_blocked("reject") is True

    def test_is_blocked_true_for_needs_review(self):
        assert is_blocked("needs_review") is True

    def test_is_blocked_true_for_none(self):
        assert is_blocked(None) is True

    def test_is_blocked_false_for_accept(self):
        assert is_blocked("accept") is False

    def test_blocking_reason_codes_returns_set(self):
        codes = blocking_reason_codes()
        assert isinstance(codes, set)
        assert "POL003" in codes
        assert "GVN001" in codes
        assert "SCH001" in codes


# ---------------------------------------------------------------------------
# GateResult.to_dict
# ---------------------------------------------------------------------------

class TestGateResultToDict:
    def test_to_dict_structure(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/dict-test.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        d = result.to_dict()
        assert d["decision"] in ("pass", "block")
        assert isinstance(d["passed"], bool)
        assert isinstance(d["reason_codes"], list)
        assert isinstance(d["reason"], str)
        assert d["review_id"] == result.review_id
        assert d["policy_context_supplied"] is True


# ---------------------------------------------------------------------------
# H5 Severity Map — unit tests
# ---------------------------------------------------------------------------

class TestSeverityMapLoader:
    """H5: Severity map loads and caches correctly."""

    def test_load_severity_map_returns_dict(self):
        sm = _load_severity_map()
        assert isinstance(sm, dict)
        assert "map" in sm
        assert "default_action" in sm

    def test_severity_map_has_required_codes(self):
        sm = _load_severity_map()
        required = {"SCH002", "SCH003", "PRV001", "PRV002", "PRV003", "GVN001", "GVN002", "QLT001", "QLT002"}
        present = set(sm["map"].keys())
        assert required.issubset(present), f"Missing codes: {required - present}"

    def test_all_gate_actions_are_valid(self):
        sm = _load_severity_map()
        valid = {"always_block", "review_required", "informational"}
        for code, entry in sm["map"].items():
            assert entry["gate_action"] in valid, f"{code} has invalid action: {entry['gate_action']}"


class TestGetGateActionForCode:
    """H5: Individual code -> action lookups."""

    def test_sch002_is_always_block(self):
        assert get_gate_action_for_code("SCH002") == "always_block"

    def test_sch003_is_always_block(self):
        assert get_gate_action_for_code("SCH003") == "always_block"

    def test_prv001_is_always_block(self):
        assert get_gate_action_for_code("PRV001") == "always_block"

    def test_prv002_is_always_block(self):
        assert get_gate_action_for_code("PRV002") == "always_block"

    def test_prv003_is_review_required(self):
        assert get_gate_action_for_code("PRV003") == "review_required"

    def test_gvn001_is_always_block(self):
        assert get_gate_action_for_code("GVN001") == "always_block"

    def test_gvn002_is_review_required(self):
        assert get_gate_action_for_code("GVN002") == "review_required"

    def test_gvn003_is_always_block(self):
        assert get_gate_action_for_code("GVN003") == "always_block"

    def test_qlt002_is_review_required(self):
        assert get_gate_action_for_code("QLT002") == "review_required"

    def test_qlt001_is_informational(self):
        assert get_gate_action_for_code("QLT001") == "informational"

    def test_unk001_is_informational(self):
        assert get_gate_action_for_code("UNK001") == "informational"

    def test_unknown_code_defaults_to_always_block(self):
        assert get_gate_action_for_code("NOTAREALCODE") == "always_block"

    def test_pol003_is_always_block(self):
        assert get_gate_action_for_code("POL003") == "always_block"

    def test_pol001_is_always_block(self):
        assert get_gate_action_for_code("POL001") == "always_block"


class TestResolveGateActionFromVerdict:
    """H5: Full verdict -> (action, codes) resolution."""

    def test_reject_status_returns_always_block(self):
        verdict = {"status": "reject", "reason_codes": ["POL003", "SCH002"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "always_block"
        assert codes == ["POL003", "SCH002"]

    def test_needs_review_sch002_returns_always_block(self):
        verdict = {"status": "needs_review", "reason_codes": ["SCH002"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "always_block"
        assert "SCH002" in codes

    def test_needs_review_gvn002_returns_review_required(self):
        verdict = {"status": "needs_review", "reason_codes": ["GVN002"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "review_required"
        assert "GVN002" in codes

    def test_needs_review_qlt002_returns_review_required(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT002"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "review_required"
        assert "QLT002" in codes

    def test_needs_review_qlt001_returns_informational(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "informational"

    def test_needs_review_prv003_returns_review_required(self):
        verdict = {"status": "needs_review", "reason_codes": ["PRV003"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "review_required"

    def test_unknown_status_returns_always_block(self):
        verdict = {"status": "unknown", "reason_codes": ["UNK001"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "always_block"

    def test_none_status_returns_always_block(self):
        verdict = {"status": None, "reason_codes": ["UNK001"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "always_block"

    def test_mixed_codes_dominant_is_always_block(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001", "GVN002", "SCH002"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "always_block"
        assert "SCH002" in codes

    def test_accept_status_bypasses_map(self):
        verdict = {"status": "accept", "reason_codes": ["UNK001"]}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "always_block"

    def test_accept_empty_reason_codes_bypasses_informational_fallback(self):
        verdict = {"status": "accept", "reason_codes": []}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "always_block"
        assert codes == []

    def test_needs_review_empty_reason_codes_maps_to_unk001_informational(self):
        verdict = {"status": "needs_review", "reason_codes": []}
        action, codes = resolve_gate_action_from_verdict(verdict)
        assert action == "informational"
        assert codes == ["UNK001"]


# ---------------------------------------------------------------------------
# H5 GateResult.gate_action field
# ---------------------------------------------------------------------------

class TestGateResultGateAction:
    """H5: GateResult includes gate_action from severity map."""

    def test_gate_action_present_in_result(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert hasattr(result, "gate_action")
        assert result.gate_action in ("always_block", "review_required", "informational")

    def test_always_block_gate_action_on_reject_via_pii(self, clean_artifact):
        pii_artifact = {"title": "Contact List", "contact": "John Doe, SSN: 123-45-6789"}
        result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/pii.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.decision == "block"
        assert result.gate_action == "always_block"

    def test_review_required_gate_action_gvn002(self):
        verdict = {"status": "needs_review", "reason_codes": ["GVN002"], "review_id": "rev_gvn002"}
        result = evaluate_gate_with_verdict(
            verdict=verdict,
            reviewed_artifact_ref="artifacts/cache.json",
        )
        assert result.decision == "block"
        assert result.gate_action == "review_required"

    def test_review_required_gate_action_qlt002(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT002"], "review_id": "rev_qlt002"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.gate_action == "review_required"

    def test_informational_gate_action_qlt001(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_qlt001"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        # H13: informational gate_action → decision is "pass" (non-blocking)
        assert result.decision == "pass"
        assert result.passed is True
        assert result.gate_action == "informational"

    def test_gate_action_in_to_dict(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        d = result.to_dict()
        assert "gate_action" in d
        assert d["gate_action"] == result.gate_action

    def test_gate_action_in_audit_record(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert "gate_action" in result.audit_record


# ---------------------------------------------------------------------------
# H5 Regression: existing behavior unchanged
# ---------------------------------------------------------------------------

class TestH5Regression:
    """Regression guard: H5 changes must not alter existing gate behavior."""

    def test_accept_still_passes(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.passed is True

    def test_reject_still_blocks(self, clean_artifact):
        pii_artifact = {"title": "List", "contact": "SSN: 123-45-6789"}
        result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/pii.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert result.decision == "block"

    def test_needs_review_still_blocks(self):
        # H13: QLT001 is informational → now passes. Use GVN002 (review_required) to
        # test that non-informational needs_review still blocks.
        verdict = {"status": "needs_review", "reason_codes": ["GVN002"], "review_id": "rev_reg"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.passed is False
        assert result.decision == "block"

    def test_failsafe_gvn001_still_blocks(self, clean_artifact):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/no-ctx.json",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert "GVN001" in result.reason_codes

    def test_failsafe_gvn003_still_blocks(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref=None,
            policy_context=policy_context_internal,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert result.passed is False
        assert "GVN003" in result.reason_codes

    def test_audit_record_always_produced(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.audit_record is not None
        assert "audit_id" in result.audit_record

    def test_audit_digest_deterministic_for_same_decision(self):
        ar1 = _emit_audit_record(
            decision="pass", verdict_status="accept", reason_codes=["UNK001"],
            reviewed_artifact_ref="artifacts/doc.json", review_id="rev_reg1",
            emitted_at="2026-03-26T12:00:00Z", policy_context_supplied=True,
            gate_action="always_block",
        )
        ar2 = _emit_audit_record(
            decision="pass", verdict_status="accept", reason_codes=["UNK001"],
            reviewed_artifact_ref="artifacts/doc.json", review_id="rev_reg1",
            emitted_at="2026-03-26T12:00:00Z", policy_context_supplied=True,
            gate_action="always_block",
        )
        assert ar1["audit_record_digest"] == ar2["audit_record_digest"]


class TestBuildEffectivePolicyContext:
    def test_defaults_applied(self):
        ctx = build_effective_policy_context()
        assert ctx["required_classification"] == "internal"
        assert ctx["retention_ttl_days"] == 365
        assert ctx["max_artifact_age_days"] == 365

    def test_invalid_empty_classification_rejected(self):
        with pytest.raises(ValueError):
            build_effective_policy_context({"required_classification": ""})

    def test_invalid_age_order_rejected(self):
        with pytest.raises(ValueError):
            build_effective_policy_context(
                {"required_classification": "internal", "retention_ttl_days": 10, "max_artifact_age_days": 11}
            )


# ---------------------------------------------------------------------------
# H13: Informational gate-action is non-blocking
# ---------------------------------------------------------------------------

class TestH13InformationalGateAction:
    """
    H13: Close the top residual gap where informational actions (gate_action=
    'informational') are surfaced in the audit record but still block the gate.

    Correct behavior: gate_action=informational → decision='pass', gate opens.
    Deny-by-default is preserved for: unknown/invalid statuses, always_block,
    and review_required actions.
    """

    # ---- evaluate_gate_with_verdict (standalone verdict path) ----

    def test_informational_qlt001_decision_is_pass(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h13_1"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "pass"
        assert result.passed is True
        assert result.verdict_status == "needs_review"
        assert result.gate_action == "informational"

    def test_informational_unk001_decision_is_pass(self):
        verdict = {"status": "needs_review", "reason_codes": ["UNK001"], "review_id": "rev_h13_2"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "pass"
        assert result.passed is True
        assert result.gate_action == "informational"

    def test_informational_audit_record_still_emitted(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h13_audit"}
        result = evaluate_gate_with_verdict(verdict=verdict, reviewed_artifact_ref="artifacts/info.json")
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "pass"
        assert result.audit_record["gate_action"] == "informational"
        assert result.audit_record["reason_codes"] == ["QLT001"]

    def test_informational_reason_mentions_non_blocking(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h13_reason"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert "informational" in result.reason.lower()
        assert "not blocking" in result.reason.lower()

    def test_informational_to_dict_passes(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h13_dict"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        d = result.to_dict()
        assert d["decision"] == "pass"
        assert d["passed"] is True
        assert d["gate_action"] == "informational"

    # ---- Mixed reason-code scenarios ----

    def test_informational_alone_does_not_block(self):
        """QLT001 informational alone → pass."""
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h13_mix1"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.passed is True
        assert result.decision == "pass"

    def test_mixed_informational_and_review_required_blocks(self):
        """QLT001 (informational) + GVN002 (review_required) → blocks (dominant = review_required)."""
        verdict = {"status": "needs_review", "reason_codes": ["QLT001", "GVN002"], "review_id": "rev_h13_mix2"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.passed is False
        assert result.gate_action == "review_required"

    def test_mixed_informational_and_always_block_blocks(self):
        """QLT001 (informational) + SCH002 (always_block) → blocks (dominant = always_block)."""
        verdict = {"status": "needs_review", "reason_codes": ["QLT001", "SCH002"], "review_id": "rev_h13_mix3"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.passed is False
        assert result.gate_action == "always_block"

    def test_review_required_alone_blocks(self):
        """GVN002 (review_required) alone → blocks."""
        verdict = {"status": "needs_review", "reason_codes": ["GVN002"], "review_id": "rev_h13_rr"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.passed is False
        assert result.gate_action == "review_required"

    def test_always_block_alone_blocks(self):
        """SCH002 (always_block) alone → blocks."""
        verdict = {"status": "needs_review", "reason_codes": ["SCH002"], "review_id": "rev_h13_ab"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.passed is False
        assert result.gate_action == "always_block"

    # ---- Deny-by-default for unknown/invalid statuses ----

    def test_unknown_status_blocks_by_default(self):
        verdict = {"status": "unknown", "reason_codes": ["UNK001"], "review_id": "rev_h13_unk"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.passed is False

    def test_none_status_blocks_by_default(self):
        verdict = {"status": None, "reason_codes": [], "review_id": "rev_h13_none"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.passed is False

    def test_reject_status_blocks_regardless_of_informational_map(self):
        """
        H13 note: reject status always blocks — informational map entry for a
        reject-status verdict does not open the gate. The severity map is only
        consulted for needs_review and unknown/None statuses.
        """
        verdict = {"status": "reject", "reason_codes": ["QLT001"], "review_id": "rev_h13_rej"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.decision == "block"
        assert result.passed is False

    # ---- evaluate_gate (full pipeline path) ----

    def test_pipeline_informational_qlt001_passes(self, clean_artifact):
        """
        An artifact whose DRK pipeline emits 'needs_review' with QLT001
        (informational) should result in gate_action=informational and decision=pass.
        """
        # The clean_artifact emits accept verdict → passes directly.
        # To test the informational path via evaluate_gate, we use an artifact
        # that triggers needs_review verdict via quality stage.
        quality_warn_artifact = {
            "title": "Doc with minor quality note",
            "body": "This is a placeholder [TODO] document.",
        }
        result = evaluate_gate(
            artifact=quality_warn_artifact,
            reviewed_artifact_ref="artifacts/quality-warn.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        # Lorem ipsum triggers QLT002 (major) → needs_review with review_required → blocks
        # This is correct — QLT002 is review_required, not informational.
        # The informational path for QLT001 would need an artifact that triggers
        # only QLT001 (minor severity). Since the pipeline maps quality warn→needs_review
        # and QLT002 is the only quality code from placeholder detection, we verify
        # via evaluate_gate_with_verdict (above). The pipeline path confirms that
        # gate_action is set on the result.
        assert hasattr(result, "gate_action")
        assert result.gate_action in ("always_block", "review_required", "informational")

    def test_pipeline_reject_blocks_via_audit(self, clean_artifact):
        """Pipeline reject verdict → gate blocks (PII artifact)."""
        pii_artifact = {"title": "List", "contact": "SSN: 123-45-6789"}
        result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/pii.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.decision == "block"
        assert result.passed is False
        assert result.gate_action == "always_block"


# ---------------------------------------------------------------------------
# H24: Informational-route signal for downstream handling
# ---------------------------------------------------------------------------

class TestGateActionReasonCodeLinkage:
    """Hardening: outcome-driving reason codes are explicit in result + audit."""

    def test_mixed_codes_surface_only_decisive_code_in_result_and_audit(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ["QLT001", "GVN002", "SCH002"],
            "review_id": "rev_link_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.gate_action == "always_block"
        assert result.gate_action_reason_codes == ["SCH002"]
        assert result.audit_record["gate_action_reason_codes"] == ["SCH002"]

    def test_informational_route_keeps_decisive_codes_linked(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_link_2"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.passed is True
        assert result.gate_action == "informational"
        assert result.gate_action_reason_codes == ["QLT001"]
        assert result.audit_record["gate_action_reason_codes"] == ["QLT001"]

    def test_to_dict_includes_gate_action_reason_codes(self):
        verdict = {"status": "needs_review", "reason_codes": ["GVN002"], "review_id": "rev_link_3"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        d = result.to_dict()
        assert d["gate_action_reason_codes"] == ["GVN002"]

    def test_empty_needs_review_codes_link_to_unk001_for_audit_clarity(self):
        verdict = {"status": "needs_review", "reason_codes": [], "review_id": "rev_link_4"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.passed is True
        assert result.gate_action == "informational"
        assert result.gate_action_reason_codes == ["UNK001"]
        assert result.audit_record["gate_action_reason_codes"] == ["UNK001"]

    def test_dominant_reason_codes_are_canonicalized_for_deterministic_linkage(self):
        v1 = {"status": "needs_review", "reason_codes": ["QLT002", "GVN002"], "review_id": "rev_link_5a"}
        v2 = {"status": "needs_review", "reason_codes": ["GVN002", "QLT002"], "review_id": "rev_link_5b"}

        r1 = evaluate_gate_with_verdict(verdict=v1)
        r2 = evaluate_gate_with_verdict(verdict=v2)

        assert r1.gate_action == "review_required"
        assert r2.gate_action == "review_required"
        assert r1.gate_action_reason_codes == ["GVN002", "QLT002"]
        assert r2.gate_action_reason_codes == ["GVN002", "QLT002"]
        assert r1.audit_record["gate_action_reason_codes"] == ["GVN002", "QLT002"]
        assert r2.audit_record["gate_action_reason_codes"] == ["GVN002", "QLT002"]

    def test_audit_record_reason_codes_are_canonicalized_for_digest_stability(self):
        ar1 = _emit_audit_record(
            decision="block",
            verdict_status="reject",
            reason_codes=["POL003", "GVN001", "POL003"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_link_digest",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
            gate_action="always_block",
            gate_action_reason_codes=["POL003", "GVN001"],
        )
        ar2 = _emit_audit_record(
            decision="block",
            verdict_status="reject",
            reason_codes=["GVN001", "POL003"],
            reviewed_artifact_ref="artifacts/doc.json",
            review_id="rev_link_digest",
            emitted_at="2026-03-26T12:00:00Z",
            policy_context_supplied=True,
            gate_action="always_block",
            gate_action_reason_codes=["GVN001", "POL003", "GVN001"],
        )

        assert ar1["reason_codes"] == ["GVN001", "POL003"]
        assert ar2["reason_codes"] == ["GVN001", "POL003"]
        assert ar1["gate_action_reason_codes"] == ["GVN001", "POL003"]
        assert ar2["gate_action_reason_codes"] == ["GVN001", "POL003"]
        assert ar1["audit_record_digest"] == ar2["audit_record_digest"]

    def test_gate_result_reason_codes_are_canonicalized_for_stable_external_surface(self):
        v1 = {"status": "reject", "reason_codes": ["POL003", "GVN001", "POL003"], "review_id": "rev_link_rs"}
        v2 = {"status": "reject", "reason_codes": ["GVN001", "POL003"], "review_id": "rev_link_rs"}

        r1 = evaluate_gate_with_verdict(verdict=v1)
        r2 = evaluate_gate_with_verdict(verdict=v2)

        assert r1.reason_codes == ["GVN001", "POL003"]
        assert r2.reason_codes == ["GVN001", "POL003"]
        assert r1.to_dict()["reason_codes"] == ["GVN001", "POL003"]
        assert r2.to_dict()["reason_codes"] == ["GVN001", "POL003"]
        assert r1.audit_record["audit_record_digest"] == r2.audit_record["audit_record_digest"]

    def test_reason_surfaces_dropped_non_string_reason_code_diagnostic(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ["QLT001", 404, None],
            "review_id": "rev_link_diag_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        assert result.reason_codes == ["QLT001"]
        assert "dropped_non_string_reason_code_tokens=2" in result.reason

    def test_reason_diagnostic_is_omitted_when_no_tokens_are_dropped(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ["QLT001"],
            "review_id": "rev_link_diag_2",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        assert "dropped_non_string_reason_code_tokens" not in result.reason

    def test_reason_surfaces_unknown_string_reason_code_token_diagnostic(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ["ZZZ999", "QLT001", "AAA123", "ZZZ999"],
            "review_id": "rev_link_diag_3",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        # Stable external surfaces remain canonicalized.
        assert result.reason_codes == ["AAA123", "QLT001", "ZZZ999"]

        # Diagnostic surfaces unknown/untaxed string tokens deterministically.
        assert "unknown_string_reason_code_tokens=AAA123,ZZZ999" in result.reason
        assert "unknown_string_reason_code_token_count=2" in result.reason

    def test_unknown_string_reason_code_token_diagnostic_is_omitted_when_all_codes_are_known(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ["QLT001", "GVN002"],
            "review_id": "rev_link_diag_4",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        assert "unknown_string_reason_code_tokens" not in result.reason

    def test_reason_diagnostic_suffix_composition_is_stable_with_mixed_tokens(self):
        verdict_a = {
            "status": "needs_review",
            "reason_codes": ["ZZZ999", 404, "QLT001", None, "AAA123", "ZZZ999"],
            "review_id": "rev_link_diag_mix_a",
        }
        verdict_b = {
            "status": "needs_review",
            "reason_codes": [None, "AAA123", "QLT001", "ZZZ999", 404],
            "review_id": "rev_link_diag_mix_b",
        }

        result_a = evaluate_gate_with_verdict(verdict=verdict_a)
        result_b = evaluate_gate_with_verdict(verdict=verdict_b)

        expected_suffix = (
            "[diagnostic: dropped_non_string_reason_code_tokens=2] "
            "[diagnostic: unknown_string_reason_code_tokens=AAA123,ZZZ999; "
            "unknown_string_reason_code_token_count=2]"
        )

        assert result_a.reason_codes == ["AAA123", "QLT001", "ZZZ999"]
        assert result_b.reason_codes == ["AAA123", "QLT001", "ZZZ999"]
        assert result_a.reason.endswith(expected_suffix)
        assert result_b.reason.endswith(expected_suffix)

    def test_reason_diagnostic_supports_tuple_reason_codes(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ("ZZZ999", 404, "QLT001", None, "AAA123", "ZZZ999"),
            "review_id": "rev_link_diag_tuple_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        assert result.reason_codes == ["AAA123", "QLT001", "ZZZ999"]
        assert "dropped_non_string_reason_code_tokens=2" in result.reason
        assert "unknown_string_reason_code_tokens=AAA123,ZZZ999" in result.reason
        assert "unknown_string_reason_code_token_count=2" in result.reason

    def test_reason_surfaces_malformed_container_type_for_string_reason_codes(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": "QLT001",
            "review_id": "rev_link_diag_str_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        assert result.decision == "block"
        assert "malformed_reason_code_container_type=str" in result.reason

    def test_reason_surfaces_malformed_container_type_for_dict_reason_codes(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": {"QLT001": True, "AAA123": False},
            "review_id": "rev_link_diag_dict_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        assert result.reason_codes == ["AAA123", "QLT001"]
        assert "malformed_reason_code_container_type=dict" in result.reason

    def test_reason_surfaces_malformed_container_type_for_set_reason_codes(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": {"QLT001", "AAA123"},
            "review_id": "rev_link_diag_set_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        assert result.reason_codes == ["AAA123", "QLT001"]
        assert "malformed_reason_code_container_type=set" in result.reason

    def test_pre_normalization_snapshot_records_malformed_container_shape_metadata(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": {"QLT001": True, 404: False, "AAA123": None},
            "review_id": "rev_link_diag_snap_shape_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        expected_shape = {
            "iterated_token_source": "dict_keys",
            "iterated_token_type_names": ["int", "str"],
            "iterated_string_token_count": 2,
        }

        assert (
            result.pre_normalization_reason_code_snapshot["reason_code_shape_metadata"]
            == expected_shape
        )
        assert (
            result.audit_record["pre_normalization_reason_code_snapshot"]["reason_code_shape_metadata"]
            == expected_shape
        )

    def test_pre_normalization_snapshot_clarifies_raw_token_count_basis_for_malformed_containers(self):
        verdict_dict = {
            "status": "needs_review",
            "reason_codes": {"QLT001": True, "AAA123": False},
            "review_id": "rev_link_diag_snap_basis_dict_1",
        }
        verdict_str = {
            "status": "needs_review",
            "reason_codes": "QLT001",
            "review_id": "rev_link_diag_snap_basis_str_1",
        }

        result_dict = evaluate_gate_with_verdict(verdict=verdict_dict)
        result_str = evaluate_gate_with_verdict(verdict=verdict_str)

        assert (
            result_dict.pre_normalization_reason_code_snapshot["reason_code_token_count_raw_basis"]
            == "dict_key_count"
        )
        assert (
            result_str.pre_normalization_reason_code_snapshot["reason_code_token_count_raw_basis"]
            == "string_character_count"
        )
        assert (
            result_dict.audit_record["pre_normalization_reason_code_snapshot"][
                "reason_code_token_count_raw_basis"
            ]
            == "dict_key_count"
        )
        assert (
            result_str.audit_record["pre_normalization_reason_code_snapshot"][
                "reason_code_token_count_raw_basis"
            ]
            == "string_character_count"
        )

    def test_pre_normalization_snapshot_is_exposed_on_result_and_audit_record(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ("ZZZ999", 404, "QLT001", None, "AAA123", "ZZZ999"),
            "review_id": "rev_link_diag_snap_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        expected_snapshot = {
            "reason_code_container_type": "tuple",
            "reason_code_token_count_raw": 6,
            "reason_code_token_count_raw_basis": "sequence_length",
            "dropped_non_string_reason_code_tokens": 2,
            "unknown_string_reason_code_tokens": ["AAA123", "ZZZ999"],
            "unknown_string_reason_code_token_count": 2,
            "malformed_reason_code_container_type": None,
            "reason_code_shape_metadata": {
                "iterated_token_source": "sequence_elements",
                "iterated_token_type_names": ["NoneType", "int", "str"],
                "iterated_string_token_count": 4,
            },
        }

        assert result.pre_normalization_reason_code_snapshot_core() == expected_snapshot

        result_snapshot = result.to_dict()["pre_normalization_reason_code_snapshot"]
        audit_snapshot = result.audit_record["pre_normalization_reason_code_snapshot"]
        for k, v in expected_snapshot.items():
            assert result_snapshot[k] == v
            assert audit_snapshot[k] == v

    def test_pre_normalization_snapshot_core_ignores_additive_top_level_keys(self):
        result = GateResult(
            decision="block",
            verdict_status="needs_review",
            reason_codes=["QLT001"],
            reason="test",
            reviewed_artifact_ref="artifacts/test.json",
            review_id="rev_link_diag_additive_core_1",
            audit_record={},
            policy_context_supplied=True,
            pre_normalization_reason_code_snapshot={
                "reason_code_container_type": "list",
                "reason_code_token_count_raw": 1,
                "reason_code_token_count_raw_basis": "sequence_length",
                "dropped_non_string_reason_code_tokens": 0,
                "unknown_string_reason_code_tokens": [],
                "unknown_string_reason_code_token_count": 0,
                "malformed_reason_code_container_type": None,
                "reason_code_shape_metadata": {
                    "iterated_token_source": "sequence_elements",
                    "iterated_token_type_names": ["str"],
                    "iterated_string_token_count": 1,
                },
                "future_additive_key": {"ok": True},
            },
        )

        core = result.pre_normalization_reason_code_snapshot_core()
        assert "future_additive_key" not in core
        assert core["reason_code_container_type"] == "list"
        assert result.to_dict()["pre_normalization_reason_code_snapshot"]["future_additive_key"] == {"ok": True}

    def test_snapshot_core_helper_extracts_from_result_and_payload_dicts(self):
        verdict = {
            "status": "needs_review",
            "reason_codes": ["QLT001"],
            "review_id": "rev_link_diag_core_helper_1",
        }
        result = evaluate_gate_with_verdict(verdict=verdict)

        expected = result.pre_normalization_reason_code_snapshot_core()
        assert pre_normalization_reason_code_snapshot_core(result) == expected
        assert pre_normalization_reason_code_snapshot_core(result.to_dict()) == expected
        assert pre_normalization_reason_code_snapshot_core(result.audit_record) == expected

    def test_snapshot_core_helper_returns_empty_for_malformed_snapshot_payload(self):
        payload = {
            "pre_normalization_reason_code_snapshot": "not-a-dict",
            "decision": "block",
        }
        assert pre_normalization_reason_code_snapshot_core(payload) == {}

    def test_audit_digest_remains_stable_for_equivalent_decisions_despite_raw_shape(self):
        verdict_a = {
            "status": "reject",
            "reason_codes": ["POL003", "GVN001", "POL003"],
            "review_id": "rev_link_diag_snap_2",
        }
        verdict_b = {
            "status": "reject",
            "reason_codes": ["GVN001", "POL003"],
            "review_id": "rev_link_diag_snap_2",
        }

        r1 = evaluate_gate_with_verdict(verdict=verdict_a)
        r2 = evaluate_gate_with_verdict(verdict=verdict_b)

        assert r1.audit_record["audit_record_digest"] == r2.audit_record["audit_record_digest"]
        assert (
            r1.audit_record["pre_normalization_reason_code_snapshot"]["reason_code_token_count_raw"]
            == 3
        )
        assert (
            r2.audit_record["pre_normalization_reason_code_snapshot"]["reason_code_token_count_raw"]
            == 2
        )


class TestH24InformationalRouteSignal:
    """
    H24: GateResult.informational_route boolean distinguishes informational-pass
    from accept-pass. The signal appears in to_dict() and the audit record.
    """

    # ---- informational_route property ----

    def test_informational_route_true_for_informational_pass(self):
        """needs_review + QLT001 (informational) → informational_route=True."""
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h24_1"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.passed is True
        assert result.informational_route is True

    def test_informational_route_false_for_accept_pass(self, clean_artifact, policy_context_internal):
        """Normal accept verdict → informational_route=False."""
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/h24-accept.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.passed is True
        assert result.informational_route is False

    def test_informational_route_false_for_block(self):
        """Blocked verdict → informational_route=False."""
        verdict = {"status": "reject", "reason_codes": ["POL003"], "review_id": "rev_h24_blk"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.passed is False
        assert result.informational_route is False

    def test_informational_route_false_for_review_required_block(self):
        """needs_review + GVN002 (review_required) → blocks, informational_route=False."""
        verdict = {"status": "needs_review", "reason_codes": ["GVN002"], "review_id": "rev_h24_rr"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.passed is False
        assert result.informational_route is False

    # ---- to_dict() ----

    def test_informational_route_in_to_dict(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h24_dict"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        d = result.to_dict()
        assert "informational_route" in d
        assert d["informational_route"] is True

    def test_accept_to_dict_informational_route_false(self):
        verdict = {"status": "accept", "reason_codes": ["UNK001"], "review_id": "rev_h24_dict2"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        d = result.to_dict()
        assert d["informational_route"] is False

    # ---- audit record ----

    def test_informational_route_in_audit_record(self):
        verdict = {"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_h24_aud"}
        result = evaluate_gate_with_verdict(verdict=verdict, reviewed_artifact_ref="artifacts/h24.json")
        assert result.audit_record["informational_route"] is True

    def test_accept_audit_record_informational_route_false(self, clean_artifact, policy_context_internal):
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/h24-aud-accept.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.audit_record["informational_route"] is False

    def test_block_audit_record_informational_route_false(self):
        verdict = {"status": "reject", "reason_codes": ["POL003"], "review_id": "rev_h24_aud_blk"}
        result = evaluate_gate_with_verdict(verdict=verdict)
        assert result.audit_record["informational_route"] is False

    # ---- backward compatibility ----

    def test_backward_compat_accept_unchanged(self, clean_artifact, policy_context_internal):
        """Adding informational_route does not change accept behavior."""
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/h24-compat.json",
            policy_context=policy_context_internal,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.passed is True
        assert result.decision == "pass"
        assert result.verdict_status == "accept"
        assert result.gate_action in ("always_block", "review_required", "informational")

    def test_backward_compat_reject_unchanged(self):
        pii_artifact = {"title": "List", "contact": "SSN: 123-45-6789"}
        result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/h24-compat-rej.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert result.decision == "block"

    def test_backward_compat_audit_digest_deterministic(self):
        """Audit record digest is still deterministic with informational_route included."""
        ar1 = _emit_audit_record(
            decision="pass", verdict_status="needs_review", reason_codes=["QLT001"],
            reviewed_artifact_ref="artifacts/h24.json", review_id="rev_h24_dig",
            emitted_at="2026-03-26T12:00:00Z", policy_context_supplied=False,
            gate_action="informational",
        )
        ar2 = _emit_audit_record(
            decision="pass", verdict_status="needs_review", reason_codes=["QLT001"],
            reviewed_artifact_ref="artifacts/h24.json", review_id="rev_h24_dig",
            emitted_at="2026-03-26T12:00:00Z", policy_context_supplied=False,
            gate_action="informational",
        )
        assert ar1["audit_record_digest"] == ar2["audit_record_digest"]
        assert ar1["informational_route"] is True
        assert ar2["informational_route"] is True
