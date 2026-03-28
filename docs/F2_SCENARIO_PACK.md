# F2 — MVP Scenario Pack (Stage 1)

**Stage:** F2 Stage 1 / MVP  
**Module:** `src/f2_scenario_pack.py`  
**Tests:** `tests/test_f2_scenario_pack.py`

---

## Overview

F2 ties the full orthus stack into an end-to-end scenario pack that exercises law→code outputs, synthetic citizen inputs, and stress harness runs together, with full failure traceability.

```
Law source  →  B2 normalizer  →  B2 rule_compiler  →  compiled rules
                                                         ↓
                                                    B4 DRK bridge
                                                         ↓
Synthetic citizen profile (C2)  →  DRK pipeline verdict  →  verdict_ref
                                                         ↓
                              Stress harness (D1)  →  stress_run_ref
                                                         ↓
                                   F2 scenario pack bundle (this module)
```

---

## Traceability Fields

Every F2 bundle carries a `traceability` block:

| Field | Source | Description |
|---|---|---|
| `source_law_ref` | `f2_golden_policy_001` | Law source ID that generated the rules |
| `rule_refs` | B4 bridge `rule_id`s | Rules compiled from law source |
| `citizen_refs` | C2 `profile_id`s | Citizen profiles used in scenarios |
| `verdict_refs` | DRK `review_id`s | Per-scenario DRK verdict trace IDs |
| `scenario_pack_id` | hash of bundle | Deterministic bundle ID |

---

## Failure Reason Codes

F2 surfaces all reason codes from the full stack:

| Code | Layer | Meaning |
|---|---|---|
| `INV001` | B2 bridge | Empty statement |
| `INV002` | B2 bridge | Placeholder statement text |
| `INV003` | B2 bridge | Missing source_id in provenance |
| `INV004` | B2 bridge | Missing raw_digest |
| `INV005` | B2 bridge | Missing section_fingerprint |
| `AMB001` | B2 bridge | Effect=informational (no obligation) |
| `AMB002` | B2 bridge | No domain tags |
| `AMB003` | B2 bridge | Citation enforcement on, 0 citations |
| `SCH001` | DRK | Schema contract failure |
| `QLT001` | DRK | Quality: placeholder text |
| `QLT002` | DRK | Quality: content too short |
| `POL001` | DRK | PII detected (SSN, email, etc.) |
| `POL002` | DRK | Classification violation |
| `POL003` | DRK | Retention TTL exceeded |
| `GVN001` | DRK A3 | Fail-safe: policy_context not supplied |
| `GVN003` | DRK A3 | Fail-safe: evidence ref not supplied |
| `CONTRACT_FAIL` | D1 harness | Contract evaluation rejected |
| `QUALITY_FAIL` | D1 harness | Quality evaluation found issues |
| `POLICY_REJECT` | D1 harness | Policy evaluation rejected |
| `FAILSAFE_REJECT` | D1 harness | A3 fail-safe gate fired |
| `SM_TRANSITION_ERR` | D1 harness | State machine rejected transition |
| `PIPELINE_ERROR` | D1 harness | Unexpected pipeline exception |

---

## Scenario Types

| Type | Description | Expected outcome |
|---|---|---|
| `valid_clean` | Law → valid rules + clean citizen | `accept` verdict |
| `pii_detected` | Citizen with unmasked SSN | `reject` + `POL001` |
| `empty_statement` | Empty law section | Bridge rejects + `INV001` |
| `needs_review` | Informational law section | `needs_review` + `AMB001` |
| `failsafe_missing` | DRK require_policy_context=True, no context | `reject` + `GVN001` |
| `stress_sample` | Subset of D1 stress harness runs | No unexpected failures |

---

## Run Commands

```bash
cd ortus

# Run F2 tests only
PYTHONPATH=src pytest tests/test_f2_scenario_pack.py -v

# Run with a specific seed
PYTHONPATH=src python3 src/f2_scenario_pack.py --seed 99

# Write bundle to custom output dir
PYTHONPATH=src python3 src/f2_scenario_pack.py --seed 42 --output-dir tmp/f2_run/

# Validate an existing bundle
PYTHONPATH=src python3 src/f2_scenario_pack.py --validate-only tmp/f2_run/f2_bundle_abc123.json
```

---

## Verify

```bash
# Preflight (must pass before committing)
python3 automation/nsf_preflight.py --strict

# All tests
PYTHONPATH=src pytest tests/ -q
```

---

## Programmatic Usage

```python
from f2_scenario_pack import run_scenario_pack, validate_f2_bundle, ScenarioType

# Run full pack
bundle = run_scenario_pack(seed=42)

# Run subset
bundle = run_scenario_pack(
    seed=42,
    scenario_types=[ScenarioType.VALID_CLEAN, ScenarioType.PII_DETECTED],
    output_dir="tmp/f2_run/",
)

# Validate
ok, errors = validate_f2_bundle(bundle)
print("VALID" if ok else f"INVALID: {errors}")
```

---

## Scope Boundaries (F2 Stage 1 MVP)

**In scope:**
- Full stack: law → rules → bridge → citizen → DRK → stress harness
- All 6 scenario types (MVP)
- Traceability block with `source_law_ref`, `rule_refs`, `citizen_refs`, `verdict_refs`, `scenario_pack_id`
- Failure reason codes surfaced at result level
- Deterministic bundle_id from content hash
- `validate_f2_bundle()` structural validator
- Bundle I/O (write + read round-trip)
- Tests covering structure, traceability, determinism, I/O, and validation

**Out of scope (deferred to F2 Stage 2+):**
- E2 policy pack integration (signed packs with HMAC)
- E3 evidence ledger persistence
- E4 integration gate in scenario pack context
- Full D1 adversarial suite coverage in stress_sample (Stage 1 = sample run only)
- Replay of bundles for regression comparison
