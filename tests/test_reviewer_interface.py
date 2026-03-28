"""
H18 — Pluggable Reviewer Interface Tests.

Run with:  pytest tests/test_reviewer_interface.py -v

Scope:
  1. ReviewResult construction and to_verdict_dict
  2. DRKReviewer: review() produces valid ReviewResult
  3. resolve_reviewer: None | ReviewResult | Callable | Reviewer → correct adapter
  4. evaluate_gate: backward-compat (reviewer=None → DRK pipeline as before)
  5. evaluate_gate: reviewer=ReviewResult → pipeline bypass, verdict used directly
  6. evaluate_gate: reviewer=DRKReviewer → same as reviewer=None
  7. evaluate_gate: reviewer=callable mock → callable invoked with correct args
  8. evaluate_gate: reviewer=None with failing pipeline → block (backward compat)
  9. evaluate_gate: reviewer=None with passing pipeline → pass (backward compat)
  10. Type error for invalid reviewer type
"""

import pytest

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from reviewer import (
    DRKReviewer,
    ReviewResult,
    Reviewer,
    resolve_reviewer,
    _ResultReviewer,
    _callable_to_reviewer,
)

from e4_integration_gate import (
    ACCEPT,
    BLOCKED_REJECT,
    BLOCKED_NEEDS_REVIEW,
    evaluate_gate,
    evaluate_gate_with_verdict,
    pre_normalization_reason_code_snapshot_core,
)


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

def _clean_artifact():
    """
    Verdict-compatible artifact fixture for reviewer interface tests.

    Contains both artifact fields (day, name, phase, owner, created_at) and
    verdict fields (review_id, reason_codes, emitted_at) so that it passes
    BOTH artifact.schema.json AND drk_verdict.schema.json. This ensures
    both reviewer=DRKReviewer (which does not auto-detect artifact schema)
    and reviewer=None (which does K10 schema routing) produce consistent results.
    """
    from datetime import datetime, timezone
    return {
        # Artifact fields (pass artifact.schema.json)
        "day": 1,
        "name": "test-artifact",
        "phase": "implementation",
        "status": "planned",
        "owner": "test-owner",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notes": "Test artifact for reviewer interface tests",
        # Verdict fields (pass drk_verdict.schema.json for DRKReviewer path)
        "review_id": "rev_reviewer_test",
        "reason_codes": [],
        "emitted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "accept",  # verdict status (overrides artifact status for pipeline)
    }


# ---------------------------------------------------------------------------
# ReviewResult
# ---------------------------------------------------------------------------

class TestReviewResult:
    def test_construct_minimal(self):
        r = ReviewResult(status="accept")
        assert r.status == "accept"
        assert r.reason_codes == []

    def test_construct_full(self):
        r = ReviewResult(
            status="reject",
            reason_codes=["POL003"],
            review_id="rev_test",
            severity="critical",
            category="policy",
            remediation_hint="Remove PII.",
            reviewed_artifact_ref="artifacts/test.json",
            policy_context_supplied=True,
            drk_version="1.0.0",
            emitted_at="2026-03-26T12:00:00Z",
        )
        assert r.status == "reject"
        assert r.reason_codes == ["POL003"]
        assert r.review_id == "rev_test"
        assert r.severity == "critical"

    def test_to_verdict_dict(self):
        r = ReviewResult(
            status="accept",
            reason_codes=["UNK001"],
            review_id="rev_vd",
        )
        d = r.to_verdict_dict()
        assert d["status"] == "accept"
        assert d["reason_codes"] == ["UNK001"]
        assert d["review_id"] == "rev_vd"

    def test_to_verdict_dict_roundtrip(self):
        """A ReviewResult → verdict_dict → evaluate_gate_with_verdict is consistent."""
        original = ReviewResult(
            status="reject",
            reason_codes=["POL003", "GVN001"],
            review_id="rev_round",
            severity="critical",
        )
        verdict_dict = original.to_verdict_dict()
        result = evaluate_gate_with_verdict(
            verdict=verdict_dict,
            reviewed_artifact_ref="artifacts/round.json",
        )
        assert result.verdict_status == "reject"
        assert "POL003" in result.reason_codes
        assert "GVN001" in result.reason_codes

    def test_to_verdict_dict_includes_optional_digest_chain_fields(self):
        r = ReviewResult(
            status="accept",
            reason_codes=[],
            review_id="rev_digest_fields",
            ingress_digest="a" * 64,
            canonical_input_digest="b" * 64,
            chain_digest="c" * 64,
            audit_artifact_digest="d" * 64,
        )
        d = r.to_verdict_dict()
        assert d["ingress_digest"] == "a" * 64
        assert d["canonical_input_digest"] == "b" * 64
        assert d["chain_digest"] == "c" * 64
        assert d["audit_artifact_digest"] == "d" * 64


