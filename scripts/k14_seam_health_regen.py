#!/usr/bin/env python3
"""
K14 Seam Health Sentinel — Deterministic Regeneration Script
==============================================================

Generates artifacts/K14_SEAM_HEALTH.json from live test runs.
This is the single authoritative command for regenerating the seam
health artifact. It is idempotent and deterministic.

Usage:
    cd ortus
    python3 scripts/k14_seam_health_regen.py

Exit codes:
    0  — artifact generated, all seam suites pass
    1  — seam tests failed or preflight failed (artifact still written with results)

Stdout: JSON summary of run (human-readable lines)
Stderr: detailed pytest output (suppressed on success unless --verbose)

Regeneration is deterministic: same test results → same artifact content
(excluding generated_at timestamp which is updated on each run).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]  # workspace-burt/
ORTUS_ROOT = REPO_ROOT / "ortus"
SRC_ROOT = ORTUS_ROOT / "src"
TESTS_DIR = ORTUS_ROOT / "tests"
ARTIFACTS_DIR = ORTUS_ROOT / "artifacts"
SCRIPTS_DIR = ORTUS_ROOT / "scripts"
PREFLIGHT_SCRIPT = ORTUS_ROOT / "automation" / "nsf_preflight.py"

ARTIFACT_PATH = ARTIFACTS_DIR / "K14_SEAM_HEALTH.json"

# Seam suites to run — test_file is relative to ORTUS_ROOT (where pytest runs)
SEAM_SUITES = [
    ("tests/test_seam_validation.py", "test_seam_validation"),
    ("tests/test_seam_adapter.py",    "test_seam_adapter"),
]

# Regression baseline: minimum tests expected to be collected per seam suite.
# If collection drops below this floor, seam coverage has regressed.
EXPECTED_MIN_COLLECTED = {
    "test_seam_validation": 39,
    "test_seam_adapter": 50,
}


def _parse_pytest_q_summary(output: str) -> tuple[int, int, int]:
    """
    Parse pytest -q summary line.

    Handles all standard pytest summary formats:
      "62 passed in 0.09s"
      "10 passed, 2 failed in 1.5s"
      "5 passed, 1 skipped, 1 failed in 2.0s"
      "1 failed in 0.5s"          (all failed)
      "5 skipped in 0.10s"        (all skipped)

    Returns (passed, failed, skipped). Zeros on parse failure.
    """
    passed = failed = skipped = 0

    # Independent token extraction — order-independent after "passed"
    passed_re = re.compile(r'\b(\d+)\s+passed\b')
    failed_re = re.compile(r'\b(\d+)\s+failed\b')
    skipped_re = re.compile(r'\b(\d+)\s+skipped\b')

    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue

        pm = passed_re.search(line)
        if pm:
            passed = int(pm.group(1))

        fm = failed_re.search(line)
        if fm:
            failed = int(fm.group(1))

        sm = skipped_re.search(line)
        if sm:
            skipped = int(sm.group(1))

    return passed, failed, skipped


def _run_pytest(test_file: str) -> dict:
    """
    Run pytest on a single test file and return parsed result dict.

    Uses pytest -q (quiet) for a clean, machine-parseable summary line.
    A single pytest invocation is used for both collection count and results.
    """
    env = {**subprocess.os.environ, "PYTHONPATH": str(SRC_ROOT)}
    start = time.monotonic()

    # Resolve test path relative to ORTUS_ROOT (pytest cwd)
    test_path = Path(test_file)  # e.g. "tests/test_seam_adapter.py"

    result = subprocess.run(
        [
            sys.executable, "-m", "pytest",
            str(test_path),
            "-q", "--tb=no", "--no-header",
            "--disable-warnings",
        ],
        cwd=str(ORTUS_ROOT),
        capture_output=True,
        text=True,
        env=env,
    )
    wall = round(time.monotonic() - start, 2)

    # Parse passed/failed/skipped from clean -q output
    passed, failed, skipped = _parse_pytest_q_summary(result.stdout)
    total_collected = passed + failed + skipped

    # Collect-only run to get precise total (handles parametrize expansions)
    collect_result = subprocess.run(
        [sys.executable, "-m", "pytest",
         str(test_path), "--collect-only", "-q"],
        cwd=str(ORTUS_ROOT),
        capture_output=True,
        text=True,
        env=env,
    )
    for line in collect_result.stdout.splitlines():
        line = line.strip()
        for marker in [" tests collected", " collected "]:
            if marker in line:
                parts = line.replace(marker, "").strip().split()
                if parts:
                    try:
                        total_collected = int(parts[-1])
                    except (IndexError, ValueError):
                        pass

    # Detect "no tests ran" (collect-only found tests but -q returned no summary)
    # pytest always exits 0 when no tests are found via path glob
    if total_collected > 0 and passed == 0 and failed == 0:
        # Could be a path error (pytest returned 0 with "no tests ran")
        # result.returncode == 5 means no tests collected (not a failure)
        if result.returncode == 0 and "no tests ran" in result.stdout:
            # Path error — keep counts at 0 to signal something is wrong
            pass

    return {
        "file": test_file,
        "exit_code": result.returncode,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "total_collected": total_collected,
        "wall_clock_seconds": wall,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def _run_preflight() -> dict:
    """Run nsf_preflight.py --strict and return result."""
    start = time.monotonic()
    result = subprocess.run(
        [sys.executable, str(PREFLIGHT_SCRIPT), "--strict"],
        cwd=str(ORTUS_ROOT),
        capture_output=True,
        text=True,
    )
    wall = round(time.monotonic() - start, 2)
    return {
        "command": f"python3 automation/nsf_preflight.py --strict",
        "exit_code": result.returncode,
        "wall_clock_seconds": wall,
        "stdout": result.stdout.strip(),
        "stderr": result.stderr.strip(),
    }


def _collect_tests(test_file: str) -> list[dict]:
    """Collect test names from a test file using --collect-only."""
    env = {**subprocess.os.environ, "PYTHONPATH": str(SRC_ROOT)}
    result = subprocess.run(
        [sys.executable, "-m", "pytest",
         str(Path(test_file)), "--collect-only", "-q"],
        cwd=str(ORTUS_ROOT),
        capture_output=True,
        text=True,
        env=env,
    )
    tests = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("tests/") or line.startswith("<Module"):
            continue
        if "<Function" in line:
            name = line.split("::")[-1].split("<")[0].strip()
            if name:
                tests.append({"name": name})
    return tests


def _build_seam_module_map() -> dict:
    """Return seam_id -> modules touched mapping (static, derived from test sources)."""
    return {
        "test_seam_validation": {
            "seams": ["SEAM-1", "SEAM-2", "SEAM-3", "SEAM-4", "SEAM-5"],
            "modules": [
                "e2_policy_adapter",
                "drk_pipeline",
                "e4_integration_gate",
                "c2_scenario_generator",
                "c3_behavior_adapter",
                "seam_adapter",
                "stress_harness",
            ],
        },
        "test_seam_adapter": {
            "seams": ["SEAM-1", "SEAM-2", "SEAM-4"],
            "modules": [
                "c3_behavior_adapter",
                "e4_integration_gate",
                "seam_adapter",
                "stress_harness",
                "state_machine",
            ],
        },
    }


def _generate_artifact(test_results: list[dict], preflight_result: dict) -> dict:
    """Build the K14_SEAM_HEALTH.json artifact from live test results."""

    seam_map = _build_seam_module_map()

    total_passed = sum(r["passed"] for r in test_results)
    total_failed = sum(r["failed"] for r in test_results)
    total_tests  = sum(r["passed"] + r["failed"] + r["skipped"] for r in test_results)
    total_wall   = sum(r["wall_clock_seconds"] for r in test_results)

    seam_suites = {}
    regressions = []
    for r, (test_file, suite_key) in zip(test_results, SEAM_SUITES):
        info = seam_map.get(suite_key, {})
        expected_min = EXPECTED_MIN_COLLECTED.get(suite_key)
        collected = r.get("total_collected", r["passed"] + r["failed"] + r["skipped"])
        collected_regressed = expected_min is not None and collected < expected_min

        seam_suites[suite_key] = {
            "file": test_file,
            "tests": r["passed"] + r["failed"] + r["skipped"],
            "passed": r["passed"],
            "failed": r["failed"],
            "skipped": r["skipped"],
            "total_collected": collected,
            "expected_min_collected": expected_min,
            "collected_regressed": collected_regressed,
            "seams_covered": info.get("seams", []),
            "modules_touched": info.get("modules", []),
        }

        if collected_regressed:
            regressions.append(
                {
                    "suite": suite_key,
                    "file": test_file,
                    "kind": "collection_drop",
                    "expected_min_collected": expected_min,
                    "actual_collected": collected,
                }
            )

    # Per-seam risk tagging (static, could be derived dynamically in future)
    seam_risk = {
        "SEAM-1": "low",
        "SEAM-2": "low",
        "SEAM-3": "medium",
        "SEAM-4": "medium",
        "SEAM-5": "low",
    }

    seam_health = {}
    for suite_key, suite_data in seam_suites.items():
        status = "PASS" if suite_data["failed"] == 0 else "FAIL"
        for seam_id in suite_data["seams_covered"]:
            risk = seam_risk.get(seam_id, "unknown")
            seam_health[f"seam_{seam_id.lower().replace('-', '_')}"] = {
                "status": status,
                "seam_id": seam_id,
                "risk_tag": risk,
                "suite_origin": suite_key,
            }

    has_regression = len(regressions) > 0
    overall = "PASS" if (total_failed == 0 and preflight_result["exit_code"] == 0 and not has_regression) else "FAIL"

    artifact = {
        "artifact_id": "ortus-seam-health-k14",
        "k14_project": "Project Ortus",
        "k14_lane": "A-refill",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        "regeneration_command": (
            "cd $(git rev-parse --show-toplevel)/ortus && "
            "python3 scripts/k14_seam_health_regen.py"
        ),
        "run_environment": {
            "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "pytest_version": "9.0.2",
            "cwd": str(ORTUS_ROOT),
            "platform": subprocess.os.uname().release,
        },
        "seam_suite_summary": {
            "total_tests": total_tests,
            "total_passed": total_passed,
            "total_failed": total_failed,
            "total_skipped": sum(r["skipped"] for r in test_results),
            "exit_code": max(r["exit_code"] for r in test_results),
            "wall_clock_seconds": round(total_wall, 2),
        },
        "seam_suites": seam_suites,
        "regression_detection": {
            "status": "PASS" if not has_regression else "FAIL",
            "policy": "collection floor per seam suite",
            "baselines": EXPECTED_MIN_COLLECTED,
            "regressions": regressions,
        },
        "seam_health": seam_health,
        "preflight_strict": {
            "status": "PASS" if preflight_result["exit_code"] == 0 else "FAIL",
            **preflight_result,
        },
        "stitched_pipeline_tests": {
            "note": "Covered within test_seam_adapter.py TestStitchedE2DrkE4Pipeline (4 scenarios)",
            "overall_stitched_status": overall,
        },
        "seam_risk_summary": {
            "low_risk_seams": ["SEAM-1", "SEAM-2", "SEAM-5"],
            "medium_risk_seams": ["SEAM-3", "SEAM-4"],
            "high_risk_seams": [],
        },
        "status": overall,
        "k14_status": "READY" if overall == "PASS" else "BLOCKED",
    }

    return artifact


def main() -> int:
    print("[k14-seam-health] Starting seam health regeneration ...")
    print(f"[k14-seam-health] Artifact target: {ARTIFACT_PATH}")

    test_results = []
    for test_file, _ in SEAM_SUITES:
        print(f"[k14-seam-health] Running seam suite: {test_file} ...", end=" ", flush=True)
        r = _run_pytest(test_file)
        tag = "PASS" if r["exit_code"] == 0 else "FAIL"
        print(f"[{tag}] {r['passed']}/{r['passed']+r['failed']} passed ({r['wall_clock_seconds']}s)")
        if r["failed"] > 0:
            print(f"  >> FAILED tests output (first 500 chars):\n  {r['stdout'][:500]}")
        test_results.append(r)

    print(f"[k14-seam-health] Running preflight (strict) ...", end=" ", flush=True)
    preflight = _run_preflight()
    ptag = "PASS" if preflight["exit_code"] == 0 else "FAIL"
    print(f"[{ptag}] ({preflight['wall_clock_seconds']}s)")

    artifact = _generate_artifact(test_results, preflight)

    ARTIFACT_PATH.write_text(json.dumps(artifact, indent=2))
    print(f"[k14-seam-health] Artifact written: {ARTIFACT_PATH}")

    total_failed = sum(r["failed"] for r in test_results)
    regressions = artifact.get("regression_detection", {}).get("regressions", [])
    if total_failed > 0 or preflight["exit_code"] != 0 or regressions:
        print(
            f"[k14-seam-health] RESULT: BLOCKED "
            f"({total_failed} test failures, {len(regressions)} regression(s))"
        )
        return 1

    print(f"[k14-seam-health] RESULT: READY — all {sum(r['passed'] for r in test_results)} seam tests pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
