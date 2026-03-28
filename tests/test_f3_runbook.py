"""
F3 — Governance and Operator Runbook Tests (Stage 1 / MVP).

Tests the complete operator runbook procedures:
  1. Review — blocked artifact verdict inspection
  2. Replay — deterministic replay of prior verdict
  3. Override — operator exception with audit trail
  4. DRK/Gate/Evidence alignment

Run:
  pytest tests/test_f3_runbook.py -v

Run with nsf preflight:
  python3 automation/nsf_preflight.py --strict && pytest tests/test_f3_runbook.py -v
"""

import pytest

from drk_pipeline import DRKPipeline, PolicyViolation
from e4_integration_gate import (
    evaluate_gate,
    evaluate_gate_with_verdict,
    is_accepted,
    is_blocked,
    pre_normalization_reason_code_snapshot_core,
)
from f3_override_guard import (
    OVERRIDE_CODE,
    OverrideGuardError,
    OverrideRecord,
    guard_override,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BASELINE_ARTIFACT = {
    "title": "Legal Disclaimer Draft",
    "body": "This artifact was produced under full governance. All quality checks passed.",
    "version": "1.0.0",
    "classification": "internal",
    "_artifact_age_days": 0,
}

BASELINE_POLICY_CONTEXT = {
    "required_classification": "internal",
    "retention_ttl_days": 365,
}

BASELINE_REVIEW_ID = "rev_f3_baseline_001"
BASELINE_EMITTED_AT = "2026-03-26T12:00:00Z"


# ---------------------------------------------------------------------------
# F3.1 — Review Procedure Tests
# ---------------------------------------------------------------------------

class TestF3ReviewProcedure:
    """Operator can review a blocked artifact verdict and inspect reason codes."""

    def test_blocked_artifact_reveals_reason_codes(self):
        """Blocked artifact carries actionable reason codes."""
        artifact = {
            "title": "[TODO: Add legal disclaimer]",
            "body": "Lorem ipsum dolor sit amet",
            "classification": "internal",
        }
        result = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/legal-draft.json",
            policy_context=BASELINE_POLICY_CONTEXT,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.verdict_status in ("reject", "needs_review")
        assert isinstance(result.reason_codes, list)
        assert len(result.reason_codes) > 0
        # Audit record produced
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "block"

    def test_pii_artifact_blocks_with_pol003(self):
        """PII artifact triggers POL003 and blocks at the gate."""
        pii_artifact = {
            "title": "Contact List",
            "contact": "John Doe, SSN: 123-45-6789",
            "email": "john.doe@example.com",
            "classification": "internal",
        }
        result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/pii-list.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert result.verdict_status == "reject"
        assert "POL003" in result.reason_codes
        assert is_blocked(result.verdict_status) is True

    def test_needs_review_review_required_blocks_by_default(self):
        """
        H13: needs_review verdict with a non-informational severity (review_required
        or always_block) blocks the gate. QLT001 (informational) does NOT block.
        GVN002 is used here as a review_required code to verify the blocking path.
        """
        verdict = {
            "status": "needs_review",
            "reason_codes": ["GVN002"],
            "review_id": "rev_needs_review_001",
        }
        result = evaluate_gate_with_verdict(
            verdict=verdict,
            reviewed_artifact_ref="artifacts/needs-review-doc.json",
        )
        assert result.passed is False
        assert result.decision == "block"
        assert result.gate_action == "review_required"

    def test_audit_record_contains_review_id_and_reason_codes(self):
        """Every blocked artifact audit record contains review_id and reason codes."""
        result = evaluate_gate(
            artifact={
                "title": "[TODO: Fill in]",
                "body": "Placeholder content",
                "classification": "internal",
            },
            reviewed_artifact_ref="artifacts/review-test.json",
            policy_context=BASELINE_POLICY_CONTEXT,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.audit_record["review_id"] == result.review_id
        assert isinstance(result.audit_record["reason_codes"], list)


# ---------------------------------------------------------------------------
# F3.2 — Replay Procedure Tests
# ---------------------------------------------------------------------------

class TestF3ReplayProcedure:
    """Operator can deterministically replay a prior DRK verdict."""

    def test_identical_inputs_replay_passes(self):
        """Identical (artifact, policy_context) yields identical verdict — replay True."""
        p1 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        p2 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r1 = p1.run()
        r2 = p2.run()
        assert p1.replay(p2) is True
        assert r1["verdict"]["status"] == r2["verdict"]["status"]
        assert r1["verdict"]["reason_codes"] == r2["verdict"]["reason_codes"]

    def test_different_artifact_detected_in_replay(self):
        """Different artifact content → replay returns False (different traces/provenance)."""
        # Minimal artifacts — skip_schema_check=True bypasses contract schema validation.
        # artifact v1: clean content (quality passes → accept)
        artifact_v1 = {"title": "Release Note", "body": "Some real content."}
        # artifact v2: [TODO] title triggers quality warn → needs_review
        artifact_v2 = {"title": "[TODO]", "body": "Some content."}
        p1 = DRKPipeline(
            artifact=artifact_v1,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context={},
            enabled_policies=[],
            skip_schema_check=True,
        )
        p2 = DRKPipeline(
            artifact=artifact_v2,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context={},
            enabled_policies=[],
            skip_schema_check=True,
        )
        r1 = p1.run()
        r2 = p2.run()
        assert p1.replay(p2) is False, "Different artifact content must produce different trace"
        assert r1["verdict"]["status"] == "accept"
        assert r2["verdict"]["status"] in ("needs_review", "reject"), (
            f"[TODO] title should trigger quality warn, got {r2['verdict']['status']}"
        )

    def test_replay_report_structure(self):
        """Structured replay report contains all required fields."""
        p1 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        p2 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        baseline = p1.run()
        replayed = p2.run()
        report = {
            "test": "F3 operator replay",
            "baseline_run": {
                "review_id": baseline["review_id"],
                "verdict_status": baseline["verdict"]["status"],
                "reason_codes": baseline["verdict"]["reason_codes"],
            },
            "replay_run": {
                "review_id": replayed["review_id"],
                "verdict_status": replayed["verdict"]["status"],
                "reason_codes": replayed["verdict"]["reason_codes"],
            },
            "replay_equivalent": p1.replay(p2),
            "verdict_match": (
                baseline["verdict"]["status"] == replayed["verdict"]["status"]
            ),
        }
        assert "baseline_run" in report
        assert "replay_run" in report
        assert report["replay_equivalent"] is True
        assert report["verdict_match"] is True
        # JSON serializable
        import json
        json.dumps(report)


# ---------------------------------------------------------------------------
# F3.3 — Escalation and Override Procedure Tests
# ---------------------------------------------------------------------------

class TestF3OverrideProcedure:
    """Operator can override a blocked artifact with documented reason, opening the gate."""

    def test_override_ovr001_code_is_defined(self):
        """OVR001 is the designated operator-override reason code."""
        override_verdict = {
            "status": "accept",
            "reason_codes": ["QLT001", "OVR001"],
            "review_id": "rev_override_001",
        }
        result = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref="artifacts/override-test.json",
        )
        assert "OVR001" in result.reason_codes

    def test_override_produces_audit_record(self):
        """Override produces a gate audit record with decision=pass."""
        override_verdict = {
            "status": "accept",
            "reason_codes": ["QLT001", "OVR001"],
            "review_id": "rev_override_002",
        }
        result = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref="artifacts/override-audit-test.json",
        )
        assert result.passed is True
        assert result.decision == "pass"
        assert result.audit_record is not None
        assert result.audit_record["decision"] == "pass"
        assert result.audit_record["reviewed_artifact_ref"] == "artifacts/override-audit-test.json"

    def test_override_requires_ovr001_in_reason_codes(self):
        """Override verdict must include OVR001 to be distinguishable from normal accept."""
        override_verdict = {
            "status": "accept",
            "reason_codes": ["OVR001"],
            "review_id": "rev_override_003",
        }
        result = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref="artifacts/override-code-test.json",
        )
        assert result.passed is True
        assert "OVR001" in result.reason_codes


