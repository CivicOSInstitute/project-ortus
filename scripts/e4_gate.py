#!/usr/bin/env python3
"""
E4 Integration Gate — CLI entry point.

Usage:
    e4_gate.py verdict <verdict-json> [--ref <artifact-ref>]
                              [--validate-schema] [--compatibility-mode]
                              [--json-output]
    e4_gate.py artifact <artifact-json> [--ref <artifact-ref>] [--policy <policy-json>]
                              [--validate-schema] [--compatibility-mode]
                              [--json-output]
    e4_gate.py --version
    e4_gate.py --help

Exit codes:
    0  — gate passed (decision=pass)
    1  — gate blocked (decision=block)
    2  — input/argument error
    3  — unexpected runtime error

Validation modes (default: strict — no flag needed):
    --compatibility-mode  In compatibility mode, accept verdicts with empty
                          reason_codes pass schema validation without triggering
                          the strict anyOf check. Useful for evaluating legacy
                          verdicts emitted before reason_codes was consistently
                          populated. Does NOT weaken gate logic for
                          reject/needs_review + empty codes.
    (no flag = strict)    Strict validation: reject/needs_review verdicts must
                          carry at least one reason code; accept verdicts with
                          empty reason_codes are valid (clean pass).

Structured output (--json-output):
    Prints a JSON dict to stdout. Always includes:
        decision, passed, verdict_status, reason_codes, reason,
        review_id, audit_record (full dict), gate_action,
        informational_route, gate_version, ortus_version

@file input:
    Any JSON argument (VERDICT, ARTIFACT, POLICY) accepts either:
      - A literal JSON string on the command line, or
      - A path to a file containing JSON (the path must be a valid file path;
        no "@" prefix is required — file paths are detected by existence check).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import jsonschema

# Resolve ortus/src onto the Python path so e4_gate.py is importable
# whether invoked as `python scripts/e4_gate.py` or via `ortus` package.
_SCRIPT_DIR = Path(__file__).resolve().parent
_ORTUS_ROOT = _SCRIPT_DIR.parent
_SRC = _ORTUS_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from e4_integration_gate import (
    ACCEPT,
    BLOCKED_REJECT,
    BLOCKED_NEEDS_REVIEW,
    GATE_VERSION,
    evaluate_gate,
    evaluate_gate_with_verdict,
    GateResult,
)

# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------
EXIT_PASS   = 0
EXIT_BLOCK  = 1
EXIT_USAGE  = 2
EXIT_ERROR  = 3


# ---------------------------------------------------------------------------
# Single source of truth for ortus version (displayed in --version / JSON)
# ---------------------------------------------------------------------------

ORTUS_VERSION = "1.0.0"


# ---------------------------------------------------------------------------
# Output formatters
# ---------------------------------------------------------------------------

def _format_human(result: GateResult) -> str:
    lines = [
        f"[{'PASS' if result.passed else 'BLOCK'}] review_id={result.review_id}",
        f"  verdict : {result.verdict_status}",
        f"  gate    : {result.gate_action}",
        f"  reason  : {result.reason}",
    ]
    if result.reason_codes:
        lines.append(f"  codes   : {', '.join(result.reason_codes)}")
    if result.reviewed_artifact_ref:
        lines.append(f"  ref     : {result.reviewed_artifact_ref}")
    if result.passed and result.informational_route:
        lines.append("  note    : informational pass — not a clean accept")
    lines.append(f"  audit   : {result.audit_record['audit_id']} ({result.audit_record['audit_record_digest'][:12]}...)")
    return "\n".join(lines)


def _format_json(result: GateResult) -> str:
    out = result.to_dict()
    out["gate_version"] = GATE_VERSION
    out["ortus_version"] = ORTUS_VERSION
    return json.dumps(out, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def _load_json(source: str | None, kind: str) -> dict[str, Any]:
    """Parse JSON from a string or from a file path."""
    if not source:
        raise ValueError(f"{kind} argument is required")
    try:
        # Try as a literal JSON string first
        return json.loads(source)
    except json.JSONDecodeError:
        pass
    # Try as a file path
    p = Path(source)
    if p.exists():
        with open(p) as f:
            return json.load(f)
    raise ValueError(f"{kind} is neither valid JSON nor an existing file path: {source!r}")


def _validate_against_schema(
    data: dict[str, Any],
    schema_name: str,
    *,
    compatibility_mode: bool = False,
) -> None:
    """
    Validate ``data`` against a schema loaded from schemas/<schema_name>.schema.json.

    For drk_verdict schema validation, uses ``validate_verdict`` from drk_validator
    which supports ``compatibility_mode`` (strict by default). For other schemas,
    uses standard jsonschema validation.

    Raises ``ValueError`` with a plain-text explanation if validation fails.
    The error message is safe to print directly to stderr in both --json-output
    and human output modes.
    """
    if schema_name == "drk_verdict":
        # Use drk_validator.validate_verdict for proper compatibility_mode handling
        try:
            from drk_validator import (
                VerdictValidationError as _VVE,
                validate_verdict as _validate_verdict,
            )
        except ImportError:
            raise ValueError(
                "validate-schema (drk_verdict): drk_validator module unavailable "
                "— cannot validate"
            )
        try:
            _validate_verdict(data, compatibility_mode=compatibility_mode)
        except _VVE as exc:
            raise ValueError(
                f"validate-schema: drk_verdict.schema.json validation failed: "
                f"{'; '.join(exc.errors)}"
            )
        return

    # Generic jsonschema path for non-verdict schemas
    schema_path = _ORTUS_ROOT / "schemas" / f"{schema_name}.schema.json"
    if not schema_path.exists():
        raise ValueError(
            f"validate-schema: schema file not found at {schema_path} — "
            f"cannot validate {schema_name}"
        )
    with open(schema_path) as f:
        schema = json.load(f)
    try:
        jsonschema.validate(data, schema)
    except jsonschema.ValidationError as exc:
        raise ValueError(
            f"validate-schema: {schema_name}.schema.json validation failed: "
            f"{exc.message}"
        )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="e4_gate.py",
        description="E4 Integration Gate — deny-by-default artifact evaluation.",
    )
    parser.add_argument("--json-output", action="store_true",
                        help="Emit machine-readable JSON to stdout and exit silently")
    parser.add_argument("--version", action="store_true",
                        help="Print ortus-gate version and exit")
    sub = parser.add_subparsers(dest="command", required=True)

    # verdict subcommand: evaluate a pre-existing DRK verdict
    v = sub.add_parser("verdict", help="Evaluate a pre-existing DRK verdict against the gate")
    v.add_argument("verdict", metavar="VERDICT", help="Verdict JSON (string or @file)")
    v.add_argument("--ref", dest="artifact_ref", metavar="REF",
                   help="Artifact reference URI")
    v.add_argument("--validate-schema", action="store_true",
                   help="Validate verdict JSON against drk_verdict.schema.json before evaluation")
    v.add_argument("--compatibility-mode", action="store_true", default=False,
                   help="Compatibility mode: allow accept verdicts with empty "
                        "reason_codes (legacy). Does not weaken gate logic for "
                        "reject/needs_review + empty codes. "
                        "Default: strict validation (reject/needs_review must "
                        "have at least one reason code).")

    # artifact subcommand: run full DRK pipeline + gate
    a = sub.add_parser("artifact", help="Evaluate an artifact through the full DRK pipeline + gate")
    a.add_argument("artifact", metavar="ARTIFACT", help="Artifact JSON (string or @file)")
    a.add_argument("--ref", dest="artifact_ref", metavar="REF",
                   help="Artifact reference URI")
    a.add_argument("--policy", dest="policy_context", metavar="POLICY",
                   help="Policy context JSON (string or @file)")
    a.add_argument("--require-policy-context", action="store_true",
                   help="Fail-safe: require policy context")
    a.add_argument("--require-evidence-refs", action="store_true",
                   help="Fail-safe: require evidence references")
    a.add_argument("--validate-schema", action="store_true",
                   help="Validate artifact JSON against artifact.schema.json before evaluation")
    a.add_argument("--compatibility-mode", action="store_true", default=False,
                   help="Compatibility mode: allow accept verdicts with empty "
                        "reason_codes (legacy). Does not weaken gate logic for "
                        "reject/needs_review + empty codes. "
                        "Default: strict validation (reject/needs_review must "
                        "have at least one reason code).")

    return parser


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------

def _run_verdict(args: argparse.Namespace) -> tuple[GateResult, int]:
    verdict = _load_json(args.verdict, "verdict")
    if not isinstance(verdict, dict):
        raise ValueError("verdict must be a JSON object")
    if "status" not in verdict:
        raise ValueError("verdict must contain a 'status' field")
    if getattr(args, "validate_schema", False):
        _validate_against_schema(verdict, "drk_verdict",
                                 compatibility_mode=getattr(args, "compatibility_mode", False))

    result = evaluate_gate_with_verdict(
        verdict=verdict,
        reviewed_artifact_ref=args.artifact_ref,
    )
    return result, EXIT_PASS if result.passed else EXIT_BLOCK


def _run_artifact(args: argparse.Namespace) -> tuple[GateResult, int]:
    artifact = _load_json(args.artifact, "artifact")
    if not isinstance(artifact, dict):
        raise ValueError("artifact must be a JSON object")
    if getattr(args, "validate_schema", False):
        _validate_against_schema(artifact, "artifact")

    policy = None
    if args.policy_context:
        policy = _load_json(args.policy_context, "policy context")

    result = evaluate_gate(
        artifact=artifact,
        reviewed_artifact_ref=args.artifact_ref,
        policy_context=policy,
        require_policy_context=args.require_policy_context,
        require_evidence_refs=args.require_evidence_refs,
    )
    return result, EXIT_PASS if result.passed else EXIT_BLOCK


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    # Handle --version before subcommand parser (version exits immediately)
    if "--version" in sys.argv:
        print(f"ortus-gate {ORTUS_VERSION} (gate {GATE_VERSION})")
        return EXIT_PASS

    parser = _build_parser()
    args = parser.parse_args()

    fmt = _format_json if args.json_output else _format_human

    try:
        if args.command == "verdict":
            result, exit_code = _run_verdict(args)
        elif args.command == "artifact":
            result, exit_code = _run_artifact(args)
        else:
            parser.print_help()
            return EXIT_USAGE

        print(fmt(result))
        return exit_code

    except ValueError as exc:
        if args.json_output:
            print(json.dumps({"error": str(exc), "type": "usage"}))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return EXIT_USAGE

    except Exception as exc:
        if args.json_output:
            print(json.dumps({"error": str(exc), "type": "internal"}))
        else:
            print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
