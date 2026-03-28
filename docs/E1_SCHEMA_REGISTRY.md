# Schema Registry — E1 Stage 1 + H19 Cross-Schema Ref Validation

> **Scope:** E1 Stage 1 — Schema Registry with versioned contract registration, compatibility checks, breaking-change detection, and H19 cross-schema `$ref` validation.

## Overview

The Ortus Schema Registry provides a single source of truth for all artifact schemas. It tracks versions, validates artifacts, and enforces compatibility rules so that schema evolution doesn't silently break consumers.

## What was built

- `src/schema_registry.py` — SchemaRegistry class + CLI
- `schemas/meta/schema_manifest.json` — auto-generated registry manifest
- 6 schemas patched to add missing `version` fields (1.0.0 baseline)
- H19: cross-schema `$ref` validation in preflight and `--check-refs` CLI command

## Schema Registry API

```python
from schema_registry import SchemaRegistry

registry = SchemaRegistry(repo_root=".")
registry.load_all()

# List all registered schemas
for entry in registry.list_entries():
    print(entry.id, entry.version, entry.lane)

# Check compatibility between two versions
result = registry.check_compatibility(
    "https://ortus.local/schemas/citizen_profile.schema.json",
    "1.0.0",
    "1.1.0",
)
print(result.compatible, result.breaking_changes, result.summary)

# Validate an artifact against a registered schema
valid, errors = registry.validate_artifact(schema_id, artifact_dict)

# Pre-flight: ensure all schemas have valid semver and valid $refs
ok, issues = registry.preflight_check()

# H19: check all $ref values across schemas (also included in preflight)
issues = registry.check_refs()

# Write/update schema_manifest.json
registry.write_manifest()
```

## Breaking-Change Detection Rules

The registry detects these breaking patterns when comparing schema versions:

| Code | Description |
|------|-------------|
| `required_field_removed` | Field in `required` was removed |
| `type_tightened` | Field `type` made more restrictive |
| `enum_value_removed` | Value removed from `enum` array |
| `pattern_restricted` | `pattern` regex made stricter |
| `min_length_increased` | `minLength` increased |
| `max_length_decreased` | `maxLength` decreased |
| `minimum_increased` | `minimum` increased |
| `maximum_decreased` | `maximum` decreased |
| `const_changed` | `const` value changed |
| `format_changed` | `format` string changed |
| `array_min_items_increased` | `minItems` increased |
| `array_max_items_decreased` | `maxItems` decreased |
| `object_property_removed` | Property removed from `properties` |
| `object_property_type_changed` | Property type changed |

**Compatibility policy:**
- Major version bump → breaking changes permitted
- Minor/patch bump → must be backward-compatible (no breaking changes)
- Pre-flight requires all schemas to have valid semver (`MAJOR.MINOR.PATCH`)

## H16 — $id Collision Detection

The registry enforces that every schema file has a unique `$id`. When two files declare the same `$id`, the registry raises `SchemaCollisionError` with an actionable message that names both conflicting files and the duplicate `$id`.

**Behavior:**
- `load_all()` raises immediately on the second collision (files processed in glob order)
- `preflight_check()` surfaces all recorded collisions in its issue list
- CLI exits with code 1 and prints the full error message

**Example error:**
```
ERROR: Schema ID collision detected: '$id' 'https://ortus.local/schemas/citizen_profile.schema.json' is declared by both
  first file:  schemas/citizen_profile.schema.json
  second file: schemas/citizen_profile_v2.schema.json
Each schema must have a unique $id. Rename one or assign a different $id.
```

**Resolution:** Assign a different `$id` to one of the schemas (e.g. `https://ortus.local/schemas/citizen_profile_v2.schema.json`) or remove the duplicate file.

## CLI

```bash
# List all registered schemas
python3 src/schema_registry.py --list

# Check compatibility
python3 src/schema_registry.py \
  --check https://ortus.local/schemas/citizen_profile.schema.json \
  --old 1.0.0 --new 1.1.0

# Run pre-flight checks (includes $ref validation)
python3 src/schema_registry.py --preflight

# Validate all $ref values across schemas (H19)
python3 src/schema_registry.py --check-refs

# Generate/update schema_manifest.json
python3 src/schema_registry.py --manifest
```

## Run / Verify

```bash
# Schema registry tests (including H19 ref validation tests)
pytest tests/test_schema_registry.py -v

# All tests
pytest tests/ -v

# H19: validate all $ref values across schemas
python3 src/schema_registry.py --check-refs

# NSF preflight gate
python3 automation/nsf_preflight.py --strict
```

## Schema Manifest

Generated at `schemas/meta/schema_manifest.json`. Contains:
- `schema_id` — canonical `$id` URI
- `version` — semver string
- `file_hash` — SHA256 (16-char prefix) of schema file content
- `lane` — inferred artifact lane (C1, A1, etc.)
- `generated_at` — ISO-8601 timestamp

## Known Gaps (E1 scope)

- **No historical schema snapshots**: `_detect_breaking_changes` applies structural risk rules to the current schema rather than diffing against a stored previous version. A full implementation would store each version's JSON and diff the actual schemas.
- **No migration path guidance**: the registry reports breaking changes but doesn't generate migration steps.
- **Lane inference is name-based only**: explicit lane binding in `schema_manifest.json` not yet wired into pipeline.
- **H16 (duplicate $id) — CLOSED**: `SchemaCollisionError` is raised deterministically on duplicate `$id` declarations; preflight surfaces all recorded collisions; CLI exits 1.
- **H19 (cross-schema $ref) — CLOSED**: `check_refs()` validates all `$ref` values during preflight; `#/...` local refs checked against `$defs`, absolute `https://ortus.local/...` refs checked against registered schema `$id`s; `SchemaRefError` raised on failure; `--check-refs` CLI exits 1 with actionable messages.
