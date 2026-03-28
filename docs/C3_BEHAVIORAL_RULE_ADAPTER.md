# C3 — Behavioral Rule Adapter

**Stage:** 3 / MVP (Stage 3 tightening complete)
**Status:** Implemented
**Date:** 2026-03-26

---

## Overview

C3 constrains synthetic citizen profiles (from C2) using rule artifacts produced by the B2/B4 pipeline. Each profile is evaluated against active compiled rules; violating profiles are flagged with structured reason codes for stress-lane handoff.

```
C2 Profile Generator  ──────────────────►  C3 Behavior Adapter
                                                   │
                                                   ▼
B2/B4 Rule Artifacts ──────────────────►  Per-profile verdicts
                                                   │
                                           ┌───────┴───────┐
                                           │  Compliant?   │
                                           │     ↓ yes     │
                                           │  pass through │
                                           │     ↓ no      │
                                           │  STRESS LANE  │
                                           │  (reason codes)│
                                           └───────────────┘
```

---

## Architecture

```
src/c3_behavior_adapter.py      ← C3 adapter implementation
tests/test_c3_behavior_adapter.py ← C3 tests
artifacts/reason_code_taxonomy.json ← DRK reason code taxonomy
```

---

## Key Concepts

### Adaptation Modes

| Mode | Behavior |
|------|----------|
| `ANALYZE` | Evaluate and return verdict; no side effects. |
| `CONSTRAIN` | Evaluate and flag violations; no profile mutation. |
| `ADAPT` | *(Deferred)* Auto-correct profiles to satisfy mandatory rules. |

### Compliance Status

Each rule × profile evaluation produces one of:

| Status | Meaning |
|--------|---------|
| `compliant` | Rule applies, all conditions satisfied or rule not triggered. |
| `violating` | Rule applies, conditions not met — violation flagged. |
| `not_applicable` | Rule not relevant to this profile (type/field mismatch). |

### Reason Codes (from `reason_code_taxonomy.json`)

| Code | Category | Triggered when... |
|------|----------|-------------------|
| `POL001` | `policy_violation` | Profile violates a mandatory rule (e.g., `retention_days < 180`) |
| `POL003` | `policy_violation` | Prohibited rule triggered with no applicable exemption |
| `POL002` | `policy_violation` | Retention policy violation (TTL / label missing) |
| `QLT002` | `content_quality` | Prohibited content pattern detected |
| `SCH001` | `schema_violation` | Profile fails schema validation |
| `GVN001` | `governance` | Missing governance approval |

### Stress-Lane Handoff

When a profile is `violating`, C3 emits a `stress_flag` object:

```json
{
  "profile_id": "c3-test-001",
  "rule_id": "pol_ret_001.s2.retention_rule",
  "rule_type": "retention_rule",
  "effect": "mandatory",
  "reason_code": "POL001",
  "reason": "Mandatory rule pol_ret_001.s2.retention_rule violated: retention_days gte 180",
  "category": "policy_violation",
  "checked_fields": ["edge_attributes.retention_days"],
  "condition_results": [
    {
      "field": "edge_attributes.retention_days",
      "operator": "gte",
      "expected": 180,
      "actual": 30,
      "satisfied": false
    }
  ],
  "requires_stress_lane": true
}
```

---

## API

### Single profile

```python
from c3_behavior_adapter import (
    evaluate_profile,
    constrain_profile,
    is_compliant,
    get_violations,
    get_stress_flags,
    AdaptationMode,
)

# Full evaluate with explicit mode
result = evaluate_profile(profile, rules, mode=AdaptationMode.CONSTRAIN)

# Shorthand for CONSTRAIN mode
result = constrain_profile(profile, rules)

# Helpers
if is_compliant(result):
    print("pass")

violations = get_violations(result)
flags = get_stress_flags(result)
```

### Batch

```python
from c3_behavior_adapter import evaluate_batch, constrain_batch

batch = constrain_batch(profiles, rules)
print(f"Violations: {batch.total_violations}")
print(f"Reason codes: {batch.reason_code_counts}")
print(f"Stress lane count: {batch.stress_lane_count}")
```

