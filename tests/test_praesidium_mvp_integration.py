"""
PRAESIDIUM MVP — Integration Determinism Tests.

Tests the end-to-end MVP path using fixture input to assert:
  1. Deterministic replay parity: identical inputs → identical verdict + evidence hashes
  2. Reason-code stability: same inputs → same reason codes across runs
  3. Audit linkage: trace entries carry review_id + ingress digest through to verdict

Fixture path: tests/fixtures/e4_gate/artifact_clean.json
  (schema-compliant: day, name, phase, status, owner, created_at)

Coverage across verdict paths:
  - accept  (clean artifact, policy_context supplied)
  - reject  (GVN001 — require_policy_context=True, no context supplied)
  - reject  (GVN003 — require_evidence_refs=True, no artifact ref supplied)
  - reject  (POL003 — PII detected in artifact)
  - needs_review (QLT002 — placeholder text detected)

Run:
  pytest tests/test_praesidium_mvp_integration.py -v
  python3 automation/nsf_preflight.py --strict && pytest tests/test_praesidium_mvp_integration.py -v
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure ortus src is on the import path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from drk_pipeline import DRKPipeline, FailSafeRejection, PolicyViolation, STAGE_ORDER
from audit_trace import emit_audit_trace
from reviewer import DRKReviewer, ReviewResult

# ---------------------------------------------------------------------------
# Deterministic fingerprint helper
# ---------------------------------------------------------------------------

_CANONICAL_JSON = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}


def _sha256(data: dict) -> str:
    return hashlib.sha256(
        json.dumps(data, **_CANONICAL_JSON).encode("utf-8")
    ).hexdigest()


def _stable_verdict_digest(verdict: dict) -> str:
    """Deterministic digest of verdict excluding ephemeral emitted_at."""
    stable = {k: v for k, v in verdict.items() if k != "emitted_at"}
    return _sha256(stable)


def _evidence_hashes(result: dict) -> dict[str, str]:
    """
    Extract the stable evidence hash set from a pipeline result dict.

    Captures:
      - ingress_fingerprint  (canonical input digest from stage 1)
      - chain_digest          (hash chain from stage 5 provenance)
      - verdict_digest        (stable digest of verdict body)
    """
    verdict = result["verdict"]
    provenance_entry = next(
        (t for t in result["trace"] if t.get("stage") == "provenance_synthesis"),
        None,
    )
    ingress_entry = result["trace"][0]
    return {
        "ingress_fingerprint": ingress_entry.get("fingerprint", ""),
        "chain_digest": provenance_entry.get("provenance", {}).get("chain_digest", "") if provenance_entry else "",
        "verdict_digest": _stable_verdict_digest(verdict),
    }


# ---------------------------------------------------------------------------
# Shared timestamps / review IDs
# ---------------------------------------------------------------------------

FIXTURE_TS = "2026-03-28T12:00:00Z"
FIXTURE_RID_ACCEPT = "rev_mvp_accept_001"
FIXTURE_RID_GVN001  = "rev_mvp_gvn001_001"
FIXTURE_RID_GVN003  = "rev_mvp_gvn003_001"
FIXTURE_RID_POL003  = "rev_mvp_pol003_001"
FIXTURE_RID_QLT002  = "rev_mvp_qlt002_001"

POLICY_INTERNAL = {
    "required_classification": "internal",
    "retention_ttl_days": 365,
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def clean_artifact():
    """Schema-compliant artifact that passes all DRK pipeline stages → accept verdict."""
    return {
        "day": 1,
        "name": "praesidium_mvp_clean",
        "phase": "foundations",
        "status": "complete",
        "owner": "burt-ops",
        "created_at": "2026-03-28T00:00:00Z",
        "notes": "Clean artifact. No PII. No placeholders.",
    }


@pytest.fixture
def pii_artifact():
    """Artifact containing PII → policy stage raises POL003 → reject verdict."""
    return {
        "day": 2,
        "name": "praesidium_mvp_pii",
        "phase": "review",
        "status": "complete",
        "owner": "burt-ops",
        "created_at": "2026-03-28T00:00:00Z",
        "notes": "Contact: John Doe, SSN: 123-45-6789, jane@example.com",
    }


@pytest.fixture
def placeholder_artifact():
    """Artifact with placeholder text (QLT002) — schema-compliant so contract passes."""
    return {
        "day": 3,
        "name": "praesidium_mvp_placeholder",
        "phase": "foundations",
        "status": "planned",
        "owner": "burt-ops",
        "created_at": "2026-03-28T00:00:00Z",
        "notes": "Lorem ipsum dolor sit amet",
    }


# ---------------------------------------------------------------------------
# MVP Path 1: accept verdict — deterministic replay parity
# ---------------------------------------------------------------------------

class TestMVPAcceptPath:
    """
    Full MVP accept path: clean artifact + policy_context + evidence_ref
    → accept verdict → gate passes.

    Assertions:
      - Verdict status is accept
      - Reason codes are stable across two independent runs
      - Evidence hashes (ingress_fp, chain_digest, verdict_digest) are identical across two runs
      - All 6 stages appear in trace in correct order
      - audit artifact digest is stable across runs
    """

    def test_accept_verdict_status(self, clean_artifact):
        """Clean artifact + policy_context + evidence_ref → status=accept."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        result = p.run()
        assert result["verdict"]["status"] == "accept"

    def test_accept_reason_codes_stable_across_two_runs(self, clean_artifact):
        """Identical inputs → identical reason_codes list (empty for clean accept)."""
        p1 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        p2 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        r1 = p1.run()
        r2 = p2.run()
        assert r1["verdict"]["reason_codes"] == r2["verdict"]["reason_codes"] == []

    def test_accept_evidence_hash_parity_across_two_runs(self, clean_artifact):
        """Two independent runs with identical inputs → identical evidence hash set."""
        p1 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        p2 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        h1 = _evidence_hashes(p1.run())
        h2 = _evidence_hashes(p2.run())
        assert h1 == h2, (
            f"Evidence hash mismatch:\n  run-1: {json.dumps(h1, indent=2)}\n  run-2: {json.dumps(h2, indent=2)}"
        )
        # All hashes must be non-empty
        assert all(v != "" for v in h1.values()), "All evidence hashes must be populated"

    def test_accept_audit_trace_replay_parity(self, clean_artifact):
        """emit_audit_trace produces identical audit_artifact_digest on identical inputs."""
        a1 = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        a2 = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert a1["audit_artifact_digest"] == a2["audit_artifact_digest"]
        assert a1["verdict"]["status"] == a2["verdict"]["status"] == "accept"

    def test_accept_all_six_stages_present_in_order(self, clean_artifact):
        """All 6 pipeline stages appear in trace in correct order."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        result = p.run()
        stages_in_trace = [t["stage"] for t in result["trace"]]
        assert stages_in_trace == list(STAGE_ORDER), (
            f"Expected {list(STAGE_ORDER)}, got {stages_in_trace}"
        )

    def test_accept_drk_reviewer_produces_review_result(self, clean_artifact):
        """DRKReviewer.review() returns a ReviewResult with accept status."""
        reviewer = DRKReviewer(
            require_policy_context=True,
            require_evidence_refs=True,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
        )
        result = reviewer.review(
            artifact=clean_artifact,
            policy_context=POLICY_INTERNAL,
        )
        assert isinstance(result, ReviewResult)
        assert result.status == "accept"
        assert result.reason_codes == []
        # review_id is auto-derived from artifact fingerprint by DRKReviewer
        assert isinstance(result.review_id, str) and result.review_id != ""
        assert result.drk_version == "1.0.0"

    def test_accept_replay_method_returns_true(self, clean_artifact):
        """DRKPipeline.replay() returns True for equivalent pipeline instances."""
        p1 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        p2 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        p1.run()
        p2.run()
        assert p1.replay(p2) is True


# ---------------------------------------------------------------------------
# MVP Path 2: GVN001 reject — require_policy_context=True, no context
# ---------------------------------------------------------------------------

class TestMVP_GVN001_RejectPath:
    """
    Fail-safe reject: require_policy_context=True but policy_context not supplied
    → FailSafeRejection raised → verdict status=reject, reason_codes=["GVN001"]

    Assertions:
      - FailSafeRejection is raised
      - Verdict status is reject with GVN001
      - Reason code GVN001 is stable across two independent runs
      - Provenance stage does NOT run (fail-safe fires before stage 5)
    """

    def test_gvn001_raises_failsafe_rejection(self, clean_artifact):
        """require_policy_context=True + no policy_context → FailSafeRejection."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN001,
            emitted_at=FIXTURE_TS,
            require_policy_context=True,
            # policy_context intentionally omitted
        )
        with pytest.raises(FailSafeRejection) as exc_info:
            p.run()
        assert exc_info.value.reason_code == "GVN001"
        assert exc_info.value.stage == "policy_evaluation"

    def test_gvn001_audit_trace_captures_rejection(self, clean_artifact):
        """emit_audit_trace produces reject verdict with GVN001 even when FailSafeRejection raised."""
        trace = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN001,
            emitted_at=FIXTURE_TS,
            require_policy_context=True,
        )
        assert trace["verdict"]["status"] == "reject"
        assert "GVN001" in trace["verdict"]["reason_codes"]
        assert trace["verdict"]["category"] == "governance"

    def test_gvn001_reason_code_stable_across_runs(self, clean_artifact):
        """Two independent runs with same inputs → same GVN001 reason code."""
        a1 = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN001,
            emitted_at=FIXTURE_TS,
            require_policy_context=True,
        )
        a2 = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN001,
            emitted_at=FIXTURE_TS,
            require_policy_context=True,
        )
        assert a1["verdict"]["reason_codes"] == a2["verdict"]["reason_codes"] == ["GVN001"]
        assert a1["audit_artifact_digest"] == a2["audit_artifact_digest"]

    def test_gvn001_provenance_not_in_trace(self, clean_artifact):
        """Fail-safe rejection fires BEFORE provenance_synthesis → provenance absent from trace."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN001,
            emitted_at=FIXTURE_TS,
            require_policy_context=True,
        )
        try:
            p.run()
        except FailSafeRejection:
            pass
        stages_run = [t["stage"] for t in p.trace]
        assert "provenance_synthesis" not in stages_run
        assert "policy_evaluation" in stages_run


# ---------------------------------------------------------------------------
# MVP Path 3: GVN003 reject — require_evidence_refs=True, no artifact ref
# ---------------------------------------------------------------------------

class TestMVP_GVN003_RejectPath:
    """
    Fail-safe reject: require_evidence_refs=True but reviewed_artifact_ref not supplied
    → verdict status=reject, reason_codes=["GVN003"]

    Assertions:
      - Verdict status is reject with GVN003
      - Reason code GVN003 is stable across two independent runs
      - Audit linkage: verdict carries reviewed_artifact_ref (None)
    """

    def test_gvn003_reject_verdict(self, clean_artifact):
        """require_evidence_refs=True + no reviewed_artifact_ref → reject, GVN003."""
        p = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=True,
            # reviewed_artifact_ref intentionally omitted
        )
        result = p.run()
        assert result["verdict"]["status"] == "reject"
        assert "GVN003" in result["verdict"]["reason_codes"]

    def test_gvn003_reason_code_stable_across_runs(self, clean_artifact):
        """Two independent runs → same GVN003 reason code."""
        p1 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        p2 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        r1 = p1.run()
        r2 = p2.run()
        assert r1["verdict"]["reason_codes"] == r2["verdict"]["reason_codes"]
        assert r1["verdict"]["reason_codes"] == ["GVN003"]

    def test_gvn003_evidence_hash_parity(self, clean_artifact):
        """Two independent runs → identical evidence hash set."""
        p1 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        p2 = DRKPipeline(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_GVN003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=True,
        )
        h1 = _evidence_hashes(p1.run())
        h2 = _evidence_hashes(p2.run())
        assert h1 == h2


# ---------------------------------------------------------------------------
# MVP Path 4: POL003 reject — PII detected in artifact
# ---------------------------------------------------------------------------

class TestMVP_POL003_RejectPath:
    """
    Policy reject: artifact contains PII → policy_evaluation raises PolicyViolation
    → verdict status=reject, reason_codes=["POL003"]

    Assertions:
      - PolicyViolation is raised by pipeline
      - Verdict status is reject with POL003
      - Reason code POL003 is stable across two independent runs
      - Provenance stage does NOT run (PolicyViolation fires before stage 5)
    """

    def test_pol003_raises_policy_violation(self, pii_artifact):
        """Artifact with PII → policy_evaluation raises PolicyViolation."""
        p = DRKPipeline(
            artifact=pii_artifact,
            review_id=FIXTURE_RID_POL003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        with pytest.raises(PolicyViolation) as exc_info:
            p.run()
        assert any(v["code"] == "POL003" for v in exc_info.value.violations)

    def test_pol003_audit_trace_captures_rejection(self, pii_artifact):
        """emit_audit_trace produces reject verdict with POL003 when PolicyViolation raised."""
        trace = emit_audit_trace(
            artifact=pii_artifact,
            review_id=FIXTURE_RID_POL003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert trace["verdict"]["status"] == "reject"
        assert "POL003" in trace["verdict"]["reason_codes"]

    def test_pol003_reason_code_stable_across_runs(self, pii_artifact):
        """Two independent runs → same POL003 reason code."""
        a1 = emit_audit_trace(
            artifact=pii_artifact,
            review_id=FIXTURE_RID_POL003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        a2 = emit_audit_trace(
            artifact=pii_artifact,
            review_id=FIXTURE_RID_POL003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert a1["verdict"]["reason_codes"] == a2["verdict"]["reason_codes"] == ["POL003"]
        assert a1["audit_artifact_digest"] == a2["audit_artifact_digest"]

    def test_pol003_provenance_not_in_trace(self, pii_artifact):
        """PolicyViolation fires BEFORE provenance_synthesis → provenance absent from trace."""
        p = DRKPipeline(
            artifact=pii_artifact,
            review_id=FIXTURE_RID_POL003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        try:
            p.run()
        except PolicyViolation:
            pass
        stages_run = [t["stage"] for t in p.trace]
        assert "provenance_synthesis" not in stages_run
        assert "policy_evaluation" in stages_run


# ---------------------------------------------------------------------------
# MVP Path 5: QLT002 needs_review — placeholder text detected
# ---------------------------------------------------------------------------

class TestMVP_QLT002_NeedsReviewPath:
    """
    Quality warn: artifact contains placeholder text → quality_evaluation emits QLT002
    → verdict status=needs_review, reason_codes=["QLT002"]

    Assertions:
      - Verdict status is needs_review (not reject, not accept)
      - Reason code QLT002 is present
      - Reason code QLT002 is stable across two independent runs
      - All 6 stages run (quality warn does not halt the pipeline)
    """

    def test_qlt002_verdict_is_needs_review(self, placeholder_artifact):
        """Placeholder artifact → status=needs_review, QLT002 in reason_codes."""
        p = DRKPipeline(
            artifact=placeholder_artifact,
            review_id=FIXTURE_RID_QLT002,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        result = p.run()
        assert result["verdict"]["status"] == "needs_review"
        assert "QLT002" in result["verdict"]["reason_codes"]

    def test_qlt002_reason_code_stable_across_runs(self, placeholder_artifact):
        """Two independent runs → same QLT002 reason code."""
        p1 = DRKPipeline(
            artifact=placeholder_artifact,
            review_id=FIXTURE_RID_QLT002,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        p2 = DRKPipeline(
            artifact=placeholder_artifact,
            review_id=FIXTURE_RID_QLT002,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        r1 = p1.run()
        r2 = p2.run()
        assert r1["verdict"]["reason_codes"] == r2["verdict"]["reason_codes"]
        assert "QLT002" in r1["verdict"]["reason_codes"]

    def test_qlt002_evidence_hash_parity(self, placeholder_artifact):
        """Two independent runs → identical evidence hash set."""
        p1 = DRKPipeline(
            artifact=placeholder_artifact,
            review_id=FIXTURE_RID_QLT002,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        p2 = DRKPipeline(
            artifact=placeholder_artifact,
            review_id=FIXTURE_RID_QLT002,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        h1 = _evidence_hashes(p1.run())
        h2 = _evidence_hashes(p2.run())
        assert h1 == h2

    def test_qlt002_all_six_stages_run(self, placeholder_artifact):
        """Quality warn does not halt pipeline — all 6 stages execute."""
        p = DRKPipeline(
            artifact=placeholder_artifact,
            review_id=FIXTURE_RID_QLT002,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        result = p.run()
        stages_in_trace = [t["stage"] for t in result["trace"]]
        assert stages_in_trace == list(STAGE_ORDER)


# ---------------------------------------------------------------------------
# Audit linkage: cross-cutting assertions
# ---------------------------------------------------------------------------

class TestAuditLinkage:
    """
    Cross-cutting audit linkage assertions:
      - Every trace entry carries the authoritative review_id
      - Every trace entry carries the same ingress digest (chain integrity)
      - Verdict review_id matches pipeline review_id
      - Verdict emitted_at matches the pinned timestamp
    """

    def test_audit_trace_entry_review_id_integrity(self, clean_artifact):
        """Every trace entry carries the correct review_id (no drift across stages)."""
        trace = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        for entry in trace["trace_entries"]:
            assert entry["review_id"] == FIXTURE_RID_ACCEPT, (
                f"Trace entry for stage {entry['stage']} has wrong review_id"
            )

    def test_audit_trace_entry_digest_integrity(self, clean_artifact):
        """Every trace entry carries the same ingress digest (provenance chain linkage)."""
        trace = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        digests = [e["digest"] for e in trace["trace_entries"]]
        assert len(set(digests)) == 1, (
            f"All entries must share the same digest, got: {digests}"
        )
        assert digests[0] == trace["digest"]

    def test_audit_trace_verdict_review_id_matches_pipeline(self, clean_artifact):
        """Verdict review_id matches the pipeline's review_id."""
        trace = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert trace["verdict"]["review_id"] == FIXTURE_RID_ACCEPT
        assert trace["review_id"] == FIXTURE_RID_ACCEPT

    def test_audit_trace_stages_attempted_matches_trace_length(self, clean_artifact):
        """stages_attempted count matches the number of trace entries."""
        trace = emit_audit_trace(
            artifact=clean_artifact,
            review_id=FIXTURE_RID_ACCEPT,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            reviewed_artifact_ref="urn:ortus:artifact:mvp:clean:001",
            require_policy_context=True,
            require_evidence_refs=True,
        )
        assert trace["stage_count"] == len(trace["stages"])
        assert trace["stage_count"] == len(trace["trace_entries"])

    def test_audit_trace_reject_path_stages_attempted_correct(self, pii_artifact):
        """PolicyViolation path: stages_attempted reflects stages that actually ran."""
        trace = emit_audit_trace(
            artifact=pii_artifact,
            review_id=FIXTURE_RID_POL003,
            emitted_at=FIXTURE_TS,
            policy_context=POLICY_INTERNAL,
            require_policy_context=False,
            require_evidence_refs=False,
        )
        # policy_evaluation ran, provenance and verdict did not
        assert trace["stage_count"] < len(STAGE_ORDER)
        stages_in_entries = {e["stage"] for e in trace["trace_entries"]}
        assert "policy_evaluation" in stages_in_entries
        assert "provenance_synthesis" not in stages_in_entries
        assert "verdict_emission" not in stages_in_entries
