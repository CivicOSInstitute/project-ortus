# E4 — Integration Gate (Stage 1 / MVP)

**Stage:** E4 Stage 1
**Module:** `src/e4_integration_gate.py`
**Tests:** `tests/test_e4_integration_gate.py`

---

## Purpose

Enforces a deny-by-default boundary gate: only artifacts that receive a DRK verdict of `accept` are permitted to pass into integration or downstream consumption. All other verdicts (`reject`, `needs_review`) and unreviewed artifacts are blocked with an explicit reason code and a permanent audit record.

## Deny-by-Default Posture

| Verdict status | Gate decision |
|----------------|---------------|
| `accept` | **pass** — gate opens |
| `reject` | **block** — denied with reason code(s) |
| `needs_review` | **block** — denied by default |
| `None` / not reviewed | **block** — denied by default |

An artifact that has NOT been through the DRK pipeline is treated as blocked by default. Only explicit `accept` verdicts open the gate.

---

## Key Concepts

### Gate Evaluation

Every call to `evaluate_gate()` runs the full DRK pipeline and produces a `GateResult` with:
- `decision`: `"pass"` or `"block"`
- `verdict_status`: the DRK verdict status
- `reason_codes`: full list of applicable codes (from pipeline + fail-safe)
- `reason`: human-readable explanation of why the gate passed or blocked
- `audit_record`: deterministic, self-contained audit record (always produced)

### Audit Record

Every gate evaluation — pass or block — produces exactly one audit record with:
- `audit_id`: unique identifier for this evaluation
- `review_id`: linked DRK review identifier
- `decision`: `"pass"` or `"block"`
- `verdict_status`: DRK verdict status
- `reason_codes`: codes that drove the decision
- `reviewed_artifact_ref`: artifact reference or `null`
- `emitted_at`: UTC timestamp
- `policy_context_supplied`: whether governance context was explicitly provided
- `audit_record_digest`: SHA-256 of the canonical record content (tamper-evident)

### Two Evaluation Paths

**Full pipeline run** (`evaluate_gate`): Runs DRK pipeline, then applies gate logic to the resulting verdict. Used when no prior verdict exists.

**Verdict-only** (`evaluate_gate_with_verdict`): Applies gate logic to a pre-existing verdict without re-running the pipeline. Used when the DRK pipeline has already executed separately.

---

## Usage

```python
from e4_integration_gate import evaluate_gate, is_accepted, is_blocked

# Full pipeline run → gate decision
result = evaluate_gate(
    artifact={"title": "My Doc", "body": "..."},
    reviewed_artifact_ref="artifacts/my-doc-v1.json",
    policy_context={"required_classification": "internal", "retention_ttl_days": 365},
    require_policy_context=True,   # fail-safe gate 1 (GVN001)
    require_evidence_refs=True,    # fail-safe gate 2 (GVN003)
)

if result.passed:
    print(f"Gate open: {result.reason}")
else:
    print(f"Gate blocked: {result.reason}")
    print(f"Reason codes: {result.reason_codes}")
    print(f"Audit record: {result.audit_record}")

# Convenience predicates
if is_accepted(result.verdict_status):
    print("Artifact accepted — safe to integrate")
elif is_blocked(result.verdict_status):
    print("Artifact blocked — do not integrate")
```

```python
# Evaluate a pre-existing DRK verdict (pipeline already ran separately)
from e4_integration_gate import evaluate_gate_with_verdict

verdict = {
    "status": "accept",
    "reason_codes": ["UNK001"],
    "review_id": "rev_pre_001",
}
result = evaluate_gate_with_verdict(
    verdict=verdict,
    reviewed_artifact_ref="artifacts/my-doc-v1.json",
)
```

---

## DRK / Evidence / Gate Alignment

The Integration Gate operates as the final boundary on the DRK evidence chain:

```
Artifact
  │
  ▼  A2: DRK Pipeline (6 stages)
      ├─ ingress_canonicalization → fingerprint
      ├─ contract_evaluation     → schema check
      ├─ quality_evaluation      → quality findings
      ├─ policy_evaluation       → policy violations
      ├─ provenance_synthesis     → hash chain
      └─ verdict_emission        → accept / reject / needs_review
              │
              ▼ A4: Audit Trace (emit_audit_trace)
              │   Captured in: trace_entries + verdict + audit_artifact_digest
              │
              ▼ C4: Evidence Artifacts (evidence emitter)
              │   Linked via: review_id, artifact_ref, provenance chain
              │
              ▼ E4: Integration Gate (evaluate_gate)
                  decision: pass (accept only) | block (all others)
                  audit_record: always produced (pass or block)
```

| Stage | Module | Key output | F3 Action |
|-------|--------|------------|-----------|
| A2 | `drk_pipeline.py` | `verdict` dict | Review reason codes |
| A4 | `audit_trace.py` | Audit trace artifact | Replay determinism |
| C4 | `c4_evidence_emitter.py` | Evidence artifact refs | Verify evidence chain |
| E4 | `e4_integration_gate.py` | `GateResult` + audit record | Override decision |

**Sequence for a governed artifact:**
1. Submit artifact → DRK pipeline runs → verdict emitted (A2)
2. Audit trace artifact produced with linkage integrity (A4)
3. Evidence artifacts emitted with provenance refs (C4)
4. Integration Gate evaluates verdict → `pass` or `block` (E4)
5. Operator reviews blocked artifacts, applies override if warranted (F3)