# ---------------------------------------------------------------------------
# DRKReviewer
# ---------------------------------------------------------------------------

class TestDRKReviewer:
    def test_drk_reviewer_produces_review_result(self):
        reviewer = DRKReviewer()
        artifact = _clean_artifact()
        result = reviewer.review(artifact, policy_context={})
        assert isinstance(result, ReviewResult)
        assert result.status in ("accept", "reject", "needs_review")
        assert isinstance(result.reason_codes, list)
        assert result.review_id.startswith("rev_")

    def test_drk_reviewer_accept_on_clean_artifact(self):
        # skip_schema_check=True bypasses artifact schema validation so we can
        # use simple dicts for testing. In production, use schema-valid artifacts.
        reviewer = DRKReviewer(
            require_policy_context=False,
            require_evidence_refs=False,
            skip_schema_check=True,
        )
        artifact = {"title": "Clean doc", "body": "This is a proper document."}
        result = reviewer.review(artifact, policy_context=None)
        assert result.status == "accept"
        assert result.reason_codes == []

    def test_drk_reviewer_reject_on_pii_artifact(self):
        reviewer = DRKReviewer(require_policy_context=False, require_evidence_refs=False)
        artifact = {
            "day": 1, "name": "pii-doc", "phase": "implementation",
            "status": "planned", "owner": "test",
            "created_at": "2026-03-26T12:00:00Z",
            "notes": "SSN: 123-45-6789",  # PII in notes
        }
        result = reviewer.review(artifact, policy_context=None)
        assert result.status == "reject"
        assert "POL003" in result.reason_codes

    def test_drk_reviewer_policy_context_supplied_flag(self):
        reviewer = DRKReviewer(require_policy_context=False)
        r1 = reviewer.review(_clean_artifact(), policy_context=None)
        assert r1.policy_context_supplied is False
        r2 = reviewer.review(_clean_artifact(), policy_context={"required_classification": "internal"})
        assert r2.policy_context_supplied is True

    def test_drk_reviewer_is_reviewer_subclass(self):
        assert isinstance(DRKReviewer(), Reviewer)


# ---------------------------------------------------------------------------
# resolve_reviewer
# ---------------------------------------------------------------------------

class TestResolveReviewer:
    def test_none_returns_none(self):
        assert resolve_reviewer(None) is None

    def test_reviewer_instance_passed_through(self):
        reviewer = DRKReviewer()
        resolved = resolve_reviewer(reviewer)
        assert resolved is reviewer

    def test_review_result_returns_result_reviewer(self):
        rr = ReviewResult(status="accept", reason_codes=["MOCK001"])
        resolved = resolve_reviewer(rr)
        assert isinstance(resolved, _ResultReviewer)

    def test_callable_wrapped_as_callable_reviewer(self):
        called = []

        def my_reviewer(artifact, ctx):
            called.append((artifact, ctx))
            return ReviewResult(status="accept", reason_codes=["CALL001"])

        resolved = resolve_reviewer(my_reviewer)
        assert isinstance(resolved, Reviewer)
        r = resolved.review({"test": "artifact"}, {"test": "ctx"})
        assert r.status == "accept"
        assert r.reason_codes == ["CALL001"]
        assert called == [({"test": "artifact"}, {"test": "ctx"})]

    def test_invalid_type_raises(self):
        with pytest.raises(TypeError) as exc_info:
            resolve_reviewer("not a reviewer")
        assert "Reviewer" in str(exc_info.value)
        # Error message includes the type name
        assert "str" in str(exc_info.value)

    def test_result_reviewer_returns_same_result(self):
        original = ReviewResult(status="needs_review", reason_codes=["GVN002"], review_id="rev_r2")
        resolved = resolve_reviewer(original)
        r = resolved.review({"foo": "bar"}, None)
        assert r.status == "needs_review"
        assert r.reason_codes == ["GVN002"]
        assert r.review_id == "rev_r2"


