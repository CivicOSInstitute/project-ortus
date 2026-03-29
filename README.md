# ORTUS: Ontological Rules Translation and Utility System

## Experimental software notice

This repository contains experimental software. It is still under active development and has not been validated for production or safety-critical use.

If you use, run, or download this software, you do so entirely at your own risk. CivicOS Institute and contributors provide this software "as is" without warranties of any kind, express or implied.

## What it is

ORTUS is a deterministic governance reasoning system with a built-in accountability architecture called PRAESIDIUM. It ships as a full stack: law-as-code compiler, synthetic citizen simulation, DRK engine (neuro-symbolic deterministic reasoning kernel), E4 Integration Gate, and E3 Evidence Ledger.

## Why it matters

Automated governance decisions must be explainable, reproducible, and auditable. ORTUS enforces these properties by design. Every decision carries a reason code, a deterministic trace, and a tamper-evident evidence chain. Nothing ships without passing a deny-by-default gate.

## What is novel

1. **DRK engine.** A neuro-symbolic pipeline that produces replayable verdicts with explicit reason codes (`accept`, `reject`, `needs_review`). Replay parity is a first-class requirement, not an afterthought.
2. **PRAESIDIUM accountability.** Five engines (TRM, EVE, POE, CCE, ALE) mapped directly into DRK execution, gate control, and ledger storage. Accountability is built in, not bolted on.
3. **E4 Integration Gate and E3 Evidence Ledger.** A deny-by-default boundary control paired with an immutable artifact path. Cross-artifact consistency checks tie summaries, traces, gate verdicts, and ledger references together.

## How it is verified

```bash
# full test suite
PYTHONPATH=src pytest tests/ -q --tb=short

# declaration completeness
PYTHONPATH=src python3 artifacts/F4/validate_declaration.py

# repo hygiene
PYTHONPATH=src python3 automation/preflight.py --strict

# PRAESIDIUM smoke gate
python3 scripts/p1_praesidium_smoke.py

# platform checks
python3 scripts/check_platform.py

# model diagnostic aperture (backend diagnostic gate + report)
python3 scripts/model_diagnostic_aperture.py --verbose
```

The build workflow follows a strict sequence: build, validate, verify, document, release. No release proceeds without green gate evidence.

## Architecture (summary)

| Layer | Purpose | Key References |
|---|---|---|
| Law-as-Code Compiler | Ingest legal/policy text, compile to executable rules, preserve provenance | `src/rule_compiler.py`, `src/compiler_to_drk_bridge.py` |
| Synthetic Citizen System | Deterministic cohort/scenario generation, behavior constraints, evidence manifests | `src/c2_scenario_generator.py`, `src/c3_behavior_adapter.py` |
| DRK Engine | Staged deterministic pipeline, reason codes, replay parity | `src/drk_pipeline.py`, `src/drk_validator.py` |
| PRAESIDIUM | Five-engine accountability mapped to DRK + gate + ledger | `src/praesidium_cli/`, `src/praesidium_contract.py` |
| E4 Integration Gate | Deny-by-default boundary control | `src/e4_integration_gate.py` |
| E3 Evidence Ledger | Immutable artifact path and digest linkage | `src/e3_ledger/` |

## Key documents

- System architecture: `docs/SYSTEM_ARCHITECTURE.md`
- Project charter: `docs/PROJECT_CHARTER.md`
- Value proposition: `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md`
- MVP runbook: `docs/PRAESIDIUM_MVP_RUNBOOK.md`
- Operator controls: `docs/F3_OPERATOR_RUNBOOK.md`
- Go-live checklist: `docs/GO_LIVE_TODAY.md`
- Readiness artifact: `artifacts/PRAESIDIUM_MVP_READY.md`
- **Runtime deployment**: `ops/runtime/README.md` (systemd unit, Docker Compose, env var contract)

## Repository structure

- `src/` - core modules (DRK, compiler bridge, citizens, gates, ledger, PRAESIDIUM CLI)
- `schemas/` - machine contracts
- `tests/` - unit, integration, smoke, and consistency coverage
- `docs/` - architecture, governance, runbooks
- `artifacts/` - declarations, readiness evidence, generated outputs
- `automation/` - preflight and helper tooling
- `scripts/` - operational smoke and health scripts
- `ops/runtime/` - **API service launch profiles — Docker Compose is the canonical deploy target**

## Canonical architecture principle

### Intelligence Source Agnosticism and Governance Invariance
ORTUS is source-agnostic by design. Any model or intelligence source may be connected, but no source can bypass DRK and PRAESIDIUM controls.

Decision acceptance is based on verifiable replay, policy compliance, and evidence integrity. It is never based on provider prestige or model branding.

## Governance posture

- Deterministic by default.
- Fail-safe by default.
- Evidence-bound outputs.
- Auditability is a required output, not an optional add-on.

## License and security

See `LICENSE`, `SECURITY.md`, and `CONTRIBUTING.md`.
