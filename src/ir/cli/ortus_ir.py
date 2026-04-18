#!/usr/bin/env python3
"""
ORTUS IR CLI — compile, verify, replay, hash, and evaluate IR artifacts.

Usage:
    ortus-ir compile --input <legal_ir.json> --tenant <id> --output <dir>
    ortus-ir verify --legal-ir <file> --rule-ir <file>
    ortus-ir replay --input <snapshot.json> --pass <pass_name>
    ortus-ir hash --input <file>
    ortus-ir evaluate --rule-ir <file> --facts <facts.json>
"""

import argparse
import json
import os
import sys

# Add project root to path (works from any cwd)
_project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, _project_root)

from src.ir.schemas.legal_ir_schema import LegalIRDocument, IRValidationError
from src.ir.schemas.rule_ir_schema import RuleIRDocument
from src.ir.passes.legal_to_rule import LegalToRuleTransform
from src.ir.passes.verification import VerificationEngine
from src.ir.parser.canonical_json import compute_hash, canonicalize


def cmd_compile(args):
    """Compile a Legal IR document to Rule IR with full evidence chain."""
    with open(args.input) as f:
        data = json.load(f)

    try:
        legal_ir = LegalIRDocument.from_dict(data)
    except IRValidationError as e:
        print(f"ERROR: Legal IR validation failed: {e}", file=sys.stderr)
        sys.exit(1)

    transform = LegalToRuleTransform()
    result = transform.transform(legal_ir)

    # Output directory
    os.makedirs(args.output, exist_ok=True)

    # Write Legal IR canonical form
    legal_ir_path = os.path.join(args.output, "legal_ir.json")
    with open(legal_ir_path, "w") as f:
        json.dump(legal_ir.to_dict(), f, indent=2, sort_keys=True)

    # Write Rule IR
    rule_ir_path = os.path.join(args.output, "rule_ir.json")
    with open(rule_ir_path, "w") as f:
        json.dump(result.rule_ir.to_dict(), f, indent=2, sort_keys=True)

    # Write trace
    trace_path = os.path.join(args.output, "trace.json")
    with open(trace_path, "w") as f:
        json.dump(result.transformation_artifact, f, indent=2, sort_keys=True)

    # Write verification
    verification_path = os.path.join(args.output, "verification.json")
    verification_summary = {
        "checks_run": len(result.verification.details),
        "checks_passed": result.verification.checks_passed,
        "checks_failed": result.verification.checks_failed,
        "element_coverage": result.verification.element_coverage,
        "details": [d.to_dict() if hasattr(d, 'to_dict') else d for d in result.verification.details],
    }
    with open(verification_path, "w") as f:
        json.dump(verification_summary, f, indent=2, sort_keys=True)

    # Write snapshot for replay
    snapshot_path = os.path.join(args.output, "snapshot.json")
    snapshot = {
        "snapshot_type": "ortus_ir_compilation",
        "snapshot_version": "1.0.0",
        "input_file": os.path.basename(args.input),
        "legal_ir_hash": legal_ir.compute_hash(),
        "rule_ir_hash": result.rule_ir.compute_hash(),
        "document_id": result.rule_ir.document_id,
        "trace_id": result.transformation_artifact.get("trace_id", ""),
        "pass_name": args.pass_name if hasattr(args, 'pass_name') and args.pass_name else "legal_to_rule_v1",
        "tenant_id": legal_ir.tenant_id,
        "verification": {
            "checks_passed": result.verification.checks_passed,
            "checks_failed": result.verification.checks_failed,
        },
    }
    with open(snapshot_path, "w") as f:
        json.dump(snapshot, f, indent=2, sort_keys=True)

    print(f"Compiled: {legal_ir.provision_count} provisions -> {result.rule_ir.rule_count} rules")
    print(f"Verification: {result.verification.checks_passed} passed, {result.verification.checks_failed} failed")
    print(f"Legal IR hash: {legal_ir.compute_hash()}")
    print(f"Rule IR hash:  {result.rule_ir.compute_hash()}")
    print(f"Snapshot:      {snapshot_path}")
    print(f"Output: {args.output}/")

    if result.verification.checks_failed > 0:
        print("\nWARNING: Verification failures detected:", file=sys.stderr)
        for detail in result.verification.details:
            if not detail.passed:
                print(f"  - {detail.check_name}: {detail.message}", file=sys.stderr)
        sys.exit(2)


