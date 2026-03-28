# B4 — Compiler-to-DRK Bridge

**Stage:** 4 / MVP
**Status:** Implemented
**Date:** 2026-03-26

---

## What

The B4 bridge (`src/compiler_to_drk_bridge.py`) feeds compiled rules from `rule_compiler.compile_source` into the DRK policy evaluation pipeline (`DRKPipeline` / `emit_audit_trace`), producing per-rule governance verdicts and a consolidated bridge audit summary.

```
Normalized source  →  B2 Rule Compiler  →  Compilation Result (rules[])
                                               ↓
                                    B4 Compiler-to-DRK Bridge
                                               ↓
                              Per-rule DRK verdict (accept / reject / needs_review)
```

---

## Architecture

```
src/compiler_to_drk_bridge.py     ← bridge implementation
tests/test_b4_bridge.py           ← bridge integration + determinism tests
src/rule_compiler.py              ← upstream: B2 compiler
src/drk_pipeline.py               ← downstream: DRK pipeline
src/audit_trace.py                ← downstream: audit trace emission
```

---

## Key Functions

| Function | Responsibility |
|----------|---------------|
| `evaluate_compiled_rules(compilation, ...)` | Main entry point; feeds all rules through DRK, returns structured bridge result |
| `_classify_rule_ambiguity(rule)` | Detects invalid/ambiguous compiler outputs, returns codes |
| `_build_rule_artifact(rule)` | Converts a rule artifact into a DRK-compatible artifact dict |
| `filter_rules_by_verdict(result, status)` | Filter rule_verdicts by verdict status |
| `bridge_audit_summary(result)` | Human-readable summary string |

---

## Verdict Mapping

| Compiler Output Condition | DRK Verdict |
|---------------------------|-------------|
| Valid rule (complete provenance, non-empty statement, non-informational effect) | `accept` |
| `INV001` — empty statement | `reject` |
| `INV002` — placeholder text in statement | `reject` |
| `INV003` — missing source_id | `reject` |
| `INV004` — missing/unknown raw_digest | `reject` |
| `INV005` — missing section_fingerprint | `reject` |
| `AMB001` — effect=informational (no obligation) | `needs_review` |
| `AMB002` — no domain tags | `needs_review` |
| `enforce_citations=True` + 0 citations | `needs_review` |

---

## Ambiguity Codes

| Code | Meaning | Disposition |
|------|---------|-------------|
| `INV001` | Empty statement | `reject` |
| `INV002` | Placeholder statement text | `reject` |
| `INV003` | Missing source_id in provenance | `reject` |
| `INV004` | Missing raw_digest | `reject` |
| `INV005` | Missing section_fingerprint | `reject` |
| `AMB001` | Effect=informational (ambiguous intent) | `needs_review` |
| `AMB002` | No domain tags (over-generalized) | `needs_review` |
| `AMB003` | Citation enforcement enabled and rule has zero citations | `needs_review` |

---

## Running

```bash
# Run bridge tests
cd ortus
python3 -m pytest tests/test_b4_bridge.py -v

# Preflight (strict)
python3 automation/nsf_preflight.py --strict
```

---

## Expected Output

```
============================== 30 passed in 0.xx s ==============================
[b4_bridge] RESULT: ALL TESTS PASSED
[preflight] PASS
```

---

## Usage Example

```python
from rule_compiler import compile_source
from compiler_to_drk_bridge import evaluate_compiled_rules, bridge_audit_summary, filter_rules_by_verdict

# Compile normalized source to rules
compilation = compile_source(normalized_source)

# Feed through bridge
bridge_result = evaluate_compiled_rules(
    compilation,
    policy_context={"required_classification": "internal"},
    require_policy_context=False,
    require_evidence_refs=True,
    enforce_citations=False,
)

# Audit summary
print(bridge_audit_summary(bridge_result))
# [B4 Bridge] compilation_id=cmp_xxx | rules: 2 total
# [B4] verdicts: 1 accept, 1 needs_review, 0 reject

# Filter by status
rejected = filter_rules_by_verdict(bridge_result, "reject")
needs_review = filter_rules_by_verdict(bridge_result, "needs_review")
```

---

## Determinism Contract

`evaluate_compiled_rules` is deterministic: equivalent `(compilation, policy_context, require_policy_context, require_evidence_refs, enforce_citations)` → equivalent bridge results after normalizing volatile timestamps.

- Each rule is evaluated independently with its own `review_id` (rule's own `rule_id`)
- Missing `compilation_id` / `rule_id` values are replaced with stable hash-derived fallbacks instead of random UUIDs
- Exception and override paths still emit a minimal bridge-owned audit trace so downstream consumers always receive trace metadata
- Ambiguity classification is a pure function of the rule dict

---

## Known Gaps (B4 Stage 1 MVP)

1. **No per-rule policy context routing** — All rules receive the same `policy_context`. Production would route rules to domain-specific policy packs (e.g., `pii_handling_rule` → PII policy pack).
2. **No rule-type-specific quality thresholds** — E.g., `retention_rule` with 0 citations is not currently flagged (only when `enforce_citations=True` globally).
3. **Citation enforcement is boolean** — No distinction between citation quality (statute vs. generic reference).
4. **No GVN001/GVN003 override** — When `require_policy_context=True` and `require_evidence_refs=True`, both gates apply; there's no way to acknowledge a rule is "governance-exempt" at the bridge level.
5. **audit_trace on invalid rules** — When a rule is rejected due to INV* codes before DRK evaluation, the audit_trace may be None (exception path). Stage 2 would ensure a partial trace is always attached.
6. **No provenance chain across bridge evaluations** — Each bridge evaluation is independent; there's no cross-compilation provenance linking.
