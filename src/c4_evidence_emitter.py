"""
C4 — Synthetic citizen evidence artifact emitter.

Provides:
  - emit_run_manifest(run_id, label, seed, pass_index, n, cohort_weights, ndjson_path)
      -> dict  (validates and returns the manifest dict)
  - emit_run_summary(run_manifest) -> str  (human-readable markdown summary)
  - validate_manifest(manifest, schema_path) -> bool  (schema + cross-field checks)
  - validate_ndjson(ndjson_path, schema_path) -> ValidationResult
  - write_ndjson(profiles, output_path) -> str  (sha256 of written file)
  - run_and_emit(seed, pass_index, n, output_dir, label) -> RunResult

Reproducibility proof fields (in manifest):
  - seed + pass_index + cohort_weights -> deterministic RNG state
  - config_snapshot (schema_version, n_common, n_tail, total)
  - input_hash (SHA-256 of the output NDJSON file)

Usage:
  python3 -m src.c4_evidence_emitter --seed 42 --pass-index 3 --n 100
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import jsonschema
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False

# C1 dependencies — reuse the existing validator
try:
    from citizen_profile_validator import validate_profile
    _HAS_C1_VALIDATOR = True
except ImportError:
    _HAS_C1_VALIDATOR = False
    validate_profile = None

from c2_scenario_generator import Cohort, generate_batch


# ---------------------------------------------------------------------------
# Schema path helper
# ---------------------------------------------------------------------------

def _default_schema_path() -> Path:
    return Path(__file__).parent.parent / "schemas" / "c4_run_manifest.schema.json"


# ---------------------------------------------------------------------------
# Validation result
# ---------------------------------------------------------------------------

@dataclass
class ValidationResult:
    """Result of NDJSON validation."""
    total: int
    valid: int
    failed: int
    errors: list[str] = field(default_factory=list)
    all_valid: bool = False

    def __post_init__(self):
        self.all_valid = (self.failed == 0 and self.valid == self.total)


# ---------------------------------------------------------------------------
# SHA-256 helper
# ---------------------------------------------------------------------------

def _sha256_hex(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# NDJSON write / hash
# ---------------------------------------------------------------------------

def write_ndjson(profiles: list[dict[str, Any]], output_path: str | Path) -> str:
    """
    Write profiles as newline-delimited JSON.
    Returns SHA-256 hex digest of the written file.
    """
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    with open(path, "w", encoding="utf-8") as f:
        for p in profiles:
            line = json.dumps(p, sort_keys=True, ensure_ascii=False)
            f.write(line + "\n")
            h.update(line.encode("utf-8"))
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Manifest emit
# ---------------------------------------------------------------------------

def _assert_manifest_consistency(manifest: dict[str, Any]) -> None:
    """Enforce cross-field consistency beyond schema shape validation."""
    repro = manifest.get("reproducibility", {})
    outputs = manifest.get("outputs", {})
    run_summary = manifest.get("run_summary", {})

    config_snapshot = repro.get("config_snapshot", {})
    cohort_weights = repro.get("cohort_weights", {})
    ndjson_meta = outputs.get("ndjson", {})

    n_common = config_snapshot.get("n_common")
    n_tail = config_snapshot.get("n_tail")
    total = config_snapshot.get("total")
    record_count = ndjson_meta.get("record_count")

    if isinstance(n_common, int) and isinstance(n_tail, int) and isinstance(total, int):
        if n_common + n_tail != total:
            raise ValueError(
                "Manifest consistency failed: config_snapshot.n_common + n_tail must equal config_snapshot.total"
            )

    if isinstance(total, int) and isinstance(record_count, int) and total != record_count:
        raise ValueError(
            "Manifest consistency failed: config_snapshot.total must equal outputs.ndjson.record_count"
        )

    input_hash = repro.get("input_hash")
    ndjson_sha = ndjson_meta.get("sha256")
    if input_hash and ndjson_sha and input_hash != ndjson_sha:
        raise ValueError(
            "Manifest consistency failed: reproducibility.input_hash must equal outputs.ndjson.sha256"
        )

    common_w = cohort_weights.get("common")
    tail_w = cohort_weights.get("tail")
    if isinstance(common_w, (int, float)) and isinstance(tail_w, (int, float)):
        if abs((common_w + tail_w) - 1.0) > 1e-9:
            raise ValueError(
                "Manifest consistency failed: reproducibility.cohort_weights.common + tail must equal 1.0"
            )

    # Summary cross-checks (if present)
    summary_total = run_summary.get("total_profiles")
    summary_common = run_summary.get("common_count")
    summary_tail = run_summary.get("tail_count")
    if isinstance(summary_total, int) and isinstance(summary_common, int) and isinstance(summary_tail, int):
        if summary_common + summary_tail != summary_total:
            raise ValueError(
                "Manifest consistency failed: run_summary.common_count + tail_count must equal run_summary.total_profiles"
            )
        if isinstance(total, int) and summary_total != total:
            raise ValueError(
                "Manifest consistency failed: run_summary.total_profiles must equal config_snapshot.total"
            )


def emit_run_manifest(
    run_id: str,
    label: str,
    seed: int,
    pass_index: int,
    n_common: int,
    n_tail: int,
    ndjson_path: str | Path,
    config_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build and validate a C4 run manifest dict.

    Parameters
    ----------
    run_id : str
        Short 8-char hex identifier for this run.
    label : str
        Human-readable run label.
    seed : int
        Primary RNG seed.
    pass_index : int
        Evolution pass index used.
    n_common : int
        Number of COMMON cohort profiles generated.
    n_tail : int
        Number of TAIL cohort profiles generated.
    ndjson_path : str or Path
        Path to the generated NDJSON file.
    config_snapshot : dict, optional
        Additional config fields to store.

    Returns
    -------
    dict
        Validated manifest dict, ready to serialize to JSON.
    """
    if not _HAS_JSONSCHEMA:
        raise ImportError("jsonschema is required. pip install jsonschema")

    ndjson_path = Path(ndjson_path)
    if not ndjson_path.exists():
        raise FileNotFoundError(f"NDJSON file not found: {ndjson_path}")

    input_hash = _sha256_hex(ndjson_path)
    total = n_common + n_tail
    run_label = label or f"ortus-c4-run-{run_id}"

    manifest: dict[str, Any] = {
        "run_id": run_id,
        "run_label": run_label,
        "schema_version": "1.0.0",
        "stage": "C4",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "generator": "c4_evidence_emitter / c2_scenario_generator",
        "reproducibility": {
            "seed": seed,
            "pass_index": pass_index,
            "cohort_weights": {"common": 0.7, "tail": 0.3},
            "config_snapshot": config_snapshot or {
                "schema_version": "1.1.0",
                "n_common": n_common,
                "n_tail": n_tail,
                "total": total,
            },
            "input_hash": input_hash,
        },
        "outputs": {
            "ndjson": {
                "path": str(ndjson_path),
                "record_count": total,
                "sha256": input_hash,
            }
        },
        "run_summary": {
            "total_profiles": total,
            "common_count": n_common,
            "tail_count": n_tail,
            "pass_index": pass_index,
            "seed": seed,
        },
    }

    # Validate manifest against schema
    schema_path = _default_schema_path()
    if not schema_path.exists():
        raise FileNotFoundError(f"c4_run_manifest.schema.json not found at {schema_path}")

    with open(schema_path) as f:
        schema = json.load(f)

    validator = jsonschema.Draft202012Validator(schema)
    errors = list(validator.iter_errors(manifest))
    if errors:
        raise ValueError(
            f"Manifest validation failed: " + "; ".join(f"{e.json_path}: {e.message}" for e in errors)
        )

    _assert_manifest_consistency(manifest)
    return manifest


