# Project Charter: ORTUS

## What it is

ORTUS is a deterministic governance reasoning system in prototype stage, with a clear path to production readiness. It combines law-as-code compilation, synthetic citizen simulation, deterministic DRK execution, and PRAESIDIUM accountability in one verifiable architecture.

## Why it matters

Governance decisions that affect people must be deterministic, traceable, and auditable. ORTUS exists to make those properties provable, not just promised.

## Scope

This repository is the canonical implementation and documentation surface for:

- Law-as-code compiler contracts and validation.
- Synthetic citizen scenario generation and evidence emission.
- DRK deterministic reasoning pipeline and replay parity.
- PRAESIDIUM accountability architecture (trace, evidence, compliance, audit).
- E4 Integration Gate and E3 Evidence Ledger.
- Operator runbooks, readiness artifacts, and release evidence.

## Stakeholders

- Product owner.
- Engineering maintainers.
- Governance and review operators.
- External technical reviewers (public transparency lane).

## What is novel

- Deterministic replay is a structural property, not a testing convenience.
- Accountability engines (PRAESIDIUM) execute inside the reasoning pipeline, not alongside it.
- The E4 Integration Gate enforces a deny-by-default boundary. Nothing passes without verifiable evidence.

## How it is verified (success criteria)

1. Full-stack architecture is represented and coherent in code and documentation.
2. Deterministic replay and reason-code stability are proven by tests.
3. Deny-by-default integration boundary is enforced by the E4 Integration Gate.
4. Audit and evidence outputs are tamper-evident and cross-consistent.
5. All gates are green before any release declaration.

## Delivery workflow

1. Build features and contracts in scoped lanes.
2. Run strict gates: tests, declaration validator, preflight, platform checks.
3. Execute smoke and deterministic replay checks.
4. Update proof artifacts and runbooks.
5. Publish release evidence with tagged commits.

## Non-negotiable constraints

- Determinism over convenience.
- Recoverability over speed shortcuts.
- No release without verifiable gate evidence.
- Public documentation must match implemented architecture state.

## Intelligence source doctrine

ORTUS is required to remain model and source agnostic. Platform governance must remain invariant as model capabilities change.

This means:
- any source can be connected,
- no source can bypass DRK/PRAESIDIUM controls,
- and release acceptance depends on evidence-linked, replayable outputs.
