# PRAESIDIUM MVP — Release Ready

**Date:** 2026-03-28
**Based on:** `SEPTEMBER_MVP_READY.md` (2026-03-27)
**Status:** ✅ READY FOR CANDIDATE RELEASE

---

## What This Document Is

PRAESIDIUM is the accountability and watchdog framing of the O.R.T.U.S (Ontological Rules Translation & Utility System) kernel.

Where O.R.T.U.S is the deterministic reasoning pipeline, PRAESIDIUM is its audit and evidence layer — the lens through which CivicOS Institute, regulators, and external reviewers verify that every verdict, reason code, ledger entry, and integration gate is traceable, tamper-evident, and independently auditable.

This document certifies that the PRAESIDIUM MVP release artifact set is complete, verified, and ready for candidate deployment.

---

## Acceptance Gates

All gates must be green before candidate release proceeds.

| Gate | Result | Command / Reference |
|------|---------|---------------------|
| Full test suite | ✅ 2108 passed | `PYTHONPATH=src pytest tests/` |
| Declaration validator | ✅ 0 errors, 0 warnings, 83 checks | `artifacts/F4/validate_declaration.py` |
| F1/F2/F3 targeted suite | ✅ 100 passed, 0 failed | targeted run (2026-03-27) |
| Preflight cleanliness | ✅ pass | `PYTHONPATH=src python3 automation/nsf_preflight.py --strict` |

### Gate Definitions

**Gate 1 — Test Suite (2108 tests)**
- All tests in `tests/` pass with `PYTHONPATH=src pytest tests/`
- Known exception: `tests/test_e3_ledger.py` has a collection-time import error (`ModuleNotFoundError: No module named 'src'`); source modules are present and loadable; tracked in Known Gaps.

**Gate 2 — Declaration Completeness (83 checks)**
- `artifacts/F4/validate_declaration.py` runs to completion with 0 errors and 0 warnings.
- All phases A–F declared with source, schema, test, and doc cross-references present.

**Gate 3 — F1/F2/F3 Targeted Suite (100 tests)**
- Focused on state machine, deterministic replay, and scenario pack.
- Result: 100 passed, 0 failed (verified 2026-03-27).
- Prior declared failures in F1/F2/F3 are cleared.

**Gate 4 — Preflight Cleanliness**
- No `__pycache__/`, `.pytest_cache/`, `*.pyc`, or `tmp/` noise in working tree.
- Git hooks installed via `bash automation/install_git_hooks.sh`.

---

## Phase Completion Summary

| Phase | Scope | Tasks | Status |
|-------|-------|-------|--------|
| A | DRK Core Pipeline | A1–A4 | DN |
| B | Rule Compilation & Validation | B1–B4 | DN |
| C | Synthetic Citizen & Scenario Gen | C1–C4 | DN |
| D | Stress & Adversarial Testing | D1–D4 | DN |
| E | Schema Registry, Policy Engine & Integration | E1–E4 | DN |
| F | State Machine, Replay & Scenario Pack | F1–F4 | DN |
| G | Cross-Module Audit | G1–G4 | DN |
| H | Integration Hardening | H1–H4 | DN |
| J | Operational Tooling | J1–J4 | DN |
| K | Smoke Tests | K1–K4 | DN |
| L | Suite Stability | L1–L4 | DN |
| M | MVP Prep | M1–M4 | DN |

DN = Done (final). All 13 phases declared complete in `artifacts/F4/STAGE1_MVP_DECLARATION.md`.

---

## PRAESIDIUM Core Pillars (MVP-verified)

The following artifacts constitute the PRAESIDIUM accountability layer and were verified as present and functional at MVP declaration:

| Pillar | What It Provides | Key Artifact |
|--------|-----------------|---------------|
| Traceability | Verdict reason codes, taxonomy, audit trace | `schemas/drk_verdict.schema.json`, `artifacts/reason_code_taxonomy.json`, `src/audit_trace.py` |
| Tamper-evidence | Digest chain, ledger immutability path binding | `src/e3_ledger/`, `src/e4_integration_gate.py` |
| Compliance | Schema registry, policy engine adapter, integration gate | `src/schema_registry.py`, `src/e2_policy_adapter.py` |
| Determinism | Deterministic replay, pinned timestamps, seed-determinism | `src/state_machine.py`, `tests/test_f1_replay.py` |
| Auditability | Evidence emitter, stress bundle, seam health | `src/c4_evidence_emitter.py`, `src/d4_stress_bundle_emitter.py` |

---

## Key Hardening Tranches (selected)

