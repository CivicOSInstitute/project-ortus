#!/usr/bin/env python3
"""
PRAESIDIUM P1 Smoke Harness — DRK pipeline gate.

Usage:
    python scripts/p1_praesidium_smoke.py [--verbose]

Exit codes:
    0  — PASS  (pipeline accepts the fixture)
    1  — FAIL  (pipeline rejects or errors)
    2  — ERROR (unexpected runtime error / usage)

The harness runs one deterministic fixture through the full DRK pipeline
and emits a stable digest summary for ops-gating without requiring a
full test suite run.

Fixture: valid_artifact (schema-compliant, no PII, no placeholders).
Expected outcome: verdict.status == "accept".

Digest summary reflects:
  - canonical_input_digest   : SHA-256 of the canonicalized artifact
  - review_id                : deterministic, derived from artifact content
  - pipeline_version         : embedded in provenance
  - verdict_status           : accept | reject | needs_review
  - reason_codes             : sorted list of DRK reason codes (may be empty)
"""

from __future__ import annotations

import hashlib
import json
import sys
import os
import textwrap
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

_SCRIPT_DIR = Path(__file__).resolve().parent
_SRC_DIR = _SCRIPT_DIR.parent / "src"
sys.path.insert(0, str(_SRC_DIR))

from drk_pipeline import DRKPipeline
from e4_integration_gate import evaluate_gate_with_verdict

# ---------------------------------------------------------------------------
# Deterministic fixture
# ---------------------------------------------------------------------------

_FIXTURE = {
    "day": 3,
    "name": "sprint-3-architecture-review",
    "phase": "architecture",
    "status": "complete",
    "owner": "platform-team",
    "created_at": "2026-03-28T12:00:00Z",  # pinned — deterministic
    "notes": "Architecture review for K13 integration lane.",
}

_POLICY_CONTEXT = {
    "required_classification": "internal",
    "retention_ttl_days": 365,
}


def _canonical_digest(data: dict) -> str:
    """SHA-256 hex digest of canonical JSON (sorted keys, ascii-safe)."""
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Smoke run
# ---------------------------------------------------------------------------

def _run_smoke(verbose: bool = False) -> tuple[int, str, dict]:
    """
    Execute the smoke fixture through DRK pipeline.

    Returns:
        (exit_code, outcome_tag, result_dict)
    """
    artifact = _FIXTURE.copy()
    review_id = f"rev_smoke_{_canonical_digest(artifact)[:12]}"
    emitted_at = artifact["created_at"]

    pipeline = DRKPipeline(
        artifact=artifact,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context=_POLICY_CONTEXT,
        reviewed_artifact_ref="artifacts/smoke/p1_praesidium_smoke.json",
        require_policy_context=True,
        require_evidence_refs=True,
    )

    pipeline_result = pipeline.run()
    verdict = pipeline_result["verdict"]

    gate_result = evaluate_gate_with_verdict(
        verdict=verdict,
        reviewed_artifact_ref="artifacts/smoke/p1_praesidium_smoke.json",
        emitted_at=emitted_at,
    )

    if gate_result.passed and gate_result.decision == "pass":
        exit_code = 0
        outcome = "PASS"
    else:
        exit_code = 1
        outcome = "FAIL"

    summary = {
        "canonical_input_digest": _canonical_digest(artifact),
        "review_id": review_id,
        "pipeline_version": pipeline_result.get("pipeline_version", "unknown"),
        "verdict_status": verdict["status"],
        "reason_codes": sorted(verdict.get("reason_codes", [])),
        "gate_decision": gate_result.decision,
        "gate_passed": gate_result.passed,
        "audit_record_digest": gate_result.audit_record.get("audit_record_digest") if gate_result.audit_record else None,
    }

    return exit_code, outcome, summary


# ---------------------------------------------------------------------------
# CLI output
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    verbose = "-v" in argv or "--verbose" in argv

    try:
        exit_code, outcome, summary = _run_smoke(verbose=verbose)
    except Exception as exc:  # pragma: no cover — unexpected runtime failure
        print(f"FAIL  # ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    digest = summary["canonical_input_digest"]

    if verbose:
        print(textwrap.dedent(f"""\
            PRAESIDIUM P1 SMOKE
            {'=' * 50}
            Fixture digest : {digest}
            Review ID      : {summary['review_id']}
            Pipeline ver   : {summary['pipeline_version']}
            Verdict status : {summary['verdict_status']}
            Reason codes   : {summary['reason_codes']}
            Gate decision  : {summary['gate_decision']}
            Gate passed    : {summary['gate_passed']}
            Audit digest   : {summary['audit_record_digest']}
            {'=' * 50}
            {outcome}  # canonical_input_digest={digest}
            """).strip())
    else:
        print(f"{outcome}  # canonical_input_digest={digest}")

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
