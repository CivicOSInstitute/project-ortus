# core/contracts — Canonical Schema Contracts

## Overview

`core/contracts` is the single source of truth for Ortus data-type definitions and validation rules. All pipeline components that produce or consume structured payloads must validate against these contracts before emitting or accepting data.

## Schema types

| Contract type | Schema file | Validator function |
|---|---|---|
| `GovernancePacket` | `schemas/governance_packet.schema.json` | `validate_governance_packet` |
| `GradingSummary` | `schemas/grading_summary.schema.json` | `validate_grading_summary` |
| `SimulationTrace` | `schemas/simulation_trace.schema.json` | `validate_simulation_trace` |
| `ValidationReceipts` | `schemas/validation_receipts.schema.json` | `validate_validation_receipts` |

## Quick usage

```python
from core.contracts import validate_governance_packet, ContractError

errors = validate_governance_packet(payload)
if errors:
    raise ContractError(errors)
```

Each validator returns a list of error strings. An empty list means the payload satisfies all contract rules.

## Contract rules summary

### GovernancePacket
- Required: `packet_id`, `run_id`, `generated_at_utc`, `controls`, `approvals`, `status`
- `packet_id` must match `gov-[a-z0-9-]+`
- `status` ∈ `{approved, conditional, rejected}`
- Each control: `result` ∈ `{pass, fail, waived}`
- Each approval: `decision` ∈ `{approve, deny, hold}`

### GradingSummary
- Required: `run_id`, `generated_at_utc`, `rubric_version`, `cohorts`, `totals`
- `mean_score` ∈ [0, 100]; `count` ≥ 0
- `grade_distribution` must contain all of `A`, `B`, `C`, `D`, `F` as non-negative integers
- `totals.overall_mean` ∈ [0, 100]; `totals.n` ≥ 0

### SimulationTrace
- Required: `run_id`, `generated_at_utc`, `scenario_set`, `traces`
- Each trace: `outcome` ∈ `{success, degraded, failure}`; `latency_ms` ≥ 0; `seed` must be integer

### ValidationReceipts
- Required: `run_id`, `generated_at_utc`, `receipts`
- Each receipt: `result` ∈ `{pass, fail}`; `checksum_sha256` must be a 64-char hex string

## Running validators

```bash
pytest tests/test_contracts.py -v
```

## Design notes

- Validators are pure Python (no external dependencies) for maximum portability.
- Each validator function is independent and stateless.
- `ContractError(errors)` is a `ValueError` subclass that captures the full error list for programmatic inspection.
