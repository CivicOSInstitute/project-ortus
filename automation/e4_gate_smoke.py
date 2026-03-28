#!/usr/bin/env python3
"""
E4 Gate CLI smoke runner.

Runs all fixtures in tests/fixtures/e4_gate/ against scripts/e4_gate.py
and validates exit codes + structured JSON output.

Usage:
    python3 automation/e4_gate_smoke.py          # human-readable progress
    python3 automation/e4_gate_smoke.py --ci      # CI-friendly compact output
    python3 automation/e4_gate_smoke.py --verbose  # show stdout/stderr on failure

Exit codes:
    0  All smoke cases pass
    1  One or more smoke cases failed
    2  Setup / invocation error
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ORTUS_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = ORTUS_ROOT / "tests" / "fixtures" / "e4_gate"
CLI_SCRIPT = ORTUS_ROOT / "scripts" / "e4_gate.py"

# Deterministic fixture index: (filename, subcommand, expected_exit, expected_pass)
# expected_pass maps directly to: pass=True → exit 0, pass=False → exit 1
SMOKE_CASES = [
    # verdict cases
    ("verdict_accept_clean.json",             "verdict",  0, True,  "accept + empty codes → pass"),
    ("verdict_accept_with_codes.json",       "verdict",  0, True,  "accept + UNK001 → pass"),
    ("verdict_reject_pol003.json",           "verdict",  1, False, "reject + POL003 → block"),
    ("verdict_needs_review_gvn002.json",     "verdict",  1, False, "needs_review + GVN002 → block"),
    ("verdict_needs_review_qlt001.json",     "verdict",  0, True,  "needs_review + QLT001 → informational pass"),
    ("verdict_accept_invalid_status.json",   "verdict",  1, False, "UNKNOWN status → block"),
    # artifact cases: blocked by contract_evaluation applying drk_verdict.schema.json
    # instead of artifact.schema.json (known gap — see fixtures/README.md)
    ("artifact_clean.json",                  "artifact", 0, True,  "clean artifact → PASS (artifact.schema.json: contract passes, no policy violations)"),
    ("artifact_pii_notes.json",              "artifact", 1, False, "PII artifact → BLOCK at policy (POL003; contract passes with artifact.schema.json)"),
    # artifact cases: pass contract, fail at policy_evaluation
    # post-schema-routing-fix expectations (schema-routing routes to artifact.schema.json)
    ("artifact_pol001_classification.json",  "artifact", 1, False, "restricted classification → BLOCK at policy (POL001; pass contract)"),
    ("artifact_pol002_retention.json",       "artifact", 1, False, "TTL exceeded → BLOCK at policy (POL002; pass contract)"),
]

# Additional JSON structure checks keyed by fixture name
STRUCTURE_CHECKS = {
    "verdict_accept_clean.json": {
        "decision": "pass",
        "passed": True,
        "verdict_status": "accept",
        "gate_action": "always_block",
        "informational_route": False,
        "reason_codes": [],
        "audit_record": dict,  # must be present, value is a dict
    },
    "verdict_reject_pol003.json": {
        "decision": "block",
        "passed": False,
        "verdict_status": "reject",
        "gate_action": "always_block",
        "informational_route": False,
        "reason_codes": list,
    },
    "verdict_needs_review_gvn002.json": {
        "decision": "block",
        "passed": False,
        "verdict_status": "needs_review",
        "gate_action": "review_required",
        "informational_route": False,
    },
    "verdict_needs_review_qlt001.json": {
        "decision": "pass",
        "passed": True,
        "gate_action": "informational",
        "informational_route": True,
    },
    "verdict_accept_invalid_status.json": {
        "decision": "block",
        "passed": False,
    },
    # artifact_clean: passes contract (artifact.schema.json) and has no policy violations
    "artifact_clean.json": {
        "decision": "pass",
        "passed": True,
        "verdict_status": "accept",
        "gate_action": "always_block",
        "informational_route": False,
        "reason_codes": list,
    },
    "artifact_pii_notes.json": {
        "decision": "block",
        "passed": False,
        "verdict_status": "reject",
        "gate_action": "always_block",
        "reason_codes": list,  # will contain SCH001; post-fix: POL003
    },
    # artifact fixtures: pass contract, fail at policy_evaluation (post-schema-routing-fix)
    "artifact_pol001_classification.json": {
        "decision": "block",
        "passed": False,
        "verdict_status": "reject",
        "gate_action": "always_block",
        "reason_codes": list,  # will contain POL001
    },
    "artifact_pol002_retention.json": {
        "decision": "block",
        "passed": False,
        "verdict_status": "reject",
        "gate_action": "always_block",
        "reason_codes": list,  # will contain POL002
    },
}


def run_cli(subcommand: str, fixture_path: Path) -> tuple[subprocess.CompletedProcess, str]:
    """Run e4_gate.py with --json-output and return (process, fixture_name)."""
    cmd = [
        sys.executable, str(CLI_SCRIPT),
        "--json-output",
        subcommand,
        str(fixture_path),
    ]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=str(ORTUS_ROOT),
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Timeout after 30s: {' '.join(cmd)}")
    return r, fixture_path.name


def check_structure(fixture_name: str, data: dict) -> list[str]:
    """Check JSON output structure. Returns list of error messages (empty = OK)."""
    errors = []
    checks = STRUCTURE_CHECKS.get(fixture_name, {})
    for key, expected in checks.items():
        if key not in data:
            errors.append(f"missing field: {key}")
            continue
        val = data[key]
        if expected is dict and not isinstance(val, dict):
            errors.append(f"field {key!r}: expected dict, got {type(val).__name__}")
        elif expected is list and not isinstance(val, list):
            errors.append(f"field {key!r}: expected list, got {type(val).__name__}")
        elif expected not in (dict, list) and val != expected:
            errors.append(f"field {key!r}: expected {expected!r}, got {val!r}")
    return errors


def run_smoke(*, ci_mode: bool = False, verbose: bool = False) -> tuple[int, int, int]:
    """
    Run all smoke cases. Returns (passed, failed, errors).
    errors = setup/invocation failures (distinct from test failures).
    """
    if not CLI_SCRIPT.exists():
        print(f"[ERROR] CLI script not found: {CLI_SCRIPT}", file=sys.stderr)
        return 0, 0, 1

    if not FIXTURES_DIR.exists():
        print(f"[ERROR] Fixtures directory not found: {FIXTURES_DIR}", file=sys.stderr)
        return 0, 0, 1

    passed = 0
    failed = 0
    errors = 0

    for fixture_file, subcommand, expected_exit, expected_pass, description in SMOKE_CASES:
        fixture_path = FIXTURES_DIR / fixture_file
        if not fixture_path.exists():
            print(f"[ERROR] Fixture not found: {fixture_path}", file=sys.stderr)
            errors += 1
            continue

        try:
            r, name = run_cli(subcommand, fixture_path)
        except RuntimeError as exc:
            print(f"[ERROR] {name}: {exc}", file=sys.stderr)
            errors += 1
            continue

        actual_exit = r.returncode
        exit_ok = actual_exit == expected_exit

        # Parse JSON if --json-output was used
        struct_ok = True
        struct_errors: list[str] = []
        if r.stdout.strip().startswith("{") and exit_ok:
            try:
                data = json.loads(r.stdout)
                struct_errors = check_structure(fixture_file, data)
                struct_ok = len(struct_errors) == 0
            except json.JSONDecodeError as exc:
                struct_errors = [f"JSON parse error: {exc}"]
                struct_ok = False

        ok = exit_ok and struct_ok

        if ci_mode:
            # Compact CI line
            status = "PASS" if ok else "FAIL"
            details = []
            if not exit_ok:
                details.append(f"exit={actual_exit}(expected {expected_exit})")
            if not struct_ok:
                details.append(f"struct: {'; '.join(struct_errors)}")
            detail_str = f" | {', '.join(details)}" if details else ""
            print(f"{'✓' if ok else '✗'} {name}: {status}{detail_str}")
        else:
            # Human-readable
            icon = "✓" if ok else "✗"
            print(f"[{icon}] {fixture_file}: {description}")
            print(f"    exit: {actual_exit} (expected {expected_exit})")
            if not struct_ok:
                for se in struct_errors:
                    print(f"    struct: {se}")
            if verbose and not ok:
                if r.stdout:
                    print(f"    stdout: {r.stdout[:300]}")
                if r.stderr:
                    print(f"    stderr: {r.stderr[:300]}")

        if ok:
            passed += 1
        else:
            failed += 1

    return passed, failed, errors


def main() -> int:
    parser = argparse.ArgumentParser(description="E4 Gate CLI smoke runner")
    parser.add_argument("--ci", action="store_true",
                        help="Compact CI-friendly output")
    parser.add_argument("--verbose", action="store_true",
                        help="Show stdout/stderr on failure")
    args = parser.parse_args()

    passed, failed, errs = run_smoke(ci_mode=args.ci, verbose=args.verbose)

    if errs > 0:
        print(f"\n[ABORT] {errs} setup/invocation error(s)", file=sys.stderr)
        return 2

    total = passed + failed
    if failed == 0:
        print(f"\n[OK] {passed}/{total} smoke cases passed")
        return 0
    else:
        print(f"\n[FAIL] {failed}/{total} smoke cases failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
