# B2 — Rule Extraction and Codification Engine

**Stage:** 2 / MVP
**Status:** Implemented
**Date:** 2026-03-26

---

## Overview

B2 transforms normalized legal/policy source documents into executable rule artifacts. Each rule carries provenance links back to the specific source section(s) that produced it, enabling full audit trails from generated rule back to the legal text.

B2 builds on:
- **B1** (`src/legal_policy_normalizer.py`): normalizes raw legal text into `legal_policy_source.schema.json` contracts
- **A2/A3** (`src/drk_pipeline.py`): DRK stage pipeline with provenance synthesis

---

## Schema

**File:** `schemas/rule_artifact.schema.json`

| Field | Type | Description |
|-------|------|-------------|
| `rule_id` | `string` | Unique ID: `{source_id}.{section_id}.{rule_type}` |
| `rule_type` | `string` | Canonical type (e.g., `retention_rule`, `pii_handling_rule`) |
| `effect` | `enum` | One of: `mandatory`, `prohibited`, `conditional`, `informational` |
| `source_section` | `string` | Section ID from source document |
| `heading` | `string` | Section heading from source |
| `statement` | `string` | Extracted rule text (truncated to 500 chars) |
| `conditions` | `array` | Field+operator+value conditions extracted from text |
| `triggers` | `array` | Pure trigger conditions (no operator/value) |
| `citations` | `array` | Citation references found in rule text |
| `tags` | `array` | Domain tags inherited from source section |
| `provenance` | `object` | Provenance chain (see below) |
| `version` | `string` | Rule artifact version |
| `status` | `enum` | One of: `active`, `superseded`, `retired` |

### Provenance Block

Each rule carries a `provenance` object:

```json
{
  "source_id": "pol_retention_001",
  "section_ids": ["s2"],
  "raw_digest": "a1b2c3...",
  "normalizer_version": "1.0.0",
  "rule_compiler_version": "1.0.0",
  "compiled_at": "2026-03-26T13:00:00Z",
  "section_fingerprint": "e3b0c44298fc..."
}
```

This links the rule back to the original document's SHA-256 digest and the specific section fingerprint.

---

## Rule Type Taxonomy

Tags from the normalizer's section inference drive rule type selection:

| Tag | Rule Types Produced |
|-----|-------------------|
| `data_retention` | `retention_rule`, `disposal_rule` |
| `security` | `access_control_rule`, `encryption_rule` |
| `pii` | `pii_handling_rule`, `consent_rule` |
| `reporting` | `reporting_rule`, `disclosure_rule` |
| `breach` | `breach_response_rule`, `incident_rule` |
| `consent` | `consent_rule` |
| `jurisdiction` | `jurisdiction_rule` |
| `definitions` | `definition_rule` |
| *(none/unknown)* | `general_compliance_rule` |

---

## Effect Detection

| Pattern | Effect |
|---------|--------|
| `shall not`, `must not`, `prohibited` | `prohibited` |
| `if`, `when`, `upon`, `in the event of` | `conditional` |
| `should`, `may`, `recommended` | `informational` |
| `shall`, `must` | `mandatory` |
| *(none detected)* | `informational` |

---

## Condition Extraction (MVP)

The compiler extracts conditional logic using regex patterns:

| Pattern | Operator | Field |
|---------|----------|-------|
| `minimum of N days` | `gte` | `retention_days` |
| `for at least N days` | `gte` | `retention_days` |
| `maximum of N days` | `lte` | `retention_days` |
| `retain for N days` | `eq` | `retention_days` |
| `older than N days` | `gt` | `artifact_age_days` |
| `within N days` | `lte` | `artifact_age_days` |
| `upon expiration of...` | *(trigger)* | — |
| `in the event of a breach` | *(trigger)* | — |
| `if user is located in XX` | `eq` | `user_region` |
| `requires consent` | `eq` | `consent_required` |
| `must be encrypted` | *(trigger)* | — |

---

## Usage

### Python API

```python
from legal_policy_normalizer import normalize_source
from rule_compiler import compile_source, get_rule_provenance

# B1: Normalize the source
normalized = normalize_source(
    raw_text=open("policy.txt").read(),
    source_id="pol_retention_001",
    source_title="Data Retention Policy",
    source_type="policy",
    jurisdiction_country="US",
    schema_validate=True,
)

# B2: Compile rules
compilation = compile_source(normalized)

# Inspect rules
for rule in compilation["rules"]:
    print(f"Rule: {rule['rule_id']}")
    print(f"  Type: {rule['rule_type']}, Effect: {rule['effect']}")
    print(f"  Source: {rule['provenance']['source_id']} / {rule['source_section']}")
    print(f"  Raw digest: {rule['provenance']['raw_digest'][:16]}...")

# Get provenance chain for audit
prov = get_rule_provenance(rule)
# prov["section_fingerprint"] — fingerprint of this section at compile time
# prov["raw_digest"]         — SHA-256 of original document
```

### CLI

```bash
# Normalize then compile (two-step)
python -m src.legal_policy_normalizer \
    --raw docs/RETENTION_POLICY.md \
    --source-id ret_pol_001 \
    --title "Retention Policy" \
    --type policy --country US \
    --no-validate --out /tmp/normalized.json

python -m src.rule_compiler \
    --source /tmp/normalized.json \
    --out /tmp/rules.json

# Pretty-print rules
python -c "
import json, sys
sys.path.insert(0, 'src')
from rule_compiler import compile_source
import json
src = json.load(open('/tmp/normalized.json'))
result = compile_source(src)
print(json.dumps(result, indent=2))
"
```

---

## Run & Verify

```bash
# Run B2 tests
cd ortus
python -m pytest tests/test_rule_compiler.py -v

# Run all tests
python -m pytest tests/ -v

# Run preflight (NSF cleanliness gate)
python3 automation/nsf_preflight.py
python3 automation/nsf_preflight.py --strict  # include working tree
```

---

## Files

| File | Purpose |
|------|---------|
| `src/rule_compiler.py` | Rule extraction and codification engine |
| `schemas/rule_artifact.schema.json` | Rule artifact contract |
| `tests/test_rule_compiler.py` | B2 tests |
| `docs/B2_RULE_EXTRACTION_AND_CODIFICATION.md` | This document |

---

## Known Gaps (B2 MVP)

1. **Condition extraction is regex-based (MVP)** — limited to the patterns defined in `_CONDITION_PATTERNS`. Full NLP extraction is out of scope.
2. **Rule deduplication** — if two sections produce identical rules, both are emitted. A deduplication step would merge them.
3. **Rule conflict detection** — no cross-rule conflict resolution (e.g., a `prohibited` and `mandatory` rule on the same field).
4. **Rule version migration** — no mechanism for tracking rule updates when source documents change.
5. **No DRK pipeline integration** — rules are not yet fed through the DRK pipeline for policy evaluation.
6. **Citation disambiguation** — inline citation extraction may produce duplicates or miss jurisdiction-specific variants.
7. **Cross-section rules** — rules are always 1:1 with sections. Multi-section rules (common in legal drafting) are not yet aggregated.
8. **No rule priority/weighting** — rules have no ordering semantics; enforcement priority is undefined.
9. **Statement truncation at 500 chars** — very long rule statements are truncated; full text is in the normalized source.
10. **Schema validation is optional** — the CLI and `compile_source()` do not validate by default; schema validation must be requested explicitly.
