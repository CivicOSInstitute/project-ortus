"""
Tests for PRAESIDIUM summary ↔ audit trace artifact cross-check hardening.

Verifies that ``validate_summary`` (with ``audit_trace_artifact`` provided)
correctly enforces:
  1. ``summary.audit_trace_digest`` matches the canonical digest of the
     linked audit trace artifact (detects post-summary tampering).
  2. ``summary.run_id`` is the 8-char hex short-form of ``verdict.review_id``
     (detects mis-routed or swapped summaries).

Run with:  pytest tests/test_praesidium_summary_cross_check.py -v
"""

from __future__ import annotations

import pytest

from audit_trace import emit_audit_trace, _fingerprint
from praesidium_contract import (
    emit_praesidium_summary,
    validate_summary,
)
from e4_integration_gate import (
    ACCEPT,
    BLOCKED_REJECT,
    GATE_VERSION,
    evaluate_gate_with_verdict,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def clean_artifact():
    return {
        "day": 3,
        "name": "sprint-3-architecture-review",
        "phase": "architecture",
        "status": "complete",
        "owner": "platform-team",
        "created_at": "2026-03-28T12:00:00Z",
        "notes": "Architecture review for K13 integration lane.",
    }


@pytest.fixture
def reject_artifact():
    return {
        "day": 1,
        "name": "bad",
        # missing required fields → contract_evaluation fails → SCH001
    }


# ---------------------------------------------------------------------------
# Helper: build a consistent summary + audit artifact pair
# ---------------------------------------------------------------------------

def _build_consistent_summary_and_audit(artifact: dict) -> tuple[dict, dict]:
    """Return (summary, audit_artifact) that are mutually consistent."""
    audit = emit_audit_trace(
        artifact=artifact,
        reviewed_artifact_ref="/test/artifact.json",
        require_policy_context=False,
        require_evidence_refs=False,
    )
    verdict = audit["verdict"]
    # Use the CLI's run_id derivation: SHA256 of the raw review_id field.
    # (The verdict.review_id is set to the full review_id by emit_praesidium_summary,
    # so we cannot use the short-form; we must mirror the CLI's hashing approach.)
    import hashlib
    run_id = hashlib.sha256(audit["review_id"].encode()).hexdigest()[:8]

    gate_result = evaluate_gate_with_verdict(
        verdict=verdict,
        reviewed_artifact_ref="/test/artifact.json",
        review_id=audit["review_id"],
        emitted_at=audit["emitted_at"],
    )

    summary = emit_praesidium_summary(
        run_id=run_id,
        verdict=verdict,
        audit_trace_artifact=audit,
        stages_completed=audit["stages"],
        gate_status="pass" if gate_result.passed else "fail",
        gate_passed=gate_result.passed,
        gate_version=GATE_VERSION,
        gate_reason_codes=gate_result.reason_codes,
        ledger_status="not_required",
        total_artifacts=1,
        artifacts_accepted=1 if verdict["status"] == ACCEPT else 0,
        artifacts_rejected=1 if verdict["status"] == BLOCKED_REJECT else 0,
        artifacts_needs_review=0,
    )

    return summary, audit


# ---------------------------------------------------------------------------
# Positive cases: valid summary + artifact pairs pass
# ---------------------------------------------------------------------------

class TestCrossCheckPositive:
    """Summary validates cleanly when audit artifact linkage is intact."""

    def test_accept_verdict_passes_with_matching_digest_and_run_id(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Both positive and consistency checks pass
        result = validate_summary(summary, audit_trace_artifact=audit)
        assert result["valid"] is True

    def test_reject_verdict_passes_with_matching_digest_and_run_id(self, reject_artifact):
        summary, audit = _build_consistent_summary_and_audit(reject_artifact)

        result = validate_summary(summary, audit_trace_artifact=audit)
        assert result["valid"] is True

    def test_without_audit_trace_artifact_still_passes(self, clean_artifact):
        """Cross-check is gated on the optional audit_trace_artifact argument."""
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Legacy call without audit_trace_artifact still works
        result = validate_summary(summary)
        assert result["valid"] is True

    def test_audit_trace_digest_matches_canonical_fingerprint(self, clean_artifact):
        """summary.audit_trace_digest equals the canonical fingerprint of the audit artifact."""
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        safe_artifact = {k: v for k, v in audit.items() if k != "audit_artifact_digest"}
        expected = _fingerprint(safe_artifact)

        assert summary["audit_trace_digest"] == expected
        assert summary["audit_trace_digest"] == audit["audit_artifact_digest"]

    def test_run_id_is_short_form_of_verdict_review_id(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Mirrors the CLI's derivation: SHA256 of verdict.review_id (which is the full ID)
        import hashlib
        expected_run_id = hashlib.sha256(summary["verdict"]["review_id"].encode()).hexdigest()[:8]
        assert summary["run_id"] == expected_run_id


# ---------------------------------------------------------------------------
# Negative cases: tampered digest
# ---------------------------------------------------------------------------

class TestCrossCheckTamperedDigest:
    """Post-summary tampering with the audit artifact is detected."""

    def _tampered_summary(self, artifact: dict, tamper_fn) -> tuple[dict, dict]:
        """Return (tampered_summary, original_audit) where summary no longer matches artifact."""
        summary, audit = _build_consistent_summary_and_audit(artifact)
        tamper_fn(summary, audit)
        return summary, audit

    def test_rejects_summary_when_audit_artifact_was_modified(self, clean_artifact):
        summary, audit = self._tampered_summary(clean_artifact, lambda s, a: None)

        # No tampering — should pass
        assert validate_summary(summary, audit_trace_artifact=audit)["valid"] is True

        # Now tamper with the audit artifact after summary was produced.
        # Use a non-schema-guarded field so digest mismatch fires before schema.
        # The verdict's severity field is not validated by schema, but tampering
        # with it still changes the digest.
        audit["verdict"]["severity"] = "critical"

        with pytest.raises(ValueError, match="audit_trace_digest.*does not match"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_rejects_wrong_audit_trace_digest_in_summary(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Replace digest with a wrong value (but keep valid 64-char hex format)
        summary["audit_trace_digest"] = "aa" + "bb" * 31

        with pytest.raises(ValueError, match="audit_trace_digest.*does not match"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_rejects_summary_missing_audit_trace_digest_field(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # summary.audit_trace_digest is set by emit_praesidium_summary; verify it's present
        assert "audit_trace_digest" in summary

        del summary["audit_trace_digest"]

        with pytest.raises(ValueError, match="audit_trace_digest is absent"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_rejects_when_verdict_status_changed_in_artifact(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Tamper with a content field in the artifact (not a metadata field).
        # This changes the artifact's canonical digest and is detected.
        audit["verdict"]["status"] = "reject"
        audit["verdict"]["reason_codes"] = ["SCH001"]

        with pytest.raises(ValueError, match="audit_trace_digest.*does not match"):
            validate_summary(summary, audit_trace_artifact=audit)


# ---------------------------------------------------------------------------
# Negative cases: tampered run_id / review_id
# ---------------------------------------------------------------------------

class TestCrossCheckTamperedRunId:
    """Mismatches between summary.run_id and verdict.review_id are detected."""

    def test_rejects_run_id_mismatch_with_verdict_review_id(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Corrupt run_id to a different valid 8-char hex value
        original_run_id = summary["run_id"]
        summary["run_id"] = "ffffffff" if original_run_id != "ffffffff" else "eeeeeeee"

        with pytest.raises(ValueError, match="run_id.*does not match the derived run_id"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_rejects_verdict_review_id_tampered_after_summary_emit(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Tamper verdict.review_id — this changes the summary's verdict digest,
        # which cascades to a digest mismatch with the provided artifact.
        # Either the digest cross-check or the run_id cross-check fires.
        summary["verdict"]["review_id"] = "rev_" + ("cc" * 5)

        with pytest.raises(ValueError, match="audit_trace_digest.*does not match|run_id.*does not match"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_rejects_verdict_review_id_without_rev_prefix(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Strip prefix from verdict.review_id — this changes the summary's verdict
        # digest, cascading to a digest mismatch with the artifact.
        summary["verdict"]["review_id"] = audit["review_id"].replace("rev_", "")
        summary["run_id"] = "aaaaaaaa"  # definitely wrong short-form

        with pytest.raises(ValueError, match="audit_trace_digest.*does not match|run_id.*does not match"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_rejects_missing_verdict_review_id(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        del summary["verdict"]["review_id"]

        # Either jsonschema (required property) or the cross-check fires.
        with pytest.raises(ValueError, match="verdict.review_id|schema validation"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_rejects_missing_run_id_in_summary(self, clean_artifact):
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        del summary["run_id"]

        # Missing run_id: jsonschema catches it first (schema validation runs before
        # the cross-check). If jsonschema is unavailable the core shape check catches it.
        with pytest.raises(ValueError, match="missing required field|schema validation"):
            validate_summary(summary, audit_trace_artifact=audit)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestCrossCheckEdgeCases:
    """Boundary conditions and error-handling paths."""

    def test_audit_trace_digest_correct_after_stage_count_mismatch(self, clean_artifact):
        """Digest cross-check fires even when other fields (stage_count) are also wrong."""
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Also corrupt stage_count (triggers separate consistency check)
        summary["pipeline_integrity"]["stage_count"] = 99
        # And corrupt the digest
        summary["audit_trace_digest"] = "aa" + "bb" * 31

        # Both mismatches present — either may be reported depending on check order
        with pytest.raises(ValueError):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_consistency_check_still_runs_when_audit_trace_artifact_is_none(self, clean_artifact):
        """assert_consistency=False disables cross-checks; True (default) keeps them."""
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Without artifact, validate_summary runs only schema + consistency
        result = validate_summary(summary, assert_consistency=True)
        assert result["valid"] is True

    def test_rejects_audit_trace_artifact_that_fails_its_own_validation(self, clean_artifact):
        """An invalid audit artifact cannot be used to cross-check."""
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Corrupt the artifact so its own self-integrity check fails
        audit["audit_artifact_digest"] = "00" * 32
        audit["trace_entries"].clear()

        # The cross-check computes the *correct* digest of the corrupted artifact
        # (without audit_artifact_digest field) and compares it to the summary's
        # stored digest — they won't match, so we get a digest mismatch error.
        with pytest.raises(ValueError, match="audit_trace_digest"):
            validate_summary(summary, audit_trace_artifact=audit)

    def test_passing_case_with_only_required_fields_populated(self, clean_artifact):
        """Minimal summary with only required fields still cross-checks correctly."""
        summary, audit = _build_consistent_summary_and_audit(clean_artifact)

        # Drop only truly optional fields (run_stats); ledger_ref is schema-required.
        summary.pop("run_stats", None)

        result = validate_summary(summary, audit_trace_artifact=audit)
        assert result["valid"] is True
