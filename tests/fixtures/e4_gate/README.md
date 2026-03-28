# E4 Gate Smoke Fixtures

Deterministic JSON inputs for `e4_gate.py` smoke testing.

All fixtures use:
- `review_id` prefixed with `k4_` and a zero-padded scenario index
- Timestamps pinned to `2026-03-27T00:00:00Z`
- Zero-padding for deterministic ordering

## Fixture Index

| File | Scenario | Gate Outcome | Reason Codes |
|------|----------|-------------|--------------|
| `verdict_accept_clean.json` | `status=accept`, empty codes | PASS (exit 0) | — |
| `verdict_accept_with_codes.json` | `status=accept`, `UNK001` | PASS (exit 0) | `UNK001` |
| `verdict_reject_pol003.json` | `status=reject`, `POL003` | BLOCK (exit 1) | `POL003` |
| `verdict_needs_review_gvn002.json` | `status=needs_review`, `GVN002` | BLOCK (exit 1) | `GVN002` |
| `verdict_needs_review_qlt001.json` | `status=needs_review`, `QLT001` | PASS (exit 0, informational) | `QLT001` |
| `verdict_accept_invalid_status.json` | `status=UNKNOWN` | BLOCK (exit 1) | `SCH001` |
| `artifact_clean.json` | Valid artifact, no PII | **BLOCK** (SCH001) | `SCH001` *(pre-fix)* / PASS *(post-fix)* |
| `artifact_pii_notes.json` | Artifact with SSN+email in `notes` | **BLOCK** (SCH001) | `SCH001` *(pre-fix)* / `POL003` *(post-fix)* |
| `artifact_pol001_classification.json` | Artifact with `classification=restricted` | BLOCK (exit 1) | `POL001` |
| `artifact_pol002_retention.json` | Artifact with `_artifact_age_days=730` | BLOCK (exit 1) | `POL002` |

### Artifact Pipeline Path — Policy-Stage Assertions

The last three artifact fixtures (`artifact_clean.json`, `artifact_pii_notes.json`,
`artifact_pol001_classification.json`, `artifact_pol002_retention.json`) exercise
the artifact subcommand pipeline path.

**Pre-schema-routing-fix behavior:** All artifact fixtures block at `SCH001`
because `stage_contract_evaluation` applies `drk_verdict.schema.json` to
artifacts instead of `artifact.schema.json`.

**Post-schema-routing-fix behavior (deterministic policy-stage assertions):**

| Fixture | Policy Stage | Reason Codes |
|---------|-------------|-------------|
| `artifact_clean.json` | Pass | — (accept verdict) |
| `artifact_pii_notes.json` | `POL003` (PII detected: SSN pattern, email) | `POL003` |
| `artifact_pol001_classification.json` | `POL001` (classification=restricted blocked) | `POL001` |
| `artifact_pol002_retention.json` | `POL002` (TTL exceeded: 730 > 365 days) | `POL002` |

The `TestPolicyStageReasonCodes` test class in `test_e4_gate_smoke.py`
provides deterministic assertions for these policy-stage reason codes.
When the schema-routing fix is applied to `contract_evaluation`, the
pipeline will route artifacts to `artifact.schema.json` (passing contract)
and reach `policy_evaluation` with the documented reason codes.

## Usage

```bash
# Run smoke against a specific fixture
python3 scripts/e4_gate.py --json-output verdict "$(cat tests/fixtures/e4_gate/verdict_accept_clean.json)"

# Smoke runner (all fixtures)
python3 automation/e4_gate_smoke.py --ci
```