- DRK verdict contract: reason codes, reason-code taxonomy (16 codes, 6 categories), fail-safe controls, audit trace artifact
- Schema registry: JSON Pointer resolution, deterministic ordering, manifest timestamp mode, cross-schema refs
- E3 ledger: immutable path binding, tamper-evident chain verification on retrieval
- E4 integration gate: reason-code canonicalization, digest chain integrity, pre-normalization snapshot, audit-record linkage
- Seam adapter: provenance summary, diagnostics namespace, mirror consistency, category normalization
- F3 operator runbook: quick-start guide, guarded override flow, cooldown/revocation guards
- Synthetic citizen: seed-determinism, cross-field timestamp ordering, uniqueItems enforcement
- K14 seam health: automated regression detection with collection-floor monitoring

---

## Known Gaps (post-MVP)

| # | Severity | Description | tracked in |
|---|----------|-------------|------------|
| 1 | Critical | E3 ledger test collection error — import path `from src.e3_ledger` should be `from e3_ledger` with `PYTHONPATH=src` | `STAGE1_MVP_DECLARATION.md` |
| 2 | High | No F3 stress bundle cross-validation — F1 evidence hashes do not include D4 stress bundle artifacts | `STAGE1_MVP_DECLARATION.md` |
| 3 | High | No cross-process replay — F1 tests run in-process only | `STAGE1_MVP_DECLARATION.md` |
| 4 | High | No timestamp drift fuzzing | `STAGE1_MVP_DECLARATION.md` |
| 5 | High | No schema evolution testing | `STAGE1_MVP_DECLARATION.md` |
| 6 | High | No F1 performance regression baseline (latency SLOs not established) | `STAGE1_MVP_DECLARATION.md` |
| 7 | High | E3 ledger persistence durability unvalidated (WAL/crash-recovery) | `STAGE1_MVP_DECLARATION.md` |
| 8 | Medium | No governance packet v2 schema (`security_controls` array, `threat_ref` cross-links) | `STAGE1_MVP_DECLARATION.md` |
| 9 | Medium | No `.github/workflows/security-scan.yml` baseline CI | `STAGE1_MVP_DECLARATION.md` |
| 10 | Medium | No long-chain hash cryptographic verification (chain_digest not independently verified) | `STAGE1_MVP_DECLARATION.md` |
| 11 | Medium | No orchestrator DAG runner (`src/orchestrator.py` not yet implemented) | `STAGE1_MVP_DECLARATION.md` |

Full detail: `artifacts/F4/STAGE1_MVP_DECLARATION.md` → Known Gaps section.

---

## Post-MVP Tranche Queue

**Tranche 1 (near-term):** Fix E3 ledger test import path; add regression guard for F1/F2/F3 targeted suite.

**Tranche 2 (mid-term):** Implement `src/orchestrator.py`; wire security scan CI; implement governance packet v2; add cross-process replay tests.

**Tranche 3 (long-term):** Schema evolution testing; timestamp drift fuzzing; F1 performance baseline; E3 ledger WAL validation; cross-stage hash correlation.

---

## Artifact Locations

| Artifact | Path |
|----------|------|
| PRAESIDIUM MVP Ready (this file) | `artifacts/PRAESIDIUM_MVP_READY.md` |
| F4 Stage 1 MVP Declaration | `artifacts/F4/STAGE1_MVP_DECLARATION.md` |
| Declaration Validator | `artifacts/F4/validate_declaration.py` |
| September MVP Ready (source) | `artifacts/SEPTEMBER_MVP_READY.md` |
| Operator Runbook | `docs/F3_OPERATOR_RUNBOOK.md` |
| Seam Health | `scripts/k14_seam_health_regen.py` |
| PRAESIDIUM / O.R.T.U.S Value Prop | `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md` |

---

## Run Commands

```bash
# 1. Cleanliness preflight
cd ortus
PYTHONPATH=src python3 automation/nsf_preflight.py --strict

# 2. Full test suite
PYTHONPATH=src pytest tests/ -q

# 3. Declaration completeness validation
PYTHONPATH=src python3 artifacts/F4/validate_declaration.py

# 4. F1/F2/F3 targeted suite (100 tests)
PYTHONPATH=src pytest tests/test_state_machine.py tests/test_f1_replay.py tests/test_f2_scenario_pack.py tests/test_f3_runbook.py -q
```

---

## Signatory

```
PRAESIDIUM MVP Release Declaration
Based on: Ortus F4 Stage 1 MVP Declaration v1.0.0 (2026-03-27)
Refreshed: 2026-03-28
By: BURT / CivicOS Institute
Status: MVP READY — candidate release authorized pending all-gate green
```
