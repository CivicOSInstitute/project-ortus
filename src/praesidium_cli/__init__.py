"""
PRAESIDIUM MVP — CLI Entry Point.

Deterministic review path: reads an artifact, runs the DRK audit trace pipeline,
emits a trace artifact and audit artifact reference.

Usage:
    python -m praesidium_cli --artifact <path> [--policy-context <path>]
                                [--output <dir>] [--review-id <id>]
                                [--require-policy-context] [--require-evidence-refs]
                                [--emit-trace] [--emit-audit] [--validate-only]

    # Via ortus module:
    python -m ortus --artifact <path> [...]

    # Direct script:
    python src/praesidium_cli/__main__.py --artifact <path> [...]

Deny-by-default:
    Missing --artifact → exit 1 with usage.
    Artifact file not found → exit 1.
    JSON parse failure → exit 1.
    require_policy_context=True but no policy_context → FailSafeRejection captured,
      audit artifact emitted with reject verdict.

Exit codes:
    0  — audit trace artifact emitted (verdict may be accept/reject/needs_review)
    1  — missing required input, file not found, JSON parse error, unexpected exception
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Core imports — deterministic review path
# ---------------------------------------------------------------------------

from audit_trace import emit_audit_trace, validate_audit_trace_artifact
from model_diagnostic_gate import run_diagnostic_gate, format_gate_status_line, GateStatus
from drk_pipeline import FailSafeRejection, PipelineStageError, PolicyViolation
from praesidium_contract import emit_praesidium_summary, validate_summary

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_OUTPUT_DIR = Path.cwd()
AUDIT_TRACE_FILENAME = "praesidium_audit_trace.json"
TRACE_FILENAME = "praesidium_trace.json"
PROVENANCE_FILENAME = "praesidium_provenance.json"
SUMMARY_FILENAME = "praesidium_summary.json"


# ---------------------------------------------------------------------------
# Artifact loading
# ---------------------------------------------------------------------------

def load_artifact(path: Path | None) -> dict:
    """Load and parse a JSON artifact file. Dies with a clear message on failure."""
    if path is None:
        raise ValueError("path must not be None")
    if not path.exists():
        sys.exit(f"praesidium: error: artifact file not found: {path}")
    try:
        with open(path) as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        sys.exit(f"praesidium: error: failed to parse {path}: {exc}")


def load_policy_context(path: Path | None) -> dict | None:
    """Load an optional JSON policy context file. Dies on parse failure."""
    if path is None:
        return None
    if not path.exists():
        sys.exit(f"praesidium: error: policy-context file not found: {path}")
    try:
        with open(path) as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        sys.exit(f"praesidium: error: failed to parse policy-context {path}: {exc}")


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def _fmt_ts(ts: str) -> str:
    """Format ISO-8601 UTC timestamp for display."""
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return ts


def print_summary(
    audit_artifact: dict,
    trace_artifact_path: Path | None,
    summary_path: Path | None,
    args: argparse.Namespace,
) -> None:
    """Print a human-readable review summary to stdout."""
    verdict = audit_artifact.get("verdict", {})
    status = verdict.get("status", "unknown")
    reason_codes = verdict.get("reason_codes", [])
    review_id = audit_artifact.get("review_id", "n/a")
    digest = audit_artifact.get("digest", "n/a")
    audit_digest = audit_artifact.get("audit_artifact_digest", "n/a")
    emitted_at = _fmt_ts(audit_artifact.get("emitted_at", ""))
    stage_count = audit_artifact.get("stage_count", 0)
    stages = audit_artifact.get("stages", [])

    print("=" * 60)
    print("PRAESIDIUM — Deterministic Review Summary")
    print("=" * 60)
    print(f"  review_id            : {review_id}")
    print(f"  status               : {status}")
    print(f"  reason_codes         : {reason_codes or '(none)'}")
    print(f"  severity             : {verdict.get('severity', 'n/a')}")
    print(f"  category             : {verdict.get('category', 'n/a')}")
    print(f"  ingress_digest       : {digest}")
    print(f"  audit_artifact_digest: {audit_digest}")
    print(f"  stages run           : {stage_count} / {len(stages)}")
    print(f"  emitted_at           : {emitted_at}")

    if args.emit_trace and trace_artifact_path:
        print(f"  trace_artifact       : {trace_artifact_path}")
    print(f"  audit_artifact       : {args.output / AUDIT_TRACE_FILENAME}")
    if summary_path:
        print(f"  summary_artifact     : {summary_path}")
    print("=" * 60)


def write_artifacts(
    audit_artifact: dict,
    trace_entries: list[dict] | None,
    summary: dict | None,
    output_dir: Path,
) -> tuple[Path, Path | None, Path | None]:
    """
    Write audit (and optionally trace + summary) artifacts to disk.

    Returns (audit_path, trace_path, summary_path).
    summary_path is None when summary is None.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    # Write the audit trace artifact
    audit_path = output_dir / AUDIT_TRACE_FILENAME
    with open(audit_path, "w") as f:
        json.dump(audit_artifact, f, indent=2, sort_keys=True)

    trace_path = None
    if trace_entries is not None:
        trace_payload = {
            "review_id": audit_artifact.get("review_id"),
            "digest": audit_artifact.get("digest"),
            "trace_entries": trace_entries,
            "emitted_at": audit_artifact.get("emitted_at"),
        }
        trace_path = output_dir / TRACE_FILENAME
        with open(trace_path, "w") as f:
            json.dump(trace_payload, f, indent=2, sort_keys=True)

    summary_path = None
    if summary is not None:
        summary_path = output_dir / SUMMARY_FILENAME
        with open(summary_path, "w") as f:
            json.dump(summary, f, indent=2, sort_keys=True)

    return audit_path, trace_path, summary_path


