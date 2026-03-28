# ONTOLOGICAL RULES TRANSLATION & UTILITY SYSTEM (O.R.T.U.S)

Project ORTUS is a governed artifact and evidence pipeline for shipping testable architecture, policy, and implementation outputs on a fixed production cadence.

## Mission
Ship high-quality technical artifacts with clear definitions of done, auditability, and recoverable workflows.

## PRAESIDIUM Convergence Model
PRAESIDIUM and O.R.T.U.S are one unified system:
- **O.R.T.U.S** = deterministic governance reasoning kernel and execution pipeline
- **PRAESIDIUM** = accountability/watchdog framing of the same kernel (trace, evidence verification, compliance, audit)

Canonical reference: `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md`

### MVP Build
Three artifacts ship the Stage 1 PRAESIDIUM accountability capability:

| Artifact | Role |
|---|---|
| `docs/PRAESIDIUM_ORTUS_VALUE_PROPOSITION.md` | Five-engine value proposition and convergence framing |
| `docs/F3_OPERATOR_RUNBOOK.md` | Bounded operator procedures: review, replay, override |
| `artifacts/SEPTEMBER_MVP_READY.md` | Stage 1 readiness declaration and gate results |

## Current Status
- Active development repository
- Security policy and contribution standards included (`SECURITY.md`, `CONTRIBUTING.md`)
- Full test suite currently passing in local validation

## 14-Day Production Cadence
- **Days 1–3:** Foundations, legal, baseline architecture
- **Days 4–6:** Core architecture and interface contracts
- **Days 7–9:** Implementation modules and composition
- **Days 10–12:** Validation and quality hardening
- **Days 13–14:** Integration, release polish, handoff

## Repository Structure
- `docs/` — architecture, plans, governance docs
- `src/` — implementation modules
- `schemas/` — contracts and schema definitions
- `tests/` — validation suite
- `artifacts/` — generated project outputs
- `automation/` — operational helpers
- `templates/` — day-specific templates

## Quick Start
```bash
# run tests
pytest -q

# generate an artifact scaffold
python3 automation/generate_artifact.py --day 4 --name system-context --type md

# run cleanliness preflight
python3 automation/nsf_preflight.py --strict
```

## Governance
Before merge/publish, verify Definition-of-Done and security controls in `SECURITY.md`.

## Cleanliness Gate
To keep runtime noise out of the repository:
```bash
bash automation/install_git_hooks.sh
python3 automation/nsf_preflight.py --strict
```

This gate blocks common noise such as `__pycache__/`, `.pytest_cache/`, `*.pyc`, and `tmp/*`.
