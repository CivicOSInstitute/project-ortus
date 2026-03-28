# Legal / Policy Source Ingestion Contract (B1)

**Stage 1 — MVP**

## Overview

This document describes the ingestion contract and normalizer for legal and policy text sources. It is scoped strictly to B1: defining the source schema, providing a normalization parser, and testing the pipeline.

## Schema

**File:** `schemas/legal_policy_source.schema.json`

The schema defines the canonical form for a normalized legal/policy source. Key fields:

| Field | Type | Description |
|---|---|---|
| `source_id` | `string` | Unique identifier, 8–64 chars, alphanumeric + `_-` |
| `source_title` | `string` | Human-readable document title |
| `source_type` | `enum` | One of: `statute`, `regulation`, `policy`, `contract`, `case_law`, `standard`, `guidance`, `other` |
| `jurisdiction.country` | `string` | ISO 3166-1 alpha-2 code (e.g., `US`, `GB`, `EU`) |
| `jurisdiction.region` | `string` | Sub-national region or `federal` |
| `jurisdiction.cross_border` | `boolean` | Whether source spans multiple jurisdictions |
| `effective_date` | `string` | ISO date from which the source is effective |
| `sections[]` | `array` | One or more document sections |
| `sections[].section_id` | `string` | Identifier as it appears in source (e.g., `§ 1234`, `Article 5`) |
| `sections[].heading` | `string` | Section heading or title |
| `sections[].text` | `string` | Full body text of the section |
| `sections[].citations[]` | `array` | Citations referenced within this section |
| `sections[].tags[]` | `string` | Domain tags inferred from heading/text (e.g., `pii`, `data_retention`) |
| `citations[]` | `array` | Top-level document citations |
| `ingested_at` | `string` | ISO datetime of ingestion |
| `normalizer_version` | `string` | Version of normalizer that produced this contract |
| `raw_digest` | `string` | SHA-256 hex digest of the raw source text |

### Citation Object

```json
{
  "type": "statute",          // statute | regulation | rule | case | standard | contract | other
  "reference": "42 U.S.C. 1981",
  "jurisdiction_hint": "US",   // optional, derived from citation text
  "cited_in": ["s1", "s2"]    // section IDs that reference this citation
}
```

## Normalizer

**File:** `src/legal_policy_normalizer.py`

### What It Does

1. **Section splitting** — Detects `§ N`, `§ N. Title`, `Article N`, `Section N` headings and splits text into sections. Falls back to paragraph-mode split when fewer than two headings are found.
2. **Citation extraction** — Extracts inline citations (U.S.C., C.F.R., GDPR, case citations, section symbols) from section body text and document-level preamble.
3. **Citation normalization** — Canonicalizes references (e.g., `U S C` → `U.S.C.`; `§1234` → `§ 1234`).
4. **Country code inference** — Derives jurisdiction hints from citation text.
5. **Tag inference** — Infers domain tags (`pii`, `data_retention`, `security`, `reporting`, etc.) from section heading and body text.
6. **SHA-256 digest** — Computes digest of raw source text for tamper detection.
7. **Schema validation** — Optionally validates the output against `legal_policy_source.schema.json` (requires `jsonschema`).

### Usage

**Python API:**
```python
from legal_policy_normalizer import normalize_source

result = normalize_source(
    raw_text=open("policy.txt").read(),
    source_id="pol_retention_001",
    source_title="Data Retention Policy",
    source_type="policy",
    jurisdiction_country="US",
    jurisdiction_region="federal",
    effective_date="2025-01-01",
    schema_validate=True,
    schema_path="schemas/legal_policy_source.schema.json",
)
```

**CLI:**
```bash
python -m src.legal_policy_normalizer \
    --raw docs/data_retention_policy.txt \
    --source-id pol_retention_001 \
    --title "Data Retention Policy" \
    --type policy \
    --country US \
    --region federal \
    --effective 2025-01-01 \
    --out normalized_output.json
```

## Run & Verify

```bash
# Run tests
cd ortus
python -m pytest tests/test_legal_policy_normalizer.py -v

# Run full test suite
python -m pytest tests/ -v

# Run preflight
python automation/nsf_preflight.py

# Normalize a sample document
python -m src.legal_policy_normalizer \
    --raw docs/RETENTION_POLICY.md \
    --source-id ret_pol_001 \
    --title "Retention Policy" \
    --type policy \
    --country US \
    --region federal \
    --no-validate
```

## Verified Behavior

- Section headings (`§ N`, `§ N. Title`, `Article N`, `Section N`) are correctly split from body text
- Inline legal citations (U.S.C., C.F.R., GDPR, section symbols) are extracted from section body
- Jurisdiction hints are derived from citation text (US, EU, etc.)
- SHA-256 raw digest is computed correctly
- Country codes are uppercased, region normalized to `federal` or state code
- `cross_border` flag preserved when set
- Tag inference covers: `pii`, `data_retention`, `security`, `reporting`, `breach`, `consent`, `jurisdiction`, `definitions`
- Schema validation fails on invalid `source_type` and malformed data

## Known Gaps (B1 Scope)

- Heading line citations (e.g., `42 U.S.C. § 1981` in a heading) are not yet extracted from the heading itself; they appear only in section body text when the heading text leaks into body
- OCR noise and malformed headings are not handled
- Cross-jurisdiction citation disambiguation is not yet implemented
- No support for footnote citations or margin citations
- Jurisdiction hints are inferred heuristics, not authoritative
- The `cited_in` field on citations refers to section IDs; authoritative section-level annotation requires document structure knowledge