# ---------------------------------------------------------------------------
# Deterministic review path
# ---------------------------------------------------------------------------

def run_review(
    artifact: dict,
    args: argparse.Namespace,
) -> tuple[dict, list[dict] | None, str]:
    """
    Execute the deterministic review path and return the audit artifact,
    raw trace entries list (for optional trace emission), and emitted_at string.

    Captures FailSafeRejection, PolicyViolation, and PipelineStageError
    gracefully — the audit artifact is always emitted with a valid reject
    verdict regardless of where the pipeline exits.
    """
    # Keep emitted_at deterministic when a fixed review_id is provided.
    # This prevents replay drift for repeated runs of the same artifact.
    artifact_created_at = artifact.get("created_at") if isinstance(artifact, dict) else None
    if args.review_id and isinstance(artifact_created_at, str) and artifact_created_at.strip():
        emitted_at = artifact_created_at.replace("+00:00", "Z")
    else:
        emitted_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _fp(d: dict) -> str:
        return hashlib.sha256(
            json.dumps(d, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    try:
        audit_artifact = emit_audit_trace(
            artifact=artifact,
            review_id=args.review_id or None,
            emitted_at=emitted_at,
            policy_context=args.policy_context,
            reviewed_artifact_ref=str(args.artifact),
            require_policy_context=args.require_policy_context,
            require_evidence_refs=args.require_evidence_refs,
        )
        trace_entries = audit_artifact.get("trace_entries")

    except FailSafeRejection as exc:
        # A3 fail-safe: no policy context when one was required.
        review_id = args.review_id or str(uuid.uuid4())
        digest = _fp(artifact)
        audit_artifact = {
            "review_id": review_id,
            "digest": digest,
            "trace_entries": [],
            "verdict": {
                "review_id": review_id,
                "status": "reject",
                "reason_codes": ["GVN001"],
                "severity": "major",
                "category": "governance",
                "remediation_hint": (
                    "Supply a valid policy_context via --policy-context "
                    "to authorize this review."
                ),
                "emitted_at": emitted_at,
            },
            "stages": [],
            "stage_count": 0,
            "emitted_at": emitted_at,
            "fail_safe_reasons": [{"code": "GVN001", "reason": str(exc)}],
        }
        audit_artifact["audit_artifact_digest"] = _fp(
            {k: v for k, v in audit_artifact.items() if k != "audit_artifact_digest"}
        )
        trace_entries = []

    except PolicyViolation as exc:
        review_id = args.review_id or str(uuid.uuid4())
        digest = _fp(artifact)
        codes = [v["code"] for v in exc.violations]
        sev = exc.violations[0].get("severity", "major") if exc.violations else "major"
        audit_artifact = {
            "review_id": review_id,
            "digest": digest,
            "trace_entries": [],
            "verdict": {
                "review_id": review_id,
                "status": "reject",
                "reason_codes": codes,
                "severity": sev,
                "category": "policy_violation",
                "emitted_at": emitted_at,
            },
            "stages": [],
            "stage_count": 0,
            "emitted_at": emitted_at,
        }
        audit_artifact["audit_artifact_digest"] = _fp(
            {k: v for k, v in audit_artifact.items() if k != "audit_artifact_digest"}
        )
        trace_entries = []

    except PipelineStageError as exc:
        sys.exit(
            f"praesidium: pipeline stage error [{exc.stage}]: {exc.reason}"
            + (f": {exc.detail}" if exc.detail else "")
        )

    except Exception as exc:
        sys.exit(f"praesidium: unexpected error during review: {exc}")

    return audit_artifact, trace_entries, emitted_at


# ---------------------------------------------------------------------------
# CLI argument parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="praesidium",
        description="PRAESIDIUM MVP — Deterministic DRK review and audit trace.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exit codes:
  0 — audit artifact emitted (verdict may be accept/reject/needs_review)
  1 — missing required input, file not found, parse error, unexpected exception

Examples:
  praesidium --artifact artifact.json
  praesidium --artifact artifact.json --policy-context governance.json
  praesidium --artifact artifact.json --require-policy-context --output ./audit/
  praesidium --artifact artifact.json --emit-trace --emit-audit
        """,
    )

    parser.add_argument(
        "--artifact", "-a",
        type=Path,
        default=None,
        metavar="PATH",
        help="Path to the JSON artifact to review "
             "(required unless --validate-only-artifact is used).",
    )
    parser.add_argument(
        "--policy-context", "-p",
        type=Path,
        required=False,
        metavar="PATH",
        dest="policy_context_path",
        help="Path to an optional JSON governance policy context file.",
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        required=False,
        default=DEFAULT_OUTPUT_DIR,
        metavar="DIR",
        dest="output",
        help=f"Output directory for artifacts (default: current working directory).",
    )
    parser.add_argument(
        "--review-id", "-r",
        type=str,
        required=False,
        metavar="ID",
        help="Explicit review identifier (UUID recommended). "
             "Auto-generated if not provided.",
    )
    parser.add_argument(
        "--require-policy-context",
        action="store_true",
        help="Deny acceptance when no policy context is supplied.",
    )
    parser.add_argument(
        "--require-evidence-refs",
        action="store_true",
        help="Require reviewed_artifact_ref in the pipeline.",
    )
    parser.add_argument(
        "--emit-trace",
        action="store_true",
        help="Also emit the raw trace entries artifact alongside the audit artifact.",
    )
    parser.add_argument(
        "--emit-audit",
        action="store_true",
        default=True,
        help="Emit the audit trace artifact (default: True). "
             "Provided for symmetry with --emit-trace.",
    )
    parser.add_argument(
        "--validate-only-artifact",
        type=Path,
        required=False,
        metavar="PATH",
        help="Validate a pre-existing audit trace artifact file.",
    )
    parser.add_argument(
        "--diagnostic-gate",
        action="store_true",
        help="Run the model diagnostic gate before the review pipeline. "
             "Emits gate status to stdout without blocking (non-strict mode).",
    )
    parser.add_argument(
        "--diagnostic-gate-strict",
        action="store_true",
        help="Run the model diagnostic gate in strict mode: BLOCKED providers "
             "cause sys.exit before the review pipeline runs. "
             "Implies --diagnostic-gate.",
    )

    return parser


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # Deny-by-default: --artifact required unless validating a pre-existing artifact.
    if not args.validate_only_artifact and args.artifact is None:
        parser.error("the following arguments are required: --artifact/-a")

    # Validate-only mode: validate a pre-existing audit artifact without running the pipeline.
    if args.validate_only_artifact:
        path = args.validate_only_artifact
        if not path.exists():
            sys.exit(f"praesidium: error: artifact file not found: {path}")
        try:
            with open(path) as f:
                artifact = json.load(f)
        except json.JSONDecodeError as exc:
            sys.exit(f"praesidium: error: failed to parse {path}: {exc}")

        try:
            result = validate_audit_trace_artifact(artifact)
            print(f"praesidium: audit artifact valid: {path}")
            print(f"  review_id : {result['artifact']['review_id']}")
            print(f"  digest    : {result['artifact']['digest']}")
            print(f"  verdict   : {result['artifact']['verdict']['status']}")
            print(f"  stages    : {result['artifact']['stage_count']}")
            return 0
        except ValueError as exc:
            sys.exit(f"praesidium: validation failed: {exc}")

    # Load inputs
    artifact = load_artifact(args.artifact)
    args.policy_context = load_policy_context(args.policy_context_path)

    # ── Optional: model diagnostic gate ───────────────────────────────────────
    # Run the diagnostic gate before the review pipeline when requested.
    # Non-strict (--diagnostic-gate only): emit status, always continue.
    # Strict (--diagnostic-gate-strict): if any provider is BLOCKED, exit before pipeline.
    if args.diagnostic_gate or args.diagnostic_gate_strict:
        gate_strict = args.diagnostic_gate_strict
        gate_result = run_diagnostic_gate(strict=gate_strict)
        print(format_gate_status_line(gate_result))
        if gate_strict and not gate_result.allow_reasoning:
            sys.exit(
                f"praesidium: diagnostic gate BLOCKED — "
                f"allow_reasoning={gate_result.allow_reasoning} | {gate_result.summary}"
            )

    # Run deterministic review path
    audit_artifact, trace_entries, emitted_at = run_review(artifact, args)

    # ── Emit PRAESIDIUM summary contract ─────────────────────────────────
    verdict_status = audit_artifact.get("verdict", {}).get("status", "unknown")
    review_id_raw = audit_artifact["review_id"]

    # Ensure verdict.review_id is set from the authoritative artifact-level field
    # (the DRK pipeline does not propagate review_id into the verdict sub-object;
    # the audit cross-check in validate_summary requires it for run_id consistency).
    # Set it BEFORE deriving run_id so both the summary and the cross-check
    # derive from the same value.
    if "review_id" not in audit_artifact.get("verdict", {}):
        audit_artifact["verdict"]["review_id"] = review_id_raw

    # Use verdict.review_id (not the raw artifact field) for run_id derivation,
    # so the summary and cross-check are always consistent.
    verdict_review_id = audit_artifact["verdict"]["review_id"]

    # Derive a valid 8-char hex run_id from verdict_review_id.
    def _is_8hex(s: str) -> bool:
        return len(s) == 8 and all(c in "0123456789abcdef" for c in s.lower())

    if _is_8hex(verdict_review_id):
        run_id = verdict_review_id.lower()
    else:
        run_id = hashlib.sha256(verdict_review_id.encode()).hexdigest()[:8]

    summary = emit_praesidium_summary(
        run_id=run_id,
        run_label=f"praesidium-cli-run-{run_id}",
        verdict=audit_artifact["verdict"],
        audit_trace_artifact=audit_artifact,
        stages_completed=audit_artifact.get("stages", []),
        gate_status="not_run",
        gate_passed=False,
        ledger_status="not_required",
        total_artifacts=1,
        artifacts_accepted=1 if verdict_status == "accept" else 0,
        artifacts_rejected=1 if verdict_status == "reject" else 0,
        artifacts_needs_review=1 if verdict_status == "needs_review" else 0,
        _run_at=emitted_at,
    )

    # ── Enforce audit cross-check before write-out ──────────────────────────
    # validate_summary runs schema validation, cross-field consistency checks,
    # and the audit_trace_artifact cross-check (digest linkage + run_id/review_id
    # consistency). Raising ValueError here blocks write-out if the summary
    # does not correspond to the actual in-memory audit artifact.
    try:
        validate_summary(summary, audit_trace_artifact=audit_artifact)
    except ValueError as exc:
        sys.exit(f"praesidium: validation failed: {exc}")

    # Write artifacts
    audit_path, trace_path, summary_path = write_artifacts(
        audit_artifact,
        trace_entries if args.emit_trace else None,
        summary,
        args.output,
    )

    # Print summary
    print_summary(audit_artifact, trace_path, summary_path, args)

    # Emit structured reference line for machine consumption
    ref = {
        "review_id": audit_artifact["review_id"],
        "digest": audit_artifact["digest"],
        "audit_artifact_digest": audit_artifact["audit_artifact_digest"],
        "verdict": verdict_status,
        "reason_codes": audit_artifact["verdict"].get("reason_codes", []),
        "audit_artifact_path": str(audit_path),
        "trace_artifact_path": str(trace_path) if trace_path else None,
        "summary_artifact_path": str(summary_path),
        "summary_run_id": summary["run_id"],
        "summary_audit_trace_digest": summary.get("audit_trace_digest"),
        "emitted_at": emitted_at,
    }
    print(f"\n# REFERENCE — machine-readable")
    print(json.dumps(ref, indent=2, sort_keys=True))

    return 0


__all__ = ["main"]
