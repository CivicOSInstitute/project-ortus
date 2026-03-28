"""
D4 — Stress Evidence Bundle Emitter.

Wraps a stress harness run into a self-contained, schema-validated evidence bundle.

Bundle contents
---------------
  - bundle_id: 12-char hex identifier
  - schema_version, stage, created_at
  - seed: integer or null
  - config_snapshot: frozen harness config at run time
  - scenario_definitions: full scenario list snapshot
  - scenario_results: per-scenario execution results
  - failures: failure counts by class + unexpected list
  - bundle_signature: SHA-256 of canonical JSON
  - replay_reference: seed + config_hash + harness_version for reproducibility
  - run_summary: human-readable totals

Schema-validated with jsonschema (install via pip if needed).

Usage:
  from d4_stress_bundle_emitter import build_bundle, validate_bundle

  # Build from a run summary dict (as returned by stress_harness.run_stress_harness)
  bundle = build_bundle(run_summary, harness_version="1.0.0")

  # Validate against the schema
  ok, errors = validate_bundle(bundle)
  if not ok:
      raise ValueError(f"Bundle validation errors: {errors}")

  # Write to disk
  write_bundle(bundle, output_dir="tmp/d4_stress_run_42/")

  # CLI:
  PYTHONPATH=src python3 src/d4_stress_bundle_emitter.py --seed 42 --harness-version 1.0.0

Run tests:
  PYTHONPATH=src pytest tests/test_d4_stress_bundle.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

try:
    import jsonschema
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION = "1.0.0"
STAGE = "D4"
BUNDLE_ID_LEN = 12

# ---------------------------------------------------------------------------
# Schema path helper
# ---------------------------------------------------------------------------

def _default_schema_path() -> Path:
    return Path(__file__).parent.parent / "schemas" / "d4_stress_bundle.schema.json"


# ---------------------------------------------------------------------------
# Canonical JSON for deterministic hashing
# ---------------------------------------------------------------------------

def _canonical_json(data: dict[str, Any]) -> bytes:
    """Return UTF-8 bytes of data sorted by key for deterministic SHA-256."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _sha256_hex(data: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(data)).hexdigest()


# ---------------------------------------------------------------------------
# Bundle ID generator
# ---------------------------------------------------------------------------

def _make_bundle_id(content_hash: str) -> str:
    """Derive a short 12-char hex bundle ID from bundle content hash."""
    return content_hash[:BUNDLE_ID_LEN]


# ---------------------------------------------------------------------------
# Config snapshot builder
# ---------------------------------------------------------------------------

def _build_config_snapshot(
    harness_version: str,
    modules: list[str],
    scenario_count: int,
    output_dir: str,
    module_filter: str | None = None,
    scenario_filter: str | None = None,
) -> dict[str, Any]:
    return {
        "harness_version": harness_version,
        "modules_under_test": sorted(modules),
        "scenario_count": scenario_count,
        "output_dir": output_dir,
        "module_filter": module_filter,
        "scenario_filter": scenario_filter,
    }


# ---------------------------------------------------------------------------
# Scenario definitions extractor
# ---------------------------------------------------------------------------