# ---------------------------------------------------------------------------
# evaluate_gate backward compatibility: reviewer=None
# ---------------------------------------------------------------------------

class TestEvaluateGateBackwardCompat:
    """
    When reviewer=None (default), evaluate_gate must produce identical results
    to the pre-H18 pipeline path. This is the core backward-compatibility contract.

    Note: existing E4 tests pass DRK verdict dicts as artifacts (matching the
    drk_verdict.schema.json contract validated in stage_contract_evaluation).
    We mirror that same pattern here for backward-compat verification.
    """

    def test_backward_compat_accept_still_passes(self):
        """DRK verdict (accept) → gate passes (identical to pre-H18 behavior)."""
        # Mirrors existing test_e4_integration_gate.py::TestAcceptPath::test_accept_verdict_passes
        artifact = {
            "day": 1,
            "name": "foundation-day-01",
            "phase": "foundations",
            "status": "complete",
            "owner": "burt",
            "created_at": "2026-03-01T12:00:00Z",
        }
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=True,
            require_evidence_refs=True,
            reviewer=None,
        )
        assert result.passed is True
        assert result.decision == "pass"
        assert result.verdict_status == "accept"

    def test_backward_compat_reject_still_blocks(self):
        """PII artifact → DRK reject → gate blocks (same as before H18)."""
        artifact = {
            "day": 1, "name": "pii-doc", "phase": "implementation",
            "status": "planned", "owner": "test",
            "created_at": "2026-03-26T12:00:00Z",
            "notes": "SSN: 123-45-6789",
        }
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/pii.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
            reviewer=None,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"
        assert "POL003" in result.reason_codes

    def test_backward_compat_missing_ctx_still_blocks(self):
        """require_policy_context=True, no ctx → FailSafe → blocks (same as before H18)."""
        artifact = _clean_artifact()
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/no-ctx.json",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=False,
            reviewer=None,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"
        assert "GVN001" in result.reason_codes

    def test_backward_compat_audit_record_always_present(self):
        """Every gate eval produces audit record regardless of reviewer=None."""
        artifact = {
            "day": 1,
            "name": "foundation-day-01",
            "phase": "foundations",
            "status": "complete",
            "owner": "burt",
            "created_at": "2026-03-01T12:00:00Z",
        }
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/audit.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=True,
            require_evidence_refs=True,
            reviewer=None,
        )
        assert result.audit_record is not None
        assert "audit_id" in result.audit_record
        assert result.audit_record["decision"] == "pass"

    def test_backward_compat_implicit_none_reviewer(self):
        """No reviewer arg at all → reviewer=None → pipeline runs (backward compat)."""
        artifact = _clean_artifact()
        r_with_none = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=True,
            require_evidence_refs=True,
            reviewer=None,
        )
        r_without = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=True,
            require_evidence_refs=True,
            # reviewer omitted
        )
        assert r_with_none.decision == r_without.decision
        assert r_with_none.verdict_status == r_without.verdict_status
        assert r_with_none.reason_codes == r_without.reason_codes

    def test_backward_compat_snapshot_core_accessor_tolerates_additive_keys(self):
        """Snapshot-core accessor remains stable if future additive keys appear."""
        artifact = {
            "day": 1,
            "name": "foundation-day-01",
            "phase": "foundations",
            "status": "complete",
            "owner": "burt",
            "created_at": "2026-03-01T12:00:00Z",
        }
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/snapshot-core.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=True,
            require_evidence_refs=True,
            reviewer=None,
        )

        # Simulate a downstream additive key in the serialized payload.
        payload = result.to_dict()
        payload["pre_normalization_reason_code_snapshot"]["future_additive_key"] = {"ok": True}

        core_from_payload = pre_normalization_reason_code_snapshot_core(payload)
        core_from_result = result.pre_normalization_reason_code_snapshot_core()

        assert "future_additive_key" not in core_from_payload
        assert core_from_payload == core_from_result


# ---------------------------------------------------------------------------
# evaluate_gate with reviewer=DRKReviewer
# ---------------------------------------------------------------------------

