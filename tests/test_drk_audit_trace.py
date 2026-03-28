"""
Tests for A4 — DRK Audit Trace Artifact.

Run with:  pytest tests/test_drk_audit_trace.py -v

Covers:
  - emit_audit_trace produces well-formed artifact with all required fields
  - review_id and digest linkage integrity across all trace entries
  - Stage outcomes with reason codes present per entry
  - Full-pipeline success case
  - Fail-safe rejection case (GVN001/GVN003)
  - Policy violation case (verdict captured even when exception raised)
  - Schema validation passes
  - Determinism: same inputs → same audit_artifact_digest
  - validate_audit_trace_artifact catches linkage breakage
"""

import builtins
import json
import pytest

from audit_trace import (
    _canonical_json,
    _fingerprint,
    _normalize_trace_entry,
    _unknown_stage_non_ascii_diagnostic_suffixes,
    emit_audit_trace,
    validate_audit_trace_artifact,
)
from drk_pipeline import FailSafeRejection, PolicyViolation


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def clean_artifact():
    """Minimal artifact that passes all pipeline stages."""
    return {
        "review_id": "rev_clean_001",
        "status": "accept",
        "reason_codes": ["UNK001"],
        "emitted_at": "2026-03-26T12:00:00Z",
    }


@pytest.fixture
def pii_artifact():
    """Artifact containing PII (triggers PolicyViolation)."""
    return {
        "title": "Test with PII",
        "contact": "John Doe, SSN: 123-45-6789",
        "email": "test@example.com",
    }


@pytest.fixture
def placeholder_artifact():
    """Artifact containing placeholder text (triggers quality warn)."""
    return {
        "title": "[TODO: Fill in title]",
        "body": "Lorem ipsum",
    }


# ---------------------------------------------------------------------------
# Test: Artifact Structure
# ---------------------------------------------------------------------------

