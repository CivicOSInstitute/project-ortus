# ORTUS System Architecture

## 1. What it is

ORTUS is a deterministic governance reasoning platform with integrated accountability. It operates as a full stack, not a collection of disconnected modules.

Core outcome: the same governed input and context must yield replayable verdicts, stable reason codes, and auditable evidence artifacts.

## 2. Why it matters

Governance automation demands more than correct outputs. It demands provable correctness: deterministic replay, tamper-evident evidence, and deny-by-default boundaries. ORTUS makes these properties structural rather than aspirational.

## 3. Architecture layers

### 3.1 Law-as-Code compiler

- Source ingestion and normalization of legal/policy text.
- Rule extraction to executable artifacts.
- Provenance links from rule outputs to source clauses.

Primary references:
- `src/legal_policy_normalizer.py`
- `src/rule_compiler.py`
- `src/compiler_to_drk_bridge.py`

### 3.2 Synthetic citizen system

- Deterministic citizen and scenario generation by seed.
- Behavior constraints bound to compiled rules.
- Reproducible evidence manifests and run summaries.

Primary references:
- `src/c2_scenario_generator.py`
- `src/c3_behavior_adapter.py`
- `src/c4_evidence_emitter.py`

### 3.3 DRK engine (neuro-symbolic deterministic kernel)

- Staged deterministic pipeline: canonicalization, contract/quality/policy checks, provenance, verdict.
- Explicit verdicts and reason-code taxonomy.
- Replay parity and fail-safe controls.

Primary references:
- `src/drk_pipeline.py`
- `src/drk_validator.py`
- `src/audit_trace.py`

### 3.4 PRAESIDIUM accountability architecture

PRAESIDIUM is the ORTUS-native accountability mode. It is not an external add-on. It maps five accountability engines into DRK, gate, and ledger execution.

| PRAESIDIUM Engine | System Stage | Function |
|---|---|---|
| TRM | Trace stages | Deterministic reasoning trace capture |
| EVE | Evidence binding | Verifiable evidence linkage |
| POE | Policy stage | Executable governance constraints |
| CCE | E4 Integration Gate | Compliance boundary and pass/block decision |
| ALE | E3 Evidence Ledger | Immutable audit artifact and digest chain |

Canonical reference:
- `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md`

### 3.5 Boundary enforcement

- **E4 Integration Gate**: deny-by-default decision boundary.
- **E3 Evidence Ledger**: immutable storage and replay lookup.
- Cross-artifact consistency checks ensure summary, trace, and gate alignment.

Primary references:
- `src/e4_integration_gate.py`
- `src/e3_ledger/`
- `src/praesidium_contract.py`
- `src/praesidium_cli/`

## 4. What is novel

1. **Deterministic replay as a structural guarantee.** The DRK engine enforces replay parity at every stage. Equivalent inputs produce equivalent outputs, with no hidden state.
2. **Accountability built into execution.** PRAESIDIUM engines are mapped directly into DRK pipeline stages, not layered on after the fact.
3. **Deny-by-default integration.** The E4 Integration Gate blocks by default. Passage requires explicit, verifiable evidence.

## 5. How it is verified

### Required gate commands

```bash
PYTHONPATH=src pytest tests/ -q --tb=short
PYTHONPATH=src python3 artifacts/F4/validate_declaration.py
PYTHONPATH=src python3 automation/preflight.py --strict
python3 scripts/p1_praesidium_smoke.py
python3 scripts/check_platform.py
```

### Operational workflow

1. Build or update code and schema contracts.
2. Execute deterministic and contract tests.
3. Run gate validations and smoke checks.
4. Emit readiness and audit artifacts.
5. Release only after green gate evidence.

## 6. Non-functional requirements

- **Determinism**: equivalent inputs produce equivalent outputs.
- **Traceability**: every decision includes reason codes and stage trace.
- **Auditability**: artifacts are digest-linked and replayable.
- **Safety**: fail-safe defaults on missing required governance context.
- **Recoverability**: operator runbooks support replay, override, and recovery flows.

## 7. Documentation map

- `docs/PROJECT_CHARTER.md`
- `docs/PRAESIDIUM_MVP_RUNBOOK.md`
- `docs/F3_OPERATOR_RUNBOOK.md`
- `artifacts/PRAESIDIUM_MVP_READY.md`

## 6. Intelligence source policy

ORTUS enforces intelligence source agnosticism with governance invariance:

- Any external or local model source can be plugged into the system.
- All sources must pass the same DRK and PRAESIDIUM gating path.
- No source can bypass E4 integration controls or E3 evidence requirements.
- Final acceptance is based on replay parity, policy compliance, and artifact integrity.
- Source identity is metadata, not authority.

