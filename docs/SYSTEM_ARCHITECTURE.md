# Ortus System Architecture Baseline (Days 1-3)

## System Context
Project Ortus orchestrates daily artifact production through a controlled pipeline: planning → generation → validation → commit.

### Primary Actors
- **Maintainer**: reviews and approves artifacts
- **Contributor**: creates planned artifacts
- **Automation Layer**: scaffolds artifacts and enforces commit hygiene

## Component Boundaries
1. **Planning Layer (`docs/`, `templates/`)**
   - Defines day goals, artifact lists, and DoD requirements
2. **Production Layer (`src/`, `artifacts/`)**
   - Holds implementation code and generated deliverables
3. **Contract Layer (`schemas/`)**
   - Enforces data/interface shape for machine-readable assets
4. **Quality Layer (`tests/`)**
   - Validates schema conformance and module behavior
5. **Automation Layer (`automation/`)**
   - Deterministic artifact generation and commit wrapping

## 5. PRAESIDIUM: ORTUS-Native Accountability Architecture

PRAESIDIUM is the ORTUS-native accountability architecture. It is not a layer on top of ORTUS — it is the self-observation property built into the ORTUS execution path itself. The trace it generates is the evidence chain. The audit ledger is the accountability mechanism.

### Five Engines → DRK Stage Mapping

| PRAESIDIUM Engine | Full Name | DRK Stage | Accountability Function |
|---|---|---|---|
| **TRM** | Traceable Reasoning | Ingress / Trace (A2) | Captures the deterministic reasoning path from input to decision; every stage entry is immutably logged |
| **EVE** | Evidence Verification | Evidence binding (A2 stage 2) | Binds verified evidence to the reasoning trace; artifact fingerprint anchored to trace digest |
| **POE** | Policy Operationalization | Policy evaluation (A2 stage 4) | Maps governance rules to executable schema checks; codifies legal/policy intent as machine-verifiable contracts |
| **CCE** | Compliance Checking | Gate (E4) | Validates the full decision against schema contract; reject/accept determined by deterministic rule evaluation |
| **ALE** | Audit Logging | Ledger (E3/E5) | Produces the immutable, tamper-evident audit artifact; digest chain proves output has not been altered post-commit |

### Accountability Property

A governance system that produces deterministic decisions is useful.
A governance system that produces deterministic decisions **and watches itself do it** — with evidence chains and cryptographic audit proof — is significantly harder to compromise.

The convergence is not a feature add. It is the removal of a false distinction: government watchdog accountability and deterministic governance reasoning are one capability when trace, evidence, and audit are unified in the same execution path.

### Design Constraints

- **Determinism**: Equivalent inputs → equivalent trace and verdict (no wall-clock, no side-effect-dependent branching)
- **Tamper-evident trace**: SHA-256 digest chain; no stage can be retroactively altered without breaking the chain
- **Self-observation**: ALE watches all stages; the audit is produced as a first-class output, not a side effect
- **Fail-safe defaults**: Non-acceptance when required governance context is absent (`require_policy_context`, `require_evidence_refs`)

### Canonical References

- DRK pipeline implementation: `src/drk_pipeline.py`
- Audit trace schema: `schemas/drk_verdict.schema.json`
- Evidence ledger: `docs/E3_EVIDENCE_LEDGER.md`
- Integration gate (CCE): `docs/E4_INTEGRATION_GATE.md`
- Fail-safe controls: `docs/A2_DRK_STAGE_PIPELINE.md` (§A3)

---

## MVP Build
The Stage 1 PRAESIDIUM accountability capability is fully declared and gate-verified. Three artifacts define its scope:

- **Value proposition** — `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md`: five-engine framing and convergence model  
- **Operator runbook** — `docs/F3_OPERATOR_RUNBOOK.md`: review → replay → override procedures (lanes R1–R5)  
- **Readiness declaration** — `artifacts/SEPTEMBER_MVP_READY.md`: gate results and phase completion summary

Runbook smoke tests validate the full guarded operator flow; full suite passing is verified by the readiness artifact.

## Baseline Non-Functional Requirements
- Traceability: every daily artifact maps to roadmap day
- Reproducibility: artifact generation from templates is deterministic
- Auditability: structured commit metadata by day/phase
- Security hygiene: no secrets and explicit boundary validation
