# Seam Adapter — C3 → D1/D2 Handoff

**Module:** `src/seam_adapter.py`

**Purpose:** Lightweight, reversible translation layer between C3 behavioral rule evaluation (which emits `stress_flags` on violations) and D1/D2 scenario harness layers (which drive adversarial DRK pipeline and StateMachine runs).

This module does NOT rewrite C3, D1, or D2 internals. It adds only a translation layer that can be audited, removed, or replaced independently.

---

## Run Commands

```bash
# Seam adapter unit tests
PYTHONPATH=src pytest tests/test_seam_adapter.py -v

# NSF cleanliness preflight
python3 automation/nsf_preflight.py --strict

# Full ortus test suite (excluding known broken collectors)
PYTHONPATH=src pytest tests/ \
  --ignore=tests/test_e3_ledger.py \
  --ignore=tests/test_e5_model_adapter.py \
  -v

# Deterministic stress harness run
PYTHONPATH=src python3 src/stress_harness.py --seed 42

# Seam adapter — programmatic usage
PYTHONPATH=src python3 -c "
from c3_behavior_adapter import evaluate_profile, get_stress_flags
from seam_adapter import stress_flags_to_drk_scenarios, stress_flags_to_sm_scenarios
from stress_harness import _run_drk_scenario

# Evaluate a profile → get stress_flags → run as DRK scenarios
result = evaluate_profile(profile, rules)
flags = get_stress_flags(result)
drk_scenarios = stress_flags_to_drk_scenarios(flags)
for sc in drk_scenarios:
    run_result = _run_drk_scenario(sc)
    print(sc['id'], run_result['failure_class'])
"
```

---

## Architecture

### Seam 1 — `stress_flags` → DRK scenarios

```
ProfileAdaptationResult.stress_flags (list[dict])
  └─► stress_flags_to_drk_scenarios(flags)
        └─► list[scenario_dict]  (compatible with _run_drk_scenario)
```

Each generated DRK scenario contains:
- `id` — stable scenario ID (deterministic given same flags)
- `artifact` — shaped to reproduce the same violation class in the DRK pipeline
- `expected_failure_class` — mapped from reason_code → FailureClass
- `skip_schema_check: True` — artifact schema mismatch is a known gap (D1 known gap)
- `_seam_source` — full provenance of original stress_flag fields

**Artifact shaping by category:**
| Category | Artifact strategy |
|---|---|
| `policy_violation` | Title/body with policy-triggering text + `policy_flags` |
| `content_quality` | Placeholder `[TODO:...]` text |
| `schema_violation` | Extra field + missing required field |
| `governance` | Governance metadata + `conflict_detail` |

### Seam 2 — `stress_flags` → SM scenarios

```
ProfileAdaptationResult.stress_flags (list[dict])
  └─► stress_flags_to_sm_scenarios(flags)
        └─► list[scenario_dict]  (compatible with _run_sm_scenario)
```

Only governance-category (`governance`) or fail-safe reason codes (`GVN001`, `GVN003`) produce SM scenarios, since those are the flags that could affect state-transition guard logic.

### Failure-class mapping

| Reason code | FailureClass |
|---|---|
| POL001 / POL002 / POL003 | `POLICY_REJECT` |
| GVN001 / GVN003 | `FAILSAFE_REJECT` |
| QLT001 / QLT002 | `QUALITY_FAIL` |
| SCH001 | `CONTRACT_FAIL` |
| `_unknown_` | `PIPELINE_ERROR` (conservative; requires manual review) |

---

## End-to-End Stitched Flow

```
E2 (artifact emission)
  → DRKPipeline.run()  [via evaluate_gate]
      → verdict (accept / reject / needs_review)
  → E4 Integration Gate  [evaluate_gate]
      → GateResult(decision=pass|block, audit_record=...)
```

The stitched E2→DRK→E4 path is tested in `TestStitchedE2DrkE4Pipeline` (4 cases):
1. Clean artifact + valid policy_context → `pass`
2. PII artifact → `block` with `POL003`
3. Missing policy_context when `require_policy_context=True` → `block` with `GVN001`
4. Audit record always present regardless of pass/block

---

## Files

| File | Purpose |
|---|---|
| `src/seam_adapter.py` | Seam adapter implementation |
| `tests/test_seam_adapter.py` | 26 tests covering all seam paths and E2E pipeline |
| `docs/SEAM_ADAPTER.md` | This document |

---

## Known Gaps

1. **Artifact schema mismatch (D1 known gap):** All generated DRK scenarios use `skip_schema_check=True` because `schemas/artifact.schema.json` has `additionalProperties: false` with required fields (`day/name/phase/owner/created_at`) that make it impossible to express arbitrary DRK verdict-shaped fixtures. A dedicated `stress_test_artifact.schema.json` should be added in D2.

2. **Rule-type relevance filter:** The C3 `_is_rule_relevant()` function uses `_RULE_TYPE_FIELD_MAP` to determine which rule types apply to which profile fields. Custom rule types (e.g., `prohibited`, `schema`, `mandatory`) are not in the map and return `not_applicable` for all profiles. Test fixtures use `general_compliance_rule` (which maps to `tags/demographics/edge_attributes`) as a workaround. A proper fix would extend `_RULE_TYPE_FIELD_MAP` to cover all used rule types.

3. **Seam 2 limited scope:** SM scenarios are only generated for governance-category flags. Future work could extend seam 2 to derive specific SM state-transition tests from conflict-detail metadata.

4. **No load/throughput scenarios:** The seam adapter tests correctness, not throughput. Load testing (concurrency, rate limiting) is out of H4 scope.
