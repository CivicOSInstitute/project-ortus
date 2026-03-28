# D2 — Adversarial Suite

Extends the D1 stress harness with citizen-profile-aware adversarial scenarios, malformed policy inputs, contradictory rule sets, and high-load state machine transitions.

## Run

```bash
# Full adversarial suite (43 scenarios)
PYTHONPATH=src python3 src/stress_adversarial.py --seed 42

# Filter by module
PYTHONPATH=src python3 src/stress_adversarial.py --seed 42 --module-filter citizen_profile_validator

# Single scenario
PYTHONPATH=src python3 src/stress_adversarial.py --seed 42 --scenario-filter PROFILE-MAL-MISSYNTH

# Profile validator only
PYTHONPATH=src python3 src/stress_adversarial.py --seed 42 --module-filter citizen_profile_validator
```

## Verify

```bash
# D2 adversarial tests (31 tests)
PYTHONPATH=src pytest tests/test_stress_adversarial.py -v

# D1 stress tests (16 tests)
PYTHONPATH=src pytest tests/test_stress_harness.py -v

# Full test suite (650 tests)
PYTHONPATH=src pytest tests/ -q

# NSF preflight
python3 automation/nsf_preflight.py --strict
```

## Scenario Coverage (43 total)

### Citizen Profile — Malformed (10 scenarios)

| ID | Malformation | Expected Failure |
|----|-------------|-----------------|
| PROFILE-MAL-MISSYNTH | synthetic flag missing | PROFILE_SYNTHETIC_VIOLATION |
| PROFILE-MAL-SYNTHFALS | synthetic: false | PROFILE_SYNTHETIC_VIOLATION |
| PROFILE-MAL-MISREQQ | profile_id/schema_version missing | PROFILE_SCHEMA_VIOLATION |
| PROFILE-MAL-FUTUREDOB | date_of_birth in future | PROFILE_SCHEMA_VIOLATION |
| PROFILE-MAL-HOUSHREL | household_id without relationship_to_head | PROFILE_GOVERNANCE_VIOLATION |
| PROFILE-MAL-MASKEDNMC | masked=true but no mask chars in value | PROFILE_GOVERNANCE_VIOLATION |
| PROFILE-MAL-WHITESPACE | whitespace-only given name | PROFILE_GOVERNANCE_VIOLATION |
| PROFILE-MAL-BADUUIDFMT | invalid UUID format | PROFILE_SCHEMA_VIOLATION |
| PROFILE-MAL-NEGATIVEAG | invalid age_group value | PROFILE_SCHEMA_VIOLATION |
| PROFILE-MAL-MISSINGOPT | only required fields present | PASS (valid) |

### Citizen Profile — Boundary Cohorts (2 scenarios)

| ID | Description | Expected |
|----|-------------|----------|
| PROFILE-BOUNDARY-00 | 1920 DOB, max linked profiles/enrollments, boundary age_group | PASS |
| PROFILE-BOUNDARY-01 | 20 jurisdiction codes, non-binary gender, max boundary | PASS |

### Malformed Policy Input (6 scenarios)

| ID | Malformation | Expected |
|----|-------------|----------|
| POLICY-MAL-MISSING_RE | required_classification absent | PASS (known gap) |
| POLICY-MAL-WRONG_TYPE | required_classification is int | PASS (known gap) |
| POLICY-MAL-CONFLICTIN | retention_ttl_days = -5 | POLICY_REJECT |
| POLICY-MAL-CONTRADICT | required_classification + allow_public conflict | PASS (known gap) |
| POLICY-MAL-EMPTY_STRI | required_classification = "" | PASS (known gap) |
| POLICY-MAL-RETENTION_ | retention_ttl_days < max_artifact_age_days | PASS (known gap) |

### Contradictory Rule Sets (2 scenarios)

| ID | Description | Expected |
|----|-------------|----------|
| RULE-CONTRADICTION-001 | RULE-001 allow(status=accept) + RULE-002 block(phase=implementation) | PASS (known gap) |
| RULE-CONTRADICTION-002 | Artifact declares conflicting classification fields | PASS |

### High-Load State Machine (2 scenarios)

| ID | Description | Expected |
|----|-------------|----------|
| SM-LOAD-BURST-001 | Rapid-fire 6-transition sequence on 4-state machine | PASS + >=2 rejections recorded |
| SM-TERMINAL-OSCILLATION-001 | Rapid oscillation to/from terminal state | SM_TERMINAL_OSCILLATION |

### DRK Batch Load (20 scenarios)

DRK-BATCH-00..19: 20 clean artifacts — all pass (throughput/load baseline).

### Cross-Module (1 scenario)

| ID | Description | Expected |
|----|-------------|----------|
| CROSS-PROFILE-POLICY-001 | DRK policy_context embeds profile with synthetic=false | PASS (known gap) |

## D2 Failure Classes

New in D2:

- `PROFILE_SYNTHETIC_VIOLATION` — profile lacks `synthetic: true` or fails strict synthetic check
- `PROFILE_SCHEMA_VIOLATION` — profile fails JSON Schema validation
- `PROFILE_GOVERNANCE_VIOLATION` — cross-field governance check failure (masking, household, DOB)
- `POLICY_CONFLICT` — contradictory constraints within policy_context (not yet detected in MVP)
- `POLICY_MALFORMED` — policy_context missing required keys or wrong types (not yet detected in MVP)
- `RULE_CONTRADICTION` — two rules produce conflicting verdicts on same artifact (not yet detected in MVP)
- `SM_LOAD_REJECT` — transition rejected under load stress
- `SM_TERMINAL_OSCILLATION` — rapid alternating transitions to/from terminal state

## Artifact Output

Results written to `tmp/d2_stress_run_<seed>/d2_stress_run_<timestamp>.json` with keys:
`run_id`, `seed`, `scenario_count`, `duration_seconds`, `failure_summary` (per-class counts),
`unexpected_count`, `unexpected_scenarios`, `known_gap_count`, `known_gap_scenarios`, `results`.

## Determinism

Pass `--seed <int>` for reproducible runs. Same seed always produces:
- Identical scenario ID order and count
- Identical failure_class per scenario

## Known Gaps (D2 Stage 1)

1. **DRK does not validate policy_context schema**: Missing or wrong-type `policy_context` fields pass through silently. POLICY-MAL-* scenarios documenting this gap all return PASS in D2.

2. **DRK does not detect policy_context contradictions**: Conflicting fields within `policy_context` (e.g., `required_classification=confidential` + `allow_public=True`) are not detected.

3. **DRK does not validate embedded profiles in policy_context**: `CROSS-PROFILE-POLICY-001` scenario demonstrates that a profile with `synthetic=false` embedded in `policy_context` does not trigger a rejection in the current MVP.

4. **rule_compiler not fully implemented**: `RULE-CONTRADICTION-001` cannot be evaluated in the current MVP — returns PASS with a `_gap_note`. The contradiction detection logic exists in the harness runner but the `RuleCompiler.compile_rule()` method does not yet support the rule shape used in D2 scenarios.

5. **No concurrent load testing**: SM-LOAD-BURST-001 sequences transitions serially. True concurrent load testing (threading, async) is out of D2 Stage 1 scope.
