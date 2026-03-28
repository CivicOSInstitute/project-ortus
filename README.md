# O.R.T.U.S — Ontological Rules Translation & Utility System

Public repository for the CivicOS Institute NSF-track build of O.R.T.U.S.

O.R.T.U.S is a deterministic governance reasoning system with a built-in accountability architecture (**PRAESIDIUM**). It ships as a full stack: law-as-code compiler, synthetic citizen simulation, DRK engine (neuro-symbolic deterministic reasoning), integration gate, immutable evidence ledger, and operator controls.

## Architecture (current state)

### 1) Law-as-Code Compiler
- Ingests legal/policy source material
- Normalizes and compiles source clauses into executable rule artifacts
- Preserves provenance links from output rules back to source clauses

### 2) Synthetic Citizen System
- Deterministic cohort and scenario generation by seed
- Behavioral adapters constrained by law/code rules
- Evidence manifests for reproducible stress and replay workflows

### 3) DRK Engine (Neuro-Symbolic Deterministic Kernel)
- Staged deterministic pipeline (canonicalization → contract/quality/policy checks → provenance → verdict)
- Explicit reason codes (`accept`, `reject`, `needs_review`)
- Replay parity as a first-class requirement

### 4) PRAESIDIUM Accountability Architecture
- ORTUS-native accountability mode (not a separate layer)
- Five-engine framing (TRM/EVE/POE/CCE/ALE) mapped to DRK + gate + ledger
- Produces tamper-evident trace/evidence/audit outputs for governance review

### 5) Integration + Evidence Boundary
- **E4 Integration Gate**: deny-by-default boundary control
- **E3 Evidence Ledger**: immutable artifact path + digest linkage
- Cross-artifact consistency checks for summary, trace, gate verdict, and ledger references

## Build workflow (current)

1. **Build** implementation + contracts (`src/`, `schemas/`)
2. **Validate** with strict gates (schema, declaration, preflight, tests)
3. **Verify** deterministic replay and smoke harnesses
4. **Document** runbook/readiness/proof artifacts
5. **Release** with tagged evidence and gate results

### Tight-gate commands
```bash
# full suite
PYTHONPATH=src pytest tests/ -q --tb=short

# declaration completeness
PYTHONPATH=src python3 artifacts/F4/validate_declaration.py

# repo hygiene / cleanliness
PYTHONPATH=src python3 automation/nsf_preflight.py --strict

# PRAESIDIUM smoke gate
python3 scripts/p1_praesidium_smoke.py

# platform checks
python3 scripts/check_platform.py
```

## MVP operator path
- Value proposition: `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md`
- System architecture: `docs/SYSTEM_ARCHITECTURE.md`
- Runbook: `docs/PRAESIDIUM_MVP_RUNBOOK.md`
- Operator controls: `docs/F3_OPERATOR_RUNBOOK.md`
- Readiness artifact: `artifacts/PRAESIDIUM_MVP_READY.md`

## Repository structure
- `src/` — core modules (DRK, compiler bridge, citizens, gates, ledger, PRAESIDIUM CLI)
- `schemas/` — machine contracts
- `tests/` — unit/integration/smoke/consistency coverage
- `docs/` — architecture, governance, runbooks
- `artifacts/` — declarations, readiness evidence, generated outputs
- `automation/` — preflight and helper tooling
- `scripts/` — operational smoke and health scripts

## Governance posture
- Deterministic by default
- Fail-safe by default
- Evidence-bound outputs
- Auditability as a required output, not an optional add-on

## License / security
See `LICENSE`, `SECURITY.md`, and `CONTRIBUTING.md`.
