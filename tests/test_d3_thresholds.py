"""
Tests for D3 Performance & Stability Thresholds (d3_thresholds.py).

Run with:  PYTHONPATH=src pytest tests/test_d3_thresholds.py -v

Covers:
  - ThresholdConfig: default, strict, relaxed profiles produce correct values
  - ThresholdResult / D3Verdict dataclass serialization
  - evaluate_d3_thresholds: latency FAIL when scenario exceeds max_ms
  - evaluate_d3_thresholds: latency PASS when all scenarios under limit
  - evaluate_d3_thresholds: throughput PASS/FAIL based on scenarios/second
  - evaluate_d3_thresholds: stability FAIL when unexpected failures exceed limit
  - evaluate_d3_thresholds: stability PASS when zero unexpected failures
  - evaluate_d3_thresholds: pipeline_errors stability threshold
  - evaluate_d3_thresholds: overall_pass True only when ALL thresholds pass
  - evaluate_d3_thresholds: escalation_required == True when overall_pass is False
  - evaluate_d3_thresholds: artifact written to output directory
  - evaluate_d3_thresholds: raises ValueError when harness_summary missing required keys
  - run_d3_evaluation: convenience function runs D1 harness + evaluates thresholds
  - run_d3_evaluation_d2: same for D2 harness
  - Deterministic output: same inputs → identical verdicts
  - Strict vs relaxed profiles: distinct threshold values applied
  - CLI smoke: d3_thresholds.py --seed 42 --harness d1 --profile default
  - CLI smoke: d3_thresholds.py --seed 42 --harness d2 --profile strict
"""

import json
import uuid
from pathlib import Path

import pytest