### Integrating with C2 profiles

```python
from c2_scenario_generator import generate_profile, Cohort
from c3_behavior_adapter import constrain_profile

profile = generate_profile(seed=42, pass_index=3, cohort=Cohort.TAIL, index=0)
result = constrain_profile(profile, active_rules)
```

---

## Rule Type → Profile Field Mapping

C3 uses a relevance filter before full evaluation:

| Rule Type | Relevant Profile Fields |
|-----------|----------------------|
| `retention_rule` | `edge_attributes.retention_days`, `status` |
| `disposal_rule` | `edge_attributes.retention_days`, `status` |
| `pii_handling_rule` | `government_ids`, `contact` |
| `consent_rule` | `tags`, `demographics` |
| `access_control_rule` | `government_ids`, `edge_attributes` |
| `reporting_rule` | `tags`, `demographics`, `edge_attributes` |
| `disclosure_rule` | `tags`, `contact` |
| `breach_response_rule` | `tags`, `edge_attributes` |
| `incident_rule` | `tags` |
| `jurisdiction_rule` | `edge_attributes.jurisdiction_codes`, `demographics.nationality` |
| `general_compliance_rule` | `tags`, `demographics`, `edge_attributes` |
| `informational` | Always relevant (no compliance obligation) |
| `definition_rule` | Always relevant (no compliance obligation) |
| `mandatory` *(H8)* | Broad: `tags`, `demographics`, `edge_attributes`, `government_ids`, `contact` |
| `prohibited` *(H8)* | Broad: `tags`, `demographics`, `edge_attributes`, `government_ids`, `contact` |
| `conditional` *(H8)* | `tags`, `demographics`, `edge_attributes.enrollment_ids` |
| `schema` *(H8)* | Broad: `tags`, `demographics`, `edge_attributes`, `government_ids`, `contact` |

---

## Condition Operators

C3 supports all operators from `rule_artifact.schema.json`:

`eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains`, `matches_regex`, `exists`

### Operator behavior

| Operator | Signature | Notes |
|----------|----------|-------|
| `eq` | value == threshold | Exact equality |
| `neq` | value != threshold | Inequality |
| `gt` | float(value) > float(threshold) | |
| `gte` | float(value) >= float(threshold) | |
| `lt` | float(value) < float(threshold) | |
| `lte` | float(value) <= float(threshold) | |
| `in` | value in threshold (list or scalar) | |
| `not_in` | value not in threshold (list or scalar) | |
| `contains` | str(threshold) in str(value) | |
| `matches_regex` | re.search(threshold, value) succeeds | Invalid regex → False |
| `exists` | (value is not None) == threshold | Used to assert field presence/absence |

**Edge-value contract:** None value → always False except `exists: False` where None (absent) is the expected state. Unknown operator → False. Non-numeric with numeric operator → False.

---

## Run / Verify

```bash
cd ortus

# Run C3 tests only
python3 -m pytest tests/test_c3_behavior_adapter.py -v

# Run full test suite
python3 -m pytest tests/ -v

# NSF preflight
python3 automation/nsf_preflight.py
python3 automation/nsf_preflight.py --strict  # include working tree
```

### Runtime Map Override (H17)

The rule-type → field-map can be overridden at runtime via the `C3_MAP_OVERRIDE_PATH`
environment variable:

```bash
export C3_MAP_OVERRIDE_PATH=/path/to/my/c3_rule_type_map.json
python3 -c "from src.c3_behavior_adapter import evaluate_profile; ..."
```

- **Valid path:** loads and installs the custom map; merge semantics preserve defaults
  for unmentioned rule types.
- **Absent / malformed path:** silently falls back to built-in defaults — no error,
  no disruption to evaluation.
- **Unset / empty:** built-in defaults remain active (backward-compatible).
- **Call `_init_rule_type_map_from_env()`** explicitly to re-apply the env override
  at any time (useful after `reset_rule_type_map()`).
- **Call `reset_rule_type_map()`** to restore built-in defaults unconditionally.

---

## Files

