# O.R.T.U.S System Architecture (Current State)

## 1. System context
O.R.T.U.S is a deterministic governance reasoning platform with integrated accountability.
It operates as a full stack, not a collection of disconnected modules.

Core outcome: same governed input/context should yield replayable verdicts, stable reason codes, and auditable evidence artifacts.

## 2. Architecture layers

### 2.1 Law-as-Code compiler layer
- Source ingestion and normalization of legal/policy text
- Rule extraction to executable artifacts
- Provenance links from rule outputs to source clauses

Primary references:
- `src/legal_policy_normalizer.py`
- `src/rule_compiler.py`
- `src/compiler_to_drk_bridge.py`

### 2.2 Synthetic citizen layer
- Deterministic citizen/scenario generation by seed
- Behavior constraints bound to compiled rules
- Reproducible evidence manifests and run summaries

Primary references:
- `src/c2_scenario_generator.py`
- `src/c3_behavior_adapter.py`
- `src/c4_evidence_emitter.py`

### 2.3 DRK engine (neuro-symbolic deterministic kernel)
- Staged deterministic pipeline
- Explicit verdicts and reason-code taxonomy
- Replay parity and fail-safe controls

Primary references:
- `src/drk_pipeline.py`
- `src/drk_validator.py`
- `src/audit_trace.py`

### 2.4 PRAESIDIUM accountability architecture
PRAESIDIUM is ORTUS-native accountability mode (not an external add-on).
It maps five accountability engines into DRK/gate/ledger execution.

| PRAESIDIUM Engine | DRK / System Stage | Function |
|---|---|---|
| TRM | Trace stages | Deterministic reasoning trace capture |
| EVE | Evidence binding | Verifiable evidence linkage |
| POE | Policy stage | Executable governance constraints |
| CCE | E4 integration gate | Compliance boundary and pass/block decision |
| ALE | E3 ledger/audit path | Immutable audit artifact + digest chain |

Canonical reference:
- `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md`

### 2.5 Boundary enforcement layer
- **E4 Integration Gate**: deny-by-default decision boundary
- **E3 Evidence Ledger**: immutable storage and replay lookup
- Cross-artifact consistency checks ensure summary/trace/gate alignment

Primary references:
- `src/e4_integration_gate.py`
- `src/e3_ledger/`
- `src/praesidium_contract.py`
- `src/praesidium_cli/`

## 3. Operational workflow

1. Build/update code and schema contracts
2. Execute deterministic and contract tests
3. Run gate validations and smoke checks
4. Emit readiness and audit artifacts
5. Release only after green gate evidence

### Required gate commands
```bash
PYTHONPATH=src pytest tests/ -q --tb=short
PYTHONPATH=src python3 artifacts/F4/validate_declaration.py
PYTHONPATH=src python3 automation/nsf_preflight.py --strict
python3 scripts/p1_praesidium_smoke.py
python3 scripts/check_platform.py
```

## 4. Non-functional requirements
- Determinism: equivalent inputs produce equivalent outputs
- Traceability: every decision includes reason codes + stage trace
- Auditability: artifacts are digest-linked and replayable
- Safety: fail-safe defaults on missing required governance context
- Recoverability: operator runbooks support replay/override/recovery flows

## 5. Documentation map
- `docs/PROJECT_CHARTER.md`
- `docs/PRAESIDIUM_MVP_RUNBOOK.md`
- `docs/F3_OPERATOR_RUNBOOK.md`
- `artifacts/PRAESIDIUM_MVP_READY.md`
