# C1 Stage 1 — Synthetic Citizen Profile Schema

## Overview

Defines a versioned JSON Schema contract for synthetic citizen profile records used in civic tech governance testing and DRK evaluation. All profiles **must** be explicitly marked `synthetic: true`; no real PII.

## Schema

**File:** `schemas/citizen_profile.schema.json`  
**$id:** `https://ortus.local/schemas/citizen_profile.schema.json`  
**Version:** `1.0.0`  
**Draft:** JSON Schema Draft 2020-12

## Attributes

| Field | Type | Required | Notes |
|---|---|---|---|
| `profile_id` | string (UUID v4) | Yes | Format: `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx` |
| `schema_version` | string (semver) | Yes | e.g. `1.0.0` |
| `synthetic` | boolean | Yes | **Must be `true`** — enforced as `const` |
| `created_at` | string (date-time) | Yes | ISO-8601 |
| `updated_at` | string (date-time) | No | ISO-8601 |
| `profile_name` | object | No | given, family, middle[], suffix |
| `demographics` | object | No | dob, age_group, gender, nationality, language, occupation |
| `contact` | object | No | email, phone, address |
| `government_ids` | object | No | national_id (masked) |
| `edge_attributes` | object | No | Household/graph relationships |
| `tags` | string[] | No | Classification tags |
| `status` | enum | No | active\|inactive\|archived\|redacted |

### Edge Attributes

Graph edge attributes modelling relationships:

| Field | Type | Notes |
|---|---|---|
| `household_id` | UUID | Household unit |
| `relationship_to_head` | enum | head\|spouse\|child\|parent\|sibling\|other_dependent\|non_related |
| `linked_profile_ids` | UUID[] | Related individual profiles |
| `enrollment_ids` | string[] | Program/enrollment associations |
| `jurisdiction_codes` | string[] | ISO 3166-2 codes (e.g. `US-CA`, `GB-ENG`) |

### Government IDs

- `national_id` object with `id_type`, `value`, `masked` boolean
- `id_type` enum: `ssn`, `nin`, `drivers_license`, `passport`, `voter_id`, `other`
- `value` must be full or partially masked (last 4 shown)

## Validator

**File:** `src/citizen_profile_validator.py`

```python
from citizen_profile_validator import (
    validate_profile,
    validate_synthetic_strict,
    is_synthetic,
    ProfileValidationError,
    SyntheticFlagError,
)

result = validate_profile(profile_dict)
# => {"valid": True, "profile": <profile>}
```

`validate_profile(profile, strict_synthetic=True)`:
- Runs JSON Schema Draft 2020-12 validation (with format enforcement for `date-time` and `date`)
- Enforces `synthetic: true` (raises `SyntheticFlagError` if absent or false)
- Raises `ProfileValidationError` on schema violations

## Run / Verify

```bash
# Run C1 tests only
cd ortus
python3 -m pytest tests/test_citizen_profile_validator.py -v

# Run full ortus test suite
python3 -m pytest tests/ -v

# NSF preflight (blocks runtime artifacts from entering repo)
python3 automation/nsf_preflight.py --strict
```

## Scope Boundaries (C1 Stage 1)

**In scope:**
- Schema definition (attributes, constraints, edge attributes)
- Validator module with synthetic flag enforcement
- Tests for schema validity and contract behavior

**Out of scope (deferred to later stages):**
- Profile generation / synthesis utilities
- Storage and retrieval
- Integration with DRK pipeline
- Migration tooling between schema versions
