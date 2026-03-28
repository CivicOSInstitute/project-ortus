# D1 — Stress Harness

Runs adversarial and load edge-case scenarios against DRK (`drk_pipeline`) and core (`state_machine`) modules.

## Run

```bash
# Full harness (all scenarios, both modules)
PYTHONPATH=src python3 src/stress_harness.py --seed 42

# DRK only
PYTHONPATH=src python3 src/stress_harness.py --seed 42 --module-filter drk_pipeline

# State machine only
PYTHONPATH=src python3 src/stress_harness.py --seed 42 --module-filter state_machine

# Single scenario
PYTHONPATH=src python3 src/stress_harness.py --seed 42 --scenario-filter DRK-004
```

## Verify

```bash
# Harness tests (16 tests)
PYTHONPATH=src pytest tests/test_stress_harness.py -v

# Full test suite (619 tests)
PYTHONPATH=src pytest tests/ -q

# NSF preflight
python3 automation/nsf_preflight.py --strict
```

## Scenario Coverage

| ID | Module | Failure Class | Description |
|----|--------|--------------|-------------|
| DRK-001 | drk_pipeline | PASS | Clean artifact — all stages pass |
| DRK-002 | drk_pipeline | PASS | Contract-bypassed artifact (skip_schema=True) |
| DRK-003 | drk_pipeline | QUALITY_FAIL | Placeholder text triggers QLT002 → needs_review |
| DRK-004 | drk_pipeline | POLICY_REJECT | PII (SSN pattern) in artifact |
| DRK-005 | drk_pipeline | FAILSAFE_REJECT | require_policy_context=True, no context (GVN001) |
| DRK-006 | drk_pipeline | FAILSAFE_REJECT | require_evidence_refs=True, no ref (GVN003) |
| DRK-007 | drk_pipeline | POLICY_REJECT | Classification below required level |
| DRK-008 | drk_pipeline | POLICY_REJECT | Restricted classification blocked |
| DRK-009 | drk_pipeline | POLICY_REJECT | Retention TTL exceeded |
| DRK-010 | drk_pipeline | PASS | Schema skipped, no issues |
| DRK-011 | drk_pipeline | POLICY_REJECT | Schema skipped, PII still caught |
| DRK-BULK-001-00..09 | drk_pipeline | PASS | 10 clean artifact variants |
| SM-001 | state_machine | PASS | Valid transition |
| SM-002 | state_machine | SM_TRANSITION_ERR | Invalid transition (not in allowed set) |
| SM-003 | state_machine | SM_TRANSITION_ERR | Transition from terminal state |
| SM-004 | state_machine | SM_TRANSITION_ERR | Guard returns False |
| SM-005 | state_machine | PASS | Terminal state detection |

## Failure Classes

- `PASS` — scenario ran cleanly, no failure
- `CONTRACT_FAIL` — contract_evaluation stage rejected (SCH001)
- `QUALITY_FAIL` — quality_evaluation stage found issues (QLT001/QLT002 or needs_review)
- `POLICY_REJECT` — policy_evaluation raised PolicyViolation (POL001/POL002/POL003)
- `FAILSAFE_REJECT` — A3 fail-safe gate fired (GVN001/GVN003)
- `SM_TRANSITION_ERR` — state machine rejected a transition
- `PIPELINE_ERROR` — unexpected exception in pipeline stage

## Determinism

Pass `--seed <int>` for reproducible runs. The same seed always produces:
- Identical scenario manifest order and content
- Identical failure_class per scenario

## Artifact Output

Results written to `tmp/stress_run_<seed>/stress_run_<timestamp>.json` with keys:
`run_id`, `seed`, `scenario_count`, `duration_seconds`, `failure_summary` (per-class counts),
`unexpected_count`, `unexpected_scenarios`, `results` (per-scenario detail).

## Known Gaps

1. **Artifact schema misalignment** (`schemas/artifact.schema.json`): `additionalProperties: false` + required fields (`day/name/phase/owner/created_at`) make it impossible to express arbitrary DRK verdict-shaped fixtures for contract evaluation. All harness DRK scenarios use `skip_schema_check=True` to bypass this. A dedicated `stress_test_artifact.schema.json` should be added in D2.

2. **Quality critical path gap** (`stage_quality_evaluation`): QLT001/QLT002 findings are minor/major severity only — no current artifact shape produces a `critical` quality finding. The quality stage cannot independently produce a `reject` verdict; it always yields `needs_review`. A `QLT003: critical_empty_artifact` path should be added in D2 for a standalone quality-critical contract.

3. **No load/throughput scenarios**: Harness tests correctness, not throughput. Load testing (concurrency, rate limiting) is out of D1 scope.
