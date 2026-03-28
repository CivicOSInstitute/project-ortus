"""Targeted H1 integration checks for end-to-end DRK pipeline replay determinism."""

from audit_trace import emit_audit_trace, validate_audit_trace_artifact
from drk_pipeline import DRKPipeline


def _known_good_artifact() -> dict:
    return {
        "review_id": "rev_h1_known_good_001",
        "status": "accept",
        "reason_codes": ["UNK001"],
        "emitted_at": "2026-03-26T12:00:00Z",
    }


def _known_good_policy_context() -> dict:
    return {
        "required_classification": "internal",
        "retention_ttl_days": 365,
    }


def test_h1_drk_pipeline_e2e_replay_deterministic_and_audit_complete():
    artifact = _known_good_artifact()
    review_id = "rev_h1_known_good_001"
    emitted_at = "2026-03-26T12:00:00Z"
    policy_context = _known_good_policy_context()

    p1 = DRKPipeline(
        artifact=artifact,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context=policy_context,
    )
    p2 = DRKPipeline(
        artifact=artifact,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context=policy_context,
    )

    r1 = p1.run()
    r2 = p2.run()

    assert r1["verdict"] == r2["verdict"]
    assert p1.replay(p2) is True

    a1 = emit_audit_trace(
        artifact=artifact,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context=policy_context,
    )
    a2 = emit_audit_trace(
        artifact=artifact,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context=policy_context,
    )

    assert a1["verdict"] == r1["verdict"]
    assert a1["audit_artifact_digest"] == a2["audit_artifact_digest"]
    assert a1["trace_entries"] == a2["trace_entries"]

    expected_stages = [
        "ingress_canonicalization",
        "contract_evaluation",
        "quality_evaluation",
        "policy_evaluation",
        "provenance_synthesis",
        "verdict_emission",
    ]
    assert a1["stages"] == expected_stages
    assert a1["stage_count"] == len(expected_stages)

    validation = validate_audit_trace_artifact(a1)
    assert validation["valid"] is True
