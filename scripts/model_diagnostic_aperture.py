#!/usr/bin/env python3
"""
Model Diagnostic Aperture — Backend Diagnostic Gate
====================================================

Runs the E4 Integration Gate against a deterministic fixture and emits a
structured diagnostic report with a stable, versioned JSON schema.

This script is the canonical CLI entry point for the model-diagnostic gate.
It is idempotent and deterministic — same inputs always produce the same
artifact content (excluding `generated_at` which is updated on each run).

Usage:
    python scripts/model_diagnostic_aperture.py [--output DIR] [--dry-run] [--verbose]

    --output DIR   Write report to DIR/model_diagnostic_report.json (default: artifacts/diagnostics/)
    --dry-run      Run the gate without writing any files
    --verbose      Print per-gate stage details to stdout

Exit codes:
    0  — all diagnostic gates passed (decision=pass)
    1  — one or more gates blocked or errored
    2  — input/argument error
    3  — unexpected runtime error

Stable schema contract:
    model_diagnostic_report.json conforms to schema:
      schemas/model_diagnostic_report.schema.json
    Schema is versioned at report["schema_version"] (semver).
    Breaking changes to the schema require a schema_version bump.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

_SCRIPT_DIR = Path(__file__).resolve().parent
_ORTUS_ROOT = _SCRIPT_DIR.parent
_SRC_DIR = _ORTUS_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from e4_integration_gate import (
    ACCEPT,
    BLOCKED_REJECT,
    BLOCKED_NEEDS_REVIEW,
    GATE_VERSION,
    evaluate_gate,
    evaluate_gate_with_verdict,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCRIPT_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0.0"
ORTUS_VERSION = "1.0.0"

# Exit codes
EXIT_PASS  = 0
EXIT_BLOCK = 1
EXIT_USAGE = 2
EXIT_ERROR = 3

# ---------------------------------------------------------------------------
# Deterministic fixture — must remain stable across runs
# ---------------------------------------------------------------------------

_DIAGNOSTIC_FIXTURE = {
    "day": 3,
    "name": "model-diagnostic-aperture-fixture",
    "phase": "diagnostic",
    "status": "complete",
    "owner": "ortus-system",
    "created_at": "2026-03-28T12:00:00Z",
    "notes": "Deterministic fixture for model diagnostic aperture gate.",
}

_DIAGNOSTIC_POLICY = {
    "required_classification": "internal",
    "retention_ttl_days": 90,
    "allow_audit": True,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _canonical_digest(data: dict) -> str:
    """SHA-256 hex digest of canonical JSON (sorted keys, ascii-safe)."""
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _load_json(source: str | None, kind: str) -> dict:
    """Parse JSON from a string or from a file path."""
    if not source:
        raise ValueError(f"{kind} argument is required")
    try:
        return json.loads(source)
    except json.JSONDecodeError:
        pass
    p = Path(source)
    if p.exists():
        with open(p) as f:
            return json.load(f)
    raise ValueError(f"{kind} is neither valid JSON nor an existing file path: {source!r}")


# ---------------------------------------------------------------------------
# Diagnostic gate stages
# ---------------------------------------------------------------------------

def _stage_1_fresh_artifact_gate() -> dict:
    """Stage 1: E4 gate against the fresh diagnostic fixture (no prior verdict)."""
    start = time.monotonic()
    result = evaluate_gate(
        artifact=_DIAGNOSTIC_FIXTURE,
        reviewed_artifact_ref=None,
        policy_context=_DIAGNOSTIC_POLICY,
        require_policy_context=False,
        require_evidence_refs=False,
    )
    wall_ms = round((time.monotonic() - start) * 1000, 2)
    return {
        "stage": 1,
        "stage_name": "fresh_artifact_gate",
        "description": "E4 gate evaluation against the diagnostic fixture without prior verdict",
        "verdict_status": result.verdict_status,
        "gate_decision": result.decision,
        "gate_passed": result.passed,
        "gate_action": result.gate_action,
        "reason_codes": sorted(result.reason_codes),
        "reason": result.reason,
        "review_id": result.review_id,
        "informational_route": result.informational_route,
        "wall_clock_ms": wall_ms,
        "audit_record": result.audit_record,
    }


def _stage_2_pre_verdict_gate() -> dict:
    """Stage 2: E4 gate with a pre-supplied 'accept' verdict dict."""
    start = time.monotonic()
    verdict = {
        "status": "accept",
        "reason_codes": ["DIAG001"],
        "review_id": "diag-verdict-001",
    }
    result = evaluate_gate_with_verdict(
        verdict=verdict,
        reviewed_artifact_ref="ortus:fixture:model-diagnostic-aperture",
    )
    wall_ms = round((time.monotonic() - start) * 1000, 2)
    return {
        "stage": 2,
        "stage_name": "pre_verdict_accept_gate",
        "description": "E4 gate with pre-supplied accept verdict and reason code DIAG001",
        "verdict_status": result.verdict_status,
        "gate_decision": result.decision,
        "gate_passed": result.passed,
        "gate_action": result.gate_action,
        "reason_codes": sorted(result.reason_codes),
        "reason": result.reason,
        "review_id": result.review_id,
        "informational_route": result.informational_route,
        "wall_clock_ms": wall_ms,
        "audit_record": result.audit_record,
    }


def _stage_3_reject_verdict_gate() -> dict:
    """Stage 3: E4 gate with a pre-supplied 'reject' verdict — must block."""
    start = time.monotonic()
    verdict = {
        "status": "reject",
        "reason_codes": ["DIAG002", "DIAG003"],
        "review_id": "diag-verdict-002",
    }
    result = evaluate_gate_with_verdict(
        verdict=verdict,
        reviewed_artifact_ref="ortus:fixture:model-diagnostic-aperture-reject",
    )
    wall_ms = round((time.monotonic() - start) * 1000, 2)
    return {
        "stage": 3,
        "stage_name": "pre_verdict_reject_gate",
        "description": "E4 gate with pre-supplied reject verdict — must block",
        "verdict_status": result.verdict_status,
        "gate_decision": result.decision,
        "gate_passed": result.passed,
        "gate_action": result.gate_action,
        "reason_codes": sorted(result.reason_codes),
        "reason": result.reason,
        "review_id": result.review_id,
        "informational_route": result.informational_route,
        "wall_clock_ms": wall_ms,
        "audit_record": result.audit_record,
    }


def _stage_4_needs_review_gate() -> dict:
    """Stage 4: E4 gate with a pre-supplied 'needs_review' verdict — must block."""
    start = time.monotonic()
    verdict = {
        "status": "needs_review",
        "reason_codes": ["DIAG004"],
        "review_id": "diag-verdict-003",
    }
    result = evaluate_gate_with_verdict(
        verdict=verdict,
        reviewed_artifact_ref="ortus:fixture:model-diagnostic-aperture-review",
    )
    wall_ms = round((time.monotonic() - start) * 1000, 2)
    return {
        "stage": 4,
        "stage_name": "pre_verdict_needs_review_gate",
        "description": "E4 gate with pre-supplied needs_review verdict — must block",
        "verdict_status": result.verdict_status,
        "gate_decision": result.decision,
        "gate_passed": result.passed,
        "gate_action": result.gate_action,
        "reason_codes": sorted(result.reason_codes),
        "reason": result.reason,
        "review_id": result.review_id,
        "informational_route": result.informational_route,
        "wall_clock_ms": wall_ms,
        "audit_record": result.audit_record,
    }


def _run_all_stages(verbose: bool = False) -> list[dict]:
    """Run all diagnostic gate stages in deterministic order."""
    stages = [
        _stage_1_fresh_artifact_gate,
        _stage_2_pre_verdict_gate,
        _stage_3_reject_verdict_gate,
        _stage_4_needs_review_gate,
    ]
    results = []
    for i, stage_fn in enumerate(stages, start=1):
        if verbose:
            print(f"[aperture] running stage {i}: {stage_fn.__name__} ...", end=" ", flush=True)
        result = stage_fn()
        results.append(result)
        if verbose:
            tag = "PASS" if result["gate_passed"] else "BLOCK"
            print(f"[{tag}] {result['gate_decision']} ({result['wall_clock_ms']}ms)")
    return results


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------

def _build_report(stage_results: list[dict], dry_run: bool = False) -> dict:
    """Assemble the stable-schema diagnostic report."""

    fixture_digest = _canonical_digest(_DIAGNOSTIC_FIXTURE)

    passed_stages = [s for s in stage_results if s["gate_passed"]]
    blocked_stages = [s for s in stage_results if not s["gate_passed"]]

    overall_passed = (
        len(blocked_stages) == 0
        and len(passed_stages) == len(stage_results)
    )

    # Schema contract keys in deterministic order
    return {
        # Schema identity
        "schema_version": SCHEMA_VERSION,
        # Report identity
        "artifact_id": "model-diagnostic-report",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        "generated_by": "model_diagnostic_aperture",
        "script_version": SCRIPT_VERSION,
        "ortus_version": ORTUS_VERSION,
        "gate_version": GATE_VERSION,
        # Inputs
        "fixture_digest": fixture_digest,
        "policy_digest": _canonical_digest(_DIAGNOSTIC_POLICY),
        # Summary
        "overall_passed": overall_passed,
        "total_stages": len(stage_results),
        "stages_passed": len(passed_stages),
        "stages_blocked": len(blocked_stages),
        "stages": stage_results,
        # Diagnostic info
        "dry_run": dry_run,
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _format_human(report: dict) -> str:
    overall = "PASS" if report["overall_passed"] else "BLOCK"
    lines = [
        f"[model-diagnostic-aperture] {SCRIPT_VERSION}",
        f"  schema_version : {report['schema_version']}",
        f"  fixture_digest  : {report['fixture_digest'][:16]}...",
        f"  overall         : {overall}",
        f"  stages          : {report['stages_passed']}/{report['total_stages']} passed",
    ]
    for s in report["stages"]:
        tag = "PASS" if s["gate_passed"] else "BLOCK"
        lines.append(
            f"    [{tag}] stage_{s['stage']} {s['stage_name']} "
            f"| verdict={s['verdict_status']} | action={s['gate_action']} "
            f"| codes={s['reason_codes']}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        prog="model_diagnostic_aperture.py",
        description="Model Diagnostic Aperture — backend diagnostic gate CLI",
    )
    parser.add_argument(
        "--output",
        metavar="DIR",
        default=str(_ORTUS_ROOT / "artifacts" / "diagnostics"),
        help="Output directory for model_diagnostic_report.json",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run the gate without writing any files",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print per-stage details to stdout",
    )
    parser.add_argument(
        "--json-output",
        action="store_true",
        help="Print full report as JSON to stdout",
    )

    args = parser.parse_args()

    try:
        stage_results = _run_all_stages(verbose=args.verbose)
        report = _build_report(stage_results, dry_run=args.dry_run)

        if args.json_output:
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return EXIT_PASS if report["overall_passed"] else EXIT_BLOCK

        if args.verbose or not args.dry_run:
            print(_format_human(report))

        if not args.dry_run:
            output_dir = Path(args.output)
            output_dir.mkdir(parents=True, exist_ok=True)
            output_path = output_dir / "model_diagnostic_report.json"
            output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
            if not args.verbose:
                print(f"[model-diagnostic-aperture] Report written: {output_path}")

        return EXIT_PASS if report["overall_passed"] else EXIT_BLOCK

    except ValueError as exc:
        print(f"[ERROR] usage: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except Exception as exc:
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