| File | Purpose |
|------|---------|
| `src/c3_behavior_adapter.py` | C3 adapter: rule evaluation, stress flags, batch API |
| `tests/test_c3_behavior_adapter.py` | C3 tests: compliant, violating, stress lane, determinism |
| `docs/C3_BEHAVIORAL_RULE_ADAPTER.md` | This document |
| `artifacts/reason_code_taxonomy.json` | DRK reason code taxonomy (upstream) |

---

## Known Gaps (C3 Stage 3)

1. **Condition extraction is regex-based (inherited from B2)** — field path `retention_days` must be pre-extracted; C3 does not parse natural-language rule text.
2. ~~**Rule-type field map missing custom types**~~ — ✅ H8: `_RULE_TYPE_FIELD_MAP` extended with `mandatory`, `prohibited`, `conditional`, `schema` variants; also documents previously undocumented types (`disclosure_rule`, `breach_response_rule`, `incident_rule`).
3. **Trigger matching is simple keyword-in-text** — does not use semantic understanding of the trigger phrase.
4. **No ADAPT mode** — profile auto-correction is deferred.
5. ~~**No rule conflict detection**~~ — ✅ Stage 3: mandatory/prohibited conflict detection added; emits GVN001 stress flags.
6. **No C2/C3 pipeline integration** — `constrain_profile` must be called manually after `generate_profile`; no orchestrator hook yet.
7. **No integration with DRK pipeline** — C3 produces verdicts but does not feed them back into DRK for escalation.
8. **Rule set versioning** — all rules are treated as `active`; `superseded` / `retired` rules are not filtered.
9. ~~**`contains` operator on `enrollment_ids`**~~ — ✅ Stage 3: `_apply_operator` now handles None values explicitly.
10. **No policy context routing** — all rules receive the same profile; production would route rules to domain-specific policy packs.
11. ~~**Hardcoded `_RULE_TYPE_FIELD_MAP` not externalized**~~ — ✅ H11: map loadable from `artifacts/c3_rule_type_map.json` via `_load_rule_type_map()`; defaults remain backward-compatible when file is absent.
12. ~~**No env-driven activation path for the override map**~~ — ✅ H17: `C3_MAP_OVERRIDE_PATH` env var wired to `_init_rule_type_map_from_env()` called at module init; fail-safe defaults when unset or invalid.

---

## K3 — C3 / DRK Schema Parity (Baseline)

C3's output contract (`c3_decision.schema.json`) is adapted into the DRK pipeline via `adapt_to_drk()` in `src/c3_decision_artifact.py`. The two schemas share most structure but have intentional divergences that `adapt_to_drk()` resolves via null-coalescence.

### Intentionally Documented Gaps

| Field | c3_decision | drk_verdict | Resolution |
|-------|------------|-------------|------------|
| `drk_version` | required | optional | `adapt_to_drk()` always provides it |
| `severity` | nullable (`string\|null`) | non-null enum | `adapt_to_drk()` always infers from taxonomy |
| `category` | nullable (`string\|null`) | non-null enum | `adapt_to_drk()` always infers from taxonomy |
| `remediation_hint` | nullable | required `string` | `adapt_to_drk()` always populates from taxonomy |
| `reason_codes` | simple array | `anyOf` (empty-ok for `accept`) | `adapt_to_drk()` never emits empty for reject/needs_review |
| `review_id` | any non-empty string | pattern `^[a-zA-Z0-9_-]{8,64}$` | `adapt_to_drk()` review_ids satisfy the DRK pattern |

### Run the Parity Checker

```bash
# CLI
python3 -m c3_drk_parity
python3 -m c3_drk_parity --verbose   # includes per-field notes

# Python API
python3 -c "
from src.c3_drk_parity import check_parity
report = check_parity()
print(report.status, report.summary)
"

# Exit codes: 0=PASS, 1=WARN, 2=ALERT
```

### Files

| File | Purpose |
|------|---------|
| `src/c3_drk_parity.py` | Parity checker utility |
| `tests/test_c3_drk_parity.py` | Parity checker tests |
| `schemas/c3_decision.schema.json` | C3→DRK bridge output contract |
| `schemas/drk_verdict.schema.json` | DRK kernel verdict contract |
