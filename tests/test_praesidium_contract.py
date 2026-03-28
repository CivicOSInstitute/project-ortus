"""
Tests for PRAESIDIUM MVP Output Contract.

Run with:  pytest tests/test_praesidium_contract.py -v

Covers:
  - emit_praesidium_summary produces well-formed summary with all required fields
  - Schema version, stage sentinel, and run_id format are enforced
  - Cross-field consistency checks (pipeline_integrity vs verdict, gate vs verdict, ledger)
  - validate_summary rejects malformed or inconsistent summaries
  - Determinism: same inputs → same run_id + same audit_trace_digest
  - Gate-status variants: pass, fail, bypass, not_run
  - Ledger-status variants: inscribed, pending, not_required, failed
  - Fail-safe triggered flag propagates to pipeline_integrity
  - Early termination correctly recorded
  - run_stats cardinality enforcement
  - Audit trace digest format (64 hex chars)
  - Full run end-to-end (DRK pipeline integration when available)
"""

import json
import pytest

from praesidium_contract import (
    SCHEMA_VERSION,
    STAGE,
    _assert_summary_consistency,
    _canonical_json,
    _fingerprint,
    _generate_run_id,
    emit_praesidium_summary,
    validate_summary,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def minimal_verdict():
    """Clean accept verdict with no reason codes."""
    return {
        "review_id": "rev_minimal",
        "status": "accept",
        "reason_codes": [],
        "severity": "info",
        "category": "unknown",
        "remediation_hint": None,
        "reviewed_artifact_ref": None,
        "drk_version": "1.0.0",
        "emitted_at": "2026-03-28T12:00:00Z",
    }


@pytest.fixture
def reject_verdict():
    """Reject verdict with reason codes."""
    return {
        "review_id": "rev_reject_01",
        "status": "reject",
        "reason_codes": ["SCH001", "POL001"],
        "severity": "critical",
        "category": "schema_violation",
        "remediation_hint": "Fix schema violations before resubmission.",
        "reviewed_artifact_ref": "artifacts/test_artifact.json",
        "drk_version": "1.0.0",
        "emitted_at": "2026-03-28T12:00:00Z",
    }


@pytest.fixture
def full_pipeline_stages():
    return [
        "ingress_canonicalization",
        "contract_evaluation",
        "quality_evaluation",
        "policy_evaluation",
        "provenance_synthesis",
        "verdict_emission",
    ]


# ---------------------------------------------------------------------------
# Schema shape — required fields present
# ---------------------------------------------------------------------------

class TestSchemaShape:
    def test_minimal_emit_produces_all_required_fields(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            run_label="test-run",
            verdict=minimal_verdict,
            stages_completed=[
                "ingress_canonicalization",
                "contract_evaluation",
                "quality_evaluation",
                "policy_evaluation",
                "provenance_synthesis",
                "verdict_emission",
            ],
        )

        assert "run_id" in summary
        assert "schema_version" in summary
        assert "stage" in summary
        assert summary["stage"] == STAGE
        assert "run_label" in summary
        assert "run_at" in summary
        assert "verdict" in summary
        assert "pipeline_integrity" in summary
        assert "gate_status" in summary
        assert "ledger_ref" in summary
        assert "run_stats" in summary

    def test_schema_version_matches_constant(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        assert summary["schema_version"] == SCHEMA_VERSION

    def test_run_id_format_enforced_by_validator(self, minimal_verdict):
        # Validator should reject run_id that doesn't match 8-char hex pattern.
        # Schema validation fires inside emit_praesidium_summary (raises ValueError).
        with pytest.raises(ValueError, match="'INVALID!' does not match"):
            emit_praesidium_summary(
                run_id="INVALID!",
                verdict=minimal_verdict,
            )

    def test_stage_sentinel_enforced(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        assert summary["stage"] == "PRAESIDIUM_MVP_RUN"

    def test_gate_status_gate_field_is_e4_sentinel(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            gate_status="pass",
            gate_passed=True,
        )
        assert summary["gate_status"]["gate"] == "E4_INTEGRATION_GATE"

    def test_run_id_regenerated_when_none_supplied(self, minimal_verdict):
        summary1 = emit_praesidium_summary(verdict=minimal_verdict)
        summary2 = emit_praesidium_summary(verdict=minimal_verdict)
        # Each call should get a unique run_id.
        assert summary1["run_id"] != summary2["run_id"]
        # Both should be valid 8-char hex.
        assert len(summary1["run_id"]) == 8
        assert len(summary2["run_id"]) == 8


# ---------------------------------------------------------------------------
# Cross-field consistency checks
# ---------------------------------------------------------------------------

class TestConsistencyChecks:
    def test_all_stages_passed_true_requires_accept_status(self, full_pipeline_stages):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict={
                "review_id": "rev_rej_001",
                "status": "reject",
                "reason_codes": ["SCH001"],
                "emitted_at": "2026-03-28T12:00:00Z",
            },
            stages_completed=full_pipeline_stages,
        )
        # all_stages_passed should be False when status is reject.
        assert summary["pipeline_integrity"]["all_stages_passed"] is False

    def test_accept_status_requires_all_six_stages(self, minimal_verdict):
        # An "accept" verdict with fewer than 6 stages must fail — either during
        # emit or during validate. Here the emit itself enforces this invariant.
        with pytest.raises(ValueError, match="accept.*fewer than 6"):
            emit_praesidium_summary(
                run_id="a1b2c3d4",
                verdict=minimal_verdict,
                stages_completed=["ingress_canonicalization", "verdict_emission"],
            )

    def test_consistency_rejects_stage_count_mismatch(self, minimal_verdict, full_pipeline_stages):
        integrity = {
            "stages_completed": full_pipeline_stages,
            "stage_count": 3,  # wrong — should be 6
            "all_stages_passed": True,
            "early_termination": None,
            "fail_safe_triggered": False,
        }
        summary = {
            "run_id": "a1b2c3d4",
            "schema_version": SCHEMA_VERSION,
            "stage": STAGE,
            "run_label": "test",
            "run_at": "2026-03-28T12:00:00Z",
            "verdict": minimal_verdict,
            "pipeline_integrity": integrity,
            "gate_status": {"gate": "E4_INTEGRATION_GATE", "status": "not_run", "passed": False},
            "ledger_ref": {"review_id": "a1b2c3d4", "status": "not_required"},
            "run_stats": {"total_artifacts_reviewed": 1, "artifacts_accepted": 1, "artifacts_rejected": 0, "artifacts_needs_review": 0},
        }
        with pytest.raises(ValueError, match="stage_count.*does not match"):
            _assert_summary_consistency(summary)

    def test_consistency_rejects_gate_passed_true_with_reject_verdict(self, reject_verdict):
        # Build the summary manually to test the consistency check in isolation
        # (avoids double-call since emit_praesidium_summary also validates internally).
        summary = {
            "run_id": "a1b2c3d4",
            "schema_version": SCHEMA_VERSION,
            "stage": STAGE,
            "run_label": "test",
            "run_at": "2026-03-28T12:00:00Z",
            "verdict": reject_verdict,
            "pipeline_integrity": {
                "stages_completed": [
                    "ingress_canonicalization",
                    "contract_evaluation",
                    "quality_evaluation",
                    "policy_evaluation",
                    "provenance_synthesis",
                    "verdict_emission",
                ],
                "stage_count": 6,
                "all_stages_passed": False,
            },
            "gate_status": {
                "gate": "E4_INTEGRATION_GATE",
                "status": "pass",
                "passed": True,
            },
            "ledger_ref": {"review_id": "a1b2c3d4", "status": "not_required"},
            "run_stats": {
                "total_artifacts_reviewed": 1,
                "artifacts_accepted": 0,
                "artifacts_rejected": 1,
                "artifacts_needs_review": 0,
            },
        }
        with pytest.raises(ValueError) as exc_info:
            _assert_summary_consistency(summary)
        msg = str(exc_info.value)
        assert "gate_status.passed=True" in msg
        assert "reject" in msg

    def test_consistency_rejects_ledger_inscribed_without_content_hash(self):
        summary = {
            "run_id": "a1b2c3d4",
            "schema_version": SCHEMA_VERSION,
            "stage": STAGE,
            "run_label": "test",
            "run_at": "2026-03-28T12:00:00Z",
            "verdict": {"review_id": "rev_ledger_01", "status": "accept", "reason_codes": [], "emitted_at": "2026-03-28T12:00:00Z"},
            "pipeline_integrity": {
                "stages_completed": [
                    "ingress_canonicalization",
                    "contract_evaluation",
                    "quality_evaluation",
                    "policy_evaluation",
                    "provenance_synthesis",
                    "verdict_emission",
                ],
                "stage_count": 6,
                "all_stages_passed": True,
            },
            "gate_status": {"gate": "E4_INTEGRATION_GATE", "status": "not_run", "passed": False},
            "ledger_ref": {
                "review_id": "a1b2c3d4",
                "status": "inscribed",
                # missing content_hash
            },
            "run_stats": {"total_artifacts_reviewed": 1, "artifacts_accepted": 0, "artifacts_rejected": 0, "artifacts_needs_review": 0},
        }
        with pytest.raises(ValueError, match="inscribed.*content_hash"):
            _assert_summary_consistency(summary)

    def test_consistency_rejects_run_stats_exceeds_total(self):
        summary = {
            "run_id": "a1b2c3d4",
            "schema_version": SCHEMA_VERSION,
            "stage": STAGE,
            "run_label": "test",
            "run_at": "2026-03-28T12:00:00Z",
            "verdict": {"review_id": "rev_stats_01", "status": "reject", "reason_codes": ["SCH001"], "emitted_at": "2026-03-28T12:00:00Z"},
            "pipeline_integrity": {
                "stages_completed": [
                    "ingress_canonicalization",
                    "contract_evaluation",
                    "quality_evaluation",
                    "policy_evaluation",
                    "provenance_synthesis",
                    "verdict_emission",
                ],
                "stage_count": 6,
                "all_stages_passed": False,
            },
            "gate_status": {"gate": "E4_INTEGRATION_GATE", "status": "not_run", "passed": False},
            "ledger_ref": {"review_id": "a1b2c3d4", "status": "not_required"},
            "run_stats": {
                "total_artifacts_reviewed": 5,
                "artifacts_accepted": 3,
                "artifacts_rejected": 3,   # 3+3+0=6 > 5
                "artifacts_needs_review": 0,
            },
        }
        with pytest.raises(ValueError, match="exceeds total"):
            _assert_summary_consistency(summary)

    def test_consistency_rejects_invalid_audit_trace_digest_length(self):
        summary = {
            "run_id": "a1b2c3d4",
            "schema_version": SCHEMA_VERSION,
            "stage": STAGE,
            "run_label": "test",
            "run_at": "2026-03-28T12:00:00Z",
            "verdict": {"review_id": "rev_audit_01", "status": "reject", "reason_codes": ["SCH001"], "emitted_at": "2026-03-28T12:00:00Z"},
            "audit_trace_digest": "not_64_chars_long",  # wrong length
            "pipeline_integrity": {
                "stages_completed": [
                    "ingress_canonicalization",
                    "contract_evaluation",
                    "quality_evaluation",
                    "policy_evaluation",
                    "provenance_synthesis",
                    "verdict_emission",
                ],
                "stage_count": 6,
                "all_stages_passed": False,
            },
            "gate_status": {"gate": "E4_INTEGRATION_GATE", "status": "not_run", "passed": False},
            "ledger_ref": {"review_id": "a1b2c3d4", "status": "not_required"},
            "run_stats": {"total_artifacts_reviewed": 1, "artifacts_accepted": 0, "artifacts_rejected": 1, "artifacts_needs_review": 0},
        }
        with pytest.raises(ValueError, match="64 hex chars"):
            _assert_summary_consistency(summary)


# ---------------------------------------------------------------------------
# Determinism — stability across runs
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_same_run_id_produces_same_artifact_digest(self, minimal_verdict):
        """Same run_id + same verdict → same output artifact (stable hash)."""
        kwargs = dict(
            run_id="deadbeef",
            run_label="determinism-check",
            verdict=minimal_verdict,
            stages_completed=[
                "ingress_canonicalization",
                "contract_evaluation",
                "quality_evaluation",
                "policy_evaluation",
                "provenance_synthesis",
                "verdict_emission",
            ],
            gate_status="pass",
            gate_passed=True,
            digest_chain_valid=True,
            ledger_status="inscribed",
            ledger_inscribed_at="2026-03-28T12:00:00Z",
            ledger_content_hash="aabbccdd" + "00" * 28,  # 64 hex chars
        )
        summary1 = emit_praesidium_summary(**kwargs)
        summary2 = emit_praesidium_summary(**kwargs)

        assert summary1["run_id"] == summary2["run_id"]
        # audit_trace_digest is deterministic when audit_trace_artifact is None
        # (both are None, so both produce None → same).
        assert summary1.get("audit_trace_digest") == summary2.get("audit_trace_digest")

    def test_different_run_id_produces_different_artifact(self, minimal_verdict):
        """Different run_ids produce different summaries."""
        summary1 = emit_praesidium_summary(
            run_id="11111111",
            verdict=minimal_verdict,
        )
        summary2 = emit_praesidium_summary(
            run_id="22222222",
            verdict=minimal_verdict,
        )
        assert summary1["run_id"] != summary2["run_id"]

    def test_run_id_generate_produces_8_char_hex(self):
        run_id = _generate_run_id()
        assert len(run_id) == 8
        assert all(c in "0123456789abcdef" for c in run_id)

    def test_fingerprint_is_deterministic(self):
        data = {"review_id": "x", "status": "accept", "reason_codes": [], "emitted_at": "2026-03-28T12:00:00Z"}
        h1 = _fingerprint(data)
        h2 = _fingerprint(data)
        assert h1 == h2
        assert len(h1) == 64

    def test_canonical_json_is_deterministic(self):
        data = {"b": 1, "a": 2}
        c1 = _canonical_json(data)
        c2 = _canonical_json(data)
        assert c1 == c2


# ---------------------------------------------------------------------------
# Gate status variants
# ---------------------------------------------------------------------------

class TestGateStatusVariants:
    @pytest.mark.parametrize("gate_status", ["pass", "fail", "bypass", "not_run"])
    def test_gate_status_accepted_values(self, minimal_verdict, gate_status):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            gate_status=gate_status,
            gate_passed=(gate_status == "pass"),
        )
        assert summary["gate_status"]["status"] == gate_status

    def test_gate_reason_codes_included_when_present(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            gate_status="fail",
            gate_passed=False,
            gate_reason_codes=["POL001", "GVN003"],
        )
        assert summary["gate_status"]["reason_codes"] == ["POL001", "GVN003"]


# ---------------------------------------------------------------------------
# Ledger status variants
# ---------------------------------------------------------------------------

class TestLedgerStatusVariants:
    @pytest.mark.parametrize("ledger_status", ["pending", "not_required", "failed"])
    def test_ledger_status_accepted_values_no_hash(self, minimal_verdict, ledger_status):
        """Non-inscribed ledger statuses don't require content_hash."""
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            ledger_status=ledger_status,
        )
        assert summary["ledger_ref"]["status"] == ledger_status

    def test_ledger_status_inscribed_requires_content_hash(self, minimal_verdict):
        """Inscribed ledger status is accepted only when content_hash is provided."""
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            ledger_status="inscribed",
            ledger_content_hash="abcd1234" * 8,  # 64 hex chars
        )
        assert summary["ledger_ref"]["status"] == "inscribed"
        assert summary["ledger_ref"]["content_hash"] == "abcd1234" * 8

    def test_ledger_inscribed_with_full_metadata(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            ledger_status="inscribed",
            ledger_version="1.0.0",
            ledger_inscribed_at="2026-03-28T12:00:00Z",
            ledger_content_hash="abcd1234" * 8,  # 64 hex chars
        )
        assert summary["ledger_ref"]["status"] == "inscribed"
        assert summary["ledger_ref"]["ledger_version"] == "1.0.0"
        assert len(summary["ledger_ref"]["content_hash"]) == 64


