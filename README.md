# ORTUS: Ontological Rules Translation and Utility System

Project steward: **CivicOS Institute**
Official domain: **civicos-institute.org**

## What it is

ORTUS is a deterministic governance reasoning system with a built-in accountability architecture called PRAESIDIUM. It ships as a full stack: law-as-code compiler, synthetic citizen simulation, DRK engine (deterministic reasoning kernel), E4 Integration Gate, and E3 Evidence Ledger.

## Why it matters

Automated governance decisions must be explainable, reproducible, and auditable. ORTUS enforces these properties by design. Every decision carries a reason code, a deterministic trace, and a tamper-evident evidence chain. Nothing ships without passing a deny-by-default gate.

## What is novel

1. **DRK engine.** A staged deterministic pipeline that produces replayable verdicts with explicit reason codes (`accept`, `reject`, `needs_review`). Replay parity is a first-class requirement, not an afterthought.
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

## Dual-Path Architecture

ORTUS implements a dual-path architecture: probabilistic AI generates proposals, while a deterministic governance pipeline controls what the AI produces. **The AI generates. The governance architecture controls.**

### Probabilistic Intelligence Layer
Generative AI handles interpretation of natural language — policy text, citizen scenarios, unstructured regulatory language. All model outputs are treated as proposals.

### Deterministic Governance Layer (DRK Pipeline)
Once structured inputs enter the DRK pipeline, everything is deterministic. Rules are compiled, scenarios are bound, and verdicts are produced through staged, replayable execution with explicit reason codes. The same input always produces the same output.

### Intelligence Source Agnosticism
ORTUS is source-agnostic by design. Any model or intelligence source may be connected, but no source can bypass DRK and PRAESIDIUM controls. Decision acceptance is based on verifiable replay, policy compliance, and evidence integrity — never on provider prestige or model branding.

### MLIR-Powered Law-as-Code Compiler
The compiler uses MLIR (Multi-Level Intermediate Representation) for formal, inspectable compilation of legal text into executable rules. Each compilation stage produces auditable IR artifacts that link to the evidence chain.

## Design Principles

- **Deterministic by default.** Equivalent inputs produce equivalent outputs. No hidden state, no probabilistic drift in governance decisions.
- **Fail-safe by default.** Uncertain state, missing evidence, or policy ambiguity defaults to rejection. The system never guesses on behalf of the public.
- **Deny-by-default integration.** The E4 Integration Gate blocks all inputs by default. Passage requires explicit, verifiable evidence.
- **Provider-agnostic governance.** Any AI model or intelligence source may be connected. No source can bypass DRK and PRAESIDIUM controls. Governance remains invariant as models change.
- **Evidence-bound outputs.** Every decision carries reason codes, deterministic traces, and audit artifacts. Auditability is structural, not optional.
- **Controlled non-determinism.** Generative outputs are allowed for exploration and recommendation, but only deterministic, traceable, rule-bound outputs can be executed in public-service workflows.
- **Build for scale.** The system is designed for concurrent operation across multiple municipalities with independent governance policies, high-volume decision throughput, and zero-downtime model swaps.

## License and security

See `LICENSE`, `SECURITY.md`, and `CONTRIBUTING.md`.
