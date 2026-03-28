"""
F1 — End-to-End Deterministic Replay Test Suite.

Scope: prove that identical (artifact, policy_context, schema_set,
require_policy_context, require_evidence_refs) yields equivalent verdict
and evidence hash set across two independent pipeline runs.

Run:
  pytest tests/test_f1_replay.py -v

Run with nsf preflight:
  python3 automation/nsf_preflight.py --strict && pytest tests/test_f1_replay.py -v
"""

import hashlib
import json

import pytest

from drk_pipeline import DRKPipeline, STAGE_ORDER


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sha256(d: dict) -> str:
    """Deterministic JSON → SHA-256 hex."""
    return hashlib.sha256(
        json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _evidence_hashes(result: dict) -> dict[str, str]:
    """
    Extract the stable evidence hash set from a pipeline result.

    Hashes captured:
      - ingress_fingerprint  (canonical input digest)
      - chain_digest          (hash chain)
      - verdict_digest        (SHA-256 of verdict body)
    """
    verdict = result["verdict"]
    # Strip ephemeral fields before hashing
    verdict_stable = {k: verdict[k] for k in verdict if k not in ("emitted_at",)}
    provenance = next(
        (t["provenance"] for t in result["trace"] if t["stage"] == "provenance_synthesis"),
        {},
    )
    ingress = result["trace"][0]
    return {
        "ingress_fingerprint": ingress.get("fingerprint", ""),
        "chain_digest": provenance.get("chain_digest", ""),
        "verdict_digest": _sha256(verdict_stable),
    }


def _run_replay(artifact: dict, review_id: str, emitted_at: str, **kwargs) -> dict:
    """Convenience wrapper — runs pipeline and returns result."""
    p = DRKPipeline(
        artifact=artifact,
        review_id=review_id,
        emitted_at=emitted_at,
        **kwargs,
    )
    return p.run()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

BASELINE_ARTIFACT = {
    "review_id": "rev_f1_baseline_001",
    "status": "accept",
    "reason_codes": ["UNK001"],
    "emitted_at": "2026-03-26T12:00:00Z",
}

BASELINE_EMITTED_AT = "2026-03-26T12:00:00Z"
BASELINE_REVIEW_ID = "rev_f1_baseline_001"
BASELINE_POLICY_CONTEXT = {"retention_ttl_days": 365}


# ---------------------------------------------------------------------------
# F1.1: Identical inputs → identical verdict
# ---------------------------------------------------------------------------

class TestF1IdenticalInputs:
    """Core determinism claim: identical inputs across two runs yield identical outputs."""

    def test_identical_run_yields_identical_verdict(self):
        """Two pipelines with identical inputs → identical verdict status and reason_codes."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        assert r1["verdict"]["status"] == r2["verdict"]["status"]
        assert r1["verdict"]["reason_codes"] == r2["verdict"]["reason_codes"]
        assert r1["verdict"]["severity"] == r2["verdict"]["severity"]
        assert r1["verdict"]["category"] == r2["verdict"]["category"]

    def test_identical_run_yields_identical_evidence_hash_set(self):
        """Two pipelines with identical inputs → identical ingress, chain, and verdict hashes."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        h1 = _evidence_hashes(r1)
        h2 = _evidence_hashes(r2)
        assert h1 == h2, (
            f"Evidence hash mismatch:\n"
            f"  run-1: {json.dumps(h1, indent=2)}\n"
            f"  run-2: {json.dumps(h2, indent=2)}"
        )

    def test_replay_method_returns_true_for_equivalent_runs(self):
        """DRKPipeline.replay() returns True when two runs are equivalent."""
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
        p1.run()
        p2.run()
        assert p1.replay(p2) is True

    def test_ingress_fingerprint_stable_across_runs(self):
        """Ingress fingerprint (canonical input digest) is identical across two runs."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        fp1 = r1["trace"][0]["fingerprint"]
        fp2 = r2["trace"][0]["fingerprint"]
        assert fp1 == fp2

    def test_trace_length_and_stage_order_identical(self):
        """Two runs produce the same number of trace entries in the same stage order."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        assert len(r1["trace"]) == len(r2["trace"]) == len(STAGE_ORDER)
        assert [t["stage"] for t in r1["trace"]] == [t["stage"] for t in r2["trace"]]


# ---------------------------------------------------------------------------
# F1.2: Replay mismatch detection
# ---------------------------------------------------------------------------

class TestF1ReplayMismatch:
    """Prove the replay test can detect a difference when inputs diverge."""

    def test_different_review_id_detected(self):
        """Different review_id → different verdict (replay returns False)."""
        p1 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id="rev_A",
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        p2 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id="rev_B",
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        p1.run()
        p2.run()
        assert p1.replay(p2) is False

    def test_replay_detects_fail_safe_config_drift_with_same_inputs(self):
        """Same artifact/review_id but different require_evidence_refs must not replay as equivalent."""
        p1 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
            require_evidence_refs=False,
        )
        p2 = DRKPipeline(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
            require_evidence_refs=True,
        )
        r1 = p1.run()
        r2 = p2.run()

        assert r1["verdict"]["status"] != r2["verdict"]["status"]
        assert p1.replay(p2) is False

    def test_different_artifact_body_detected_in_fingerprint(self):
        """Different artifact body → different ingress fingerprint."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact={**BASELINE_ARTIFACT, "title": "Modified Title"},
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        fp1 = r1["trace"][0]["fingerprint"]
        fp2 = r2["trace"][0]["fingerprint"]
        assert fp1 != fp2

    def test_different_emitted_at_detected_in_fingerprint(self):
        """Different emitted_at (wall-clock drift stand-in) → different ingress fingerprint."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at="2026-03-26T12:00:00Z",
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at="2026-03-26T12:00:01Z",
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        fp1 = r1["trace"][0]["fingerprint"]
        fp2 = r2["trace"][0]["fingerprint"]
        assert fp1 != fp2

    def test_evidence_hash_mismatch_on_input_change(self):
        """Changed input → evidence hash set changes."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact={**BASELINE_ARTIFACT, "body": "Modified body content"},
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        h1 = _evidence_hashes(r1)
        h2 = _evidence_hashes(r2)
        assert h1 != h2

    def test_policy_context_drift_detected(self):
        """Different policy_context → detectable difference: one run passes, one raises."""
        from drk_pipeline import PolicyViolation

        # Minimal artifact — extra fields like 'classification' fail the DRK verdict schema
        # so skip_schema_check isolates the policy drift test to policy_evaluation behavior.
        artifact = {
            "title": "Release Note",
            "body": "Content",
            "_artifact_age_days": 10,
        }

        # TTL=365 → 10 < 365 → passes (retention not violated)
        p1 = DRKPipeline(
            artifact=artifact,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context={"required_classification": "internal", "retention_ttl_days": 365},
            skip_schema_check=True,
        )
        # TTL=5 → 10 > 5 → PolicyViolation raised (retention major)
        p2 = DRKPipeline(
            artifact=artifact,
            review_id=BASELINE_REVIEW_ID,
            emitted_at=BASELINE_EMITTED_AT,
            policy_context={"required_classification": "internal", "retention_ttl_days": 5},
            skip_schema_check=True,
        )
        r1 = p1.run()
        with pytest.raises(PolicyViolation) as exc:
            p2.run()
        assert exc.value.violations[0]["code"] == "POL002"
        # Drift is detected: r1 verdict=accept, p2 raises PolicyViolation
        assert r1["verdict"]["status"] == "accept"


# ---------------------------------------------------------------------------
# F1.3: Artifact with edge cases
# ---------------------------------------------------------------------------

class TestF1EdgeCases:
    """Replay holds for edge-case artifacts (empty fields, unicode, etc.)."""

    def test_unicode_artifact_replay_deterministic(self):
        """Artifact with unicode characters produces stable evidence hashes."""
        artifact = {
            "title": "Ünïcödé Tëst",
            "body": "Unicode test lock 🔒",
            "version": "1.0.0",
        }
        r1 = _run_replay(artifact=artifact, review_id="rev_unicode", emitted_at=BASELINE_EMITTED_AT)
        r2 = _run_replay(artifact=artifact, review_id="rev_unicode", emitted_at=BASELINE_EMITTED_AT)
        assert _evidence_hashes(r1) == _evidence_hashes(r2)
        assert r1["verdict"]["status"] == r2["verdict"]["status"]

    def test_empty_optional_fields_replay_deterministic(self):
        """Artifact with empty optional fields replays deterministically."""
        artifact = {
            "title": "Minimal Artifact",
        }
        r1 = _run_replay(artifact=artifact, review_id="rev_minimal", emitted_at=BASELINE_EMITTED_AT)
        r2 = _run_replay(artifact=artifact, review_id="rev_minimal", emitted_at=BASELINE_EMITTED_AT)
        assert _evidence_hashes(r1) == _evidence_hashes(r2)

    def test_numeric_values_deterministic(self):
        """Artifacts with numeric fields (int, float) replay deterministically."""
        artifact = {
            "score": 99.5,
            "count": 0,
            "threshold": -1.0,
        }
        r1 = _run_replay(artifact=artifact, review_id="rev_numeric", emitted_at=BASELINE_EMITTED_AT)
        r2 = _run_replay(artifact=artifact, review_id="rev_numeric", emitted_at=BASELINE_EMITTED_AT)
        assert _evidence_hashes(r1) == _evidence_hashes(r2)

    def test_nested_dict_replay_deterministic(self):
        """Nested dict artifacts replay deterministically (sorted key order)."""
        artifact = {
            "metadata": {"inner": {"deep": "value"}, "other": 1},
            "top": "level",
        }
        r1 = _run_replay(artifact=artifact, review_id="rev_nested", emitted_at=BASELINE_EMITTED_AT)
        r2 = _run_replay(artifact=artifact, review_id="rev_nested", emitted_at=BASELINE_EMITTED_AT)
        assert _evidence_hashes(r1) == _evidence_hashes(r2)


# ---------------------------------------------------------------------------
# F1.4: Replay artifact/report emission
# ---------------------------------------------------------------------------

class TestF1ReplayReport:
    """Emit a structured replay artifact showing hash comparison."""

    def test_replay_report_structure(self):
        """
        Produce a structured replay report dict:
          - baseline_run: review_id, status, evidence hashes
          - replay_run:   review_id, status, evidence hashes
          - match: bool
          - mismatch_detail: str or None
        """
        baseline = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id="rev_f1_report_01",
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        replay = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id="rev_f1_report_01",
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )

        h_baseline = _evidence_hashes(baseline)
        h_replay = _evidence_hashes(replay)
        match = h_baseline == h_replay

        report = {
            "test": "F1 deterministic replay",
            "baseline_run": {
                "review_id": baseline["review_id"],
                "status": baseline["verdict"]["status"],
                "reason_codes": baseline["verdict"]["reason_codes"],
                "evidence_hashes": h_baseline,
            },
            "replay_run": {
                "review_id": replay["review_id"],
                "status": replay["verdict"]["status"],
                "reason_codes": replay["verdict"]["reason_codes"],
                "evidence_hashes": h_replay,
            },
            "match": match,
            "mismatch_detail": None if match else f"hash diff: {json.dumps(h_baseline, sort_keys=True)} vs {json.dumps(h_replay, sort_keys=True)}",
        }

        assert report["match"] is True
        assert report["baseline_run"]["status"] == report["replay_run"]["status"]
        assert all(v != "" for v in report["baseline_run"]["evidence_hashes"].values())

    def test_replay_report_json_serializable(self):
        """Report dict is JSON-serializable (can be written to artifact)."""
        r1 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id="rev_json_01",
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )
        r2 = _run_replay(
            artifact=BASELINE_ARTIFACT,
            review_id="rev_json_01",
            emitted_at=BASELINE_EMITTED_AT,
            policy_context=BASELINE_POLICY_CONTEXT,
        )

        h1 = _evidence_hashes(r1)
        h2 = _evidence_hashes(r2)

        report = {
            "test": "F1 deterministic replay",
            "baseline": {"review_id": r1["review_id"], "status": r1["verdict"]["status"], "hashes": h1},
            "replay":   {"review_id": r2["review_id"], "status": r2["verdict"]["status"], "hashes": h2},
            "match": h1 == h2,
        }

        # Must not raise
        serialized = json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2)
        deserialized = json.loads(serialized)
        assert deserialized["match"] is True