from d3_thresholds import (
    D3Verdict,
    LatencyThreshold,
    StabilityThreshold,
    ThresholdConfig,
    ThresholdResult,
    ThroughputThreshold,
    evaluate_d3_thresholds,
    run_d3_evaluation,
    run_d3_evaluation_d2,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _minimal_harness_summary(
    results: list[dict],
    seed: int = 42,
    duration_seconds: float = 0.1,
    unexpected: list | None = None,
) -> dict:
    return {
        "run_id": "test_" + uuid.uuid4().hex[:8],
        "seed": seed,
        "scenario_count": len(results),
        "duration_seconds": duration_seconds,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Test: ThresholdConfig profiles
# ---------------------------------------------------------------------------

def test_threshold_config_defaults():
    cfg = ThresholdConfig()
    assert cfg.latency.max_ms == 500.0
    assert cfg.throughput.min_scenarios_per_second == 50.0
    assert cfg.stability.max_unexpected == 0
    assert cfg.stability.max_pipeline_errors == 0


def test_threshold_config_strict():
    cfg = ThresholdConfig.strict()
    assert cfg.latency.max_ms == 200.0
    assert cfg.throughput.min_scenarios_per_second == 100.0
    assert cfg.stability.max_unexpected == 0
    assert cfg.stability.max_pipeline_errors == 0


def test_threshold_config_relaxed():
    cfg = ThresholdConfig.relaxed()
    assert cfg.latency.max_ms == 2000.0
    assert cfg.throughput.min_scenarios_per_second == 10.0
    assert cfg.stability.max_unexpected == 5
    assert cfg.stability.max_pipeline_errors == 2


def test_latency_threshold_frozen():
    t = LatencyThreshold(max_ms=100.0, label="test")
    assert t.max_ms == 100.0
    assert t.label == "test"


def test_throughput_threshold_frozen():
    t = ThroughputThreshold(min_scenarios_per_second=25.0, label="test")
    assert t.min_scenarios_per_second == 25.0


def test_stability_threshold_frozen():
    t = StabilityThreshold(max_unexpected=1, max_pipeline_errors=0)
    assert t.max_unexpected == 1


# ---------------------------------------------------------------------------
# Test: ThresholdResult dataclass
# ---------------------------------------------------------------------------

def test_threshold_result_pass():
    r = ThresholdResult(
        threshold_label="latency",
        threshold_type="latency",
        threshold_value=100.0,
        measured_value=50.0,
        passed=True,
        detail="under limit",
    )
    assert r.passed is True
    assert r.threshold_label == "latency"


def test_threshold_result_fail():
    r = ThresholdResult(
        threshold_label="latency",
        threshold_type="latency",
        threshold_value=100.0,
        measured_value=150.0,
        passed=False,
        detail="exceeded limit",
    )
    assert r.passed is False


# ---------------------------------------------------------------------------
# Test: D3Verdict dataclass + serialization
# ---------------------------------------------------------------------------

def test_d3_verdict_to_dict():
    v = D3Verdict(
        run_id="abc123",
        seed=42,
        profile="default",
        overall_pass=True,
        escalation_required=False,
        threshold_results=[],
        summary={"overall_pass": True},
        artifact_path="/tmp/d3_test.json",
    )
    d = v.to_dict()
    assert d["run_id"] == "abc123"
    assert d["seed"] == 42
    assert d["profile"] == "default"
    assert d["overall_pass"] is True
    assert d["escalation_required"] is False


# ---------------------------------------------------------------------------
# Test: latency threshold evaluation
# ---------------------------------------------------------------------------

def test_latency_fail_when_exceeds_limit():
    """Scenario with duration_ms > max_ms → latency threshold FAIL."""
    cfg = ThresholdConfig(
        latency=LatencyThreshold(max_ms=10.0),
    )
    summary = _minimal_harness_summary([
        {"scenario_id": "FAST", "failure_class": "PASS", "duration_ms": 5.0},
        {"scenario_id": "SLOW", "failure_class": "PASS", "duration_ms": 200.0},  # exceeds 10ms
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    latency_result = next(t for t in verdict.threshold_results if t.threshold_type == "latency")
    assert latency_result.passed is False
    assert latency_result.measured_value == 200.0
    assert latency_result.threshold_value == 10.0


def test_latency_pass_when_all_under_limit():
    """All scenarios under max_ms → latency threshold PASS."""
    cfg = ThresholdConfig(
        latency=LatencyThreshold(max_ms=500.0),
    )
    summary = _minimal_harness_summary([
        {"scenario_id": "A", "failure_class": "PASS", "duration_ms": 10.0},
        {"scenario_id": "B", "failure_class": "PASS", "duration_ms": 20.0},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    latency_result = next(t for t in verdict.threshold_results if t.threshold_type == "latency")
    assert latency_result.passed is True
    assert latency_result.measured_value <= 500.0


def test_latency_bounded_by_slowest_scenario():
    """Latency measured value reflects the slowest (not average) scenario."""
    cfg = ThresholdConfig(
        latency=LatencyThreshold(max_ms=100.0),
    )
    summary = _minimal_harness_summary([
        {"scenario_id": "FAST", "failure_class": "PASS", "duration_ms": 5.0},
        {"scenario_id": "MEDIUM", "failure_class": "PASS", "duration_ms": 50.0},
        {"scenario_id": "SLOW", "failure_class": "PASS", "duration_ms": 80.0},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    latency_result = next(t for t in verdict.threshold_results if t.threshold_type == "latency")
    assert latency_result.passed is True
    assert latency_result.measured_value == 80.0


def test_latency_ignores_invalid_per_scenario_duration_values():
    """Invalid durations (None/NaN/negative) are ignored rather than crashing or skewing max."""
    cfg = ThresholdConfig(latency=LatencyThreshold(max_ms=100.0))
    summary = _minimal_harness_summary(
        [
            {"scenario_id": "BAD_NONE", "failure_class": "PASS", "duration_ms": None},
            {"scenario_id": "BAD_NAN", "failure_class": "PASS", "duration_ms": float("nan")},
            {"scenario_id": "BAD_NEG", "failure_class": "PASS", "duration_ms": -7},
            {"scenario_id": "GOOD", "failure_class": "PASS", "duration_ms": 80.0},
        ],
        duration_seconds=1.0,
    )

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    latency_result = next(t for t in verdict.threshold_results if t.threshold_type == "latency")
    assert latency_result.passed is True
    assert latency_result.measured_value == 80.0


# ---------------------------------------------------------------------------
# Test: throughput threshold evaluation
# ---------------------------------------------------------------------------

def test_throughput_pass_above_floor():
    """Scenarios/second above floor → PASS."""
    cfg = ThresholdConfig(
        throughput=ThroughputThreshold(min_scenarios_per_second=50.0),
    )
    # 100 scenarios in 0.5s = 200/s — well above 50/s floor
    summary = _minimal_harness_summary(
        [{"scenario_id": f"S{i}", "failure_class": "PASS"} for i in range(100)],
        duration_seconds=0.5,
    )

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    tp_result = next(t for t in verdict.threshold_results if t.threshold_type == "throughput")
    assert tp_result.passed is True
    assert tp_result.measured_value >= 50.0


def test_throughput_fail_below_floor():
    """Scenarios/second below floor → FAIL."""
    cfg = ThresholdConfig(
        throughput=ThroughputThreshold(min_scenarios_per_second=1000.0),
    )
    # 2 scenarios in 1s = 2/s — well below 1000/s floor
    summary = _minimal_harness_summary(
        [{"scenario_id": "S1", "failure_class": "PASS"}, {"scenario_id": "S2", "failure_class": "PASS"}],
        duration_seconds=1.0,
    )

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    tp_result = next(t for t in verdict.threshold_results if t.threshold_type == "throughput")
    assert tp_result.passed is False
    assert tp_result.measured_value < 1000.0


# ---------------------------------------------------------------------------
# Test: stability threshold — unexpected failures
# ---------------------------------------------------------------------------

def test_stability_unexpected_fail_triggers_fail():
    """Unexpected failures present → stability FAIL."""
    cfg = ThresholdConfig(
        stability=StabilityThreshold(max_unexpected=0),
    )
    summary = _minimal_harness_summary([
        {
            "scenario_id": "BAD",
            "failure_class": "POLICY_REJECT",
            "_unexpected_failure": True,
            "_expected": None,
            "_actual": "POLICY_REJECT",
        },
        {"scenario_id": "GOOD", "failure_class": "PASS"},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    stab = next(t for t in verdict.threshold_results if t.threshold_label == "unexpected_failures")
    assert stab.passed is False
    assert stab.measured_value == 1


def test_stability_zero_unexpected_pass():
    """No unexpected failures → stability PASS."""
    cfg = ThresholdConfig(
        stability=StabilityThreshold(max_unexpected=0),
    )
    summary = _minimal_harness_summary([
        {"scenario_id": "GOOD1", "failure_class": "PASS", "_unexpected_failure": False},
        {"scenario_id": "GOOD2", "failure_class": "PASS", "_unexpected_failure": False},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    stab = next(t for t in verdict.threshold_results if t.threshold_label == "unexpected_failures")
    assert stab.passed is True
    assert stab.measured_value == 0


# ---------------------------------------------------------------------------
# Test: stability threshold — pipeline errors
# ---------------------------------------------------------------------------

def test_stability_pipeline_errors_fail():
    """Pipeline errors present → stability FAIL."""
    cfg = ThresholdConfig(
        stability=StabilityThreshold(max_pipeline_errors=0),
    )
    summary = _minimal_harness_summary([
        {"scenario_id": "CRASH", "failure_class": "PIPELINE_ERROR", "error_detail": "KeyError: x"},
        {"scenario_id": "OK", "failure_class": "PASS"},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    err = next(t for t in verdict.threshold_results if t.threshold_label == "pipeline_errors")
    assert err.passed is False
    assert err.measured_value == 1


def test_stability_pipeline_errors_pass():
    """No pipeline errors → PASS."""
    cfg = ThresholdConfig(stability=StabilityThreshold(max_pipeline_errors=0))
    summary = _minimal_harness_summary([
        {"scenario_id": "OK1", "failure_class": "POLICY_REJECT"},
        {"scenario_id": "OK2", "failure_class": "PASS"},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    err = next(t for t in verdict.threshold_results if t.threshold_label == "pipeline_errors")
    assert err.passed is True
    assert err.measured_value == 0


# ---------------------------------------------------------------------------
# Test: overall_pass and escalation_required
# ---------------------------------------------------------------------------

def test_overall_pass_only_when_all_thresholds_pass():
    """overall_pass is True only when every threshold passes."""
    cfg = ThresholdConfig(
        latency=LatencyThreshold(max_ms=500.0),
        throughput=ThroughputThreshold(min_scenarios_per_second=1.0),
        stability=StabilityThreshold(max_unexpected=0),
    )
    summary = _minimal_harness_summary(
        [{"scenario_id": "OK", "failure_class": "PASS", "duration_ms": 10.0}],
        duration_seconds=0.5,
    )

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    assert verdict.overall_pass is True
    assert verdict.escalation_required is False
    assert all(t.passed for t in verdict.threshold_results)


def test_escalation_required_when_any_threshold_fails():
    """Any FAIL → escalation_required=True, overall_pass=False."""
    cfg = ThresholdConfig(
        latency=LatencyThreshold(max_ms=5.0),  # too tight
        throughput=ThroughputThreshold(min_scenarios_per_second=1.0),
        stability=StabilityThreshold(max_unexpected=0),
    )
    summary = _minimal_harness_summary(
        [{"scenario_id": "FAST", "failure_class": "PASS", "duration_ms": 10.0}],
        duration_seconds=0.1,
    )

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    assert verdict.overall_pass is False
    assert verdict.escalation_required is True
    assert any(not t.passed for t in verdict.threshold_results)


def test_escalation_required_when_stability_fails():
    """Unexpected failure → escalation_required=True."""
    cfg = ThresholdConfig(stability=StabilityThreshold(max_unexpected=0))
    summary = _minimal_harness_summary([
        {"scenario_id": "BAD", "failure_class": "PASS", "_unexpected_failure": True,
         "_expected": None, "_actual": "PASS"},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg)

    assert verdict.overall_pass is False
    assert verdict.escalation_required is True


# ---------------------------------------------------------------------------
# Test: artifact output
# ---------------------------------------------------------------------------

def test_artifact_written(tmp_path):
    """evaluate_d3_thresholds writes a JSON artifact to output_dir."""
    cfg = ThresholdConfig()
    # Use enough scenarios and duration to pass throughput floor (50/s default)
    summary = _minimal_harness_summary(
        [{"scenario_id": f"S{i}", "failure_class": "PASS"} for i in range(100)],
        duration_seconds=1.0,  # 100/s → well above 50/s floor
    )

    verdict = evaluate_d3_thresholds(summary, config=cfg, output_dir=tmp_path)

    assert verdict.artifact_path is not None
    artifact = Path(verdict.artifact_path)
    assert artifact.exists()
    data = json.loads(artifact.read_text())
    assert data["overall_pass"] is True
    assert "threshold_results" in data
    assert "summary" in data


def test_artifact_contains_all_threshold_results(tmp_path):
    """Artifact includes all per-threshold results with pass/fail."""
    cfg = ThresholdConfig()
    summary = _minimal_harness_summary([
        {"scenario_id": "A", "failure_class": "PASS"},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg, output_dir=tmp_path)

    artifact = Path(verdict.artifact_path)
    data = json.loads(artifact.read_text())
    assert len(data["threshold_results"]) == 5  # latency, throughput, unexpected, pipeline, failsafe
    labels = {r["threshold_label"] for r in data["threshold_results"]}
    assert "per_scenario_max" in labels
    assert "throughput_floor" in labels
    assert "unexpected_failures" in labels
    assert "pipeline_errors" in labels
    assert "failsafe_rejects" in labels


def test_artifact_contains_unexpected_failure_detail(tmp_path):
    """Artifact includes unexpected failure scenario IDs when present."""
    cfg = ThresholdConfig(stability=StabilityThreshold(max_unexpected=0))
    summary = _minimal_harness_summary([
        {"scenario_id": "BAD", "failure_class": "PASS",
         "_unexpected_failure": True, "_expected": "PASS", "_actual": "POLICY_REJECT"},
    ])

    verdict = evaluate_d3_thresholds(summary, config=cfg, output_dir=tmp_path)

    artifact = Path(verdict.artifact_path)
    data = json.loads(artifact.read_text())
    assert len(data["summary"]["unexpected_failures"]) == 1
    assert data["summary"]["unexpected_failures"][0]["id"] == "BAD"


# ---------------------------------------------------------------------------
# Test: input validation
# ---------------------------------------------------------------------------

def test_raises_value_error_missing_run_id():
    cfg = ThresholdConfig()
    summary = {"scenario_count": 10, "duration_seconds": 1.0, "results": []}
    with pytest.raises(ValueError, match="missing required key"):
        evaluate_d3_thresholds(summary, config=cfg)


def test_raises_value_error_missing_scenario_count():
    cfg = ThresholdConfig()
    summary = {"run_id": "x", "duration_seconds": 1.0, "results": []}
    with pytest.raises(ValueError, match="missing required key"):
        evaluate_d3_thresholds(summary, config=cfg)


def test_raises_value_error_missing_duration_seconds():
    cfg = ThresholdConfig()
    summary = {"run_id": "x", "scenario_count": 10, "results": []}
    with pytest.raises(ValueError, match="missing required key"):
        evaluate_d3_thresholds(summary, config=cfg)


# ---------------------------------------------------------------------------
# Test: deterministic output
# ---------------------------------------------------------------------------

def test_evaluate_deterministic(tmp_path):
    """Same harness_summary + config → identical threshold results."""
    cfg = ThresholdConfig()
    summary = _minimal_harness_summary([
        {"scenario_id": "A", "failure_class": "PASS", "duration_ms": 10.0},
        {"scenario_id": "B", "failure_class": "POLICY_REJECT"},
    ], seed=999)

    v1 = evaluate_d3_thresholds(summary, config=cfg, output_dir=tmp_path)
    v2 = evaluate_d3_thresholds(summary, config=cfg, output_dir=tmp_path)

    assert v1.overall_pass == v2.overall_pass
    for r1, r2 in zip(v1.threshold_results, v2.threshold_results):
        assert r1.passed == r2.passed
        assert r1.measured_value == r2.measured_value


# ---------------------------------------------------------------------------
# Test: strict vs relaxed profiles produce different outcomes
# ---------------------------------------------------------------------------

def test_strict_fails_when_relaxed_passes():
    """Strict latency threshold (200ms) fails where relaxed (2000ms) passes."""
    slow_scenario_ms = 500.0
    cfg_strict = ThresholdConfig.strict()
    cfg_relaxed = ThresholdConfig.relaxed()

    summary = _minimal_harness_summary([
        {"scenario_id": "SLOW", "failure_class": "PASS", "duration_ms": slow_scenario_ms},
    ])

    v_strict = evaluate_d3_thresholds(summary, config=cfg_strict)
    v_relaxed = evaluate_d3_thresholds(summary, config=cfg_relaxed)

    latency_strict = next(t for t in v_strict.threshold_results if t.threshold_type == "latency")
    latency_relaxed = next(t for t in v_relaxed.threshold_results if t.threshold_type == "latency")

    assert latency_strict.passed is False      # 500ms > 200ms
    assert latency_relaxed.passed is True       # 500ms < 2000ms


# ---------------------------------------------------------------------------
# Test: run_d3_evaluation convenience function (D1 harness)
# ---------------------------------------------------------------------------

def test_run_d3_evaluation_smoke():
    """run_d3_evaluation returns a D3Verdict with overall_pass and artifact_path."""
    verdict = run_d3_evaluation(seed=42, profile="default")

    assert isinstance(verdict, D3Verdict)
    assert verdict.overall_pass is True
    assert verdict.escalation_required is False
    assert verdict.artifact_path is not None
    assert Path(verdict.artifact_path).exists()

    # All D1 scenarios should pass thresholds
    assert all(t.passed for t in verdict.threshold_results)


def test_run_d3_evaluation_strict_profile():
    """Strict profile still passes for the fast D1 harness."""
    verdict = run_d3_evaluation(seed=42, profile="strict")

    assert isinstance(verdict, D3Verdict)
    assert verdict.profile == "strict"
    # Fast harness should pass even strict thresholds
    assert verdict.overall_pass is True


def test_run_d3_evaluation_relaxed_profile():
    """Relaxed profile passes."""
    verdict = run_d3_evaluation(seed=42, profile="relaxed")
    assert verdict.overall_pass is True


def test_run_d3_evaluation_module_filter():
    """run_d3_evaluation with module_filter forwarded to D1 harness."""
    verdict = run_d3_evaluation(seed=42, module_filter="state_machine")

    assert isinstance(verdict, D3Verdict)
    assert verdict.overall_pass is True
    # SM-only run has 5 scenarios
    latency = next(t for t in verdict.threshold_results if t.threshold_type == "latency")
    assert latency.measured_value >= 0


# ---------------------------------------------------------------------------
# Test: run_d3_evaluation_d2 convenience function (D2 harness)
# ---------------------------------------------------------------------------

def test_run_d3_evaluation_d2_smoke():
    """run_d3_evaluation_d2 returns D3Verdict with artifact written."""
    verdict = run_d3_evaluation_d2(seed=42, profile="default")

    assert isinstance(verdict, D3Verdict)
    assert verdict.seed == 42
    assert verdict.profile == "default"
    assert verdict.artifact_path is not None
    assert Path(verdict.artifact_path).exists()


def test_run_d3_evaluation_d2_passes_default_thresholds():
    """D2 adversarial suite passes default D3 thresholds."""
    verdict = run_d3_evaluation_d2(seed=42, profile="default")

    assert verdict.overall_pass is True
    assert verdict.escalation_required is False
    assert all(t.passed for t in verdict.threshold_results)


def test_run_d3_evaluation_d2_strict():
    """D2 suite passes strict thresholds (43 scenarios run very fast)."""
    verdict = run_d3_evaluation_d2(seed=42, profile="strict")

    assert verdict.profile == "strict"
    assert verdict.overall_pass is True


# ---------------------------------------------------------------------------
# Test: full suite (D1 + D2) passes D3 thresholds
# ---------------------------------------------------------------------------

def test_full_d1_harness_passes_all_thresholds():
    """Full D1 run (26 scenarios) passes all default thresholds."""
    verdict = run_d3_evaluation(seed=77, profile="default")
    assert verdict.overall_pass is True
    assert verdict.escalation_required is False


def test_full_d2_suite_passes_all_thresholds():
    """Full D2 adversarial suite (43 scenarios) passes all default thresholds."""
    verdict = run_d3_evaluation_d2(seed=77, profile="default")
    assert verdict.overall_pass is True
    assert verdict.escalation_required is False


# ---------------------------------------------------------------------------
# Test: CLI smoke — run as script
# ---------------------------------------------------------------------------

def test_d3_cli_d1_default(tmp_path):
    """CLI smoke: python src/d3_thresholds.py --seed 42 --harness d1 --profile default."""
    import subprocess, sys
    result = subprocess.run(
        [sys.executable, "src/d3_thresholds.py", "--seed", "42", "--harness", "d1", "--profile", "default"],
        cwd=Path(__file__).resolve().parents[1],
        env={**__import__("os").environ, "PYTHONPATH": "src"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, f"CLI failed: {result.stderr}"
    assert "[d3]" in result.stdout
    assert "overall_pass=True" in result.stdout or "overall_pass=True" in result.stdout


def test_d3_cli_d2_strict(tmp_path):
    """CLI smoke: python src/d3_thresholds.py --seed 42 --harness d2 --profile strict."""
    import subprocess, sys
    result = subprocess.run(
        [sys.executable, "src/d3_thresholds.py", "--seed", "42", "--harness", "d2", "--profile", "strict"],
        cwd=Path(__file__).resolve().parents[1],
        env={**__import__("os").environ, "PYTHONPATH": "src"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, f"CLI failed: {result.stderr}"
    assert "[d3]" in result.stdout


def test_d3_cli_d1_relaxed(tmp_path):
    """CLI smoke: python src/d3_thresholds.py --seed 42 --harness d1 --profile relaxed."""
    import subprocess, sys
    result = subprocess.run(
        [sys.executable, "src/d3_thresholds.py", "--seed", "42", "--harness", "d1", "--profile", "relaxed"],
        cwd=Path(__file__).resolve().parents[1],
        env={**__import__("os").environ, "PYTHONPATH": "src"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, f"CLI failed: {result.stderr}"
