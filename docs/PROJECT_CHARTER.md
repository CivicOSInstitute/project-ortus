# Project Charter — O.R.T.U.S (NSF Public Repository)

## Mission
Deliver a production-grade, deterministic governance reasoning system that combines law-as-code compilation, synthetic citizen simulation, neuro-symbolic DRK execution, and PRAESIDIUM accountability in one verifiable architecture.

## Scope (current)
This repository is the public canonical implementation target and documentation surface for:
- Law-as-code compiler contracts and validation
- Synthetic citizen scenario generation and evidence emission
- DRK deterministic reasoning pipeline and replay parity
- PRAESIDIUM accountability architecture (trace/evidence/compliance/audit)
- Integration gate and immutable evidence ledger
- Operator runbooks, readiness artifacts, and release evidence

## Stakeholders
- Product owner (CivicOS Institute)
- Engineering maintainers
- Governance/review operators
- External technical reviewers (public-facing transparency lane)

## Success criteria
1. Full-stack architecture represented and coherent in code + docs
2. Deterministic replay and reason-code stability proven by tests
3. Deny-by-default integration boundary enforced
4. Audit/evidence outputs tamper-evident and cross-consistent
5. Tight gates green before release declarations

## Delivery workflow (operating model)
1. Build features/contracts in scoped lanes
2. Run strict gates (tests, declaration validator, preflight, platform checks)
3. Execute smoke and deterministic replay checks
4. Update proof artifacts and runbooks
5. Publish release evidence with tagged commits

## Non-negotiable constraints
- Determinism over convenience
- Recoverability over speed shortcuts
- No release without verifiable gate evidence
- Public docs must match implemented architecture state