def cmd_verify(args):
    """Run verification checks on a Legal IR + Rule IR pair."""
    with open(args.legal_ir) as f:
        legal_data = json.load(f)
    with open(args.rule_ir) as f:
        rule_data = json.load(f)

    legal_ir = LegalIRDocument.from_dict(legal_data)
    rule_ir = RuleIRDocument.from_dict(rule_data)

    engine = VerificationEngine()
    result = engine.verify(legal_ir, rule_ir)

    print(f"Verification: {result['checks_passed']}/{result['checks_run']} passed")
    for detail in result["details"]:
        status = "PASS" if detail.passed else "FAIL"
        print(f"  [{status}] {detail.check_name}: {detail.message}")
        if detail.affected_ids:
            for aid in detail.affected_ids[:5]:
                print(f"         -> {aid}")

    if result["checks_failed"] > 0:
        sys.exit(1)


def cmd_hash(args):
    """Compute canonical hash of any IR artifact."""
    with open(args.input) as f:
        data = json.load(f)

    h = compute_hash(data)
    print(h)

    if args.verbose:
        canonical = canonicalize(data)
        print(f"Canonical bytes: {len(canonical)} bytes", file=sys.stderr)


def cmd_evaluate(args):
    """Evaluate rules against a fact pattern."""
    with open(args.rule_ir) as f:
        rule_data = json.load(f)
    with open(args.facts) as f:
        facts = json.load(f)

    rule_ir = RuleIRDocument.from_dict(rule_data)
    verdicts = rule_ir.evaluate_all(facts)

    print(f"Evaluated {len(verdicts)} rules:")
    for v in verdicts:
        passed = sum(1 for cr in v.condition_results if cr.passed)
        total = len(v.condition_results)
        print(f"  {v.rule_id}: {v.verdict} ({v.reason_code}) [{passed}/{total} conditions met]")

    # Output JSON if requested
    if args.output:
        results = [v.to_dict() for v in verdicts]
        with open(args.output, "w") as f:
            json.dump(results, f, indent=2)


