# C4 Stage 1 — Synthetic Citizen Evidence Artifacts

## Overview

C4 emits structured evidence artifacts for synthetic citizen generation and evaluation runs. Each run produces a **run manifest** (JSON) and a **run summary** (markdown), with full reproducibility proof.

**File:** `src/c4_evidence_emitter.py`  
**Schema:** `schemas/c4_run_manifest.schema.json`  
**Tests:** `tests/test_c4_evidence_emitter.py`

---

## What C4 Emits

| Artifact | File | Purpose |
|---|---|---|
| NDJSON | `c4_run_{id}.ndjson` | Line-by-line synthetic citizen profiles |
| Manifest | `c4_run_{id}.manifest.json` | Run metadata + reproducibility proof |
| Summary | `c4_run_{id}_summary.md` | Human-readable run report |

---

## Reproducibility Proof Fields

Every manifest records:

- **`seed`** — integer seed fed to the RNG
- **`pass_index`** — evolution pass index used
- **`cohort_weights`** — COMMON/TAIL sampling ratio (default 0.7/0.3)
- **`config_snapshot`** — schema version, cohort counts, total
- **`input_hash`** — SHA-256 of the NDJSON output file

Given the same `(seed, pass_index, cohort_weights, n)`, the NDJSON SHA-256 is deterministic and verifiable.

---

## API

```python
from c4_evidence_emitter import (
    run_and_emit,      # generate + write + validate + manifest in one call
    emit_run_manifest, # build and validate a manifest from an existing NDJSON
    emit_run_summary,  # human-readable markdown from a manifest dict
    validate_ndjson,    # validate NDJSON profiles against C1 schema
    write_ndjson,      # write profile list to NDJSON with SHA-256 return
)
```

**`run_and_emit(seed, pass_index, n, output_dir, label)` → `RunResult`**

```python
from c4_evidence_emitter import run_and_emit

result = run_and_emit(
    seed=42,
    pass_index=3,
    n=100,
    output_dir="artifacts/c4_runs",
    label="my-evaluation-run",
)
# result.ndjson_path     # Path to .ndjson file
# result.manifest_path   # Path to .manifest.json
# result.validation      # ValidationResult(valid=100, failed=0, ...)
# result.all_passed      # bool
```

---

## Run / Verify

```bash
cd ortus

# Run C4 tests only
python3 -m pytest tests/test_c4_evidence_emitter.py -v

# Run full ortus test suite
python3 -m pytest tests/ -v

# NSF preflight
python3 automation/nsf_preflight.py --strict

# CLI — dry run (no files written)
python3 -m src.c4_evidence_emitter --seed 42 --pass-index 3 -n 100 --dry-run

# CLI — emit a run
python3 -m src.c4_evidence_emitter --seed 42 --pass-index 3 -n 100 \
  --out artifacts/c4_runs \
  --label "evaluation-run-001"
```

---

## Artifact Structure

### Run Manifest (`*.manifest.json`)

```json
{
  "run_id": "a1b2c3d4",
  "run_label": "evaluation-run-001",
  "schema_version": "1.0.0",
  "stage": "C4",
  "created_at": "2026-03-26T22:00:00+00:00",
  "generator": "c4_evidence_emitter / c2_scenario_generator",
  "reproducibility": {
    "seed": 42,
    "pass_index": 3,
    "cohort_weights": { "common": 0.7, "tail": 0.3 },
    "config_snapshot": {
      "schema_version": "1.1.0",
      "n_common": 70,
      "n_tail": 30,
      "total": 100
    },
    "input_hash": "<sha256 hex>"
  },
  "outputs": {
    "ndjson": {
      "path": "artifacts/c4_runs/c4_run_a1b2c3d4.ndjson",
      "record_count": 100,
      "sha256": "<sha256 hex>"
    }
  },
  "validation": {
    "profiles_validated": 100,
    "profiles_failed": 0,
    "all_valid": true
  },
  "run_summary": {
    "total_profiles": 100,
    "common_count": 70,
    "tail_count": 30,
    "pass_index": 3,
    "seed": 42
  }
}
```

---

## Scope Boundaries (C4 Stage 1)

**In scope:**
- Scenario run manifests and run summaries for synthetic citizen generation
- Reproducibility proof fields (seed + config + SHA-256 hash)
- Schema validation for both manifest and NDJSON profiles (C1 cross-check)
- Tests for artifact validity, determinism, and reproducibility
- CLI entry point with dry-run and emit modes

**Out of scope (deferred):**
- DRK evaluation pipeline integration
- Multi-run comparison / diff tooling
- Artifact indexing or registry
- Governance packet assembly
- Performance benchmarks
