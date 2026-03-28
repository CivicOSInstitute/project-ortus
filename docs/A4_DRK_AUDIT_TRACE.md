# A4 — DRK Audit Trace Artifact

**Status:** A4 Implemented (MVP)
**Date:** 2026-03-26

---

## What

The DRK pipeline now emits a formal per-review audit trace artifact — a structured document containing all stage outcomes with reason codes, linked to `review_id` and the ingress canonical `digest`.

Produced by `emit_audit_trace()` in `src/audit_trace.py`.

---

## Artifact Shape

```json
{
  "review_id": "rev_abc123",
  "digest": "<sha256 of canonical ingress>",
  "trace_entries": [
    {
      "stage": "ingress_canonicalization",
      "review_id": "rev_abc123",
      "digest": "<shared digest>",
      "result": "pass",
      "reason_code": null,
      "reason_codes": [],
      "emitted_at": "2026-03-26T12:00:00Z",
      "_order": 0
    },
    { "...contract_evaluation..." },
    { "...quality_evaluation..." },
    { "...policy_evaluation..." },
    { "...provenance_synthesis..." },
    { "...verdict_emission..." }
  ],
  "verdict": { "review_id": "rev_abc123", "status": "accept", ... },
  "stages": ["ingress_canonicalization", "contract_evaluation", ...],
  "stage_count": 6,
  "fail_safe_reasons": [],
  "emitted_at": "2026-03-26T12:00:00Z",
  "audit_artifact_digest": "<sha256 of this artifact>"
}
```

Key properties:
- All `trace_entries` share the artifact's `review_id` and `digest` — linkage integrity is enforced by `validate_audit_trace_artifact()`.
- `audit_artifact_digest` is the SHA-256 of the canonical serialization of the artifact itself.
- `fail_safe_reasons` surfaces any A3 fail-safe codes (GVN001, GVN003) triggered during the review.

---

## Linkage Integrity

`validate_audit_trace_artifact()` checks:
1. All `trace_entries[].review_id == artifact.review_id`
2. All `trace_entries[].digest == artifact.digest`
3. Schema validation against `schemas/drk_audit_trace.schema.json`

---

## Usage

```python
from audit_trace import emit_audit_trace, validate_audit_trace_artifact

artifact = emit_audit_trace(
    artifact={"title": "My Doc", "body": "Content"},
    review_id="rev_my_review_01",
    policy_context={"required_classification": "internal"},
    reviewed_artifact_ref="artifacts/my-doc-v1.json",
    require_policy_context=False,
    require_evidence_refs=False,
)

# Validate linkage integrity
result = validate_audit_trace_artifact(artifact)
assert result["valid"] is True

# Verdict
print(artifact["verdict"]["status"])  # accept | reject | needs_review
print(artifact["verdict"]["reason_codes"])  # e.g. ["GVN003"]
```

---

## Run Tests

```bash
# A4 audit trace tests only
pytest tests/test_drk_audit_trace.py -v

# Full DRK suite (A2 + A3 + A4)
pytest tests/test_drk_pipeline.py tests/test_drk_audit_trace.py -v

# With coverage
pytest tests/test_drk_audit_trace.py -v --tb=short
```

---

## Run Preflight

```bash
python3 automation/nsf_preflight.py --strict
```

---

## Files Changed

| File | Change |
|------|--------|
| `src/audit_trace.py` | New — `emit_audit_trace()`, `_normalize_trace_entry()`, `validate_audit_trace_artifact()` |
| `schemas/drk_audit_trace.schema.json` | New — JSON Schema for the audit trace artifact |
| `tests/test_drk_audit_trace.py` | New — 37 tests covering structure, linkage, reason codes, fail-safe, policy violation, determinism, schema validation |
