# B3 — Compiler Validation Harness

**Stage:** 3 / MVP
**Status:** Implemented
**Date:** 2026-03-26

Validates that the B2 Rule Compiler (`src/rule_compiler.py`) produces correct, deterministic, and schema-compliant outputs for known inputs before pipeline use.

---

## Architecture

```
tests/test_b3_validation_harness.py   ← 68 test cases
automation/b3_validate.py              ← CLI entry point
```

**Test classes:**

| Class | What it tests |
|-------|---------------|
| `TestB3GoldenSet` | 8 known-input cases with assertions on rule_type, effect, conditions, triggers, citations |
| `TestB3SchemaCompliance` | All compiled rules from golden set validate against `rule_artifact.schema.json` using a single shared validator |
| `TestB3Provenance` | Every compiled rule carries complete provenance (source_id, raw_digest, normalizer_version, rule_compiler_version, compiled_at, section_fingerprint) |
| `TestB3Determinism` | Canonical full-result comparisons verify identical input → identical outputs after stripping volatile timestamps/IDs; plus 10-run stress test |
| `TestB3EdgeCases` | Empty sections list, whitespace-only section skip, unknown tag defaults to general_compliance_rule |

---

## Golden-Set Cases

| # | Description | Key assertions |
|---|-------------|---------------|
| 1 | Retention: minimum 180 days | `retention_rule`, mandatory, `gte` 180 |
| 2 | Breach notification: `shall notify` | `breach_response_rule`, mandatory, breach trigger |
| 3 | PII consent: `shall not...without consent` | `pii_handling_rule`, prohibited |
| 4 | Encryption mandate | `encryption_rule`, mandatory |
| 5 | Jurisdiction: `if user in CA` | `jurisdiction_rule`, conditional, `user_region=CA` |
| 6 | 42 U.S.C. § 1981 statute | `jurisdiction_rule`, mandatory, citation present |
| 7 | Must not disclose | `access_control_rule`, prohibited |
| 8 | Older-than 90 days disposal | `disposal_rule`, `gt` 90 on `artifact_age_days` |

---

## Running

```bash
# Run harness tests
cd ortus
python3 -m pytest tests/test_b3_validation_harness.py -v

# Via automation script
python3 automation/b3_validate.py

# Show test list without running
python3 automation/b3_validate.py --harness-only

# Run a specific test
python3 automation/b3_validate.py -t "determinism"

# Strict preflight check (run before any commit)
python3 automation/nsf_preflight.py --strict
```

---

## Expected Output

```
============================== 68 passed in 0.07s ==============================
[b3_validate] RESULT: ALL TESTS PASSED
[preflight] PASS
```

---

## B2 Compiler Inputs & Outputs

**Input schema:** `schemas/legal_policy_source.schema.json`
**Output schema:** `schemas/rule_artifact.schema.json`

The compiler is a pure function:
```
compile_source(normalized_source, rule_compiler_version="1.0.0") → CompilationResult
```

Equivalent inputs always produce identical compilation results after canonicalization. The harness strips volatile `compilation_id` and `compiled_at` fields before comparing whole-result equality, so determinism checks cover rule ordering, conditions, triggers, citations, provenance fingerprints, and summary counts in one assertion.

---

## Known Gaps (B3 Stage 1)

- **Effect detection false positives:** The regex `must not` matches "must notify" (substring overlap), incorrectly flagging mandatory obligations as `prohibited`. Pattern ordering or word-boundary anchors would fix this.
- **Condition deduplication:** When a section has multiple tags (e.g., `["pii", "consent"]`), the `seen_fields` dedup within `extract_conditions` suppresses subsequent rules from the same section from seeing already-matched field conditions. This means `consent_rule` in a multi-tag section may not carry the `consent_required` condition even when it was extracted.
- **Citation value normalization:** Captured regex groups like `"requires explicit consent"` become string condition values instead of a boolean `true`. Should normalize to `true` or coerce to boolean.
- **Effect ordering:** The `detect_effect` function checks `prohibited` before `conditional` — correct ordering — but the underlying regex patterns generate false positives (e.g., "must notify" → "must not").
- **Tag-to-rule-type expansion:** `_TAG_TO_RULE_TYPE["data_retention"]` returns both `retention_rule` and `disposal_rule`; no mechanism to prefer one over the other based on section content.
- **Cross-source provenance:** Provenance only links within a single source document. No cross-document rule provenance (e.g., when a rule is derived from multiple sources).

These are MVP limitations. Stage 2 would address effect detection ordering, condition per-rule tracking, and citation normalization.
