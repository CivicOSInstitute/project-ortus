# C2 Stage 1 — Deterministic Scenario Generator with Outlier Evolution

## Overview

C2 generates deterministic synthetic citizen profile scenarios with an **outlier evolution mechanism**: higher `pass_index` values produce wider variation across successive passes, and the `TAIL` cohort specifically targets boundary-case and rare enum values.

**File:** `src/c2_scenario_generator.py`  
**Tests:** `tests/test_c2_scenario_generator.py`

---

## Core Design

### Determinism

Every profile is fully determined by the tuple `(seed, pass_index, cohort, index)`. The same inputs always produce identical output, regardless of call order or runtime environment.

```
generate_profile(seed=42, pass_index=3, cohort=Cohort.COMMON, index=7)
  → always identical profile
```

### Outlier Evolution Mechanism

Mutation strength scales with `pass_index`:

```
strength = min(pass_index / 10.0, 0.8)

pass=0  → strength ≈ 0.00  (base profile only)
pass=5  → strength ≈ 0.50  (mutations fire ~50% of the time)
pass=10 → strength ≈ 0.80  (heavy mutation)
```

Four mutation operators fire probabilistically based on this strength:

| Operator | Effect |
|---|---|
| `field_swap` | Swap/remove optional top-level fields |
| `null_flip` | Add or remove optional fields (sparse/dense flip) |
| `skew_shift` | Bias enum fields toward extreme/rare values |
| `rare_value_inject` | Inject rare jurisdictions, relationships, enrollment IDs |

### Cohort Coverage

| Cohort | Targeting | Typical Use |
|---|---|---|
| `COMMON` | Central-case demographic values (70%) | Baseline population testing |
| `TAIL` | Boundary enums, rare relationships (30%) | Outlier coverage, tail-case governance |

TAIL intentionally over-samples:
- Age groups: `under_18`, `75_plus`
- Genders: `non-binary`, `prefer_not_to_say`, `other`
- Relationships: `other_dependent`, `non_related`
- Jurisdictions: `US-AK`, `US-WY`, `US-VT`, `US-DC`, `GB-NIR`

---

## API

```python
from c2_scenario_generator import (
    Cohort,
    generate_profile,   # single profile
    generate_batch,      # n profiles
)

# Single profile
p = generate_profile(
    seed=42,
    pass_index=3,
    cohort=Cohort.TAIL,
    index=7,
)

# Batch with uniform cohort
batch = generate_batch(
    seed=42,
    pass_index=5,
    n=100,
    cohort=Cohort.COMMON,
)

# Batch with automatic ~70/30 COMMON/TAIL split
batch = generate_batch(
    seed=42,
    pass_index=5,
    n=100,
    cohort=None,   # ← automatic
)
```

All profiles pass `validate_profile()` from `citizen_profile_validator.py` (C1).

---

## Run / Verify

```bash
cd ortus

# Run C2 tests only
python3 -m pytest tests/test_c2_scenario_generator.py -v

# Run full test suite
python3 -m pytest tests/ -v

# NSF preflight
python3 automation/nsf_preflight.py --strict
```

---

## Test Coverage Summary

| Class | What it tests |
|---|---|
| `TestDeterminism` | Same inputs → identical output; different inputs → different output |
| `TestEvolution` | Higher `pass_index` → measurably greater variation |
| `TestOutlierCoverage` | TAIL cohort produces boundary/rare values at higher rates |
| `TestSchemaCompliance` | All profiles pass C1 `validate_profile()` |
| `TestCohortDistribution` | Auto-assigned cohorts ≈ 70/30 COMMON/TAIL |
| `TestMutationOperators` | Mutations fire with pass-index-weighted probability |
| `TestEdgeCases` | Zero/negative seeds, large pass indices, large batches |

---

## Scope Boundaries (C2 Stage 1)

**In scope:**
- Deterministic seeded generation
- Outlier evolution mechanism (mutation operators + pass-index scaling)
- Diversity controls (COMMON/TAIL cohorts)
- Tests for determinism, evolution, outlier coverage, schema compliance
- Docs with run/verify commands

**Out of scope (deferred):**
- Integration with DRK pipeline (B-stages)
- Profile storage/retrieval
- Scenario narrative / day-plan generation
- Fuzzing or adversarial profile generation
- Output to artifact formats (governance packet, etc.)
