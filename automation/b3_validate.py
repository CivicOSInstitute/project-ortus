#!/usr/bin/env python3
"""
B3 Validation Harness — Compiler Validation Script.

Executes the B3 validation test suite and reports results.

Usage:
  python3 automation/b3_validate.py
  python3 automation/b3_validate.py --verbose
  python3 automation/b3_validate.py --harness-only   # skip pytest, just show test list

Requires: pytest, jsonschema

Verify preflight:
  python3 automation/nsf_preflight.py
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_FILE = REPO_ROOT / "tests" / "test_b3_validation_harness.py"


def main() -> int:
    parser = argparse.ArgumentParser(description="B3 Compiler Validation Harness")
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="show all test output (not just failures)"
    )
    parser.add_argument(
        "--harness-only", action="store_true",
        help="list available test cases without running"
    )
    parser.add_argument(
        "--test", "-t", dest="test_name",
        help="run a specific test by name (partial match)"
    )
    args = parser.parse_args()

    if not TEST_FILE.exists():
        print(f"[b3_validate] ERROR: test file not found: {TEST_FILE}", file=sys.stderr)
        return 1

    pytest_args = [str(TEST_FILE)]
    if args.verbose:
        pytest_args.append("-v")
    else:
        pytest_args.append("-v")  # always verbose for harness
    pytest_args.append("--tb=short")

    if args.harness_only:
        print("[b3_validate] Test cases available in test_b3_validation_harness.py:")
        print()
        result = subprocess.run(
            ["python3", "-m", "pytest", str(TEST_FILE), "--collect-only", "-q"],
            capture_output=True, text=True, cwd=REPO_ROOT
        )
        print(result.stdout)
        if result.returncode != 0:
            print(result.stderr, file=sys.stderr)
        return result.returncode

    if args.test_name:
        pytest_args.insert(1, "-k")
        pytest_args.insert(2, args.test_name)

    print("[b3_validate] Starting B3 compiler validation harness...")
    print(f"[b3_validate] Test file: {TEST_FILE}")
    print(f"[b3_validate] Repo root: {REPO_ROOT}")
    print()

    result = subprocess.run(
        ["python3", "-m", "pytest"] + pytest_args,
        cwd=REPO_ROOT,
    )

    print()
    if result.returncode == 0:
        print("[b3_validate] RESULT: ALL TESTS PASSED")
    else:
        print(f"[b3_validate] RESULT: TESTS FAILED (exit {result.returncode})")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