def cmd_replay(args):
    """Replay a compilation from a snapshot and verify determinism."""
    with open(args.input) as f:
        snapshot = json.load(f)

    pass_name = args.pass_name if args.pass_name else snapshot.get("pass_name", "legal_to_rule_v1")

    if pass_name != "legal_to_rule_v1":
        print(f"ERROR: Unknown pass: {pass_name}", file=sys.stderr)
        sys.exit(1)

    # Find the original input from the snapshot directory
    snapshot_dir = os.path.dirname(os.path.abspath(args.input))
    input_path = os.path.join(snapshot_dir, "legal_ir.json")
    if not os.path.exists(input_path):
        # Try the input_file field
        alt = os.path.join(snapshot_dir, snapshot.get("input_file", ""))
        if os.path.exists(alt):
            input_path = alt
        else:
            print(f"ERROR: Cannot find original input for replay", file=sys.stderr)
            sys.exit(1)

    # Reload and recompile
    with open(input_path) as f:
        legal_data = json.load(f)

    legal_ir = LegalIRDocument.from_dict(legal_data)
    transform = LegalToRuleTransform()

    # Run replay N times
    n_runs = args.runs if args.runs else 5
    hashes = []
    doc_ids = []
    trace_ids = []

    for i in range(n_runs):
        result = transform.transform(legal_ir)
        hashes.append(result.rule_ir.compute_hash())
        doc_ids.append(result.rule_ir.document_id)
        trace_ids.append(result.transformation_artifact.get("trace_id", ""))

    # Verify determinism
    unique_hashes = set(hashes)
    unique_doc_ids = set(doc_ids)
    unique_trace_ids = set(trace_ids)

    print(f"Replay: {n_runs} runs of {pass_name}")
    print(f"  Input:     {os.path.basename(args.input)}")
    print(f"  Legal IR:  {snapshot['legal_ir_hash']}")
    print(f"  Original:  {snapshot['rule_ir_hash']}")
    print(f"  Replay:    {hashes[0]}")
    print(f"  Document:  {doc_ids[0]}")
    print(f"  Trace:     {trace_ids[0]}")
    print(f"  Unique hashes: {len(unique_hashes)}")
    print(f"  Unique doc IDs: {len(unique_doc_ids)}")
    print(f"  Unique trace IDs: {len(unique_trace_ids)}")

    # Cross-check against snapshot
    snapshot_match = hashes[0] == snapshot["rule_ir_hash"]
    doc_match = doc_ids[0] == snapshot.get("document_id", doc_ids[0])
    print(f"  Snapshot hash match: {snapshot_match}")
    print(f"  Snapshot doc_id match: {doc_match}")

    if len(unique_hashes) != 1:
        print("FAIL: Non-deterministic output detected!", file=sys.stderr)
        sys.exit(1)

    if not snapshot_match:
        print("FAIL: Replay hash does not match snapshot!", file=sys.stderr)
        sys.exit(1)

    print("  Result: DETERMINISTIC (all runs identical, matches snapshot)")


def main():
    parser = argparse.ArgumentParser(
        prog="ortus-ir",
        description="ORTUS IR CLI — compile, verify, replay, hash, evaluate",
    )
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # compile
    p_compile = subparsers.add_parser("compile", help="Compile Legal IR to Rule IR")
    p_compile.add_argument("--input", required=True, help="Input Legal IR JSON file")
    p_compile.add_argument("--tenant", help="Tenant ID override")
    p_compile.add_argument("--output", required=True, help="Output directory")
    p_compile.add_argument("--pass-name", default="legal_to_rule_v1", help="Transformation pass name")

    # verify
    p_verify = subparsers.add_parser("verify", help="Verify Legal IR + Rule IR pair")
    p_verify.add_argument("--legal-ir", required=True, help="Legal IR JSON file")
    p_verify.add_argument("--rule-ir", required=True, help="Rule IR JSON file")

    # replay
    p_replay = subparsers.add_parser("replay", help="Replay compilation and verify determinism")
    p_replay.add_argument("--input", required=True, help="Snapshot JSON file from compile")
    p_replay.add_argument("--pass", dest="pass_name", default=None, help="Transformation pass to replay")
    p_replay.add_argument("--runs", type=int, default=5, help="Number of replay runs (default: 5)")

    # hash
    p_hash = subparsers.add_parser("hash", help="Compute canonical hash")
    p_hash.add_argument("--input", required=True, help="IR artifact JSON file")
    p_hash.add_argument("-v", "--verbose", action="store_true")

    # evaluate
    p_eval = subparsers.add_parser("evaluate", help="Evaluate rules against facts")
    p_eval.add_argument("--rule-ir", required=True, help="Rule IR JSON file")
    p_eval.add_argument("--facts", required=True, help="Facts JSON file")
    p_eval.add_argument("--output", help="Output JSON file for results")

    args = parser.parse_args()

    if args.command == "compile":
        cmd_compile(args)
    elif args.command == "verify":
        cmd_verify(args)
    elif args.command == "hash":
        cmd_hash(args)
    elif args.command == "evaluate":
        cmd_evaluate(args)
    elif args.command == "replay":
        cmd_replay(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
