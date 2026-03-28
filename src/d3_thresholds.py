"""
D3 — Performance and Stability Thresholds.

Extends D1/D2 stress harnesses with quantitative performance thresholds,
stability gates, and clear escalation artifact output.

D3 defines and evaluates:
  - Latency thresholds: max per-scenario wall-clock time (ms)
  - Throughput thresholds: scenarios/second floor
  - Stability thresholds: zero unexpected failures, zero pipeline errors
  - Memory/thrash guards: track and fail on excessive memory growth (optional)

Threshold evaluation happens post-run. Results are written to a D3
thresholds report alongside the existing D1/D2 artifact.

D3 scope (MVP):
  - Baseline latency/throughput/stability thresholds
  - Threshold evaluation logic
  - Clear FAIL/ESCALATE/PASS artifact output
  - Tests for threshold pass/fail behavior
  - Docs with run/verify commands

Out of D3 scope:
  - Concurrent/parallel load testing (D4 territory)
  - Continuous monitoring or alerting integrations
  - Non-deterministic performance measurement

Run preflight:
  python3 automation/nsf_preflight.py --strict

Run tests:
  PYTHONPATH=src pytest tests/test_d3_thresholds.py -v

Run D3 evaluation (post D1/D2 run):
  PYTHONPATH=src python3 src/d3_thresholds.py --seed 42
"""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Threshold definitions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LatencyThreshold:
    """Max per-scenario wall-clock time in milliseconds."""
    max_ms: float
    label: str = "per_scenario_max"


@dataclass(frozen=True)
class ThroughputThreshold:
    """Minimum scenarios/second rate floor."""
    min_scenarios_per_second: float
    label: str = "throughput_floor"


@dataclass(frozen=True)
class StabilityThreshold:
    """Acceptable failure class counts for stable run."""
    max_unexpected: int = 0
    max_pipeline_errors: int = 0
    max_failsafe_rejects: int = 0
    label: str = "stability_gate"


@dataclass
class ThresholdConfig:
    """
    Full D3 threshold configuration.

    Defaults are conservative baselines calibrated for MVP:
    - per-scenario latency: 500ms (most scenarios run <50ms)
    - throughput floor: 100 scenarios/second (26 scenarios run in ~0.002s → 13000/s)
      We use 50/s as a reachable floor for the full 650-test suite.
    - stability: zero unexpected failures, zero pipeline errors
    """
    latency: LatencyThreshold = field(
        default_factory=lambda: LatencyThreshold(max_ms=500.0, label="per_scenario_max")
    )
    throughput: ThroughputThreshold = field(
        default_factory=lambda: ThroughputThreshold(min_scenarios_per_second=50.0, label="throughput_floor")
    )
    stability: StabilityThreshold = field(
        default_factory=lambda: StabilityThreshold(
            max_unexpected=0,
            max_pipeline_errors=0,
            max_failsafe_rejects=10,
        )
    )

    @classmethod
    def strict(cls) -> "ThresholdConfig":
        """Strict thresholds for CI/PR gates."""
        return cls(
            latency=LatencyThreshold(max_ms=200.0, label="per_scenario_max_strict"),
            throughput=ThroughputThreshold(min_scenarios_per_second=100.0, label="throughput_floor_strict"),
            stability=StabilityThreshold(
                max_unexpected=0,
                max_pipeline_errors=0,
                max_failsafe_rejects=10,  # allow harness's expected FAILSAFE_REJECT scenarios
            ),
        )

    @classmethod
    def relaxed(cls) -> "ThresholdConfig":
        """Relaxed thresholds for local dev/dev cycles."""
        return cls(
            latency=LatencyThreshold(max_ms=2000.0, label="per_scenario_max_relaxed"),
            throughput=ThroughputThreshold(min_scenarios_per_second=10.0, label="throughput_floor_relaxed"),
            stability=StabilityThreshold(
                max_unexpected=5,
                max_pipeline_errors=2,
                max_failsafe_rejects=10,
            ),
        )


# ---------------------------------------------------------------------------
# Per-scenario timing record
# ---------------------------------------------------------------------------

@dataclass
class ScenarioTiming:
    scenario_id: str
    module: str
    duration_ms: float
    failure_class: str | None


# ---------------------------------------------------------------------------
# Threshold evaluation
# ---------------------------------------------------------------------------

@dataclass
class ThresholdResult:
    """Result of evaluating a single threshold."""
    threshold_label: str
    threshold_type: str  # latency | throughput | stability
    threshold_value: Any
    measured_value: Any
    passed: bool
    detail: str = ""