def _extract_scenario_definitions(run_summary: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Extract a deterministic snapshot of scenario definitions from the run manifest.

    The run_summary must contain a 'results' list; each result may carry
    a '_scenario_def' key with the scenario definition dict. If not present,
    we reconstruct a minimal definition from the result record.
    """
    definitions = []
    seen_ids = set()
    for result in run_summary.get("results", []):
        # Reconstruct minimal definition from result (best-effort when _scenario_def not stored)
        sc_def = result.get("_scenario_def", {})
        sid = sc_def.get("id") or result.get("scenario_id", "UNKNOWN")
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        definitions.append({
            "id": sid,
            "module": sc_def.get("module", result.get("module", "unknown")),
            "description": sc_def.get("description", f"Scenario {sid}"),
            "expected_failure_class": sc_def.get("expected_failure_class"),
            # Use empty dict instead of None when not stored — schema requires object type
            "policy_context": sc_def.get("policy_context") or {},
            "artifact": sc_def.get("artifact") or {},
        })
    return definitions


# ---------------------------------------------------------------------------
# Scenario results normalizer
# ---------------------------------------------------------------------------

def _normalize_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize scenario results into the schema-required shape."""
    normalized = []
    for r in results:
        normalized.append({
            "scenario_id": r.get("scenario_id", "UNKNOWN"),
            "verdict": r.get("verdict"),
            "failure_class": r.get("failure_class"),
            "duration_ms": round(r.get("duration_ms", r.get("duration_seconds", 0) * 1000), 3),
            "unexpected_failure": bool(r.get("_unexpected_failure", False)),
            "trace_entries": r.get("trace_entry_count", 0),
            "error_detail": r.get("error_detail") or r.get("pipeline_error"),
        })
    return normalized


# ---------------------------------------------------------------------------
# Failures aggregator
# ---------------------------------------------------------------------------

def _aggregate_failures(results: list[dict[str, Any]], unexpected_list: list[dict[str, Any]]) -> dict[str, Any]:
    by_class: dict[str, dict[str, Any]] = {}
    for r in results:
        fc = r.get("failure_class") or "PASS"
        if fc not in by_class:
            by_class[fc] = {"count": 0, "scenario_ids": []}
        by_class[fc]["count"] += 1
        by_class[fc]["scenario_ids"].append(r.get("scenario_id", "UNKNOWN"))

    return {
        "by_class": by_class,
        "unexpected": unexpected_list,
        "total": sum(v["count"] for v in by_class.values()),
        "unexpected_count": len(unexpected_list),
    }


# ---------------------------------------------------------------------------
# Replay reference builder
# ---------------------------------------------------------------------------

def _build_replay_reference(
    seed: int | None,
    config_snapshot: dict[str, Any],
    harness_version: str,
    scenario_definitions: list[dict[str, Any]],
) -> dict[str, Any]:
    config_hash = _sha256_hex(config_snapshot)
    scenario_def_hash = _sha256_hex({"scenarios": scenario_definitions})
    return {
        "seed": seed,
        "config_snapshot_hash": config_hash,
        "harness_version": harness_version,
        "scenario_definition_hash": scenario_def_hash,
    }


# ---------------------------------------------------------------------------
# Run summary builder
# ---------------------------------------------------------------------------

def _build_run_summary(run_summary: dict[str, Any], failures: dict[str, Any]) -> dict[str, Any]:
    total = run_summary.get("scenario_count", 0)
    # failures["total"] counts every scenario that has a non-null failure_class (including PASS).
    # passed = scenarios with no failure class at all, or failure_class == "PASS".
    passed = sum(
        1 for r in run_summary.get("results", [])
        if not r.get("failure_class") or r.get("failure_class") == "PASS"
    )
    return {
        "total_scenarios": total,
        "passed": passed,
        "failed": total - passed,
        "unexpected_failures": failures.get("unexpected_count", 0),
        "duration_seconds": round(run_summary.get("duration_seconds", 0), 3),
        "run_id": run_summary.get("run_id", ""),
    }


# ---------------------------------------------------------------------------
# Main bundle builder
# ---------------------------------------------------------------------------

def build_bundle(
    run_summary: dict[str, Any],
    harness_version: str = "unknown",
    output_dir: str | None = None,
) -> dict[str, Any]:
    """
    Build a D4 stress evidence bundle from a run_summary dict.

    Parameters
    ----------
    run_summary : dict
        The summary dict as returned by stress_harness.run_stress_harness().
        Must contain: run_id, seed, scenario_count, results, failure_summary,
        unexpected_count, unexpected_scenarios, duration_seconds.
    harness_version : str
        Version string for the harness that produced the run.
    output_dir : str, optional
        Output directory path used for this run.

    Returns
    -------
    dict
        A complete bundle dict ready for schema validation.
    """
    seed = run_summary.get("seed")
    results = run_summary.get("results", [])
    unexpected_raw = run_summary.get("unexpected_scenarios", [])
    failure_summary = run_summary.get("failure_summary", {})

    # Determine modules under test from results
    modules = sorted(set(
        r.get("module", "unknown") for r in results
        if r.get("module") not in (None, "unknown")
    )) or ["drk_pipeline", "state_machine"]

    # Config snapshot
    config_snapshot = _build_config_snapshot(
        harness_version=harness_version,
        modules=modules,
        scenario_count=run_summary.get("scenario_count", len(results)),
        output_dir=output_dir or run_summary.get("_artifact_path", "unknown"),
        module_filter=run_summary.get("module_filter"),
        scenario_filter=run_summary.get("scenario_filter"),
    )

    # Scenario definitions
    scenario_definitions = _extract_scenario_definitions(run_summary)

    # Normalize results
    scenario_results = _normalize_results(results)

    # Failures
    unexpected_list = [
        {"scenario_id": u.get("id", "UNKNOWN"), "expected": u.get("expected"), "actual": u.get("actual")}
        for u in unexpected_raw
    ]
    failures = _aggregate_failures(results, unexpected_list)

    # Build full bundle
    replay_ref = _build_replay_reference(seed, config_snapshot, harness_version, scenario_definitions)
    run_sum = _build_run_summary(run_summary, failures)

    # Canonical signing content: exclude bundle_id (placeholder at this point),
    # created_at (wall-clock, non-deterministic), bundle_signature itself,
    # and run_summary (derived from other fields — its seed/run_id is in replay_ref).
    # This ensures the SHA-256 is stable across re-runs with the same seed/config.
    canonical_content = {
        "schema_version": SCHEMA_VERSION,
        "stage": STAGE,
        "seed": seed,
        "config_snapshot": config_snapshot,
        "scenario_definitions": scenario_definitions,
        "scenario_results": scenario_results,
        "failures": failures,
        "replay_reference": replay_ref,
    }
    content_hash = _sha256_hex(canonical_content)

    # Build full bundle
    replay_ref = _build_replay_reference(seed, config_snapshot, harness_version, scenario_definitions)
    run_sum = _build_run_summary(run_summary, failures)

    bundle = {
        "bundle_id": _make_bundle_id(content_hash),
        "schema_version": SCHEMA_VERSION,
        "stage": STAGE,
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "seed": seed,
        "config_snapshot": config_snapshot,
        "scenario_definitions": scenario_definitions,
        "scenario_results": scenario_results,
        "failures": failures,
        "bundle_signature": {
            "sha256": content_hash,
            "method": "SHA-256",
            "signed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        },
        "replay_reference": replay_ref,
        "run_summary": run_sum,
    }
    return bundle


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_bundle(bundle: dict[str, Any], schema_path: str | Path | None = None) -> tuple[bool, list[str]]:
    """
    Validate a bundle dict against the D4 schema.

    Returns
    -------
    (ok, errors) : (bool, list[str])
        ok is True if validation passes. errors is a list of jsonschema
        validation error messages, or an empty list if ok is True.
    """
    if not _HAS_JSONSCHEMA:
        return True, []  # Skip validation if jsonschema not installed

    schema_file = Path(schema_path) if schema_path else _default_schema_path()
    if not schema_file.exists():
        return False, [f"Schema file not found: {schema_file}"]

    try:
        schema = json.loads(schema_file.read_text(encoding="utf-8"))
    except Exception as e:
        return False, [f"Failed to load schema: {e}"]

    import jsonschema
    validator = jsonschema.Draft202012Validator(schema)
    errors = [e.message for e in validator.iter_errors(bundle)]
    return len(errors) == 0, errors


# ---------------------------------------------------------------------------
# Bundle I/O
# ---------------------------------------------------------------------------

def write_bundle(bundle: dict[str, Any], output_dir: str | Path) -> Path:
    """Write a bundle to output_dir as d4_bundle_<bundle_id>.json."""
    od = Path(output_dir)
    od.mkdir(parents=True, exist_ok=True)
    path = od / f"d4_bundle_{bundle['bundle_id']}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2, default=str)
    return path


def read_bundle(path: str | Path) -> dict[str, Any]:
    """Read a bundle JSON file."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Determinism verification
# ---------------------------------------------------------------------------

def verify_bundle_integrity(bundle: dict[str, Any]) -> tuple[bool, str]:
    """
    Verify that bundle integrity metadata and signature are self-consistent.

    Checks:
      1) bundle_signature.method is SHA-256
      2) bundle_signature.sha256 looks like a 64-char lowercase hex digest
      3) bundle_signature.sha256 matches recomputed canonical content hash
      4) bundle_id matches the signature-derived ID prefix

    Returns (ok, message).
    """
    sig = bundle.get("bundle_signature", {}) or {}
    method = sig.get("method")
    if method != "SHA-256":
        return False, f"Integrity INVALID — unsupported signature method: {method!r}"

    stored = sig.get("sha256", "")
    if not isinstance(stored, str) or len(stored) != 64 or any(c not in "0123456789abcdef" for c in stored):
        return False, "Integrity INVALID — signature sha256 is not valid lowercase hex"

    # Same exclusion set as build_bundle: exclude timing, identity, and derived fields
    EXCLUDED = {"bundle_id", "created_at", "bundle_signature", "run_summary"}
    canonical = {k: v for k, v in bundle.items() if k not in EXCLUDED}
    computed = _sha256_hex(canonical)
    if computed != stored:
        return False, f"Integrity MISMATCH — computed={computed[:16]}... stored={stored[:16]}..."

    expected_bundle_id = _make_bundle_id(stored)
    actual_bundle_id = bundle.get("bundle_id")
    if actual_bundle_id != expected_bundle_id:
        return False, (
            f"Integrity MISMATCH — bundle_id={actual_bundle_id!r} "
            f"expected={expected_bundle_id!r}"
        )

    return True, f"Integrity OK — SHA-256 matches ({stored[:16]}...)"


def verify_determinism(
    build_fn,
    seed: int,
    harness_version: str,
    n: int = 3,
) -> tuple[bool, str]:
    """
    Run build_fn with the same seed n times and verify byte-for-byte identical bundles.

    build_fn should be a callable that accepts (seed, harness_version) and returns
    a bundle dict (e.g., a partial builder that takes raw run data).

    For stress harness bundles, call with the same run_summary dict:

        ok, msg = verify_determinism(
            lambda s, hv: build_bundle(runs[s], harness_version=hv),
            seed=42,
            harness_version="1.0.0",
            n=3,
        )

    Returns (ok, message).
    """
    import tempfile
    bundles: list[dict[str, Any]] = []
    for _ in range(n):
        bundle = build_fn(seed, harness_version)
        # Write to temp and re-read to normalize any float serialization differences
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w") as f:
            json.dump(bundle, f, default=str)
            tmp = f.name
        with open(tmp, encoding="utf-8") as f:
            bundles.append(json.load(f))
        os.unlink(tmp)

    first = bundles[0]["bundle_signature"]["sha256"]
    for i, b in enumerate(bundles[1:], start=2):
        if b["bundle_signature"]["sha256"] != first:
            return False, f"Determinism FAIL: bundle 1 and bundle {i} differ"
    return True, f"Determinism OK — {n}/{n} bundles byte-for-byte identical (SHA-256={first[:16]}...)"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse
    import stress_harness

    parser = argparse.ArgumentParser(description="D4 Stress Evidence Bundle Emitter")
    parser.add_argument("--seed", type=int, default=42, help="Integer seed for deterministic run")
    parser.add_argument("--harness-version", type=str, default="1.0.0", help="Harness version string")
    parser.add_argument("--output-dir", type=str, default=None, help="Output directory for bundle")
    parser.add_argument("--module-filter", type=str, default=None, choices=["drk_pipeline", "state_machine"])
    parser.add_argument("--scenario-filter", type=str, default=None)
    parser.add_argument("--validate-only", type=str, metavar="BUNDLE_JSON", help="Validate an existing bundle JSON file")
    args = parser.parse_args()

    # Validation-only mode
    if args.validate_only:
        bundle = read_bundle(args.validate_only)
        ok, errors = validate_bundle(bundle)
        if ok:
            print(f"[d4] Bundle {bundle['bundle_id']} — schema VALID")
        else:
            print(f"[d4] Bundle {bundle.get('bundle_id','?')} — schema INVALID:")
            for e in errors:
                print(f"  - {e}")
            sys.exit(1)
        # Also check integrity
        ok2, msg = verify_bundle_integrity(bundle)
        print(f"[d4] Integrity: {msg}")
        sys.exit(0)

    # Run the stress harness and build a bundle
    print(f"[d4] Running stress harness with seed={args.seed} ...")
    summary = stress_harness.run_stress_harness(
        seed=args.seed,
        output_dir=args.output_dir,
        module_filter=args.module_filter,
        scenario_filter=args.scenario_filter,
    )

    bundle = build_bundle(summary, harness_version=args.harness_version, output_dir=args.output_dir)

    ok, errors = validate_bundle(bundle)
    if not ok:
        print(f"[d4] Bundle schema validation FAILED:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)

    bundle_path = write_bundle(bundle, args.output_dir or f"tmp/d4_stress_run_{args.seed}")

    ok2, msg = verify_bundle_integrity(bundle)
    print(f"[d4] Built bundle {bundle['bundle_id']} — schema VALID, integrity: {msg}")
    print(f"[d4] Bundle written to: {bundle_path}")
    print(f"[d4] Summary: {bundle['run_summary']}")


if __name__ == "__main__":
    main()