# ---------------------------------------------------------------------------
# F3.4 — Guarded Review→Replay→Escalation/Override Alignment
# ---------------------------------------------------------------------------

class TestF3GuardedOperatorFlow:
    """Runbook-aligned tests for guarded escalation and override execution."""

    def test_review_replay_then_escalate_flow_is_deterministic(self):
        """
        Bounded Runbook R1 coverage: Review -> Replay -> Escalation/Override.

        Verifies step 2 explicitly: replay on the blocked artifact path is
        deterministic before escalation is attempted.
        """
        artifact = {
            "title": "[TODO: Add legal disclaimer]",
            "body": "Lorem ipsum dolor sit amet",
            "classification": "internal",
        }
        policy_context = {"required_classification": "internal"}

        # Review baseline run: expected blocked/needs_review path.
        p1 = DRKPipeline(
            artifact=artifact,
            review_id="rev_f3_guarded_replay_001",
            policy_context=policy_context,
            require_evidence_refs=True,
        )
        baseline = p1.run()
        assert baseline["verdict"]["status"] in ("reject", "needs_review")

        # Replay with identical inputs and review_id.
        p2 = DRKPipeline(
            artifact=artifact,
            review_id="rev_f3_guarded_replay_001",
            policy_context=policy_context,
            require_evidence_refs=True,
        )
        replayed = p2.run()

        assert p1.replay(p2) is True
        assert baseline["verdict"]["status"] == replayed["verdict"]["status"]
        assert baseline["verdict"]["reason_codes"] == replayed["verdict"]["reason_codes"]

    def test_guarded_override_flow_links_gate_audit_and_review_id(self):
        """
        Review (blocked) -> Escalation (guard pass) -> Override (gate open).
        Ensures review_id/audit linkage is preserved across the full operator path.
        """
        artifact = {
            "title": "[TODO: Add legal disclaimer]",
            "body": "Lorem ipsum dolor sit amet",
            "classification": "internal",
        }

        # Review: blocked artifact path
        blocked = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/f3-guarded-flow.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert blocked.passed is False
        assert blocked.audit_record is not None

        # Escalation: override guard checks
        record = OverrideRecord(
            override_id="ovr_f3_guarded_001",
            reviewed_artifact_ref=blocked.reviewed_artifact_ref or "artifacts/f3-guarded-flow.json",
            original_verdict_status=blocked.verdict_status or "needs_review",
            original_reason_codes=blocked.reason_codes,
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Time-bound exception approved; remediation queued.",
            review_id=blocked.review_id,
        )
        guard = guard_override(
            record,
            prior_override_records=[],
            gate_audit_id=blocked.audit_record["audit_id"],
        )
        assert guard["passed"] is True
        assert guard["guard_codes"] == []
        assert guard["governance_notification"]["gate_audit_id"] == blocked.audit_record["audit_id"]

        # Override: explicit accept with OVR001
        override_verdict = {
            "status": "accept",
            "reason_codes": blocked.reason_codes + [OVERRIDE_CODE],
            "review_id": f"{blocked.review_id}_override",
            "policy_context_supplied": True,
        }
        opened = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref=record.reviewed_artifact_ref,
            review_id=override_verdict["review_id"],
        )
        assert opened.passed is True
        assert opened.decision == "pass"
        assert OVERRIDE_CODE in opened.reason_codes

    def test_guard_failure_blocks_escalation_before_override(self):
        """
        Missing governance approval fails guard and prevents legitimate override execution.
        """
        record = OverrideRecord(
            override_id="ovr_f3_guarded_fail_001",
            reviewed_artifact_ref="artifacts/f3-guarded-fail.json",
            original_verdict_status="needs_review",
            original_reason_codes=["QLT001"],
            ops_approver="ops@example.com",
            governance_approver=None,
            override_reason="Attempted escalation without governance approval.",
            review_id="rev_f3_guarded_fail_001",
        )
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(record, prior_override_records=[])
        assert "F3G001" in str(exc_info.value)
        assert record.governance_notification is not None

    def test_guard_failure_blocks_escalation_on_active_cooldown(self):
        """
        Prior override inside cooldown window fails guard with F3G002 before override executes.
        """
        record = OverrideRecord(
            override_id="ovr_f3_guarded_cooldown_001",
            reviewed_artifact_ref="artifacts/f3-guarded-cooldown.json",
            original_verdict_status="needs_review",
            original_reason_codes=["QLT002"],
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Second override attempt inside cooldown window.",
            review_id="rev_f3_guarded_cooldown_001",
            emitted_at="2026-03-27T12:00:00Z",
            cooldown_seconds=3600,
        )
        prior = [
            OverrideRecord(
                override_id="ovr_f3_guarded_cooldown_prior",
                reviewed_artifact_ref="artifacts/f3-guarded-cooldown.json",
                original_verdict_status="needs_review",
                original_reason_codes=["QLT002"],
                ops_approver="ops@example.com",
                governance_approver="gov@example.com",
                override_reason="Initial approved override.",
                review_id="rev_f3_guarded_cooldown_000",
                emitted_at="2026-03-27T11:30:00Z",
                cooldown_seconds=3600,
            )
        ]

        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(record, prior_override_records=prior)

        assert "F3G002" in str(exc_info.value)
        assert record.governance_notification is not None