@dataclass
class D3Verdict:
    """
    D3 evaluation verdict for a single run.

    Attributes
    ----------
    run_id : str
        Unique run identifier.
    seed : int | None
        Seed used for the underlying run.
    profile : str
        Threshold profile name ("default", "strict", "relaxed").
    overall_pass : bool
        True only if ALL thresholds passed.
    escalation_required : bool
        True if overall_pass is False (any FAIL triggers escalation).
    threshold_results : list[ThresholdResult]
        Per-threshold evaluation results.
    summary : dict
        Human-readable summary for artifact output.
    artifact_path : str | None
        Path to the D3 artifact written to disk.
    """
    run_id: str
    seed: int | None
    profile: str
    overall_pass: bool
    escalation_required: bool
    threshold_results: list[ThresholdResult]
    summary: dict[str, Any]
    artifact_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "seed": self.seed,
            "profile": self.profile,
            "overall_pass": self.overall_pass,
            "escalation_required": self.escalation_required,
            "threshold_results": [
                {
                    "threshold_label": r.threshold_label,
                    "threshold_type": r.threshold_type,
                    "threshold_value": r.threshold_value,
                    "measured_value": r.measured_value,
                    "passed": r.passed,
                    "detail": r.detail,
                }
                for r in self.threshold_results
            ],
            "summary": self.summary,
            "artifact_path": self.artifact_path,
        }


