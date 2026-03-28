# A2 — DRK Deterministic Stage Pipeline (+ A3 Fail-Safe Controls)

**Status:** A2 Implemented (MVP) — A3 Stage 1 implemented (MVP)
**Stages:** 2–3 of N
**Date:** 2026-03-26

---

## Overview

The DRK Deterministic Stage Pipeline (`src/drk_pipeline.py`) implements the 6 ordered stages defined in the Ortus white paper's DRK Engine section. It accepts an artifact payload and a `review_id`, runs it through the fixed stage order, and emits a structured verdict with a full per-stage trace.

Stage A3 adds DRK fail-safe controls: non-acceptance defaults enforced when required governance context is absent.

---

## Stage Order

| # | Stage | Responsibility |
|---|-------|---------------|
| 1 | `ingress_canonicalization` | Normalize payload (sorted keys, stable JSON encoding), compute fingerprint |
| 2 | `contract_evaluation` | Validate artifact against `drk_verdict.schema.json` via Draft 2020-12 JSON Schema |
| 3 | `quality_evaluation` | Check for empty content, placeholder text, prohibited patterns |
| 4 | `policy_evaluation` | PII detection (SSN, email), data classification enforcement, retention TTL check |
| 5 | `provenance_synthesis` | Bind hash chain, pipeline version, generator commit SHA, environment hash |
| 6 | `verdict_emission` | Emit verdict dict (`accept`/`reject`/`needs_review`) with reason codes and severity |

---

## Verdict Determination (A2)

| Condition | Status |
|-----------|--------|
| Contract fails OR quality critical failure | `reject` |
| Quality major/minor findings | `needs_review` |
| All stages pass | `accept` |

---

## A3 — DRK Fail-Safe Controls (MVP)

Fail-safe controls enforce non-acceptance defaults when required governance context is absent. Both gates default to `False` (opt-in per A3 requirements).

### Gate 1: `require_policy_context` (GVN001)

When `require_policy_context=True`, the pipeline rejects before entering `policy_evaluation` if no `policy_context` was explicitly supplied:

```python
# FAIL → FailSafeRejection: GVN001
p = DRKPipeline(artifact=artifact, require_policy_context=True)
# policy_context not passed at all

# PASS → no fail-safe, policy_evaluation runs normally
p = DRKPipeline(artifact=artifact, require_policy_context=True, policy_context={})
# policy_context={} explicitly supplied

# PASS → no fail-safe
p = DRKPipeline(artifact=artifact, require_policy_context=False)
```

The distinction between "not supplied" (`None`) and "explicitly empty" (`{}`) is tracked with `_policy_context_supplied`. Only the former fires the gate.

### Gate 2: `require_evidence_refs` (GVN003)

When `require_evidence_refs=True`, the verdict stage appends `GVN003` and downgrades to `reject` if `reviewed_artifact_ref` is absent:

```python
# FAIL → verdict status=reject, reason_codes includes GVN003
p = DRKPipeline(artifact=artifact, require_evidence_refs=True)
# reviewed_artifact_ref not set → defaults to None

# PASS
p = DRKPipeline(artifact=artifact, require_evidence_refs=True, reviewed_artifact_ref="artifacts/doc-v2.json")
```

### Fail-Safe Reason Codes

| Code | Meaning | Gate |
|------|---------|------|
| `GVN001` | Governance context not supplied; `require_policy_context=True` | `require_policy_context` |
| `GVN003` | Artifact traceability ref absent; `require_evidence_refs=True` | `require_evidence_refs` |

### Explicit Fail-Safe Trace Entry

When `require_policy_context=True` fires, the `policy_evaluation` trace entry includes:

```python
{
  "stage": "policy_evaluation",
  "result": "blocking_violations",
  "fail_safe_rejected": True,
  "fail_safe_reason": "require_policy_context=True but policy_context is empty",
  "reason_codes": ["GVN001"],
  "review_id": "rev_abc123",
}
```

When `require_evidence_refs=True` fires, the `verdict_emission` outcome includes:

```python
{
  "fail_safe_codes": [
    {"code": "GVN003", "reason": "reviewed_artifact_ref not supplied; require_evidence_refs=True"}
  ]
}
```

And `run()` result includes `fail_safe_reasons` when any gate fires.

### Exceptions

| Exception | When raised |
|-----------|-------------|
| `FailSafeRejection` | `require_policy_context=True` and `policy_context` not supplied — raised before `policy_evaluation` |
| `PolicyViolation` | Blocking policy violation found in `policy_evaluation` (PII, classification, retention) |
| `PipelineStageError` | Unexpected stage failure |

---

## Determinism Contract

