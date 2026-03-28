"""DRK pipeline + E4 gate end-to-end smoke test.

Run command:
  pytest tests/test_drk_pipeline_smoke.py -v
"""

from drk_pipeline import DRKPipeline
from e4_integration_gate import evaluate_gate_with_verdict


def test_drk_pipeline_to_e4_gate_smoke(valid_artifact):
    """Single-pass smoke: pipeline run -> gate evaluation -> audit linkage."""
    reviewed_artifact_ref = "artifacts/smoke/drk-pipeline-smoke.json"
    emitted_at = "2026-03-27T23:10:00Z"

    pipeline = DRKPipeline(
        artifact=valid_artifact,
        review_id="rev_smoke_drk_e4_001",
        emitted_at=emitted_at,
        policy_context={
            "required_classification": "internal",
            "retention_ttl_days": 365,
        },
        reviewed_artifact_ref=reviewed_artifact_ref,
        require_policy_context=True,
        require_evidence_refs=True,
    )
    pipeline_result = pipeline.run()

    verdict = pipeline_result["verdict"]
    assert verdict["status"] == "accept"
    assert verdict["review_id"] == pipeline_result["review_id"]

    gate_result = evaluate_gate_with_verdict(
        verdict=verdict,
        reviewed_artifact_ref=reviewed_artifact_ref,
        emitted_at=emitted_at,
    )

    assert gate_result.passed is True
    assert gate_result.decision == "pass"
    assert gate_result.verdict_status == "accept"
    assert gate_result.review_id == verdict["review_id"]

    audit = gate_result.audit_record
    assert audit["decision"] == "pass"
    assert audit["verdict_status"] == "accept"
    assert audit["review_id"] == verdict["review_id"]
    assert audit["reviewed_artifact_ref"] == reviewed_artifact_ref
    assert audit["reason_codes"] == verdict["reason_codes"]
    assert isinstance(audit["audit_id"], str) and audit["audit_id"]
    assert isinstance(audit["audit_record_digest"], str) and audit["audit_record_digest"]