---

## Pluggable Reviewer Interface (H18)

The gate accepts a pluggable `reviewer` parameter, enabling alternate reviewer implementations without modifying call sites.

**Three ways to use the reviewer argument:**

```python
# 1. Default: DRK pipeline runs internally (backward-compatible)
result = evaluate_gate(artifact, reviewed_artifact_ref="...", reviewer=None)

# 2. DRKReviewer instance: explicit DRK pipeline with custom settings
from reviewer import DRKReviewer
reviewer = DRKReviewer(
    require_policy_context=True,
    require_evidence_refs=True,
    skip_schema_check=False,
)
result = evaluate_gate(artifact, reviewed_artifact_ref="...", reviewer=reviewer)

# 3. Pre-computed ReviewResult: pipeline bypass (audit + severity map still applied)
from reviewer import ReviewResult
verdict = ReviewResult(status="accept", reason_codes=["UNK001"], review_id="rev_cached")
result = evaluate_gate(artifact, reviewed_artifact_ref="...", reviewer=verdict)

# 4. Callable mock reviewer: duck-type, no class needed
def my_reviewer(artifact, policy_context):
    return ReviewResult(status="accept", reason_codes=["MOCK001"])
result = evaluate_gate(artifact, reviewed_artifact_ref="...", reviewer=my_reviewer)
```

**Key types** (`src/reviewer.py`):
- `ReviewResult` — value object with `status`, `reason_codes`, `review_id`, `to_verdict_dict()`
- `Reviewer` — abstract base class: `review(artifact, policy_context) -> ReviewResult`
- `DRKReviewer` — default: wraps `DRKPipeline`; produces `ReviewResult`
- `resolve_reviewer()` — single resolver: `None | ReviewResult | Callable | Reviewer → Reviewer | None`

**When reviewer is supplied**: the DRK pipeline is **not run**; severity-map, audit record, and deny-by-default logic are applied to the provided verdict directly.

**When reviewer is None**: DRK pipeline runs as before — identical behavior to pre-H18 code.

See `tests/test_reviewer_interface.py` for the full test suite (34 tests covering all paths).

---

## Severity Map (H5 — Stage 1 Refill)

The gate consults a severity-to-action map (`gate_policy_severity_map.json`) when the verdict status is `needs_review` or unknown/absent. This closes the G-5 seam gap: previously, `needs_review` verdicts were blocked with no distinction; now the reason code determines the action.

| Reason code | Gate action | Meaning |
|-------------|-------------|---------|
| SCH001, SCH002, SCH003 | `always_block` | Schema/contract failure — hard block |
| POL001, POL003 | `always_block` | Critical policy violation — hard block |
| GVN001, GVN003 | `always_block` | Fail-safe rejection — hard block |
| QLT002, GVN002, PRV003 | `review_required` | Gate blocks but surfaces for operator review |
| QLT001 | `informational` | Minor quality note |
| UNK001 | `informational` | No issues found |

For `reject` status: gate **always blocks** regardless of the severity map (deny-by-default for explicit rejections is preserved).

Key functions:
- `get_gate_action_for_code(code)` — returns action for a single reason code
- `resolve_gate_action_from_verdict(verdict)` — returns `(action, codes)` for a full verdict
- `GateResult.gate_action` — field set on every gate result
- `GateResult.to_dict()["gate_action"]` — exposed in serialised output
- Audit record includes `gate_action` field

## Run / Verify

```bash
# Run H18 reviewer interface tests (34 tests)
pytest tests/test_reviewer_interface.py -v

# Run E4 integration gate tests (89 tests including H5)
pytest tests/test_e4_integration_gate.py -v

# Run full pipeline tests
pytest tests/test_drk_pipeline.py -v

# Run audit trace tests
pytest tests/test_drk_audit_trace.py -v

# Run all tests
pytest tests/ -v

# NSF cleanliness preflight (strict)
python3 automation/nsf_preflight.py --strict
```

---

## Files Added / Changed

| File | Change |
|------|--------|
| `src/reviewer.py` | **added** — H18 pluggable reviewer interface (ReviewResult, Reviewer, DRKReviewer, resolve_reviewer) |
| `tests/test_reviewer_interface.py` | **added** — H18 tests (34 tests) |
| `src/e4_integration_gate.py` | **modified** — added `reviewer` parameter + H18 adapter path, preserves all existing behavior |
| `docs/E4_INTEGRATION_GATE.md` | **modified** — added H18 section, updated run commands, removed gap #7 (DRK-only reviewer) |

---

## Known Gaps

1. **No CLI wrapper**: The gate module has no standalone CLI or script entry point yet.
2. **No artifact store integration**: Blocked artifacts are not routed or quarantined; the gate produces a result but does not act on it (no file move, no rename, no quarantine flag).
3. **No gate policy pack**: Policy overrides (e.g., whitelisting specific artifact refs) are not yet supported — the gate is hard deny-by-default.
4. **No audit log persistence**: Audit records are produced but not yet written to an append-only audit log.
5. **No latency SLO**: No p95/p99 latency tracking or SLO enforcement on gate evaluation.
6. **No benchmark**: Gate throughput/latency has not been measured or baselined.
7. **H5 informational action not acted on**: `informational` gate actions are non-blocking (H13) but downstream callers do not yet route informational verdicts differently from passes.