class TestEvaluateGateWithDRKReviewer:
    """reviewer=DRKReviewer() must produce identical results to reviewer=None."""

    def test_drk_reviewer_same_as_none_accept(self):
        artifact = _clean_artifact()
        policy_context = {"required_classification": "internal"}
        with_reviewer = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context=policy_context,
            require_policy_context=True,
            require_evidence_refs=True,
            reviewer=DRKReviewer(require_policy_context=True, require_evidence_refs=True),
        )
        without_reviewer = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context=policy_context,
            require_policy_context=True,
            require_evidence_refs=True,
            reviewer=None,
        )
        assert with_reviewer.decision == without_reviewer.decision
        assert with_reviewer.verdict_status == without_reviewer.verdict_status

    def test_drk_reviewer_same_as_none_reject(self):
        artifact = {
            "day": 1, "name": "pii-doc", "phase": "implementation",
            "status": "planned", "owner": "test",
            "created_at": "2026-03-26T12:00:00Z",
            "notes": "SSN: 123-45-6789",
        }
        with_reviewer = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/pii.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
            reviewer=DRKReviewer(require_policy_context=False, require_evidence_refs=False),
        )
        without_reviewer = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/pii.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
            reviewer=None,
        )
        assert with_reviewer.decision == without_reviewer.decision
        assert with_reviewer.verdict_status == without_reviewer.verdict_status

    def test_drk_reviewer_path_preserves_upstream_digest_chain_in_e4_audit_record(self):
        artifact = _clean_artifact()
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/clean.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=True,
            require_evidence_refs=True,
            reviewer=DRKReviewer(require_policy_context=True, require_evidence_refs=True),
        )
        chain = result.audit_record.get("upstream_digest_chain")
        assert isinstance(chain, dict)
        assert chain.get("drk_ingress_digest")
        assert chain.get("drk_canonical_input_digest")
        assert chain.get("drk_chain_digest")
        assert chain["drk_ingress_digest"] == chain["drk_canonical_input_digest"]


# ---------------------------------------------------------------------------
# evaluate_gate with reviewer=ReviewResult (adapter path)
# ---------------------------------------------------------------------------

class TestEvaluateGateWithReviewResult:
    """Passing a ReviewResult bypasses the DRK pipeline entirely."""

    def test_review_result_accept_passes(self):
        verdict = ReviewResult(
            status="accept",
            reason_codes=["UNK001"],
            review_id="rev_pre",
        )
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/pre-accept.json",
            reviewer=verdict,
        )
        assert result.passed is True
        assert result.decision == "pass"
        assert result.verdict_status == "accept"
        assert result.reason_codes == ["UNK001"]

    def test_review_result_reject_blocks(self):
        verdict = ReviewResult(
            status="reject",
            reason_codes=["POL003"],
            review_id="rev_pre_rej",
        )
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/pre-reject.json",
            reviewer=verdict,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "reject"

    def test_review_result_needs_review_blocks(self):
        verdict = ReviewResult(
            status="needs_review",
            reason_codes=["GVN002"],
            review_id="rev_pre_nr",
        )
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/pre-nr.json",
            reviewer=verdict,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status == "needs_review"
        assert result.gate_action == "review_required"

    def test_review_result_audit_record_present(self):
        verdict = ReviewResult(status="accept", reason_codes=["MOCK001"], review_id="rev_pre_audit")
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/pre-audit.json",
            reviewer=verdict,
        )
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "pass"
        assert result.audit_record["review_id"] == "rev_pre_audit"

    def test_review_result_uses_provided_review_id(self):
        verdict = ReviewResult(status="accept", reason_codes=[], review_id="rev_custom_id")
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/pre-id.json",
            reviewer=verdict,
        )
        assert result.review_id == "rev_custom_id"
        assert result.audit_record["review_id"] == "rev_custom_id"


# ---------------------------------------------------------------------------
# evaluate_gate with reviewer=callable (duck-type mock)
# ---------------------------------------------------------------------------

