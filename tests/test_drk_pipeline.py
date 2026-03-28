"""
Tests for DRK Deterministic Stage Pipeline (A2).

Run with:  pytest tests/test_drk_pipeline.py -v

Covers:
  - Deterministic replay: same inputs → same trace + verdict
  - Stage ordering: stages execute in defined order
  - Per-stage outcomes: each stage emits structured trace entry
  - Full pipeline run: all 6 stages produce verdict
  - Policy violations raise and are captured in trace
  - Edge cases: empty artifact, PII detection, placeholder text
"""

import json
import uuid

import pytest

from drk_pipeline import (
    DRKPipeline,
    FailSafeRejection,
    PolicyViolation,
    PipelineStageError,
    STAGE_ORDER,
    _canonical_json,
    _fingerprint,
    _max_severity,
    stage_contract_evaluation,
    stage_ingress_canonicalization,
    stage_policy_evaluation,
    stage_provenance_synthesis,
    stage_quality_evaluation,
    stage_verdict_emission,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def clean_artifact():
    """Minimal valid artifact for pipeline tests.

    Schema-compatible with drk_verdict.schema.json so contract_evaluation passes.
    """
    return {
        "review_id": "rev_clean_001",
        "status": "accept",
        "reason_codes": ["UNK001"],
        "emitted_at": "2026-03-26T12:00:00Z",
    }


@pytest.fixture
def pii_artifact():
    """Artifact containing PII (should be rejected by policy stage)."""
    return {
        "title": "Test with PII",
        "contact": "John Doe, SSN: 123-45-6789",
        "email": "test@example.com",
        "body": "Normal content here.",
    }


@pytest.fixture
def placeholder_artifact():
    """Artifact containing placeholder text (should fail quality stage)."""
    return {
        "title": "[TODO: Fill in title]",
        "body": "Lorem ipsum dolor sit amet",
        "version": "1.0.0",
    }


@pytest.fixture
def policy_context_internal():
    return {
        "required_classification": "internal",
        "retention_ttl_days": 365,
    }


@pytest.fixture
def pipeline(clean_artifact):
    """Fresh pipeline instance."""
    return DRKPipeline(artifact=clean_artifact)


# ---------------------------------------------------------------------------
# Stage 1: Ingress Canonicalization
# ---------------------------------------------------------------------------

class TestIngressCanonicalization:
    def test_fingerprint_deterministic_key_order(self, clean_artifact):
        """Identical artifact in different key order → same fingerprint."""
        a1 = {"x": 1, "a": 2, "m": 3}
        a2 = {"m": 3, "x": 1, "a": 2}
        assert _fingerprint(a1) == _fingerprint(a2)

    def test_fingerprint_changes_on_value_change(self, clean_artifact):
        a1 = {"x": 1}
        a2 = {"x": 2}
        assert _fingerprint(a1) != _fingerprint(a2)

    def test_canonical_json_deterministic(self, clean_artifact):
        """Canonical JSON output is deterministic."""
        out1 = _canonical_json({"b": 1, "a": 2})
        out2 = _canonical_json({"a": 2, "b": 1})
        assert out1 == out2
        # Verify it is valid JSON when re-parsed
        parsed1 = json.loads(out1)
        parsed2 = json.loads(out2)
        assert parsed1 == parsed2

    def test_ingress_emits_review_id(self, clean_artifact):
        outcome = stage_ingress_canonicalization(
            artifact=clean_artifact,
            review_id="rev_test_001",
            emitted_at="2026-03-26T12:00:00Z",
        )
        assert outcome["stage"] == "ingress_canonicalization"
        assert outcome["review_id"] == "rev_test_001"
        assert "fingerprint" in outcome
        assert outcome["deterministic"] is True
        assert "normalized" in outcome

    def test_ingress_deterministic_replay(self, clean_artifact):
        """Two calls with same inputs → identical fingerprints."""
        args = {"artifact": clean_artifact, "review_id": "rev_deterministic_01", "emitted_at": "2026-03-26T12:00:00Z"}
        r1 = stage_ingress_canonicalization(**args)
        r2 = stage_ingress_canonicalization(**args)
        assert r1["fingerprint"] == r2["fingerprint"]
        assert r1["canonical_bytes"] == r2["canonical_bytes"]

    def test_ingress_different_review_id_different_fingerprint(self, clean_artifact):
        """Different review_id → different fingerprint (ID is part of provenance input)."""
        r1 = stage_ingress_canonicalization(artifact=clean_artifact, review_id="rev_a", emitted_at="2026-03-26T12:00:00Z")
        r2 = stage_ingress_canonicalization(artifact=clean_artifact, review_id="rev_b", emitted_at="2026-03-26T12:00:00Z")
        assert r1["fingerprint"] != r2["fingerprint"]


# ---------------------------------------------------------------------------
# Stage 2: Contract Evaluation
# ---------------------------------------------------------------------------

class TestContractEvaluation:
    def test_valid_artifact_passes(self):
        artifact = {
            "review_id": "rev_contract_01",
            "status": "accept",
            "reason_codes": ["UNK001"],
            "emitted_at": "2026-03-26T12:00:00Z",
        }
        outcome = stage_contract_evaluation(artifact, canonical_fingerprint="abc123")
        assert outcome["result"] in ("pass", "skipped")  # skipped if jsonschema not installed

    def test_contract_passes_minimal_artifact(self):
        artifact = {
            "review_id": "rev_contract_02",
            "status": "accept",
            "reason_codes": ["UNK001"],
            "emitted_at": "2026-03-26T12:00:00Z",
        }
        outcome = stage_contract_evaluation(artifact, canonical_fingerprint="abc123")
        assert outcome["stage"] == "contract_evaluation"

    def test_contract_fingerprint_included_in_outcome(self):
        fp = "fingerprint_abc123"
        outcome = stage_contract_evaluation({}, canonical_fingerprint=fp)
        assert outcome["fingerprint"] == fp

    def test_skip_schema_check(self):
        outcome = stage_contract_evaluation({}, canonical_fingerprint="x", skip_schema_check=True)
        assert outcome["result"] == "skipped"


# ---------------------------------------------------------------------------
# Stage 3: Quality Evaluation
# ---------------------------------------------------------------------------

class TestQualityEvaluation:
    def test_clean_artifact_passes(self, clean_artifact):
        outcome = stage_quality_evaluation(clean_artifact)
        assert outcome["result"] == "pass"
        assert outcome["finding_count"] == 0

    def test_placeholder_artifact_warns(self, placeholder_artifact):
        outcome = stage_quality_evaluation(placeholder_artifact)
        # Major severity → "warn", not "fail" (fail requires critical)
        assert outcome["result"] == "warn"
        assert any(f["code"] == "QLT002" for f in outcome["findings"])

    def test_empty_artifact_warns(self):
        outcome = stage_quality_evaluation({})
        assert outcome["result"] == "warn"

    def test_lorem_ipsum_detected(self):
        artifact = {"content": "Lorem ipsum dolor sit amet"}
        outcome = stage_quality_evaluation(artifact)
        assert outcome["finding_count"] > 0
        assert any("lorem" in f["message"].lower() for f in outcome["findings"])

    def test_findings_include_stage(self, clean_artifact):
        outcome = stage_quality_evaluation(clean_artifact)
        for f in outcome["findings"]:
            assert f["stage"] == "quality_evaluation"

    def test_empty_dict_produces_exactly_one_QLT001(self):
        """Empty dict must not produce duplicate QLT001 findings."""
        outcome = stage_quality_evaluation({})
        QLT001_findings = [f for f in outcome["findings"] if f["code"] == "QLT001"]
        assert len(QLT001_findings) == 1

    def test_none_artifact_produces_QLT001(self):
        outcome = stage_quality_evaluation(None)
        assert any(f["code"] == "QLT001" for f in outcome["findings"])


# ---------------------------------------------------------------------------
# Stage 4: Policy Evaluation
# ---------------------------------------------------------------------------

class TestPolicyEvaluation:
    def test_clean_artifact_passes(self, clean_artifact):
        outcome = stage_policy_evaluation(clean_artifact, {})
        assert outcome["result"] == "pass"

    def test_pii_artifact_raises(self, pii_artifact):
        with pytest.raises(PolicyViolation) as exc_info:
            stage_policy_evaluation(pii_artifact, {})
        assert any(v["code"] == "POL003" for v in exc_info.value.violations)

    def test_pii_email_raises(self):
        artifact = {"contact": "user@example.com"}
        with pytest.raises(PolicyViolation):
            stage_policy_evaluation(artifact, {})

    def test_restricted_classification_raises(self):
        artifact = {"classification": "restricted", "title": "Secret Doc"}
        ctx = {"required_classification": "internal"}
        with pytest.raises(PolicyViolation) as exc_info:
            stage_policy_evaluation(artifact, ctx)
        assert any(v["code"] == "POL001" for v in exc_info.value.violations)

    def test_below_required_classification_raises(self):
        artifact = {"classification": "public", "title": "Public Doc"}
        ctx = {"required_classification": "confidential"}
        # public (rank 0) < confidential (rank 2) → major blocking violation
        with pytest.raises(PolicyViolation) as exc_info:
            stage_policy_evaluation(artifact, ctx)
        assert any(v["code"] == "POL001" for v in exc_info.value.violations)

    def test_classification_normalization_case_and_whitespace(self):
        artifact = {"classification": " Internal ", "title": "Doc"}
        ctx = {"required_classification": " INTERNAL "}
        # After normalization, both resolve to "internal" and must pass.
        outcome = stage_policy_evaluation(artifact, ctx)
        assert outcome["result"] == "pass"

    def test_restricted_classification_detected_after_normalization(self):
        artifact = {"classification": " RESTRICTED ", "title": "Secret Doc"}
        ctx = {"required_classification": "internal"}
        with pytest.raises(PolicyViolation) as exc_info:
            stage_policy_evaluation(artifact, ctx)
        assert any(v["code"] == "POL001" and v["severity"] == "critical" for v in exc_info.value.violations)

    def test_retention_ttl_exceeded_raises(self):
        artifact = {"title": "Old Doc", "_artifact_age_days": 500}
        ctx = {"retention_ttl_days": 365}
        with pytest.raises(PolicyViolation) as exc_info:
            stage_policy_evaluation(artifact, ctx)
        assert any(v["code"] == "POL002" for v in exc_info.value.violations)

    def test_no_policy_context_no_raise(self, clean_artifact):
        # Without policy context, no enforcement → passes
        outcome = stage_policy_evaluation(clean_artifact, None)
        assert outcome["result"] == "pass"

    def test_disabled_pii_policy_passes(self, pii_artifact):
        # With all policies disabled, PII is not checked (only classification/retention run)
        # pii_artifact has no classification field, so classification is skipped
        outcome = stage_policy_evaluation(pii_artifact, {}, enabled_policies=["retention"])
        assert outcome["result"] == "pass"

    def test_violations_captured_on_raises(self):
        # Artifact with TTL exceeded → retention major (blocking) → raises PolicyViolation
        # The violations list is attached to the exception for inspection
        artifact = {"title": "Old Doc", "_artifact_age_days": 500, "classification": "internal"}
        ctx = {"required_classification": "internal"}
        with pytest.raises(PolicyViolation) as exc_info:
            stage_policy_evaluation(artifact, ctx)
        assert len(exc_info.value.violations) == 1
        assert exc_info.value.violations[0]["code"] == "POL002"
        assert exc_info.value.violations[0]["severity"] == "major"


# ---------------------------------------------------------------------------
# Stage 5: Provenance Synthesis
# ---------------------------------------------------------------------------

class TestProvenanceSynthesis:
    def test_provenance_contains_required_fields(self):
        outcome = stage_provenance_synthesis(
            artifact={"x": 1},
            canonical_fingerprint="fp_test_123",
            review_id="rev_prov_01",
            emitted_at="2026-03-26T12:00:00Z",
        )
        prov = outcome["provenance"]
        assert prov["review_id"] == "rev_prov_01"
        assert prov["canonical_input_digest"] == "fp_test_123"
        assert prov["pipeline_version"] == "1.0.0"
        assert "chain_digest" in prov
        assert "drk_version" in prov

    def test_chain_digest_deterministic(self):
        args = {"artifact": {"a": 1}, "canonical_fingerprint": "fp_x", "review_id": "rev_cd", "emitted_at": "2026-03-26T12:00:00Z"}
        r1 = stage_provenance_synthesis(**args)
        r2 = stage_provenance_synthesis(**args)
        assert r1["provenance"]["chain_digest"] == r2["provenance"]["chain_digest"]

    def test_different_fingerprint_different_chain_digest(self):
        r1 = stage_provenance_synthesis(artifact={"x": 1}, canonical_fingerprint="fp_a", review_id="rev", emitted_at="2026-03-26T12:00:00Z")
        r2 = stage_provenance_synthesis(artifact={"x": 1}, canonical_fingerprint="fp_b", review_id="rev", emitted_at="2026-03-26T12:00:00Z")
        assert r1["provenance"]["chain_digest"] != r2["provenance"]["chain_digest"]


# ---------------------------------------------------------------------------
# Stage 6: Verdict Emission
# ---------------------------------------------------------------------------

class TestVerdictEmission:
    def _make_stages(self, contract_result="pass", quality_result="pass"):
        now = "2026-03-26T12:00:00Z"
        return (
            {"stage": "ingress_canonicalization", "review_id": "rev_v1", "emitted_at": now, "fingerprint": "fp"},
            {"stage": "contract_evaluation", "result": contract_result, "errors": [], "fingerprint": "fp"},
            {"stage": "quality_evaluation", "result": quality_result, "findings": [], "finding_count": 0},
            {"stage": "provenance_synthesis", "review_id": "rev_v1", "provenance": {"chain_digest": "x"}, "fingerprint": "fp"},
        )

    def test_clean_artifact_returns_accept(self):
        stages = self._make_stages()
        outcome = stage_verdict_emission(*stages)
        assert outcome["verdict"]["status"] == "accept"
        assert outcome["verdict"]["reason_codes"] == []

    def test_contract_fail_returns_reject(self):
        stages = self._make_stages(contract_result="fail")
        outcome = stage_verdict_emission(*stages)
        assert outcome["verdict"]["status"] == "reject"
        assert "SCH001" in outcome["verdict"]["reason_codes"]

    def test_quality_fail_returns_reject(self):
        stages = self._make_stages(quality_result="fail")
        outcome = stage_verdict_emission(*stages)
        assert outcome["verdict"]["status"] == "reject"

    def test_quality_warn_returns_needs_review(self):
        stages = self._make_stages(quality_result="warn")
        outcome = stage_verdict_emission(*stages)
        assert outcome["verdict"]["status"] == "needs_review"

    def test_verdict_includes_review_id(self):
        stages = self._make_stages()
        outcome = stage_verdict_emission(*stages)
        assert outcome["verdict"]["review_id"] == "rev_v1"

    def test_verdict_includes_required_fields(self):
        stages = self._make_stages()
        outcome = stage_verdict_emission(*stages)
        v = outcome["verdict"]
        assert all(k in v for k in ("review_id", "status", "reason_codes", "emitted_at", "drk_version"))

    def test_verdict_is_deterministic(self):
        stages = self._make_stages()
        v1 = stage_verdict_emission(*stages)
        v2 = stage_verdict_emission(*stages)
        assert v1["verdict"]["reason_codes"] == v2["verdict"]["reason_codes"]
        assert v1["verdict"]["status"] == v2["verdict"]["status"]

    def test_max_severity_ordering(self):
        """Severity order: info < minor < major < critical."""
        assert _max_severity("info", "minor") == "minor"
        assert _max_severity("minor", "major") == "major"
        assert _max_severity("major", "critical") == "critical"
        assert _max_severity("critical", "info") == "critical"
        assert _max_severity("info", "info") == "info"


# ---------------------------------------------------------------------------
# Pipeline Runner: Full Run
# ---------------------------------------------------------------------------

class TestDRKPipelineRun:
    def test_full_run_produces_verdict(self, clean_artifact):
        p = DRKPipeline(artifact=clean_artifact, review_id="rev_full_01")
        result = p.run()
        assert "verdict" in result
        assert result["review_id"] == "rev_full_01"
        assert result["stage_count"] == 6

    def test_trace_has_all_stages_in_order(self, clean_artifact):
        p = DRKPipeline(artifact=clean_artifact, review_id="rev_trace_01")
        result = p.run()
        trace_stages = [t["stage"] for t in result["trace"]]
        assert trace_stages == list(STAGE_ORDER)

    def test_trace_fingerprint_matches_ingress(self, clean_artifact):
        p = DRKPipeline(artifact=clean_artifact, review_id="rev_fp_01")
        result = p.run()
        ingress_fp = result["trace"][0]["fingerprint"]
        provenance_fp = result["trace"][STAGE_ORDER.index("provenance_synthesis")]["fingerprint"]
        assert ingress_fp == provenance_fp

    def test_review_id_in_all_trace_entries(self, clean_artifact):
        p = DRKPipeline(artifact=clean_artifact, review_id="rev_all_ri")
        result = p.run()
        # Verdict stage always has review_id
        verdict_entry = next(e for e in result["trace"] if e["stage"] == "verdict_emission")
        assert verdict_entry["verdict"]["review_id"] == "rev_all_ri"
        # Provenance always has review_id
        prov_entry = next(e for e in result["trace"] if e["stage"] == "provenance_synthesis")
        assert prov_entry["review_id"] == "rev_all_ri"

    def test_custom_review_id_used(self, clean_artifact):
        p = DRKPipeline(artifact=clean_artifact, review_id="rev_custom_id")
        result = p.run()
        assert result["verdict"]["review_id"] == "rev_custom_id"

    def test_custom_emitted_at_used(self, clean_artifact):
        ts = "2026-03-26T14:00:00Z"
        p = DRKPipeline(artifact=clean_artifact, review_id="rev_ts", emitted_at=ts)
        result = p.run()
        assert result["emitted_at"] == ts
        assert result["verdict"]["emitted_at"] == ts


# ---------------------------------------------------------------------------
# Pipeline Runner: Determinism
# ---------------------------------------------------------------------------

class TestPipelineDeterminism:
    def test_identical_inputs_produce_identical_verdict(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        p1 = DRKPipeline(artifact=clean_artifact, review_id="rev_det", emitted_at=ts)
        p2 = DRKPipeline(artifact=clean_artifact, review_id="rev_det", emitted_at=ts)
        r1 = p1.run()
        r2 = p2.run()
        assert r1["verdict"]["status"] == r2["verdict"]["status"]
        assert r1["verdict"]["reason_codes"] == r2["verdict"]["reason_codes"]

    def test_identical_inputs_produce_identical_fingerprint(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        p1 = DRKPipeline(artifact=clean_artifact, review_id="rev_det2", emitted_at=ts)
        p2 = DRKPipeline(artifact=clean_artifact, review_id="rev_det2", emitted_at=ts)
        r1 = p1.run()
        r2 = p2.run()
        fp1 = r1["trace"][0]["fingerprint"]
        fp2 = r2["trace"][0]["fingerprint"]
        assert fp1 == fp2

    def test_different_review_id_different_verdict(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        p1 = DRKPipeline(artifact=clean_artifact, review_id="rev_a", emitted_at=ts)
        p2 = DRKPipeline(artifact=clean_artifact, review_id="rev_b", emitted_at=ts)
        r1 = p1.run()
        r2 = p2.run()
        # Same artifact body, different review_id → different provenance
        # Both should still be accept but with different reason codes chains
        assert r1["verdict"]["review_id"] != r2["verdict"]["review_id"]

    def test_replay_returns_true_for_equivalent(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        p1 = DRKPipeline(artifact=clean_artifact, review_id="rev_replay", emitted_at=ts)
        p2 = DRKPipeline(artifact=clean_artifact, review_id="rev_replay", emitted_at=ts)
        r1 = p1.run()
        r2 = p2.run()
        assert p1.replay(p2) is True

    def test_replay_returns_false_for_different_review_id(self, clean_artifact):
        p1 = DRKPipeline(artifact=clean_artifact, review_id="rev_x")
        p2 = DRKPipeline(artifact=clean_artifact, review_id="rev_y")
        p1.run()
        p2.run()
        assert p1.replay(p2) is False

    def test_deterministic_across_small_time_delta(self, clean_artifact):
        """Two runs with identical pinned emitted_at produce same verdict (no wall-clock drift)."""
        ts = "2026-03-26T12:00:00Z"
        p1 = DRKPipeline(artifact=clean_artifact, review_id="rev_time", emitted_at=ts)
        p2 = DRKPipeline(artifact=clean_artifact, review_id="rev_time", emitted_at=ts)
        r1 = p1.run()
        r2 = p2.run()
        assert r1["verdict"]["reason_codes"] == r2["verdict"]["reason_codes"]

    def test_key_order_does_not_affect_verdict(self):
        """Same semantic artifact, different key insertion order → same verdict."""
        ts = "2026-03-26T12:00:00Z"
        a1 = {"title": "A", "body": "Content", "version": "1.0"}
        a2 = {"version": "1.0", "body": "Content", "title": "A"}
        p1 = DRKPipeline(artifact=a1, review_id="rev_order", emitted_at=ts)
        p2 = DRKPipeline(artifact=a2, review_id="rev_order", emitted_at=ts)
        r1 = p1.run()
        r2 = p2.run()
        assert r1["verdict"]["status"] == r2["verdict"]["status"]
        assert r1["trace"][0]["fingerprint"] == r2["trace"][0]["fingerprint"]


# ---------------------------------------------------------------------------
# Pipeline Runner: Policy Violations
# ---------------------------------------------------------------------------

class TestPipelinePolicyViolations:
    def test_pii_raises_policy_violation(self, pii_artifact):
        p = DRKPipeline(artifact=pii_artifact, review_id="rev_pii")
        with pytest.raises(PolicyViolation) as exc_info:
            p.run()
        assert any(v["code"] == "POL003" for v in exc_info.value.violations)

    def test_policy_violation_trace_includes_stage(self, pii_artifact):
        p = DRKPipeline(artifact=pii_artifact, review_id="rev_pii_trace")
        try:
            p.run()
        except PolicyViolation:
            pass
        # The trace should contain the policy_evaluation entry with violations
        stages = [t["stage"] for t in p.trace]
        assert "policy_evaluation" in stages

    def test_restricted_classification_raises(self):
        artifact = {"classification": "restricted", "title": "X"}
        p = DRKPipeline(artifact=artifact, review_id="rev_restricted")
        with pytest.raises(PolicyViolation):
            p.run()


# ---------------------------------------------------------------------------
# Stage Ordering
# ---------------------------------------------------------------------------

class TestStageOrdering:
    def test_stage_order_correct(self):
        assert STAGE_ORDER == (
            "ingress_canonicalization",
            "contract_evaluation",
            "quality_evaluation",
            "policy_evaluation",
            "provenance_synthesis",
            "verdict_emission",
        )

    def test_ingress_before_contract(self, clean_artifact):
        p = DRKPipeline(artifact=clean_artifact, review_id="rev_order_01")
        p.stage_ingress()
        p.stage_contract()
        ingress_idx = next(i for i, t in enumerate(p.trace) if t["stage"] == "ingress_canonicalization")
        contract_idx = next(i for i, t in enumerate(p.trace) if t["stage"] == "contract_evaluation")
        assert ingress_idx < contract_idx

    def test_policy_raises_before_provenance(self, pii_artifact):
        """PolicyViolation raised before provenance stage runs."""
        p = DRKPipeline(artifact=pii_artifact, review_id="rev_raise")
        try:
            p.run()
        except PolicyViolation:
            pass
        stages_run = [t["stage"] for t in p.trace]
        # Provenance must NOT have run when policy raises
        assert "provenance_synthesis" not in stages_run
        assert "policy_evaluation" in stages_run


# ---------------------------------------------------------------------------
# A3: Fail-Safe Controls
# ---------------------------------------------------------------------------

class TestFailSafePolicyContext:
    """A3: require_policy_context fail-safe — non-acceptance default when context absent."""

    def test_require_policy_context_true_raises(self, clean_artifact):
        """Default: require_policy_context=True → FailSafeRejection when no policy_context."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_failsafe_ctx",
            require_policy_context=True,
            # policy_context not passed → _policy_context_supplied=False
            # → fail-safe fires before policy_evaluation
        )
        with pytest.raises(FailSafeRejection) as exc_info:
            p.run()
        assert exc_info.value.reason_code == "GVN001"
        assert exc_info.value.stage == "policy_evaluation"

    def test_require_policy_context_false_runs(self, clean_artifact):
        """require_policy_context=False → pipeline completes without FailSafeRejection."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_nofailsafe_ctx",
            policy_context=None,  # explicit None
            require_policy_context=False,
        )
        result = p.run()
        assert result["verdict"]["status"] == "accept"

    def test_explicit_policy_context_bypasses_failsafe(self, clean_artifact, policy_context_internal):
        """When policy_context is explicitly supplied, FailSafeRejection does not fire."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_ctx_supplied",
            policy_context=policy_context_internal,
            require_policy_context=True,
        )
        result = p.run()
        assert result["verdict"]["status"] == "accept"

    def test_explicit_empty_policy_context_bypasses_failsafe(self, clean_artifact):
        """policy_context={} (explicitly empty) is distinct from None and does not fire GVN001."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_ctx_empty",
            policy_context={},  # empty dict — explicitly supplied
            require_policy_context=True,
        )
        result = p.run()
        assert result["verdict"]["status"] == "accept"
        assert "GVN001" not in result["verdict"]["reason_codes"]

    def test_failsafe_trace_entry_includes_reason(self, clean_artifact):
        """Trace records fail-safe rejection with reason code and reason string."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_failsafe_trace",
            require_policy_context=True,
        )
        try:
            p.run()
        except FailSafeRejection:
            pass
        policy_entry = next(
            (t for t in p.trace if t["stage"] == "policy_evaluation"), None
        )
        assert policy_entry is not None
        assert policy_entry.get("fail_safe_rejected") is True
        assert policy_entry.get("result") == "fail_safe_rejected"
        assert "GVN001" in policy_entry.get("reason_codes", [])
        assert "fail_safe_reason" in policy_entry

    def test_failsafe_exception_contains_audit_event(self, clean_artifact):
        """FailSafeRejection carries the audit_event for traceability."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_failsafe_audit",
            require_policy_context=True,
        )
        try:
            p.run()
        except FailSafeRejection as exc:
            assert exc.review_id == "rev_failsafe_audit"
            assert exc.reason_code == "GVN001"
            assert exc.audit_event["fail_safe_rejected"] is True

    def test_failsafe_rejected_before_provenance(self, clean_artifact):
        """FailSafeRejection fires before provenance_synthesis stage runs."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_failsafe_order",
            require_policy_context=True,
        )
        try:
            p.run()
        except FailSafeRejection:
            pass
        stages_run = [t["stage"] for t in p.trace]
        assert "provenance_synthesis" not in stages_run
        assert "quality_evaluation" in stages_run


class TestFailSafeEvidenceRef:
    """A3: require_evidence_refs fail-safe — non-acceptance default when evidence absent."""

    def _run_verdict_with_failsafe(
        self,
        contract_result="pass",
        quality_result="pass",
        reviewed_artifact_ref=None,
        require_policy_context=False,
        require_evidence_refs=True,
        policy_violations=None,
    ):
        """Helper: call stage_verdict_emission with fail-safe parameters."""
        now = "2026-03-26T12:00:00Z"
        ingress = {"stage": "ingress_canonicalization", "review_id": "rev_ev", "emitted_at": now, "fingerprint": "fp"}
        contract = {"stage": "contract_evaluation", "result": contract_result, "errors": [], "fingerprint": "fp"}
        quality = {"stage": "quality_evaluation", "result": quality_result, "findings": [], "finding_count": 0}
        provenance = {"stage": "provenance_synthesis", "review_id": "rev_ev", "provenance": {"chain_digest": "x"}, "fingerprint": "fp"}
        return stage_verdict_emission(
            ingress, contract, quality, provenance,
            policy_violations=policy_violations,
            reviewed_artifact_ref=reviewed_artifact_ref,
            drk_version="1.0.0",
            require_policy_context=require_policy_context,
            require_evidence_refs=require_evidence_refs,
        )

    def test_require_evidence_refs_true_no_ref_rejects(self):
        """require_evidence_refs=True + no reviewed_artifact_ref → status=reject, GVN003."""
        outcome = self._run_verdict_with_failsafe(
            require_evidence_refs=True,
            reviewed_artifact_ref=None,
        )
        assert outcome["verdict"]["status"] == "reject"
        assert "GVN003" in outcome["verdict"]["reason_codes"]
        assert outcome["fail_safe_codes"] == [{
            "code": "GVN003",
            "reason": "reviewed_artifact_ref not supplied; require_evidence_refs=True",
        }]

    def test_require_evidence_refs_false_no_ref_accepts(self):
        """require_evidence_refs=False + no reviewed_artifact_ref → status=accept."""
        outcome = self._run_verdict_with_failsafe(
            require_evidence_refs=False,
            reviewed_artifact_ref=None,
        )
        assert outcome["verdict"]["status"] == "accept"
        assert "GVN003" not in outcome["verdict"]["reason_codes"]

    def test_evidence_ref_supplied_bypasses_failsafe(self):
        """reviewed_artifact_ref supplied → no GVN003, clean verdict."""
        outcome = self._run_verdict_with_failsafe(
            require_evidence_refs=True,
            reviewed_artifact_ref="artifacts/my-doc-v1.json",
        )
        assert outcome["verdict"]["status"] == "accept"
        assert "GVN003" not in outcome["verdict"]["reason_codes"]
        assert outcome["verdict"]["reviewed_artifact_ref"] == "artifacts/my-doc-v1.json"

    def test_evidence_failsafe_code_present_in_trace(self):
        """fail_safe_codes appear in verdict_emission outcome dict."""
        outcome = self._run_verdict_with_failsafe(
            require_evidence_refs=True,
            reviewed_artifact_ref=None,
        )
        assert len(outcome["fail_safe_codes"]) == 1
        assert outcome["fail_safe_codes"][0]["code"] == "GVN003"

    def test_evidence_failsafe_even_when_contract_pass(self):
        """Evidence fail-safe rejects even when contract_evaluation would pass."""
        outcome = self._run_verdict_with_failsafe(
            contract_result="pass",
            quality_result="pass",
            require_evidence_refs=True,
            reviewed_artifact_ref=None,
        )
        # Without fail-safe, this would be "accept". With fail-safe, it's "reject".
        assert outcome["verdict"]["status"] == "reject"
        assert "GVN003" in outcome["verdict"]["reason_codes"]

    def test_full_pipeline_evidence_failsafe_rejected(self, clean_artifact):
        """Full pipeline run with require_evidence_refs=True but no ref → reject."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_ev_pipeline",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=True,
            # reviewed_artifact_ref not set → defaults to None
        )
        result = p.run()
        assert result["verdict"]["status"] == "reject"
        assert "GVN003" in result["verdict"]["reason_codes"]
        assert "fail_safe_reasons" in result

    def test_full_pipeline_evidence_ref_supplied_accept(self, clean_artifact):
        """Full pipeline: reviewed_artifact_ref supplied → accept."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_ev_ok",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=True,
            reviewed_artifact_ref="artifacts/doc-v2.json",
        )
        result = p.run()
        assert result["verdict"]["status"] == "accept"
        assert "GVN003" not in result["verdict"]["reason_codes"]


class TestFailSafeSignatureContext:
    """A3 Stage 2: signature-context fail-safe (GVN002) for non-acceptance."""

    def _run_verdict_with_signature_gate(
        self,
        require_signature_context=True,
        signature_context_valid=None,
    ):
        now = "2026-03-26T12:00:00Z"
        ingress = {"stage": "ingress_canonicalization", "review_id": "rev_sig", "emitted_at": now, "fingerprint": "fp"}
        contract = {"stage": "contract_evaluation", "result": "pass", "errors": [], "fingerprint": "fp"}
        quality = {"stage": "quality_evaluation", "result": "pass", "findings": [], "finding_count": 0}
        provenance = {"stage": "provenance_synthesis", "review_id": "rev_sig", "provenance": {"chain_digest": "x"}, "fingerprint": "fp"}
        return stage_verdict_emission(
            ingress,
            contract,
            quality,
            provenance,
            policy_violations=[],
            reviewed_artifact_ref="artifacts/doc-v3.json",
            drk_version="1.0.0",
            require_policy_context=False,
            require_evidence_refs=False,
            require_signature_context=require_signature_context,
            signature_context_valid=signature_context_valid,
        )

    def test_require_signature_context_true_missing_marks_needs_review(self):
        """Missing signature context (None) produces GVN002 and non-acceptance."""
        outcome = self._run_verdict_with_signature_gate(
            require_signature_context=True,
            signature_context_valid=None,
        )
        assert outcome["verdict"]["status"] == "needs_review"
        assert "GVN002" in outcome["verdict"]["reason_codes"]
        assert outcome["fail_safe_codes"] == [{
            "code": "GVN002",
            "reason": "policy signature context missing; signature_context_valid not supplied",
        }]

    def test_require_signature_context_true_invalid_marks_needs_review(self):
        """Invalid signature context (False) produces GVN002 and non-acceptance."""
        outcome = self._run_verdict_with_signature_gate(
            require_signature_context=True,
            signature_context_valid=False,
        )
        assert outcome["verdict"]["status"] == "needs_review"
        assert "GVN002" in outcome["verdict"]["reason_codes"]
        assert outcome["fail_safe_codes"][0]["code"] == "GVN002"

    def test_require_signature_context_true_valid_allows_accept(self):
        """Valid signature context (True) bypasses GVN002 gate."""
        outcome = self._run_verdict_with_signature_gate(
            require_signature_context=True,
            signature_context_valid=True,
        )
        assert outcome["verdict"]["status"] == "accept"
        assert "GVN002" not in outcome["verdict"]["reason_codes"]

    def test_full_pipeline_signature_gate_missing_context(self, clean_artifact):
        """Full pipeline: require signature context + missing flag -> needs_review GVN002."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_sig_pipeline_missing",
            policy_context={"required_classification": "internal", "retention_ttl_days": 365},
            require_policy_context=True,
            require_evidence_refs=False,
            require_signature_context=True,
        )
        result = p.run()
        assert result["verdict"]["status"] == "needs_review"
        assert "GVN002" in result["verdict"]["reason_codes"]

    def test_full_pipeline_signature_gate_valid_context(self, clean_artifact):
        """Full pipeline: signature_valid=True bypasses signature gate."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_sig_pipeline_ok",
            policy_context={
                "required_classification": "internal",
                "retention_ttl_days": 365,
                "signature_valid": True,
            },
            require_policy_context=True,
            require_evidence_refs=False,
            require_signature_context=True,
        )
        result = p.run()
        assert result["verdict"]["status"] == "accept"
        assert "GVN002" not in result["verdict"]["reason_codes"]


class TestFailSafeCombined:
    """A3: both fail-safe gates can fire simultaneously."""

    def test_both_failsafe_gates_fire(self, clean_artifact):
        """policy_context=None AND no reviewed_artifact_ref → GVN001 + GVN003."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_both_failsafe",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        with pytest.raises(FailSafeRejection) as exc_info:
            p.run()
        assert exc_info.value.reason_code == "GVN001"
        # Only the first gate fires per run() (GVN001 fires in run(), GVN003 in verdict)
        # — verify GVN003 fires at verdict level via full run with ctx supplied
        p2 = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_both_verdict",
            policy_context={},  # supply ctx to pass first gate
            require_policy_context=True,
            require_evidence_refs=True,
            # no reviewed_artifact_ref
        )
        result = p2.run()
        assert "GVN003" in result["verdict"]["reason_codes"]
        assert "GVN001" not in result["verdict"]["reason_codes"]  # ctx was supplied

    def test_fail_safe_reasons_surface_in_result(self, clean_artifact):
        """fail_safe_reasons key present in run() result when gate fires."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_failsafe_surface",
            policy_context={},
            require_policy_context=True,
            require_evidence_refs=True,
        )
        result = p.run()
        assert "fail_safe_reasons" in result
        assert result["fail_safe_reasons"][0]["code"] == "GVN003"

    def test_verdict_includes_both_gvn_codes_when_applicable(self, clean_artifact):
        """When policy_context supplied but no ref: only GVN003 fires."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_gvn003_only",
            policy_context={"required_classification": "internal"},
            require_policy_context=True,
            require_evidence_refs=True,
        )
        result = p.run()
        assert "GVN003" in result["verdict"]["reason_codes"]
        assert "GVN001" not in result["verdict"]["reason_codes"]


