# Ortus Governance Model Codification (O1.2)

## Decision Rights

| Decision Domain | Primary Owner | Required Secondary Approval | Notes |
|---|---|---|---|
| Contract/schema changes (`schemas/`, `core/contracts/`) | Engineering Maintainer | Governance Maintainer | Breaking changes require migration notes |
| Governance packet semantics | Governance Maintainer | Engineering Maintainer | Must remain machine-parseable |
| CI/release gate policy changes | Engineering Maintainer | Governance Maintainer | Any gate relaxation requires risk memo |
| Security control changes | Security Maintainer | Governance Maintainer | Update `SECURITY.md` if process changes |
| Emergency hotfix promotion | Incident Commander | Governance Maintainer | Post-incident review due next business day |

## Risk Controls

1. Deterministic validation required before merge.
2. Provenance required: `run_id`, UTC timestamps, lane attribution.
3. Integrity required: manifest file count + SHA-256 checksums.
4. Dual-role approval required for governance-impacting changes.
5. Author cannot satisfy both required approvals.
6. Evidence must include reproducible commands and output summary.
7. Drift (schema/policy) requires explicit compatibility or migration note.

## Release Gates

### Gate 1: Contract Integrity
- Required: passing contract/schema validation in CI.
- Blockers: contract regressions, unreviewed schema edits.

### Gate 2: Governance Evidence Completeness
- Required: same-day evidence file under `evidence/YYYY-MM-DD.md`.
- Blockers: missing changed-files list, verification, or risks.

### Gate 3: Approval Policy
- Required: one engineering + one governance approval.
- Blockers: single-person dual approval.

### Gate 4: Security + Rollback Readiness
- Required: no unresolved high-severity scoped findings; rollback target documented.
- Blockers: missing rollback reference.

## Policy Enforcement Hooks

1. Branch protection: require CI checks and required reviews.
2. CODEOWNERS coverage for governed paths (`schemas/`, `core/contracts/`, workflows, governance docs).
3. CI guard: reject governed-path PRs missing same-day evidence update.
4. PR template fields: decision domain, risk class, rollback target, evidence path.
5. Release workflow guard: block release unless all gates pass.

## Controlled Exceptions

Exceptions must include owner, scope, UTC expiry, mitigation, and governance approver. Expired exceptions are invalid and block promotion.