class TestEvaluateGateWithCallableMock:
    """A bare callable matching (artifact, policy_context) -> ReviewResult works as mock."""

    def test_callable_mock_accept(self):
        def mock_reviewer(artifact, ctx):
            return ReviewResult(status="accept", reason_codes=["MOCK001"], review_id="rev_mock")

        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/mock.json",
            reviewer=mock_reviewer,
        )
        assert result.passed is True
        assert result.decision == "pass"
        assert result.verdict_status == "accept"

    def test_callable_mock_reject(self):
        def mock_reviewer(artifact, ctx):
            return ReviewResult(status="reject", reason_codes=["MOCK002"], review_id="rev_mock_rej")

        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/mock-rej.json",
            reviewer=mock_reviewer,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert "MOCK002" in result.reason_codes

    def test_callable_receives_correct_artifact_and_ctx(self):
        received = []

        def tracking_reviewer(artifact, ctx):
            received.append({"artifact": artifact, "ctx": ctx})
            return ReviewResult(status="accept", reason_codes=["TRACK001"])

        artifact = _clean_artifact()
        raw_ctx = {"required_classification": "internal"}
        evaluate_gate(
            artifact=artifact,
            policy_context=raw_ctx,
            reviewer=tracking_reviewer,
        )
        assert len(received) == 1
        # ctx received is the effective_policy_context (enriched with defaults)
        assert received[0]["artifact"] == artifact
        assert received[0]["ctx"]["required_classification"] == "internal"

    def test_callable_with_review_result_subclass(self):
        """ReviewResult subclasses via callable work the same as direct ReviewResult."""
        class CustomReviewResult(ReviewResult):
            pass

        def custom_reviewer(artifact, ctx):
            return CustomReviewResult(status="accept", reason_codes=["SUB001"])

        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/subclass.json",
            reviewer=custom_reviewer,
        )
        assert result.passed is True


# ---------------------------------------------------------------------------
# Severity map with reviewer path
# ---------------------------------------------------------------------------

class TestReviewerSeverityMapIntegration:
    """Severity-map hardening (H5) applies to verdicts from any reviewer."""

    def test_informational_from_mock_passes(self):
        verdict = ReviewResult(
            status="needs_review",
            reason_codes=["QLT001"],  # informational
            review_id="rev_info_mock",
        )
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/info-mock.json",
            reviewer=verdict,
        )
        # H13: informational → non-blocking
        assert result.decision == "pass"
        assert result.gate_action == "informational"

    def test_review_required_from_mock_blocks(self):
        verdict = ReviewResult(
            status="needs_review",
            reason_codes=["GVN002"],  # review_required
            review_id="rev_rr_mock",
        )
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/rr-mock.json",
            reviewer=verdict,
        )
        assert result.decision == "block"
        assert result.gate_action == "review_required"

    def test_always_block_from_mock_blocks(self):
        verdict = ReviewResult(
            status="needs_review",
            reason_codes=["SCH002"],  # always_block
            review_id="rev_ab_mock",
        )
        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/ab-mock.json",
            reviewer=verdict,
        )
        assert result.decision == "block"
        assert result.gate_action == "always_block"


# ---------------------------------------------------------------------------
# End-to-end smoke: reviewer interface paths
# ---------------------------------------------------------------------------

class TestReviewerInterfaceSmoke:
    """Bounded e2e smoke that exercises all supported reviewer entry paths."""

    @pytest.mark.parametrize(
        "reviewer_input, expected_status, expected_decision",
        [
            (None, "accept", "pass"),
            (DRKReviewer(require_policy_context=False, require_evidence_refs=False), "accept", "pass"),
            (ReviewResult(status="reject", reason_codes=["POL003"], review_id="rev_smoke_rr"), "reject", "block"),
        ],
    )
    def test_smoke_reviewer_paths_core(self, reviewer_input, expected_status, expected_decision):
        artifact = {
            "day": 1,
            "name": "foundation-day-01",
            "phase": "foundations",
            "status": "complete",
            "owner": "burt",
            "created_at": "2026-03-01T12:00:00Z",
        }
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/reviewer-smoke.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=False,
            require_evidence_refs=False,
            reviewer=reviewer_input,
        )
        assert result.verdict_status == expected_status
        assert result.decision == expected_decision
        assert result.audit_record is not None
        assert result.audit_record["review_id"] == result.review_id

    def test_smoke_reviewer_paths_callable(self):
        """Callable reviewer path runs end-to-end and keeps review linkage."""

        def callable_reviewer(artifact, ctx):
            assert artifact["name"] == "test-artifact"
            assert ctx["required_classification"] == "internal"
            return ReviewResult(status="needs_review", reason_codes=["GVN002"], review_id="rev_smoke_call")

        result = evaluate_gate(
            artifact=_clean_artifact(),
            reviewed_artifact_ref="artifacts/reviewer-smoke-callable.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=False,
            require_evidence_refs=False,
            reviewer=callable_reviewer,
        )

        assert result.verdict_status == "needs_review"
        assert result.decision == "block"
        assert result.gate_action == "review_required"
        assert result.review_id == "rev_smoke_call"
        assert result.audit_record["review_id"] == "rev_smoke_call"