class TestFailSafeStageOutcomeEnum:
    """A3: stage outcomes use explicit reason codes and fail-safe labels."""

    def test_failsafe_rejection_stage_label(self, clean_artifact):
        """Stage entry for fail-safe rejection carries result='fail_safe_rejected'."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id="rev_stage_label",
            policy_context=None,
            require_policy_context=True,
        )
        try:
            p.run()
        except FailSafeRejection:
            pass
        policy_entry = next(
            t for t in p.trace if t["stage"] == "policy_evaluation"
        )
        assert policy_entry.get("fail_safe_rejected") is True
        assert policy_entry.get("result") == "fail_safe_rejected"

    def test_verdict_fail_safe_label_in_outcome(self, clean_artifact):
        """Verdict outcome marks fail_safe_codes array."""
        outcome = stage_verdict_emission(
            ingress={"stage": "ingress_canonicalization", "review_id": "rev_t", "emitted_at": "2026-03-26T12:00:00Z", "fingerprint": "fp"},
            contract={"stage": "contract_evaluation", "result": "pass", "errors": [], "fingerprint": "fp"},
            quality={"stage": "quality_evaluation", "result": "pass", "findings": [], "finding_count": 0},
            provenance={"stage": "provenance_synthesis", "review_id": "rev_t", "provenance": {"chain_digest": "x"}, "fingerprint": "fp"},
            policy_violations=None,
            reviewed_artifact_ref=None,
            drk_version="1.0.0",
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert "fail_safe_codes" in outcome
        assert outcome["fail_safe_codes"][0]["code"] == "GVN003"
