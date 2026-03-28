# A1 — DRK Verdict Contract & Reason Code Taxonomy

**Stage:** 1 / MVP
**Status:** Implemented
**Date:** 2026-03-26

---

## What was added

### 1. Verdict Schema Contract
**File:** `schemas/drk_verdict.schema.json`

JSON Schema (Draft 2020-12) defining the DRK verdict contract. Required fields:

| Field | Type | Description |
|-------|------|-------------|
| `review_id` | string | Unique ID for the review pass (8–64 chars, alphanumeric + `_-`) |
| `status` | enum | One of: `accept`, `reject`, `needs_review` |
| `reason_codes` | string[] | Non-empty array; each code matches `^[A-Z][A-Z0-9]{2,6}$` |
| `emitted_at` | date-time | ISO-8601 UTC timestamp |

Optional fields: `severity`, `category`, `remediation_hint`, `evidence_refs`, `reviewed_artifact_ref`, `drk_version`.

### 2. Reason Code Taxonomy
**File:** `artifacts/reason_code_taxonomy.json`

Versioned machine-readable taxonomy (`taxonomy_version: "1.0.0"`) with 16 reason codes across 6 categories:

| Code prefix | Category | Example codes |
|-------------|----------|---------------|
| SCH | schema_violation | SCH001 (schema fail), SCH002 (missing field), SCH003 (version mismatch) |
| POL | policy_violation | POL001 (data class), POL002 (retention), POL003 (PII) |
| PRV | provenance_gap | PRV001 (missing chain), PRV002 (bad signature), PRV003 (pipeline version mismatch) |
| QLT | content_quality | QLT001 (threshold), QLT002 (prohibited content) |
| GVN | governance | GVN001 (missing approval), GVN002 (cleanliness gate fail), GVN003 (compliance matrix) |
| UNK | unknown | UNK001 (internal DRK error) |

Each code has: `code`, `description`, `severity`, `category`, `remediation`.

### 3. Validation Module
**File:** `src/drk_validator.py`

```python
from drk_validator import (
    validate_verdict,       # full schema + taxonomy check
    load_taxonomy,          # load taxonomy from JSON
    validate_reason_codes,  # check codes against taxonomy
    derive_severity,        # highest severity across codes
    derive_category,        # category of primary code
    ReasonCodeNotFound,
    VerdictValidationError,
)
```

**Usage:**
```python
from drk_validator import validate_verdict, load_taxonomy

taxonomy = load_taxonomy()          # loads bundled taxonomy
verdict = {
    "review_id": "rev_abc123",
    "status": "accept",
    "reason_codes": ["SCH001"],
    "emitted_at": "2026-03-26T12:00:00Z",
}
result = validate_verdict(verdict)  # raises on invalid
```

### 4. Tests
**File:** `tests/test_drk_validator.py`

Run with:
```
pytest tests/test_drk_validator.py -v
```

Tests cover:
- Schema file existence and structure
- Taxonomy loading and field completeness
- Severity/category derivation
- Valid verdict acceptance (accept, reject, needs_review)
- Rejection of missing required fields
- Rejection of invalid status values
- Rejection of unknown reason codes
- Rejection of empty reason code arrays
- Rejection of non-matching code patterns
- Rejection of additional properties
- `skip_reason_code_check` option

---

## Verification commands

```bash
# 1. Verify schema is valid JSON
python3 -c "import json; json.load(open('schemas/drk_verdict.schema.json'))"

# 2. Verify taxonomy is valid JSON
python3 -c "import json; json.load(open('artifacts/reason_code_taxonomy.json'))"

# 3. Run all tests
pytest tests/test_drk_validator.py -v

# 4. Smoke-test the validator module directly
python3 -c "
import sys; sys.path.insert(0, 'src')
from drk_validator import validate_verdict, load_taxonomy
taxonomy = load_taxonomy()
verdict = {'review_id': 'rev_test001', 'status': 'accept', 'reason_codes': ['SCH001'], 'emitted_at': '2026-03-26T12:00:00Z'}
result = validate_verdict(verdict)
print('OK:', result)
"
```

---

## Files changed / added

| File | Change |
|------|--------|
| `schemas/drk_verdict.schema.json` | added |
| `artifacts/reason_code_taxonomy.json` | added |
| `src/drk_validator.py` | added |
| `tests/test_drk_validator.py` | added |
| `docs/A1_DRK_VERDICT_AND_REASON_CODES.md` | added |

---

## Known gaps

1. **No DRK engine**: This stage defines the contract and validation only. The actual DRK engine that emits verdicts (accept/reject/needs_review) is not yet implemented.
2. **No provenance integration**: Verdict objects reference `reviewed_artifact_ref` but no pipeline-stage binding exists yet.
3. **No signing**: Verdict signing (mentioned in WHITEPAPER.md) is not implemented.
4. **No CI gate**: The verdict contract is not yet wired into any pre-merge or artifact-integration gate.
5. **Taxonomy is static**: No programmatic taxonomy update mechanism; changes require manual JSON edit + version bump.
6. **jsonschema is a runtime dependency**: Currently a soft import; an `ImportError` is raised if not installed.
7. **No back-compat story for schema evolution**: Future breaking changes to the verdict schema need a migration/conpatibility policy.