class TestAuditTraceStructure:
    def test_artifact_has_all_required_top_level_fields(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_struct_01")
        assert "review_id" in artifact
        assert "digest" in artifact
        assert "trace_entries" in artifact
        assert "verdict" in artifact
        assert "stages" in artifact
        assert "stage_count" in artifact
        assert "emitted_at" in artifact
        assert "audit_artifact_digest" in artifact

    def test_audit_artifact_digest_is_sha256_hex(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_sha_01")
        digest = artifact["audit_artifact_digest"]
        assert len(digest) == 64
        assert all(c in "0123456789abcdef" for c in digest)

    def test_trace_entries_ordered_by_stage_order(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_order_01")
        stages_in_entries = [e["stage"] for e in artifact["trace_entries"]]
        assert stages_in_entries == artifact["stages"]

    def test_stage_count_matches_trace_entries_length(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_count_01")
        assert artifact["stage_count"] == len(artifact["trace_entries"])
        assert artifact["stage_count"] == len(artifact["stages"])


# ---------------------------------------------------------------------------
# Test: Linkage Integrity — review_id
# ---------------------------------------------------------------------------

class TestAuditTraceReviewIdLinkage:
    def test_all_trace_entries_share_artifact_review_id(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_link_ri_01")
        review_id = artifact["review_id"]
        for entry in artifact["trace_entries"]:
            assert entry["review_id"] == review_id, (
                f"Stage {entry['stage']!r} has review_id {entry['review_id']!r} "
                f"≠ artifact review_id {review_id!r}"
            )

    def test_verdict_review_id_matches_artifact_review_id(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_link_v_01")
        assert artifact["verdict"]["review_id"] == artifact["review_id"]

    def test_different_review_id_produces_different_digest(self, clean_artifact):
        a1 = emit_audit_trace(artifact=clean_artifact, review_id="rev_a")
        a2 = emit_audit_trace(artifact=clean_artifact, review_id="rev_b")
        assert a1["review_id"] != a2["review_id"]
        # Ingress digest differs because review_id is part of canonical input
        assert a1["digest"] != a2["digest"]


# ---------------------------------------------------------------------------
# Test: Linkage Integrity — digest
# ---------------------------------------------------------------------------

class TestAuditTraceDigestLinkage:
    def test_all_trace_entries_share_artifact_digest(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_link_dg_01")
        digest = artifact["digest"]
        for entry in artifact["trace_entries"]:
            assert entry["digest"] == digest, (
                f"Stage {entry['stage']!r} has digest {entry['digest']!r} "
                f"≠ artifact digest {digest!r}"
            )

    def test_digest_links_to_ingress_fingerprint(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_fp_01")
        ingress_entry = next(
            e for e in artifact["trace_entries"]
            if e["stage"] == "ingress_canonicalization"
        )
        assert ingress_entry["digest"] == artifact["digest"]

    def test_ingress_digest_is_deterministic(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        a1 = emit_audit_trace(artifact=clean_artifact, review_id="rev_det", emitted_at=ts)
        a2 = emit_audit_trace(artifact=clean_artifact, review_id="rev_det", emitted_at=ts)
        assert a1["digest"] == a2["digest"]


# ---------------------------------------------------------------------------
# Test: Reason Codes in Trace Entries
# ---------------------------------------------------------------------------

class TestAuditTraceReasonCodes:
    def test_clean_artifact_no_reason_codes_in_ingress(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_rc_01")
        ingress = next(e for e in artifact["trace_entries"] if e["stage"] == "ingress_canonicalization")
        assert ingress["reason_codes"] == []

    def test_contract_pass_no_reason_codes(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_rc_02")
        contract = next(e for e in artifact["trace_entries"] if e["stage"] == "contract_evaluation")
        assert contract["reason_codes"] == []

    def test_quality_warn_includes_qlty_codes(self, placeholder_artifact):
        artifact = emit_audit_trace(artifact=placeholder_artifact, review_id="rev_rc_03")
        quality = next(e for e in artifact["trace_entries"] if e["stage"] == "quality_evaluation")
        assert quality["result"] == "warn"
        assert len(quality["reason_codes"]) >= 1
        assert quality["reason_codes"][0] in ("QLT002", "QLT001")

    def test_verdict_entry_includes_reason_codes(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_rc_04")
        verdict_entry = next(e for e in artifact["trace_entries"] if e["stage"] == "verdict_emission")
        assert "reason_codes" in verdict_entry
        assert isinstance(verdict_entry["reason_codes"], list)
        if verdict_entry.get("result") == "accept":
            assert verdict_entry["reason_codes"] == []
        else:
            assert len(verdict_entry["reason_codes"]) >= 1

    def test_provenance_entry_has_no_reason_codes(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_rc_05")
        prov = next(e for e in artifact["trace_entries"] if e["stage"] == "provenance_synthesis")
        assert prov["reason_codes"] == []


# ---------------------------------------------------------------------------
# Test: Full-Pipeline Success Case
# ---------------------------------------------------------------------------

class TestAuditTraceFullPipelineSuccess:
    def test_accept_verdict_status(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_acc_01")
        assert artifact["verdict"]["status"] == "accept"

    def test_all_6_stages_present(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_all6_01")
        expected_stages = [
            "ingress_canonicalization",
            "contract_evaluation",
            "quality_evaluation",
            "policy_evaluation",
            "provenance_synthesis",
            "verdict_emission",
        ]
        assert artifact["stages"] == expected_stages
        assert artifact["stage_count"] == 6

    def test_verdict_severity_info_for_clean_run(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_sv_01")
        assert artifact["verdict"]["severity"] == "info"


# ---------------------------------------------------------------------------
# Test: Fail-Safe Rejection Case
# ---------------------------------------------------------------------------

class TestAuditTraceFailSafeRejection:
    def test_require_policy_context_true_without_context_raises_and_captures(
        self, clean_artifact
    ):
        """
        When require_policy_context=True but no policy_context supplied:
        - FailSafeRejection is raised by the pipeline
        - emit_audit_trace catches it and returns an artifact
        - verdict status is 'reject' with GVN001 reason code
        - trace captures stages that ran before the exception
        """
        artifact = emit_audit_trace(
            artifact=clean_artifact,
            review_id="rev_failsafe_01",
            require_policy_context=True,
        )
        assert artifact["verdict"]["status"] == "reject"
        assert "GVN001" in artifact["verdict"]["reason_codes"]
        # Stages before fail-safe point should be in trace
        stage_names = [e["stage"] for e in artifact["trace_entries"]]
        assert "ingress_canonicalization" in stage_names
        assert "contract_evaluation" in stage_names
        assert "quality_evaluation" in stage_names

    def test_failsafe_trace_includes_fail_safe_rejected_entry(self, clean_artifact):
        artifact = emit_audit_trace(
            artifact=clean_artifact,
            review_id="rev_failsafe_trace_01",
            require_policy_context=True,
        )
        policy_entries = [
            e for e in artifact["trace_entries"]
            if e["stage"] == "policy_evaluation"
        ]
        assert len(policy_entries) >= 1
        policy_entry = policy_entries[-1]
        assert policy_entry.get("fail_safe_rejected") is True
        assert "GVN001" in policy_entry.get("reason_codes", [])

    def test_fail_safe_reasons_surface_in_artifact(self, clean_artifact):
        artifact = emit_audit_trace(
            artifact=clean_artifact,
            review_id="rev_failsafe_reasons_01",
            require_policy_context=True,
        )
        assert "fail_safe_reasons" in artifact
        assert any(r["code"] == "GVN001" for r in artifact["fail_safe_reasons"])

    def test_evidence_failsafe_captured_in_audit_trace(self, clean_artifact):
        """require_evidence_refs=True without ref → GVN003 in verdict."""
        artifact = emit_audit_trace(
            artifact=clean_artifact,
            review_id="rev_ev_failsafe_01",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert artifact["verdict"]["status"] == "reject"
        assert "GVN003" in artifact["verdict"]["reason_codes"]
        assert "fail_safe_reasons" in artifact
        assert any(r["code"] == "GVN003" for r in artifact["fail_safe_reasons"])

    def test_failsafe_evidence_trace_entry_has_gvn003(self, clean_artifact):
        artifact = emit_audit_trace(
            artifact=clean_artifact,
            review_id="rev_ev_trace_01",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=True,
        )
        verdict_entry = next(
            e for e in artifact["trace_entries"]
            if e["stage"] == "verdict_emission"
        )
        assert "GVN003" in verdict_entry["reason_codes"]


# ---------------------------------------------------------------------------
# Test: Policy Violation Case
# ---------------------------------------------------------------------------

class TestAuditTracePolicyViolation:
    def test_pii_triggers_policy_violation_and_audit_trace(
        self, pii_artifact
    ):
        """PII artifact raises PolicyViolation; audit artifact still produced."""
        artifact = emit_audit_trace(
            artifact=pii_artifact,
            review_id="rev_pii_audit_01",
        )
        assert artifact["verdict"]["status"] == "reject"
        assert "POL003" in artifact["verdict"]["reason_codes"]

    def test_policy_violation_trace_has_violations_payload(
        self, pii_artifact
    ):
        artifact = emit_audit_trace(
            artifact=pii_artifact,
            review_id="rev_pii_trace_01",
        )
        policy_entry = next(
            e for e in artifact["trace_entries"]
            if e["stage"] == "policy_evaluation"
        )
        assert "violations" in policy_entry
        assert len(policy_entry["violations"]) >= 1
        assert policy_entry["violations"][0]["code"] == "POL003"

    def test_verdict_category_policy_violation(self, pii_artifact):
        artifact = emit_audit_trace(
            artifact=pii_artifact,
            review_id="rev_pii_cat_01",
        )
        assert artifact["verdict"]["category"] == "policy_violation"


# ---------------------------------------------------------------------------
# Test: Determinism
# ---------------------------------------------------------------------------

class TestAuditTraceDeterminism:
    def test_identical_inputs_produce_identical_audit_artifact_digest(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        a1 = emit_audit_trace(artifact=clean_artifact, review_id="rev_det_a", emitted_at=ts)
        a2 = emit_audit_trace(artifact=clean_artifact, review_id="rev_det_a", emitted_at=ts)
        assert a1["audit_artifact_digest"] == a2["audit_artifact_digest"]
        assert a1["digest"] == a2["digest"]

    def test_artifact_serialization_is_deterministic(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        a1 = emit_audit_trace(artifact=clean_artifact, review_id="rev_ser_01", emitted_at=ts)
        a2 = emit_audit_trace(artifact=clean_artifact, review_id="rev_ser_01", emitted_at=ts)
        s1 = _canonical_json(a1)
        s2 = _canonical_json(a2)
        assert s1 == s2
        # Re-parse and verify equality
        assert json.loads(s1) == json.loads(s2)

    def test_fingerprint_changes_with_artifact_change(self, clean_artifact):
        ts = "2026-03-26T12:00:00Z"
        a1 = emit_audit_trace(artifact=clean_artifact, review_id="rev_chg_01", emitted_at=ts)
        modified = dict(clean_artifact)
        modified["title"] = "Modified Title"
        a2 = emit_audit_trace(artifact=modified, review_id="rev_chg_01", emitted_at=ts)
        assert a1["digest"] != a2["digest"]

    def test_audit_artifact_digest_reflects_content(self, clean_artifact):
        """audit_artifact_digest must change when trace content changes (proves it is not static)."""
        ts = "2026-03-26T12:00:00Z"
        a1 = emit_audit_trace(artifact=clean_artifact, review_id="rev_aad_01", emitted_at=ts)
        modified = dict(clean_artifact)
        modified["extra_field"] = "canary"
        a2 = emit_audit_trace(artifact=modified, review_id="rev_aad_01", emitted_at=ts)
        assert a1["audit_artifact_digest"] != a2["audit_artifact_digest"]


# ---------------------------------------------------------------------------
# Test: Schema Validation
# ---------------------------------------------------------------------------

class TestAuditTraceSchemaValidation:
    def test_validate_clean_artifact_passes(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_01")
        result = validate_audit_trace_artifact(artifact)
        assert result["valid"] is True

    def test_validate_pii_artifact_passes(self, pii_artifact):
        artifact = emit_audit_trace(artifact=pii_artifact, review_id="rev_val_pii_01")
        result = validate_audit_trace_artifact(artifact)
        assert result["valid"] is True

    def test_validate_placeholder_artifact_passes(self, placeholder_artifact):
        artifact = emit_audit_trace(artifact=placeholder_artifact, review_id="rev_val_ph_01")
        result = validate_audit_trace_artifact(artifact)
        assert result["valid"] is True

    def test_validate_catches_mismatched_review_id_in_entry(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_ri_01")
        # Corrupt one trace entry's review_id
        artifact["trace_entries"][0]["review_id"] = "rev_tampered"
        with pytest.raises(ValueError, match="review_id"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_mismatched_digest_in_entry(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_dg_01")
        # Corrupt one trace entry's digest
        artifact["trace_entries"][0]["digest"] = "tampered_digest_value"
        with pytest.raises(ValueError, match="digest"):
            validate_audit_trace_artifact(artifact)

    def test_validate_rejects_missing_required_field(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_req_01")
        del artifact["stage_count"]
        with pytest.raises(ValueError, match="stage_count"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_stage_count_mismatch(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_stage_count_01")
        artifact["stage_count"] = artifact["stage_count"] + 1
        with pytest.raises(ValueError, match="stage_count"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_stages_list_mismatch(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_stages_01")
        artifact["stages"] = list(reversed(artifact["stages"]))
        with pytest.raises(ValueError, match="stages"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_tampered_audit_artifact_digest(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_aad_01")
        artifact["audit_artifact_digest"] = "0" * 64
        with pytest.raises(ValueError, match="audit_artifact_digest mismatch"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_verdict_review_id_mismatch(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_vrid_01")
        artifact["verdict"]["review_id"] = "rev_tampered"
        with pytest.raises(ValueError, match="Verdict review_id"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_verdict_emitted_at_mismatch(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_vts_01")
        artifact["verdict"]["emitted_at"] = "2027-01-01T00:00:00Z"
        with pytest.raises(ValueError, match="Verdict emitted_at"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_content_tamper_without_digest_refresh(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_aad_02")
        artifact["verdict"]["severity"] = "major"
        with pytest.raises(ValueError, match="audit_artifact_digest mismatch"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_verdict_parity_mismatch_even_with_digest_refresh(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_vparity_01")
        verdict_entry = next(
            e for e in artifact["trace_entries"]
            if e["stage"] == "verdict_emission"
        )
        verdict_entry["verdict"] = dict(verdict_entry["verdict"])
        verdict_entry["verdict"]["status"] = "reject"

        # Recompute digest so this is a pure seam-parity tamper, not digest tamper.
        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        with pytest.raises(ValueError, match="Verdict parity mismatch"):
            validate_audit_trace_artifact(artifact)

    def test_validate_catches_duplicate_stage_entries_even_with_digest_refresh(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_dup_stage_01")
        artifact["trace_entries"].append(dict(artifact["trace_entries"][0]))
        artifact["stages"].append(artifact["stages"][0])
        artifact["stage_count"] = len(artifact["trace_entries"])

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        with pytest.raises(ValueError, match="Duplicate stage entries") as excinfo:
            validate_audit_trace_artifact(artifact)

        assert "ingress_canonicalization" in str(excinfo.value)

    def test_validate_catches_order_stage_linkage_mismatch_even_with_digest_refresh(self, clean_artifact):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_order_stage_01")
        artifact["trace_entries"][0]["_order"] = artifact["trace_entries"][1]["_order"]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        with pytest.raises(ValueError, match="Duplicate _order values") as excinfo:
            validate_audit_trace_artifact(artifact)

        assert "[1]" in str(excinfo.value)

    def test_validate_fallback_without_jsonschema_still_runs_structural_guards(self, clean_artifact, monkeypatch):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_01")
        artifact["stage_count"] += 1

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match="stage_count"):
            validate_audit_trace_artifact(artifact)

    def test_validate_fallback_without_jsonschema_catches_missing_required_field(self, clean_artifact, monkeypatch):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_02")
        del artifact["stages"]

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match="missing required field"):
            validate_audit_trace_artifact(artifact)

    def test_validate_fallback_without_jsonschema_rejects_noncanonical_stage_sequence(
        self, clean_artifact, monkeypatch
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_03")

        # Swap two entries while preserving per-entry _order values and digest,
        # simulating semantic tamper that should be rejected by fallback guards.
        artifact["trace_entries"][0], artifact["trace_entries"][1] = (
            artifact["trace_entries"][1],
            artifact["trace_entries"][0],
        )
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match="canonical prefix") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert "first mismatch at index 0" in msg
        assert "expected 'ingress_canonicalization'" in msg
        assert "got 'contract_evaluation'" in msg

    def test_validate_fallback_without_jsonschema_rejects_unknown_stage_with_clear_diagnostic(
        self, clean_artifact, monkeypatch
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_04")
        artifact["trace_entries"][2]["stage"] = "quality_eval_typo"
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match=r"Unknown stage name\(s\)") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert "trace_entries[2]='quality_eval_typo'" in msg
        assert "nearest canonical: 'quality_evaluation'" in msg
        assert "allowed stages" in msg

    def test_validate_fallback_without_jsonschema_unknown_stage_reports_normalized_canonical_hint(
        self, clean_artifact, monkeypatch
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_04b")
        artifact["trace_entries"][2]["stage"] = " Quality_Evaluation "
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match=r"Unknown stage name\(s\)") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert "trace_entries[2]=' Quality_Evaluation '" in msg
        assert "normalized canonical: 'quality_evaluation'" in msg
        assert "allowed stages" in msg

    @pytest.mark.parametrize(
        "variant",
        [
            "quality-evaluation",
            "quality evaluation",
            "quality.evaluation",
            "quality/evaluation",
            "quality:evaluation",
            "quálity—evaluation",
        ],
    )
    def test_validate_fallback_without_jsonschema_unknown_stage_separator_variants_report_normalized_canonical_hint(
        self, clean_artifact, monkeypatch, variant
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_04c")
        artifact["trace_entries"][2]["stage"] = variant
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match=r"Unknown stage name\(s\)") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert f"trace_entries[2]={variant!r}" in msg
        assert "normalized canonical: 'quality_evaluation'" in msg
        assert "allowed stages" in msg

    def test_validate_fallback_without_jsonschema_unknown_stage_mixed_script_reports_confusable_hint(
        self, clean_artifact, monkeypatch
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_04cs")
        artifact["trace_entries"][2]["stage"] = "quаlity_evaluation"  # Cyrillic small a (U+0430)
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match=r"Unknown stage name\(s\)") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert "trace_entries[2]='quаlity_evaluation'" in msg
        assert "non_ascii_alpha_codepoints=['U+0430:CYRILLIC SMALL LETTER A']" in msg
        assert "mixed-script token=['CYRILLIC', 'LATIN']" in msg
        assert "potential confusable-script hint" in msg
        assert "allowed stages" in msg

    def test_validate_fallback_without_jsonschema_unknown_stage_single_non_ascii_omits_redundant_count_diagnostic(
        self, clean_artifact, monkeypatch
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_04cs1")
        artifact["trace_entries"][2]["stage"] = "quаlity_evaluation"  # One Cyrillic small a (U+0430)
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match=r"Unknown stage name\(s\)") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert "trace_entries[2]='quаlity_evaluation'" in msg
        assert "non_ascii_alpha_codepoints=['U+0430:CYRILLIC SMALL LETTER A']" in msg
        assert "non_ascii_alpha_codepoint_counts=" not in msg

    def test_validate_fallback_without_jsonschema_unknown_stage_mixed_script_reports_deduped_non_ascii_codepoints(
        self, clean_artifact, monkeypatch
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_04cs2")
        artifact["trace_entries"][2]["stage"] = "quаlity_evaluаtion"  # Two Cyrillic small a (U+0430)
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match=r"Unknown stage name\(s\)") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert "trace_entries[2]='quаlity_evaluаtion'" in msg
        assert "non_ascii_alpha_codepoints=['U+0430:CYRILLIC SMALL LETTER A']" in msg
        assert "non_ascii_alpha_codepoint_counts=['U+0430:CYRILLIC SMALL LETTER A x2']" in msg

    def test_validate_fallback_without_jsonschema_unknown_stage_non_latin_reports_empty_normalization_diagnostic(
        self, clean_artifact, monkeypatch
    ):
        artifact = emit_audit_trace(artifact=clean_artifact, review_id="rev_val_nojs_04d")
        artifact["trace_entries"][2]["stage"] = "качество"
        artifact["stages"] = [e["stage"] for e in artifact["trace_entries"]]

        artifact_without_digest = dict(artifact)
        artifact_without_digest.pop("audit_artifact_digest", None)
        artifact["audit_artifact_digest"] = _fingerprint(artifact_without_digest)

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "jsonschema":
                raise ImportError("jsonschema not available")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(ValueError, match=r"Unknown stage name\(s\)") as excinfo:
            validate_audit_trace_artifact(artifact)

        msg = str(excinfo.value)
        assert "trace_entries[2]='качество'" in msg
        assert "normalization collapsed to empty token" in msg
        assert "allowed stages" in msg


class TestUnknownStageDiagnosticHelpers:
    def test_unknown_stage_non_ascii_suffixes_omit_redundant_count_when_single(self):
        suffixes = _unknown_stage_non_ascii_diagnostic_suffixes("quаlity_evaluation")

        assert suffixes == [
            " (diagnostic: non_ascii_alpha_codepoints=['U+0430:CYRILLIC SMALL LETTER A'])"
        ]

    def test_unknown_stage_non_ascii_suffixes_include_count_when_repeated(self):
        suffixes = _unknown_stage_non_ascii_diagnostic_suffixes("quаlity_evaluаtion")

        assert suffixes == [
            " (diagnostic: non_ascii_alpha_codepoints=['U+0430:CYRILLIC SMALL LETTER A'])",
            " (diagnostic: non_ascii_alpha_codepoint_counts=['U+0430:CYRILLIC SMALL LETTER A x2'])",
        ]


# ---------------------------------------------------------------------------
# Test: reviewed_artifact_ref linkage
# ---------------------------------------------------------------------------

class TestAuditTraceArtifactRef:
    def test_reviewed_artifact_ref_passes_through_to_verdict(self, clean_artifact):
        artifact = emit_audit_trace(
            artifact=clean_artifact,
            review_id="rev_ref_01",
            reviewed_artifact_ref="artifacts/my-doc-v2.json",
            policy_context={},
            require_policy_context=False,
        )
        assert artifact["verdict"]["status"] == "accept"
        assert artifact["verdict"].get("reviewed_artifact_ref") == "artifacts/my-doc-v2.json"

    def test_evidence_failsafe_when_ref_absent(self, clean_artifact):
        """Without reviewed_artifact_ref and require_evidence_refs=True → reject."""
        artifact = emit_audit_trace(
            artifact=clean_artifact,
            review_id="rev_ref_02",
            policy_context={},
            require_policy_context=False,
            require_evidence_refs=True,
        )
        assert artifact["verdict"]["status"] == "reject"
        assert "GVN003" in artifact["verdict"]["reason_codes"]