# ---------------------------------------------------------------------------
# F3.5 — End-to-End Incident/Override Path Test
# ---------------------------------------------------------------------------

class TestF3EndToEndOverride:
    """
    Complete incident/override path:

    1. Placeholder artifact → gate blocked (QLT001)
    2. Operator reviews, accepts override with OVR001
    3. Gate re-evaluation → pass
    4. Audit record produced with override audit trail
    5. Override is reproducible (replay returns True)
    """

    def test_e2e_override_path_blocked_to_override_accept(self):
        """
        E2E: Placeholder artifact blocked → operator override → gate opens.
        """
        # Step 1: Artifact that fails quality check (placeholder text)
        placeholder_artifact = {
            "title": "[TODO: Add legal disclaimer]",
            "body": "Lorem ipsum dolor sit amet",
            "classification": "internal",
        }

        # Step 2: Run gate — expect block
        result_blocked = evaluate_gate(
            artifact=placeholder_artifact,
            reviewed_artifact_ref="artifacts/legal-doc-draft.json",
            policy_context={"required_classification": "internal"},
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert result_blocked.passed is False, "Gate should block placeholder artifact"
        assert result_blocked.verdict_status in ("reject", "needs_review")
        assert result_blocked.audit_record is not None
        audit_id_blocked = result_blocked.audit_record["audit_id"]

        # Step 3: Operator override — accept with OVR001
        override_verdict = {
            "status": "accept",
            "reason_codes": ["QLT001", "OVR001"],
            "review_id": result_blocked.review_id + "_override",
            "policy_context_supplied": True,
        }
        result_override = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref=result_blocked.reviewed_artifact_ref,
            review_id=result_blocked.review_id + "_override",
        )
        assert result_override.passed is True, "Override should open gate"
        assert result_override.decision == "pass"
        assert "OVR001" in result_override.reason_codes, "OVR001 must be in reason codes"
        assert result_override.audit_record is not None, "Override must produce audit record"
        assert result_override.audit_record["decision"] == "pass"
        assert (
            result_override.audit_record["reviewed_artifact_ref"]
            == result_blocked.reviewed_artifact_ref
        ), "Override audit ref must match original artifact ref"

    def test_e2e_override_replay_deterministic(self):
        """
        Override verdict is reproducible: same inputs → same gate result.
        """
        override_verdict = {
            "status": "accept",
            "reason_codes": ["QLT001", "OVR001"],
            "review_id": "rev_override_e2e_001",
            "policy_context_supplied": True,
        }

        p1 = DRKPipeline(
            artifact={
                "title": "[TODO: Add legal disclaimer]",
                "body": "Lorem ipsum dolor sit amet",
                "classification": "internal",
            },
            review_id="rev_override_e2e_001",
            emitted_at=BASELINE_EMITTED_AT,
            policy_context={"required_classification": "internal"},
            require_evidence_refs=True,
        )
        r1 = p1.run()
        assert r1["verdict"]["status"] in ("reject", "needs_review"), "Baseline should be blocked"

        result_override = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref="artifacts/legal-doc-draft.json",
            review_id="rev_override_e2e_001",
        )
        assert result_override.passed is True

        # Replay with identical verdict dict → identical gate result
        result_replay = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref="artifacts/legal-doc-draft.json",
            review_id="rev_override_e2e_001",
        )
        assert result_replay.passed is True
        assert result_replay.audit_record["audit_id"] != result_override.audit_record["audit_id"]
        # Digest of substantive content is same
        assert (
            result_replay.audit_record["audit_record_digest"]
            == result_override.audit_record["audit_record_digest"]
        ), "Identical content must produce same digest"

    def test_e2e_governance_context_absence_blocks_without_override(self):
        """
        When require_policy_context=True and no context supplied: GVN001 blocks.
        Override must supply policy_context to pass the gate legitimately.
        """
        artifact = {
            "title": "Important Document",
            "body": "Real content, not placeholder.",
            "classification": "internal",
        }

        # Blocked: no policy context, context required
        result_blocked = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/ctx-test.json",
            policy_context=None,
            require_policy_context=True,
            require_evidence_refs=False,
        )
        assert result_blocked.passed is False
        assert "GVN001" in result_blocked.reason_codes

        # Override: supply context + OVR001 → gate opens
        override_verdict = {
            "status": "accept",
            "reason_codes": ["GVN001", "OVR001"],
            "review_id": result_blocked.review_id + "_ctx_override",
            "policy_context_supplied": True,
        }
        result_override = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref=result_blocked.reviewed_artifact_ref,
            review_id=result_blocked.review_id + "_ctx_override",
        )
        assert result_override.passed is True
        assert "OVR001" in result_override.reason_codes
        assert result_override.audit_record["decision"] == "pass"