`DRKPipeline` is deterministic: equivalent `(artifact, review_id, emitted_at, policy_context, require_policy_context, require_evidence_refs)` → equivalent `(trace, verdict)`.

Key determinism guarantees:
- Canonical JSON uses `sort_keys=True` — key insertion order does not affect output
- `review_id` and `emitted_at` are embedded in the fingerprint input, making each review session unique while being reproducible when replayed with the same IDs
- No wall-clock time enters the trace (only the caller-supplied `emitted_at`)
- Policy checks are gated by explicit `enabled_policies` list — no implicit state
- Fail-safe gates are pure functions of the inputs (`require_policy_context`, `require_evidence_refs`, `policy_context`) — no side effects

---

## Usage

### Python API — Basic

```python
from drk_pipeline import DRKPipeline

pipeline = DRKPipeline(
    artifact={"title": "My Artifact", "body": "Content here."},
    review_id="rev_my_review_01",
    emitted_at="2026-03-26T12:00:00Z",
    policy_context={"required_classification": "internal", "retention_ttl_days": 365},
)
result = pipeline.run()
# result["verdict"] — final verdict dict
# result["trace"] — ordered list of per-stage outcomes
```

### Python API — A3 Fail-Safe (strict mode)

```python
from drk_pipeline import DRKPipeline

# Strict: require governance context and artifact traceability
pipeline = DRKPipeline(
    artifact=my_artifact,
    review_id="rev_strict_01",
    policy_context={"required_classification": "internal"},
    require_policy_context=True,
    require_evidence_refs=True,
    reviewed_artifact_ref="artifacts/my-doc-v2.json",
)
result = pipeline.run()
# result["verdict"] — reject if context or ref is absent
# result["fail_safe_reasons"] — present when any fail-safe gate fired
```

### Standalone Stage Functions

```python
from drk_pipeline import (
    stage_ingress_canonicalization,
    stage_contract_evaluation,
    stage_quality_evaluation,
    stage_policy_evaluation,
    stage_provenance_synthesis,
    stage_verdict_emission,
    FailSafeRejection,
    PolicyViolation,
)
```

### Skip Schema Check (for testing malformed input)

```python
pipeline = DRKPipeline(artifact=bad_artifact, skip_schema_check=True)
```

### Disable Specific Policies

```python
pipeline = DRKPipeline(
    artifact=my_artifact,
    enabled_policies=["retention"],  # skip PII and classification checks
)
```

---

## Run Tests

```bash
# A2+A3 pipeline tests only
python3 -m pytest tests/test_drk_pipeline.py -v

# Full Ortus test suite
python3 -m pytest tests/ -v
```

---

## Run Preflight

```bash
# Standard (staged files only)
python3 automation/nsf_preflight.py

# Strict (staged + working tree)
python3 automation/nsf_preflight.py --strict
```

---

## Schema Compatibility

The verdict object emitted by stage 6 conforms to `schemas/drk_verdict.schema.json`. Use `drk_validator.validate_verdict()` to validate the output:

```python
from drk_validator import validate_verdict

validated = validate_verdict(result["verdict"])
# {"valid": True, "verdict": ...}
```

---

## Artifacts Required

| File | Purpose |
|------|---------|
| `schemas/drk_verdict.schema.json` | Contract evaluation schema (loaded at runtime) |
| `artifacts/reason_code_taxonomy.json` | Reason code taxonomy (referenced by validator) |
| `src/drk_validator.py` | Verdict validation and reason code helpers (A1) |
| `src/drk_pipeline.py` | This module (A2+A3) |

---

## Limitations (MVP / Known Gaps)

1. **No external policy pack loading** — policies are hardcoded MVP patterns. Full implementation will load versioned signed policy packs.
2. **No KMS/key management** — provenance signatures are digest-only (SHA-256 chain), not asymmetrically signed.
3. **No replay service** — deterministic replay must be done manually by instantiating two `DRKPipeline` instances with identical parameters.
4. **No async/concurrent execution** — stages execute sequentially.
5. **PII detection is regex-based (MVP)** — does not replace a dedicated PII scanner.
6. **Retention TTL** uses a `_artifact_age_days` field injected at test time; production would compute from provenance timestamps.
7. **Quality evaluation** placeholder detection covers `[TODO ...]`, `Lorem ipsum`, `undefined`, `null` only.
8. **A3 fail-safe gates default to `False`** — opt-in for backward compatibility. Production deployments should set both to `True`.
9. **No signature requirement gate** — `require_signature` (digital signature on artifact) is not yet implemented. This is the remaining A3 gate.
10. **No governance approval workflow** — GVN001 signals missing governance approval but does not integrate with an approval system. Future work: bind `policy_context` to a signed approval token.
