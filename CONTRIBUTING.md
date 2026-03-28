# Contributing to Project Ortus

## Principles
- Ship daily, but only with documented quality checks.
- Keep each artifact scoped, reviewable, and testable.
- Favor explicit contracts (schemas/interfaces) over implicit behavior.

## Workflow
1. Create/update artifacts in the correct day folder or domain directory.
2. Ensure related docs and schemas remain in sync.
3. Run tests/lint relevant to changed scope.
4. Commit with a structured message via automation script.

## Branch/Commit Conventions
- Branch naming: `day-<NN>/<theme>`
- Commit format:
  - `day-<NN>: <artifact or milestone> [phase:<phase>]`

## Pull Request Checklist
- [ ] Day objective clearly satisfied
- [ ] Artifacts mapped to roadmap
- [ ] Definition of Done checklist met
- [ ] Security/privacy impact reviewed
- [ ] Tests or validation evidence included