# ---------------------------------------------------------------------------
# Fail-safe and early termination
# ---------------------------------------------------------------------------

class TestFailSafeAndEarlyTermination:
    def test_fail_safe_triggered_sets_flag(self, reject_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=reject_verdict,
            fail_safe_triggered=True,
            stages_completed=[
                "ingress_canonicalization",
                "contract_evaluation",
                "quality_evaluation",
                "policy_evaluation",
                "provenance_synthesis",
                "verdict_emission",
            ],
        )
        assert summary["pipeline_integrity"]["fail_safe_triggered"] is True
        # all_stages_passed is False because fail_safe was triggered.
        assert summary["pipeline_integrity"]["all_stages_passed"] is False

    def test_early_termination_recorded(self, reject_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=reject_verdict,
            stages_completed=[
                "ingress_canonicalization",
                "contract_evaluation",
            ],
            early_termination="policy_evaluation",
        )
        assert summary["pipeline_integrity"]["early_termination"] == "policy_evaluation"


# ---------------------------------------------------------------------------
# validate_summary — rejection of bad inputs
# ---------------------------------------------------------------------------

class TestValidateSummary:
    def test_validate_summary_accepts_valid_summary(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        result = validate_summary(summary)
        assert result["valid"] is True

    def test_validate_summary_rejects_missing_required_field(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        del summary["verdict"]
        with pytest.raises(ValueError, match="'verdict' is a required property"):
            validate_summary(summary)

    def test_validate_summary_rejects_wrong_stage(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        summary["stage"] = "WRONG_STAGE"
        with pytest.raises(ValueError, match="'PRAESIDIUM_MVP_RUN' was expected"):
            validate_summary(summary)

    def test_validate_summary_rejects_wrong_schema_version(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        summary["schema_version"] = "99.99.99"
        with pytest.raises(ValueError) as exc_info:
            validate_summary(summary)
        assert "schema_version" in str(exc_info.value)

    def test_validate_summary_rejects_missing_ledger_ref(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        del summary["ledger_ref"]
        with pytest.raises(ValueError, match="missing ledger_ref"):
            validate_summary(summary)

    def test_validate_summary_allows_skipping_consistency_check(self, minimal_verdict):
        # Even an inconsistent summary passes validate_summary if consistency is disabled.
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
        )
        # Mutate to break consistency.
        summary["gate_status"]["passed"] = True
        # Status is accept so this is inconsistent, but assert_consistency=False should skip.
        result = validate_summary(summary, assert_consistency=False)
        assert result["valid"] is True


# ---------------------------------------------------------------------------
# Run stats
# ---------------------------------------------------------------------------

class TestRunStats:
    def test_run_stats_defaults_preserved(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            total_artifacts=3,
            artifacts_accepted=1,
            artifacts_rejected=1,
            artifacts_needs_review=1,
        )
        assert summary["run_stats"]["total_artifacts_reviewed"] == 3
        assert summary["run_stats"]["artifacts_accepted"] == 1
        assert summary["run_stats"]["artifacts_rejected"] == 1
        assert summary["run_stats"]["artifacts_needs_review"] == 1

    def test_run_duration_ms_included_when_measured(self, minimal_verdict):
        summary = emit_praesidium_summary(
            run_id="a1b2c3d4",
            verdict=minimal_verdict,
            run_duration_ms=42,
        )
        assert summary["run_stats"]["run_duration_ms"] == 42


# ---------------------------------------------------------------------------
# End-to-end with real DRK pipeline (when available)
# ---------------------------------------------------------------------------

class TestDRKPipelineIntegration:
    def test_emit_with_real_drk_pipeline(self):
        """If drk_pipeline is importable, verify end-to-end verdict production."""
        try:
            from drk_pipeline import DRKPipeline
        except ImportError:
            pytest.skip("drk_pipeline not available")

        artifact = {
            "review_id": "rev_e2e_01",
            "status": "accept",
            "reason_codes": [],
            "emitted_at": "2026-03-28T12:00:00Z",
        }

        summary = emit_praesidium_summary(
            run_id="e2e00001",
            run_label="e2e-drk-pipeline-test",
            artifact=artifact,
            policy_context=None,
        )

        assert summary["run_id"] == "e2e00001"
        assert summary["verdict"]["status"] == "accept"
        assert "pipeline_integrity" in summary
        assert summary["gate_status"]["gate"] == "E4_INTEGRATION_GATE"

        # Should pass full validation.
        result = validate_summary(summary)
        assert result["valid"] is True