# ---------------------------------------------------------------------------
# NDJSON validation against C1 profile schema
# ---------------------------------------------------------------------------

def validate_ndjson(
    ndjson_path: str | Path,
    schema_path: str | Path | None = None,
) -> ValidationResult:
    """
    Validate every record in an NDJSON file against the C1 citizen profile schema.

    Parameters
    ----------
    ndjson_path : str or Path
        Path to NDJSON file.
    schema_path : str or Path, optional
        Path to citizen_profile.schema.json (resolved automatically if omitted).

    Returns
    -------
    ValidationResult
        (total, valid, failed, errors, all_valid)
    """
    if not _HAS_C1_VALIDATOR:
        raise ImportError("citizen_profile_validator must be importable. Check that C1 is installed.")

    path = Path(ndjson_path)
    if not path.exists():
        raise FileNotFoundError(f"NDJSON not found: {path}")

    valid = 0
    failed = 0
    errors: list[str] = []

    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                profile = json.loads(line)
                validate_profile(profile, schema_path=schema_path, strict_synthetic=True)
                valid += 1
            except Exception as exc:
                failed += 1
                errors.append(f"line {lineno}: {exc}")

    total = valid + failed
    return ValidationResult(total=total, valid=valid, failed=failed, errors=errors)


# ---------------------------------------------------------------------------
# Manifest + validation combined runner
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    """Result of a full run_and_emit call."""
    run_id: str
    manifest: dict[str, Any]
    ndjson_path: Path
    manifest_path: Path
    validation: ValidationResult
    all_passed: bool


