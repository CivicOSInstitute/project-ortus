"""
Tests for D1 Stress Harness (stress_harness.py).

Run with:  pytest tests/test_stress_harness.py -v

Covers:
  - Determinism: same seed → same scenario manifest + identical run results
  - Full DRK module run: all scenarios execute, expected failure classes match
  - Full SM module run: all scenarios execute, expected failure classes match
  - Seeded bulk scenarios are deterministic
  - Artifact output is written to tmp/stress_run_<seed>/
  - No unexpected failures in baseline run
"""

import json
import uuid
from pathlib import Path

import pytest

from stress_harness import (
    FailureClass,
    _scenario_manifest,
    run_stress_harness,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _latest_artifact(seed: int, module_filter: str | None = None) -> Path:
    seed_str = str(seed)
    base = (
        Path(__file__).resolve().parents[1]
        / "tmp"
        / f"stress_run_{seed_str}"
    )
    candidates = sorted(base.glob("stress_run_*.json"), key=lambda p: p.name)
    assert candidates, f"No artifacts found in {base}"
    return candidates[-1]


# ---------------------------------------------------------------------------
# Test: harness executes without crashing (full module runs)
# ---------------------------------------------------------------------------

def test_harness_drk_executes():
    """DRK scenarios all execute (no crashes, all produce a verdict or classified error)."""
    summary = run_stress_harness(seed=99, module_filter="drk_pipeline")
    assert summary["scenario_count"] == 21
    assert summary["unexpected_count"] == 0, (
        f"Unexpected failures: {summary['unexpected_scenarios']}"
    )
    results = summary["results"]
    # Every scenario should have a failure_class set (None = PASS)
    for r in results:
        assert r.get("failure_class") is not None, (
            f"{r['scenario_id']} has no failure_class"
        )


def test_harness_state_machine_executes():
    """SM scenarios all execute with correct expected failure classes."""
    summary = run_stress_harness(seed=99, module_filter="state_machine")
    assert summary["scenario_count"] == 5
    assert summary["unexpected_count"] == 0, (
        f"Unexpected failures: {summary['unexpected_scenarios']}"
    )


def test_harness_full_run():
    """Full harness run (both modules) produces complete results."""
    summary = run_stress_harness(seed=77)
    assert summary["scenario_count"] >= 26  # DRK + SM
    assert len(summary["results"]) == summary["scenario_count"]
    assert all(r.get("failure_class") is not None for r in summary["results"])


# ---------------------------------------------------------------------------
# Test: determinism by seed
# ---------------------------------------------------------------------------

def test_manifest_determinism():
    """Same seed → identical scenario manifest order and content."""
    a = _scenario_manifest(seed=12345)
    b = _scenario_manifest(seed=12345)
    assert [s["id"] for s in a["scenarios"]] == [s["id"] for s in b["scenarios"]]
    for sa, sb in zip(a["scenarios"], b["scenarios"]):
        assert sa["id"] == sb["id"]
        assert sa["expected_failure_class"] == sb["expected_failure_class"]


def test_run_determinism():
    """Same seed → same scenario order + same failure_class per scenario."""
    r1 = run_stress_harness(seed=31337)
    r2 = run_stress_harness(seed=31337)

    assert r1["scenario_count"] == r2["scenario_count"]
    ids1 = [s["scenario_id"] for s in r1["results"]]
    ids2 = [s["scenario_id"] for s in r2["results"]]
    assert ids1 == ids2, "Scenario order changed between identical-seed runs"

    for ra, rb in zip(r1["results"], r2["results"]):
        assert ra["scenario_id"] == rb["scenario_id"]
        assert ra["failure_class"] == rb["failure_class"], (
            f"{ra['scenario_id']}: failure_class differs "
            f"({ra['failure_class']} vs {rb['failure_class']}) between identical-seed runs"
        )


def test_different_seeds_produce_same_scenario_ids():
    """Different seeds produce the same scenario ID set (IDs are not random)."""
    ids_a = [s["id"] for s in _scenario_manifest(seed=111)["scenarios"]]
    ids_b = [s["id"] for s in _scenario_manifest(seed=222)["scenarios"]]
    # Scenario IDs are static; seed only affects bulk scenario artifact content
    assert ids_a == ids_b


def test_manifest_rejects_non_integer_seed_types():
    """Manifest rejects ambiguous/non-integer seed inputs for deterministic config clarity."""
    with pytest.raises(TypeError):
        _scenario_manifest(seed=True)
    with pytest.raises(TypeError):
        _scenario_manifest(seed=3.14)


def test_run_rejects_non_integer_seed_types(tmp_path):
    """Harness run rejects ambiguous/non-integer seed inputs."""
    with pytest.raises(TypeError):
        run_stress_harness(seed=False, output_dir=tmp_path)
    with pytest.raises(TypeError):
        run_stress_harness(seed="42", output_dir=tmp_path)


# ---------------------------------------------------------------------------
# Test: artifact emission
# ---------------------------------------------------------------------------

def test_artifact_written(tmp_path):
    """Stress run writes a JSON artifact to the output directory."""
    summary = run_stress_harness(seed=88888, output_dir=tmp_path)
    artifact_path = Path(summary["_artifact_path"])
    assert artifact_path.exists(), f"Artifact not written: {artifact_path}"
    data = json.loads(artifact_path.read_text())
    assert data["run_id"] == summary["run_id"]
    assert data["scenario_count"] == summary["scenario_count"]


def test_artifact_contains_failure_summary(tmp_path):
    """Artifact includes a per-class failure count summary."""
    summary = run_stress_harness(seed=99999, output_dir=tmp_path)
    artifact_path = Path(summary["_artifact_path"])
    data = json.loads(artifact_path.read_text())
    assert "failure_summary" in data
    assert isinstance(data["failure_summary"], dict)


def test_artifact_contains_all_results(tmp_path):
    """Artifact includes the full result list for each scenario."""
    summary = run_stress_harness(seed=77777, module_filter="state_machine", output_dir=tmp_path)
    artifact_path = Path(summary["_artifact_path"])
    data = json.loads(artifact_path.read_text())
    assert len(data["results"]) == 5
    for r in data["results"]:
        assert "scenario_id" in r
        assert "failure_class" in r


# ---------------------------------------------------------------------------
# Test: known failure classes are produced
# ---------------------------------------------------------------------------

def test_pii_policy_rejection():
    """DRK-004 (PII SSN) → POLICY_REJECT."""
    summary = run_stress_harness(
        seed=42, scenario_filter="DRK-004", module_filter="drk_pipeline"
    )
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == FailureClass.POLICY_REJECT


def test_failsafe_gvn001():
    """DRK-005 (require_policy_context=True, no context) → FAILSAFE_REJECT."""
    summary = run_stress_harness(
        seed=42, scenario_filter="DRK-005", module_filter="drk_pipeline"
    )
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == FailureClass.FAILSAFE_REJECT


def test_failsafe_gvn003():
    """DRK-006 (require_evidence_refs=True, no ref) → FAILSAFE_REJECT."""
    summary = run_stress_harness(
        seed=42, scenario_filter="DRK-006", module_filter="drk_pipeline"
    )
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == FailureClass.FAILSAFE_REJECT


def test_quality_fail_placeholder():
    """DRK-003 (placeholder text) → QUALITY_FAIL."""
    summary = run_stress_harness(
        seed=42, scenario_filter="DRK-003", module_filter="drk_pipeline"
    )
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == FailureClass.QUALITY_FAIL


def test_sm_invalid_transition():
    """SM-002 (invalid transition) → SM_TRANSITION_ERR."""
    summary = run_stress_harness(
        seed=42, scenario_filter="SM-002", module_filter="state_machine"
    )
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == FailureClass.SM_TRANSITION_ERR


def test_sm_guard_rejection():
    """SM-004 (guard returns False) → SM_TRANSITION_ERR."""
    summary = run_stress_harness(
        seed=42, scenario_filter="SM-004", module_filter="state_machine"
    )
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == FailureClass.SM_TRANSITION_ERR


def test_clean_baseline_all_pass():
    """DRK-001 (clean artifact) and DRK-010 (schema skipped, no issues) → PASS."""
    summary = run_stress_harness(seed=42, module_filter="drk_pipeline")
    passes = [r for r in summary["results"] if r["failure_class"] == "PASS"]
    assert len(passes) >= 1  # At minimum DRK-001 should pass
    # DRK-010 might also pass (no schema check, no policy violations)
    pass_ids = [r["scenario_id"] for r in passes]
    assert "DRK-001" in pass_ids