# ---------------------------------------------------------------------------
# F3.5 — DRK / Evidence / Gate Alignment Tests
# ---------------------------------------------------------------------------

class TestF3DRKEvidenceGateAlignment:
    """F3 procedures correctly use DRK verdict, evidence, and gate in proper sequence."""

    def test_drk_verdict_feeds_into_gate(self):
        """DRK verdict (accept) opens the integration gate."""
        # Use schema-compatible clean artifact (matches drk_verdict.schema.json)
        clean_artifact = {
            "day": 1,
            "name": "foundation-day-01",
            "phase": "foundations",
            "status": "complete",
            "owner": "burt",
            "created_at": "2026-03-01T12:00:00Z",
        }
        result = evaluate_gate(
            artifact=clean_artifact,
            reviewed_artifact_ref="artifacts/clean-doc-align.json",
            policy_context=BASELINE_POLICY_CONTEXT,
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert result.passed is True
        assert result.verdict_status == "accept"
        assert is_accepted(result.verdict_status) is True

    def test_reject_verdict_blocks_gate(self):
        """DRK verdict (reject) blocks the integration gate."""
        pii_artifact = {
            "title": "User Data",
            "ssn": "123-45-6789",
            "classification": "internal",
        }
        result = evaluate_gate(
            artifact=pii_artifact,
            reviewed_artifact_ref="artifacts/pii-align.json",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result.passed is False
        assert is_blocked(result.verdict_status) is True

    def test_audit_record_links_review_id_across_review_and_override(self):
        """Audit records produced during review and override both reference the review_id."""
        artifact = {
            "title": "[TODO: Fix]",
            "body": "Placeholder text",
            "classification": "internal",
        }
        # Review pass through gate
        result_review = evaluate_gate(
            artifact=artifact,
            reviewed_artifact_ref="artifacts/align-audit.json",
            policy_context=BASELINE_POLICY_CONTEXT,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert result_review.audit_record is not None

        # Override pass through gate
        override_verdict = {
            "status": "accept",
            "reason_codes": ["QLT001", "OVR001"],
            "review_id": result_review.review_id + "_align",
            "policy_context_supplied": True,
        }
        result_override = evaluate_gate_with_verdict(
            verdict=override_verdict,
            reviewed_artifact_ref=result_review.reviewed_artifact_ref,
            review_id=result_review.review_id + "_align",
        )
        assert result_override.audit_record is not None
        assert (
            result_override.audit_record["review_id"]
            == override_verdict["review_id"]
        )
        assert result_override.audit_record["decision"] == "pass"

    def test_snapshot_core_helper_tolerates_additive_audit_snapshot_keys(self):
        """F3 consumers can safely read stable snapshot-core from additive audit payloads."""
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
            reviewed_artifact_ref="artifacts/f3-snapshot-core.json",
            policy_context=BASELINE_POLICY_CONTEXT,
            require_policy_context=True,
            require_evidence_refs=True,
        )

        audit_payload = dict(result.audit_record)
        audit_snapshot = dict(audit_payload["pre_normalization_reason_code_snapshot"])
        audit_snapshot["future_additive_key"] = {"ok": True}
        audit_payload["pre_normalization_reason_code_snapshot"] = audit_snapshot

        core_from_audit_payload = pre_normalization_reason_code_snapshot_core(audit_payload)
        core_from_result = result.pre_normalization_reason_code_snapshot_core()

        assert "future_additive_key" not in core_from_audit_payload
        assert core_from_audit_payload == core_from_result
