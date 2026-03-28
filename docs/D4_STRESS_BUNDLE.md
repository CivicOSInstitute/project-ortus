# D4 — Stress Evidence Bundle

**Stage:** D4 (Stress Evidence & Reproducibility)  
**Schema:** `schemas/d4_stress_bundle.schema.json`  
**Module:** `src/d4_stress_bundle_emitter.py`

---

## Overview

D4 wraps stress harness runs into self-contained, schema-validated evidence bundles.

Each bundle contains:
- **bundle_id** — 12-char hex identifier derived from content SHA-256
- **seed** — integer seed for deterministic replay, or null
- **config_snapshot** — frozen harness config at run time
- **scenario_definitions** — full scenario list snapshot
- **scenario_results** — per-scenario execution results with verdict and failure class
- **failures** — aggregated failure counts by class + unexpected failure list
- **bundle_signature** — SHA-256 of canonical JSON (deterministic, sorted keys)
- **replay_reference** — seed + config hash + harness version for reproducibility
- **run_summary** — human-readable totals

---

## Run Commands

### Full run (harness + bundle)
```bash
cd ortus
PYTHONPATH=src python3 src/d4_stress_bundle_emitter.py --seed 42 --harness-version 1.0.0
```

### Bundle validate-only (existing bundle)
```bash
PYTHONPATH=src python3 src/d4_stress_bundle_emitter.py \
  --validate-only tmp/d4_stress_run_42/d4_bundle_abcdef123456.json
```

### Run stress harness standalone (no bundle)
```bash
PYTHONPATH=src python3 src/stress_harness.py --seed 42 --module-filter drk_pipeline
```

---

## Verify Commands

### Preflight (must pass before committing)
```bash
python3 automation/nsf_preflight.py --strict
```

### Run D4 tests
```bash
PYTHONPATH=src pytest tests/test_d4_stress_bundle.py -v
```

### Run all stress-related tests
```bash
PYTHONPATH=src pytest tests/test_stress_harness.py tests/test_stress_adversarial.py tests/test_d4_stress_bundle.py -v
```

### Validate bundle against schema
```python
from d4_stress_bundle_emitter import build_bundle, validate_bundle, verify_bundle_integrity

bundle = build_bundle(run_summary, harness_version="1.0.0")
ok, errors = validate_bundle(bundle)
print("VALID" if ok else f"INVALID: {errors}")

ok2, msg = verify_bundle_integrity(bundle)
print(msg)  # "Integrity OK — SHA-256 matches ..."
```

---

## Bundle Schema Summary

| Field | Type | Description |
|---|---|---|
| `bundle_id` | string (12 hex) | Content-derived identifier |
| `schema_version` | semver | Schema version (1.0.0) |
| `stage` | const "D4" | Ortus stage |
| `created_at` | ISO-8601 | Bundle creation timestamp |
| `seed` | integer\|null | RNG seed |
| `config_snapshot` | object | Frozen harness config |
| `scenario_definitions` | array | Scenario list snapshot |
| `scenario_results` | array | Per-scenario results |
| `failures` | object | By-class counts + unexpected list |
| `bundle_signature` | object | SHA-256 + method + signed_at |
| `replay_reference` | object | seed + config_hash + version |
| `run_summary` | object | Totals (passed/failed/duration) |

---

## Reproducibility

D4 bundles are **deterministic**: same seed + same harness version + same module/filters → identical SHA-256 signature.

The `replay_reference.config_snapshot_hash` and `replay_reference.scenario_definition_hash` fields provide short-circuit verification of reproducibility without rebuilding the full bundle.

To reproduce a bundle:
1. Use the same `--seed` value
2. Confirm `harness_version` matches
3. Confirm `module_filter` / `scenario_filter` match the `config_snapshot`
4. Run the harness and call `build_bundle()` on the resulting `run_summary`