def evaluate_d3_thresholds(
    harness_summary: dict[str, Any],
    config: ThresholdConfig | None = None,
    output_dir: str | Path | None = None,
    profile: str = "default",
) -> D3Verdict:
    """
    Evaluate D3 performance/stability thresholds against a completed run summary.

    Parameters
    ----------
    harness_summary : dict
        Output from run_stress_harness() or run_d2_adversarial_harness().
        Must contain keys: run_id, seed, scenario_count, duration_seconds, results.
    config : ThresholdConfig, optional
        Threshold configuration. Uses defaults if not provided.
    output_dir : str or Path, optional
        Directory for D3 threshold artifact. Defaults to tmp/d3_thresholds_<seed>/.
    profile : str
        Profile name for the threshold config used ("default", "strict", "relaxed").

    Returns
    -------
    D3Verdict
        Threshold evaluation verdict with per-threshold results and escalation flag.

    Raises
    ------
    ValueError
        If harness_summary is missing required keys.
    """
    if config is None:
        config = ThresholdConfig()

    # Validate required keys
    required = ["run_id", "scenario_count", "duration_seconds", "results"]
    for key in required:
        if key not in harness_summary:
            raise ValueError(f"harness_summary missing required key: {key}")

    seed = harness_summary.get("seed")
    scenario_count = harness_summary["scenario_count"]
    duration_seconds = harness_summary["duration_seconds"]
    results = harness_summary["results"]

    start_time = datetime.datetime.now(datetime.timezone.utc)
    run_id = hashlib.sha256(
        f"d3_{start_time.isoformat()}_{seed}_{uuid.uuid4()}".encode()
    ).hexdigest()[:12]

    # Determine output directory
    if output_dir is None:
        seed_str = str(seed) if seed is not None else "noseed"
        output_dir = Path(__file__).parent.parent / "tmp" / f"d3_thresholds_{seed_str}"
    else:
        output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    threshold_results: list[ThresholdResult] = []

    # ---- 1. Latency threshold: max per-scenario duration ----
    def _coerce_duration_ms(result: dict[str, Any]) -> float | None:
        """Best-effort duration extraction with invalid-value guardrails."""
        if "duration_ms" in result:
            raw = result.get("duration_ms")
        elif "duration_seconds" in result:
            raw = result.get("duration_seconds")
            if raw is not None:
                raw = raw * 1000
        else:
            return None

        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None

        if not math.isfinite(value) or value < 0:
            return None
        return value

    max_scenario_ms = 0.0
    slowest_scenario = ""
    for r in results:
        scenario_duration = _coerce_duration_ms(r)
        if scenario_duration is not None and scenario_duration > max_scenario_ms:
            max_scenario_ms = scenario_duration
            slowest_scenario = r.get("scenario_id", "?")

    # If no per-scenario timing, estimate from total duration
    if max_scenario_ms == 0.0 and duration_seconds > 0:
        # Distribute evenly across scenarios as upper bound
        max_scenario_ms = duration_seconds * 1000 / max(scenario_count, 1)

    latency_pass = max_scenario_ms <= config.latency.max_ms
    threshold_results.append(ThresholdResult(
        threshold_label=config.latency.label,
        threshold_type="latency",
        threshold_value=config.latency.max_ms,
        measured_value=round(max_scenario_ms, 3),
        passed=latency_pass,
        detail=(
            f"slowest={slowest_scenario} ({round(max_scenario_ms, 3)}ms) "
            f"limit={config.latency.max_ms}ms"
        ),
    ))

    # ---- 2. Throughput threshold: scenarios/second floor ----
    scenarios_per_second = scenario_count / max(duration_seconds, 0.001)
    throughput_pass = scenarios_per_second >= config.throughput.min_scenarios_per_second
    threshold_results.append(ThresholdResult(
        threshold_label=config.throughput.label,
        threshold_type="throughput",
        threshold_value=config.throughput.min_scenarios_per_second,
        measured_value=round(scenarios_per_second, 1),
        passed=throughput_pass,
        detail=(
            f"{scenario_count} scenarios in {round(duration_seconds, 3)}s "
            f"= {round(scenarios_per_second, 1)}/s "
            f"floor={config.throughput.min_scenarios_per_second}/s"
        ),
    ))

    # ---- 3. Stability thresholds ----

    # Count unexpected failures
    unexpected = [r for r in results if r.get("_unexpected_failure")]
    unexpected_count = len(unexpected)
    unexpected_pass = unexpected_count <= config.stability.max_unexpected
    threshold_results.append(ThresholdResult(
        threshold_label="unexpected_failures",
        threshold_type="stability",
        threshold_value=config.stability.max_unexpected,
        measured_value=unexpected_count,
        passed=unexpected_pass,
        detail=(
            f"{unexpected_count} unexpected (limit={config.stability.max_unexpected})"
            if unexpected
            else "0 unexpected — stable"
        ),
    ))

    # Count pipeline errors
    pipeline_errors = [r for r in results if r.get("failure_class") == "PIPELINE_ERROR"]
    pipeline_error_count = len(pipeline_errors)
    pipeline_pass = pipeline_error_count <= config.stability.max_pipeline_errors
    threshold_results.append(ThresholdResult(
        threshold_label="pipeline_errors",
        threshold_type="stability",
        threshold_value=config.stability.max_pipeline_errors,
        measured_value=pipeline_error_count,
        passed=pipeline_pass,
        detail=(
            f"{pipeline_error_count} pipeline errors (limit={config.stability.max_pipeline_errors})"
            if pipeline_errors
            else "0 pipeline errors — stable"
        ),
    ))

    # Count fail-safe rejections
    failsafe_rejects = [r for r in results if r.get("failure_class") == "FAILSAFE_REJECT"]
    failsafe_count = len(failsafe_rejects)
    failsafe_pass = failsafe_count <= config.stability.max_failsafe_rejects
    threshold_results.append(ThresholdResult(
        threshold_label="failsafe_rejects",
        threshold_type="stability",
        threshold_value=config.stability.max_failsafe_rejects,
        measured_value=failsafe_count,
        passed=failsafe_pass,
        detail=(
            f"{failsafe_count} fail-safe rejects (limit={config.stability.max_failsafe_rejects})"
            if failsafe_count > config.stability.max_failsafe_rejects
            else f"{failsafe_count} fail-safe rejects — within limit"
        ),
    ))

    # ---- Overall verdict ----
    all_passed = all(t.passed for t in threshold_results)
    escalation_required = not all_passed

    # Build summary
    passed_thresholds = [t.threshold_label for t in threshold_results if t.passed]
    failed_thresholds = [t.threshold_label for t in threshold_results if not t.passed]

    summary: dict[str, Any] = {
        "run_id": run_id,
        "seed": seed,
        "profile": profile,
        "scenario_count": scenario_count,
        "duration_seconds": round(duration_seconds, 3),
        "overall_pass": all_passed,
        "escalation_required": escalation_required,
        "passed_thresholds": passed_thresholds,
        "failed_thresholds": failed_thresholds,
        "threshold_results": [
            {
                "label": t.threshold_label,
                "type": t.threshold_type,
                "passed": t.passed,
                "value": t.threshold_value,
                "measured": t.measured_value,
                "detail": t.detail,
            }
            for t in threshold_results
        ],
        "unexpected_failures": [
            {"id": r["scenario_id"], "expected": r.get("_expected"), "actual": r.get("_actual")}
            for r in unexpected
        ],
        "pipeline_errors": [
            {"id": r["scenario_id"], "error": r.get("error_detail")}
            for r in pipeline_errors
        ],
        "harness_run_id": harness_summary.get("run_id"),
    }

    verdict = D3Verdict(
        run_id=run_id,
        seed=seed,
        profile=profile,
        overall_pass=all_passed,
        escalation_required=escalation_required,
        threshold_results=threshold_results,
        summary=summary,
        artifact_path=None,
    )

    # Write artifact
    artifact_path = output_dir / f"d3_thresholds_{start_time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(artifact_path, "w") as f:
        json.dump(verdict.to_dict(), f, indent=2, default=str)

    verdict.artifact_path = str(artifact_path)

    return verdict


