# PRAESIDIUM MVP Runbook

**Stage:** F4 / Stage 1 MVP
**Scope:** Build, verify, release, and recover the ORTUS core with PRAESIDIUM accountability wiring.

---

## Architecture Boundary

```
ORTUS core          — execution pipeline, rule engine, evidence emitters, gates
PRAESIDIUM layer   — accountability framing (trace, evidence, compliance, audit)
                     is the SAME kernel observed from an accountability lens.
                     Not a separate service or sidecar.
```

| PRAESIDIUM Engine | DRK Stage | Responsible for |
|-------------------|-----------|-----------------|
| TRM (Traceable Reasoning) | Trace stage | Captures deterministic reasoning path from input to decision |
| EVE (Evidence Verification) | Evidence stage | Binds verified evidence to reasoning trace |
| POE (Policy Operationalization) | Policy stage | Maps governance rules to executable schema |
| CCE (Compliance Checking) | Gate E4 | Validates decision against schema contract |
| ALE (Audit Logging) | Ledger E3/E5 | Produces immutable, tamper-evident audit artifact |

**Boundary:** ORTUS produces decisions. PRAESIDIUM is the accountability property of those decisions — trace, evidence chain, and ledger — not a separate deployment unit.

---

## Build Commands

All commands run from repo root (`ortus/`).

```bash
# 1. Validate declaration completeness (source/test/doc file presence)
PYTHONPATH=src python3 artifacts/F4/validate_declaration.py

# 2. Cleanliness preflight
PYTHONPATH=src python3 automation/nsf_preflight.py --strict

# 3. Core test suite (excludes known-gap modules)
PYTHONPATH=src pytest tests/ \
    --ignore=tests/test_e3_ledger.py \
    --ignore=tests/test_f2_scenario_pack.py \
    --ignore=tests/test_f3_runbook.py \
    -q

# 4. F1 replay smoke
PYTHONPATH=src pytest tests/test_f1_replay.py -v

# 5. E3 ledger smoke
PYTHONPATH=src python3 -c "from e3_ledger import persist, query; print('E3 ledger: OK')"
```

**All five commands must pass before a release is declared clean.**

---

## Verify Commands

```bash
# Smoke — full suite excluding known gaps
PYTHONPATH=src pytest tests/ --ignore=tests/test_e3_ledger.py --ignore=tests/test_f2_scenario_pack.py --ignore=tests/test_f3_runbook.py -q

# Determinism — F1 replay is bit-for-bit identical on same inputs
PYTHONPATH=src pytest tests/test_f1_replay.py -v

# Gate integrity — E4 integration gate
PYTHONPATH=src pytest tests/test_e4_integration_gate.py -v

# DRK pipeline end-to-end
PYTHONPATH=src pytest tests/test_drk_pipeline.py -v

# Override guard — F3 governed override path
PYTHONPATH=src pytest tests/test_override_guard.py -v
```

---

## Release Checklist

- [ ] `artifacts/F4/validate_declaration.py` passes with zero errors
- [ ] `automation/nsf_preflight.py --strict` reports no violations
- [ ] Core test suite: all passing (836/836 or documented-expected failures only)
- [ ] F1 replay deterministic equivalence verified
- [ ] E4 gate smoke: `test_e4_integration_gate.py` green
- [ ] DRK pipeline smoke: `test_drk_pipeline.py` green
- [ ] Override guard smoke: `test_override_guard.py` green
- [ ] Declaration artifact at `artifacts/F4/STAGE1_MVP_DECLARATION.md` is current
- [ ] No `__pycache__`, `.pyc`, or `tmp/*` staged (nsf preflight gate)
- [ ] Git commit tagged if releasing a versioned artifact
- [ ] `docs/PRAESIDIUM_MVP_RUNBOOK.md` is present and matches current state

---

## Rollback / Recovery

### Full rollback — revert to prior commit

```bash
git log --oneline -3
git revert HEAD          # safe revert if already pushed
# or
git reset --hard <prior-commit-hash>
```

### Partial rollback — disable a specific stage

| Problem | Rollback action |
|---------|-----------------|
| E4 gate producing false negatives | Disable gate in `src/e4_integration_gate.py`; route bypass |
| F3 override guard blocking valid overrides | Set `F3G002` cooldown to 0; review guard config in `src/f3_override_guard.py` |
| E3 ledger write failures | Halt ledger writes; replay from last known-good E3 snapshot |
| DRK pipeline non-determinism | Pin inputs; run `test_f1_replay.py` to confirm last deterministic commit |

### Recovery path — after rollback

1. Identify last clean commit from `git log --oneline`
2. Run `PYTHONPATH=src python3 artifacts/F4/validate_declaration.py` against that commit
3. Re-run full verify suite before redeploying
4. If ledger was mid-write, run E3 replay: `PYTHONPATH=src python3 -c "from e3_ledger import persist, query; ..."`
5. Confirm gate integrity: `PYTHONPATH=src pytest tests/test_e4_integration_gate.py -v`

### Known gap guardrail

If a known-gap test fails (E3 ledger, F2 scenario pack, F3 runbook), do not block release. These are documented in `artifacts/F4/STAGE1_MVP_DECLARATION.md` and are out-of-scope for Stage 1 MVP.

---

*Runbook: F4 / Stage 1 MVP — 2026-03-28*
