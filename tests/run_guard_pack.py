#!/usr/bin/env python3
"""
run_guard_pack.py — G2 Stability & Regression Guard Pack Entrypoint
=====================================================================

Project Ortus G2 Stage 1 — MiniMax lane A refill.

Single command to run all stability and regression guards for
recently-completed A–F modules.

Usage:
    python3 tests/run_guard_pack.py          # full guard pack
    python3 tests/run_guard_pack.py --smoke    # smoke tests only
    python3 tests/run_guard_pack.py --fast     # skip NSF preflight
    python3 tests/run_guard_pack.py --verbose  # verbose pytest output

When to run:
    - After F4 declaration artifacts (this is the primary use case)
    - After any module change in lanes A–F
    - Before tagging a release or merging to main
    - After pulling a large branch that touched multiple phases

Why:
    After F4 declaration, we need a lightweight, fast signal that
    lane saturation is intact and no module has regressed against
    the A→E gate chain. The full test suite takes longer; this
    guard pack is designed to complete in ~30s and catch the most
    likely regressions: import breakage, determinism drift, and
    gate outcome changes.

Exit codes:
    0  — all guards passed
    1  — one or more guards failed (details printed)
    2  — unexpected error (e.g., missing dependencies)
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD_TEST = REPO_ROOT / "tests" / "test_g2_stability_guard.py"


def run_guard(cmd: list[str], *, label: str) -> tuple[bool, float]:
    """Run a command, print label, return (success, elapsed_seconds)."""
    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"  running: {' '.join(cmd)}")
    print(f"{'='*60}")
    t0 = time.monotonic()
    result = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env={**subprocess.os.environ, "PYTHONPATH": "src"},
    )
    elapsed = time.monotonic() - t0
    ok = result.returncode == 0
    status = "✅ PASS" if ok else "❌ FAIL"
    print(f"\n[{status}] {label} ({elapsed:.1f}s)")
    if not ok:
        print(f"stdout:\n{result.stdout}")
        print(f"stderr:\n{result.stderr}")
    return ok, elapsed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run G2 Stability & Regression Guard Pack",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run smoke tests only (skip NSF preflight and cross-module chain)",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Skip NSF preflight (faster, less thorough)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Pass -v to pytest",
    )
    args = parser.parse_args()

    print(f"Ortus G2 Stability Guard Pack")
    print(f"Repo: {REPO_ROOT}")
    print(f"Python: {sys.version.split()[0]}")

    if not GUARD_TEST.exists():
        print(f"ERROR: Guard test not found at {GUARD_TEST}", file=sys.stderr)
        return 2

    results: list[tuple[str, bool, float]] = []

    # --- NSF preflight ---
    if not args.smoke and not args.fast:
        ok, elapsed = run_guard(
            [sys.executable, "automation/nsf_preflight.py", "--strict"],
            label="NSF Preflight (--strict)",
        )
        results.append(("NSF preflight", ok, elapsed))
        if not ok:
            print("\n❌ NSF preflight failed — fix forbidden files before running guard pack")
            return 1

    # --- G2 guard test suite ---
    pytest_args = [sys.executable, "-m", "pytest", str(GUARD_TEST), "-q"]
    if args.verbose:
        pytest_args[pytest_args.index("-q")] = "-v"

    if args.smoke:
        pytest_args.extend(["-k", "Smoke"])

    ok, elapsed = run_guard(pytest_args, label="G2 Stability Guard Suite")
    results.append(("G2 guard suite", ok, elapsed))

    # --- Summary ---
    print(f"\n{'='*60}")
    print("  Guard Pack Summary")
    print(f"{'='*60}")
    total_elapsed = 0.0
    all_passed = True
    for name, ok, elapsed in results:
        mark = "✅" if ok else "❌"
        print(f"  {mark} {name}: {elapsed:.1f}s")
        total_elapsed += elapsed
        if not ok:
            all_passed = False

    print(f"\n  Total time: {total_elapsed:.1f}s")

    if all_passed:
        print("\n✅ All guards passed — lane saturation intact")
        return 0
    else:
        print("\n❌ One or more guards failed — review output above")
        return 1


if __name__ == "__main__":
    sys.exit(main())