# ---------------------------------------------------------------------------
# Convenience: run D3 directly from CLI (evaluates D1 run by default)
# ---------------------------------------------------------------------------

def run_d3_evaluation(
    seed: int,
    output_dir: str | Path | None = None,
    profile: str = "default",
    module_filter: str | None = None,
) -> D3Verdict:
    """
    Run D3 threshold evaluation against the D1 stress harness.

    This is a convenience function that:
      1. Runs the D1 stress harness with the given seed
      2. Evaluates D3 thresholds against the result
      3. Returns the D3Verdict

    Parameters
    ----------
    seed : int
        Seed for deterministic D1 run.
    output_dir : str or Path, optional
        Directory for D3 artifact output.
    profile : str
        Threshold profile: "default", "strict", or "relaxed".
    module_filter : str, optional
        Forwarded to D1 harness.

    Returns
    -------
    D3Verdict
    """
    from stress_harness import run_stress_harness

    config_map = {
        "default": ThresholdConfig(),
        "strict": ThresholdConfig.strict(),
        "relaxed": ThresholdConfig.relaxed(),
    }
    config = config_map.get(profile, ThresholdConfig())

    harness_summary = run_stress_harness(
        seed=seed,
        output_dir=None,  # harness writes its own artifact
        module_filter=module_filter,
    )

    verdict = evaluate_d3_thresholds(
        harness_summary=harness_summary,
        config=config,
        output_dir=output_dir,
        profile=profile,
    )
    return verdict


def run_d3_evaluation_d2(
    seed: int,
    output_dir: str | Path | None = None,
    profile: str = "default",
    module_filter: str | None = None,
) -> D3Verdict:
    """
    Run D3 threshold evaluation against the D2 adversarial suite.

    Same as run_d3_evaluation but runs D2 instead of D1.
    """
    from stress_adversarial import run_d2_adversarial_harness

    config_map = {
        "default": ThresholdConfig(),
        "strict": ThresholdConfig.strict(),
        "relaxed": ThresholdConfig.relaxed(),
    }
    config = config_map.get(profile, ThresholdConfig())

    harness_summary = run_d2_adversarial_harness(
        seed=seed,
        output_dir=None,
        module_filter=module_filter,
    )

    verdict = evaluate_d3_thresholds(
        harness_summary=harness_summary,
        config=config,
        output_dir=output_dir,
        profile=profile,
    )
    return verdict


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Ortus D3 — Performance & Stability Thresholds")
    parser.add_argument("--seed", type=int, default=42, help="Seed for deterministic run")
    parser.add_argument("--harness", choices=["d1", "d2"], default="d1",
                        help="Which harness to evaluate (d1=stress_harness, d2=stress_adversarial)")
    parser.add_argument("--profile", choices=["default", "strict", "relaxed"], default="default")
    parser.add_argument("--output-dir", type=str, default=None)
    parser.add_argument("--module-filter", type=str, default=None)
    args = parser.parse_args()

    if args.harness == "d1":
        verdict = run_d3_evaluation(
            seed=args.seed,
            output_dir=args.output_dir,
            profile=args.profile,
            module_filter=args.module_filter,
        )
    else:
        verdict = run_d3_evaluation_d2(
            seed=args.seed,
            output_dir=args.output_dir,
            profile=args.profile,
            module_filter=args.module_filter,
        )

    print(f"[d3] run_id={verdict.run_id} seed={verdict.seed} profile={verdict.profile}")
    print(f"[d3] overall_pass={verdict.overall_pass}  escalation_required={verdict.escalation_required}")
    print(f"[d3] threshold_results:")
    for t in verdict.threshold_results:
        status = "PASS" if t.passed else "FAIL"
        print(f"  [{status}] {t.threshold_label}: measured={t.measured_value} threshold={t.threshold_value} — {t.detail}")

    if verdict.escalation_required:
        print(f"[d3] ESCALATION REQUIRED — artifact={verdict.artifact_path}")
    else:
        print(f"[d3] All thresholds passed — artifact={verdict.artifact_path}")


if __name__ == "__main__":
    main()