def run_and_emit(
    seed: int,
    pass_index: int,
    n: int,
    output_dir: str | Path,
    label: str | None = None,
) -> RunResult:
    """
    Generate profiles, write NDJSON, emit manifest, and validate.

    Parameters
    ----------
    seed : int
        RNG seed.
    pass_index : int
        Evolution pass index.
    n : int
        Total number of profiles to generate.
    output_dir : str or Path
        Directory for output files.
    label : str, optional
        Run label for the manifest.

    Returns
    -------
    RunResult
        run_id, manifest dict, paths, validation result, and all_passed flag.
    """
    n_common = int(n * 0.7)
    n_tail = n - n_common

    # Generate
    profiles = generate_batch(
        seed=seed,
        pass_index=pass_index,
        n=n,
        cohort=None,  # auto 70/30 split
    )

    # Write NDJSON
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Build a short run_id from the first 8 hex chars of a random token
    run_id = secrets.token_hex(4)[:8]

    ndjson_name = f"c4_run_{run_id}.ndjson"
    ndjson_path = output_dir / ndjson_name
    sha256 = write_ndjson(profiles, ndjson_path)

    # Emit manifest
    manifest = emit_run_manifest(
        run_id=run_id,
        label=label or f"ortus-c4-run-{run_id}",
        seed=seed,
        pass_index=pass_index,
        n_common=n_common,
        n_tail=n_tail,
        ndjson_path=ndjson_path,
    )

    manifest_name = f"c4_run_{run_id}.manifest.json"
    manifest_path = output_dir / manifest_name
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    # Validate NDJSON against C1
    validation = validate_ndjson(ndjson_path)

    # Update manifest validation section
    manifest["validation"] = {
        "profiles_validated": validation.valid,
        "profiles_failed": validation.failed,
        "all_valid": validation.all_valid,
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    return RunResult(
        run_id=run_id,
        manifest=manifest,
        ndjson_path=ndjson_path,
        manifest_path=manifest_path,
        validation=validation,
        all_passed=validation.all_valid,
    )


# ---------------------------------------------------------------------------
# Human-readable run summary (markdown)
# ---------------------------------------------------------------------------

def emit_run_summary(manifest: dict[str, Any]) -> str:
    """
    Emit a human-readable markdown summary from a run manifest.
    """
    repro = manifest.get("reproducibility", {})
    summary = manifest.get("run_summary", {})
    outputs = manifest.get("outputs", {})
    validation = manifest.get("validation", {})

    ndjson_meta = outputs.get("ndjson", {})
    cohort_weights = repro.get("cohort_weights", {})

    lines = [
        f"# C4 Run Summary: {manifest.get('run_label', 'unknown')}",
        "",
        "## Run Identity",
        f"- **Run ID**: `{manifest.get('run_id', 'N/A')}`",
        f"- **Stage**: `{manifest.get('stage', 'N/A')}`",
        f"- **Schema version**: `{manifest.get('schema_version', 'N/A')}`",
        f"- **Created**: `{manifest.get('created_at', 'N/A')}`",
        f"- **Generator**: `{manifest.get('generator', 'N/A')}`",
        "",
        "## Reproducibility Proof",
        f"- **Seed**: `{repro.get('seed', 'N/A')}`",
        f"- **Pass index**: `{repro.get('pass_index', 'N/A')}`",
        f"- **Cohort weights**: COMMON={cohort_weights.get('common', 'N/A')}, TAIL={cohort_weights.get('tail', 'N/A')}",
        "",
        "## Config Snapshot",
        f"- **Schema version (profiles)**: `{repro.get('config_snapshot', {}).get('schema_version', 'N/A')}`",
        f"- **COMMON cohort count**: `{repro.get('config_snapshot', {}).get('n_common', 'N/A')}`",
        f"- **TAIL cohort count**: `{repro.get('config_snapshot', {}).get('n_tail', 'N/A')}`",
        f"- **Total profiles**: `{repro.get('config_snapshot', {}).get('total', 'N/A')}`",
        "",
        "## Output",
        f"- **NDJSON path**: `{ndjson_meta.get('path', 'N/A')}`",
        f"- **Record count**: `{ndjson_meta.get('record_count', 'N/A')}`",
        f"- **SHA-256**: `{ndjson_meta.get('sha256', 'N/A')}`",
        "",
        "## Validation (C1 schema)",
        f"- **Profiles validated**: `{validation.get('profiles_validated', 'N/A')}`",
        f"- **Profiles failed**: `{validation.get('profiles_failed', 'N/A')}`",
        f"- **All valid**: `{validation.get('all_valid', 'N/A')}`",
        "",
        "## Summary Counts",
        f"- **Total profiles**: `{summary.get('total_profiles', 'N/A')}`",
        f"- **COMMON**: `{summary.get('common_count', 'N/A')}`",
        f"- **TAIL**: `{summary.get('tail_count', 'N/A')}`",
        "",
    ]

    if validation.get("errors"):
        lines.append("## Validation Errors")
        for err in validation["errors"][:20]:  # cap at 20
            lines.append(f"- `{err}`")
        if len(validation["errors"]) > 20:
            lines.append(f"- ... and {len(validation['errors']) - 20} more")
        lines.append("")

    lines.append("---  \n*Generated by ortus C4 evidence emitter*")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="C4 synthetic citizen evidence artifact emitter")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed (default: 42)")
    parser.add_argument("--pass-index", type=int, default=3, help="Evolution pass index (default: 3)")
    parser.add_argument("-n", "--count", type=int, default=100, help="Total profiles to generate (default: 100)")
    parser.add_argument("--out", default="artifacts/c4_runs", help="Output directory (default: artifacts/c4_runs)")
    parser.add_argument("--label", help="Human-readable run label")
    parser.add_argument("--dry-run", action="store_true", help="Generate in-memory, don't write files")
    args = parser.parse_args()

    if args.dry_run:
        profiles = generate_batch(
            seed=args.seed,
            pass_index=args.pass_index,
            n=args.count,
            cohort=None,
        )
        print(f"[dry-run] Would generate {len(profiles)} profiles")
        print(f"[dry-run] Seed={args.seed}, pass_index={args.pass_index}")
        print(f"[dry-run] COMMON≈{int(args.count*0.7)}, TAIL≈{args.count - int(args.count*0.7)}")
        # Validate first 10
        if _HAS_C1_VALIDATOR:
            valid, failed = 0, 0
            for p in profiles[:10]:
                try:
                    validate_profile(p)
                    valid += 1
                except Exception:
                    failed += 1
            print(f"[dry-run] Sample validation (first 10): {valid} valid, {failed} failed")
        return 0

    result = run_and_emit(
        seed=args.seed,
        pass_index=args.pass_index,
        n=args.count,
        output_dir=args.out,
        label=args.label,
    )

    print(f"[c4] Run complete: {result.run_id}")
    print(f"[c4] NDJSON: {result.ndjson_path}")
    print(f"[c4] Manifest: {result.manifest_path}")
    print(f"[c4] Validation: {result.validation.valid}/{result.validation.total} profiles valid")
    if result.validation.failed:
        print(f"[c4] FAILED: {result.validation.failed} profiles invalid")
        for err in result.validation.errors[:5]:
            print(f"  - {err}")
    print(f"[c4] SHA-256: {result.manifest['reproducibility']['input_hash']}")

    summary = emit_run_summary(result.manifest)
    summary_path = Path(args.out) / f"c4_run_{result.run_id}_summary.md"
    summary_path.write_text(summary, encoding="utf-8")
    print(f"[c4] Summary: {summary_path}")

    return 0 if result.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
