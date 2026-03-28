# F3 — Governance and Operator Runbook (Stage 1 / MVP)

**Stage:** Ortus F3 (MiniMax lane B — refill)
**Scope:** MVP operator runbook covering DRK verdict review, replay, escalation, and override procedures.
**Module:** Relies on `src/drk_pipeline.py`, `src/e4_integration_gate.py`, `src/audit_trace.py`
**Tests:** `tests/test_f3_runbook.py`

---

## Overview

F3 provides the human-facing operational procedures for running, reviewing, and overriding the PRAESIDIUM accountability pipeline. It is the control surface that operators use to make decisions when automated verdicts require judgment.

F3 operates in three lanes:

| Lane | Trigger | Action |
|------|---------|--------|
| **Review** | Artifact blocked or flagged | Operator reviews DRK verdict, trace, and evidence |
| **Replay** | Dispute or audit | Deterministic replay of any prior verdict |
| **Escalation / Override** | Exception warranted | Operator documents override with reason, audit record updated |

### Bounded Runbook R1 — Review → Replay → Escalation/Override

Use this when a single artifact is blocked and an operator needs a governed decision quickly.

1. **Review** the blocked gate result (`evaluate_gate`) and capture:
   - `review_id`
   - `audit_record.audit_id`
   - `reason_codes`
   - `reviewed_artifact_ref`
2. **Replay** with identical inputs (same `review_id`, artifact payload, and policy context) and verify deterministic equivalence via `DRKPipeline.replay(...)`.
3. **Escalate** only when business need is explicit. Build an `OverrideRecord` and run `guard_override(...)`.
   - Required baseline: dual approvers + override rationale.
   - Guard checks also enforce cooldown (`F3G002`), cooldown bypass flagging (`F3G003`), and optional revocation blocking (`F3G004`) when a revocation store is wired.
   - On failure: do not open the gate; treat as blocked incident.
4. **Override** by evaluating an explicit `accept` verdict including `OVR001` via `evaluate_gate_with_verdict(...)`.
5. **Audit closeout**: persist the linkage between original `gate_audit_id`, override review_id, and guard/governance artifacts.

The R1 flow is regression-covered by:
- `tests/test_f3_runbook.py::TestF3GuardedOperatorFlow`

## Quick Start — Common Operator Workflows (Smoke-Testable)

Run from repo root:

```bash
cd ortus
```

| Workflow | One-liner command | Expected smoke result |
|---|---|---|
| 1) Review a blocked artifact (capture `review_id` + reason codes) | `PYTHONPATH=src python3 - <<'PY'\nfrom e4_integration_gate import evaluate_gate\nr=evaluate_gate(artifact={'title':'[TODO]','body':'Lorem ipsum','classification':'internal'}, reviewed_artifact_ref='artifacts/quickstart-review.json', policy_context={'required_classification':'internal'}, require_policy_context=False, require_evidence_refs=True)\nprint({'passed': r.passed, 'status': r.verdict_status, 'reason_codes': r.reason_codes, 'review_id': r.review_id})\nPY` | `passed=False`; includes `review_id` and non-empty `reason_codes` |
| 2) Replay determinism check (same input + same `review_id`) | `PYTHONPATH=src python3 - <<'PY'\nfrom drk_pipeline import DRKPipeline\na={'title':'Runbook Smoke','body':'Operator content','classification':'internal'}; p={'required_classification':'internal','retention_ttl_days':365}\np1=DRKPipeline(artifact=a, review_id='rev_quickstart_replay_001', policy_context=p); b=p1.run()\np2=DRKPipeline(artifact=a, review_id='rev_quickstart_replay_001', policy_context=p); r=p2.run()\nprint({'replay_ok': p1.replay(p2), 'status_match': b['verdict']['status']==r['verdict']['status'], 'reason_codes_match': b['verdict']['reason_codes']==r['verdict']['reason_codes']})\nPY` | `replay_ok=True`, `status_match=True`, `reason_codes_match=True` |
| 3) Escalation pre-check (guard override with dual approval) | `PYTHONPATH=src python3 - <<'PY'\nfrom f3_override_guard import OverrideRecord, guard_override\nrec=OverrideRecord(override_id='ovr_quickstart_001', review_id='rev_quickstart_001', reviewed_artifact_ref='artifacts/quickstart-review.json', original_verdict_status='needs_review', original_reason_codes=['QLT001'], ops_approver='ops@example.com', governance_approver='gov@example.com', override_reason='Quick-start smoke test')\nres=guard_override(rec, prior_override_records=[])\nprint({'passed': res['passed'], 'guard_codes': res['guard_codes']})\nPY` | `passed=True`, `guard_codes=[]` |
| 4) Apply operator override verdict through E4 gate | `PYTHONPATH=src python3 - <<'PY'\nfrom e4_integration_gate import evaluate_gate_with_verdict\nv={'status':'accept','reason_codes':['QLT001','OVR001'],'review_id':'rev_quickstart_001','policy_context_supplied':True}\nr=evaluate_gate_with_verdict(verdict=v, reviewed_artifact_ref='artifacts/quickstart-review.json', review_id='rev_quickstart_001_override')\nprint({'passed': r.passed, 'decision': r.decision, 'audit_id': r.audit_record['audit_id']})\nPY` | `passed=True`, `decision='pass'`, emits `audit_id` |
| 5) Run the guarded operator regression test | `pytest tests/test_f3_runbook.py::TestF3GuardedOperatorFlow -v` | test passes |

---

## 1 — Review Procedure

### When to Review

Review is triggered automatically when the DRK verdict is **`needs_review`** or **`reject`**, or when the Integration Gate (`E4`) blocks an artifact.

### Steps

1. **Locate the artifact's DRK review record.**
   The `review_id` is embedded in the audit trace artifact and gate result:

   ```python
   from e4_integration_gate import evaluate_gate_with_verdict

   # Blocked artifact — retrieve verdict by review_id
   result = evaluate_gate_with_verdict(
       verdict={"status": "needs_review", "reason_codes": ["QLT001"], "review_id": "rev_abc123"},
       reviewed_artifact_ref="artifacts/my-doc-v1.json",
   )
   print(f"Blocked: {result.reason}")
   print(f"Codes: {result.reason_codes}")
   ```

2. **Inspect the full DRK trace.**
   Run the pipeline directly to reproduce the trace:

   ```python
   from drk_pipeline import DRKPipeline
   from audit_trace import emit_audit_trace, validate_audit_trace_artifact

   artifact = emit_audit_trace(
       artifact={"title": "My Doc", "body": "Content"},
       review_id="rev_abc123",
       policy_context={"required_classification": "internal"},
       reviewed_artifact_ref="artifacts/my-doc-v1.json",
   )
   validated = validate_audit_trace_artifact(artifact)
   for entry in artifact["trace_entries"]:
       print(f"[{entry['stage']}] {entry['result']} — codes: {entry['reason_codes']}")
   ```

3. **Interpret reason codes.**

   | Code | Meaning | Typical Resolution |
   |------|---------|-------------------|
   | `POL001` | Artifact classification below required level | Reclassify artifact or update policy |
   | `POL002` | Retention TTL exceeded | Archive or extend TTL |
   | `POL003` | PII or prohibited content detected | Remove or redact sensitive content |
   | `QLT001` | Quality: empty or null content | Populate required content |
   | `QLT002` | Quality: placeholder pattern detected (e.g., TODO/lorem ipsum) | Replace placeholder text with real content |
   | `SCH001` | Schema contract violation | Fix artifact schema |
   | `GVN001` | Fail-safe: policy context missing | Supply `policy_context` |
   | `GVN003` | Fail-safe: artifact ref missing | Supply `reviewed_artifact_ref` |
   | `UNK001` | Unknown — low confidence, no issues found | Accept if operator confirms |

4. **Make a decision:**
   - **Accept the artifact** — manually record acceptance rationale, then re-run gate with `accept` verdict
   - **Reject** — leave the gate blocked, document in incident log
   - **Escalate** — see Section 3

---

## 2 — Replay Procedure

Replay proves whether a prior verdict was correct by re-running the DRK pipeline with identical inputs and comparing results.

### When to Replay

- Audits: auditor requests deterministic proof of prior verdict
- Disputes: operator contests a prior verdict
- Debugging: understanding why a verdict changed after artifact modification

### Steps

```python
from drk_pipeline import DRKPipeline

artifact_payload = {"title": "My Doc", "body": "Content", "classification": "internal"}
policy_context = {"required_classification": "internal", "retention_ttl_days": 365}

# Original run (baseline)
p1 = DRKPipeline(
    artifact=artifact_payload,
    review_id="rev_original_001",
    policy_context=policy_context,
)
baseline = p1.run()

# Replay run (identical inputs)
p2 = DRKPipeline(
    artifact=artifact_payload,
    review_id="rev_original_001",  # same review_id for determinism
    policy_context=policy_context,
)
replayed = p2.run()

# Verify equivalence
assert p1.replay(p2) is True
assert baseline["verdict"]["status"] == replayed["verdict"]["status"]
assert baseline["verdict"]["reason_codes"] == replayed["verdict"]["reason_codes"]
```

### Replay Report

```python
# Generate structured replay report
report = {
    "test": "F3 operator replay",
    "baseline_run": {
        "review_id": baseline["review_id"],
        "verdict_status": baseline["verdict"]["status"],
        "reason_codes": baseline["verdict"]["reason_codes"],
    },
    "replay_run": {
        "review_id": replayed["review_id"],
        "verdict_status": replayed["verdict"]["status"],
        "reason_codes": replayed["verdict"]["reason_codes"],
    },
    "replay_equivalent": p1.replay(p2),
    "verdict_match": baseline["verdict"]["status"] == replayed["verdict"]["status"],
}
print(report)
```

---

## 3 — Escalation and Override Procedure

Override is a governed exception: an operator with authority can open the gate for a blocked artifact, but the decision must be documented with a reason and a new audit record.

### When Override Is Appropriate

- Critical business need overrides a quality flag (`QLT001`, `QLT002`)
- PII false positive (`POL003`) — content was misidentified
- Policy context was absent but governance intent was satisfied by other means
- Emergency integration required before full review completes

### Override Is NOT Appropriate When

- The artifact contains actual sensitive data requiring remediation
- A schema contract violation exists (`SCH001`)
- The override would bypass a legal or security control

### Override Steps

1. **Document the override intent.**
   Record the `review_id`, `reviewed_artifact_ref`, the original verdict, the override reason, and the operator's identity.

   ```python
   override_record = {
       "override_id": "ovr_abc123",
       "review_id": "rev_blocked_001",
       "reviewed_artifact_ref": "artifacts/blocked-doc-v1.json",
       "original_verdict": "reject",
       "original_reason_codes": ["QLT001"],
       "override_reason": "Content is a template stub; business need requires immediate integration; full content will follow within 24h",
       "operator": "ops@company.com",
       "approved_by": "gov@company.com",
       "emitted_at": "2026-03-26T15:00:00Z",
   }
   ```

2. **Emit a new gate result with override verdict.**
   Use `evaluate_gate_with_verdict` to record the override in the audit trail:

   ```python
   from e4_integration_gate import evaluate_gate_with_verdict

   override_verdict = {
       "status": "accept",       # operator upgrades verdict
       "reason_codes": ["QLT001", "OVR001"],  # OVR001 = operator override
       "review_id": override_record["review_id"],
       "policy_context_supplied": True,
   }
   result = evaluate_gate_with_verdict(
       verdict=override_verdict,
       reviewed_artifact_ref=override_record["reviewed_artifact_ref"],
       review_id=override_record["review_id"] + "_override",
   )
   assert result.passed is True
   print(f"Override gate: {result.decision}")
   print(f"Audit record: {result.audit_record['audit_id']}")
   ```

3. **Verify audit record is written.**
   Every override produces an `audit_record` with `decision="pass"` and the original and override reason codes. This record is permanent and auditable.

   ```python
   assert result.audit_record["decision"] == "pass"
   assert "OVR001" in result.reason_codes
   assert result.audit_record["reviewed_artifact_ref"] == override_record["reviewed_artifact_ref"]
   ```

4. **Close the incident.**
   Log the `override_id` and `audit_record.audit_id` in the incident log for post-incident review.

---

## 4 — End-to-End Incident/Override Path Test

This test validates the complete override path: blocked artifact → operator review → override verdict → gate opens → audit record produced.

```python
# Full override flow — see tests/test_f3_runbook.py::TestF3EndToEndOverride
from e4_integration_gate import evaluate_gate, evaluate_gate_with_verdict

# Step 1: Artifact that fails quality check (placeholder text)
placeholder_artifact = {
    "title": "[TODO: Add legal disclaimer]",
    "body": "Lorem ipsum dolor sit amet",
    "classification": "internal",
}

# Step 2: Run gate — expect block
result_blocked = evaluate_gate(
    artifact=placeholder_artifact,
    reviewed_artifact_ref="artifacts/legal-doc-draft.json",
    policy_context={"required_classification": "internal"},
    require_policy_context=False,
    require_evidence_refs=True,
)
assert result_blocked.passed is False
assert result_blocked.verdict_status in ("reject", "needs_review")
assert result_blocked.audit_record is not None
audit_id_blocked = result_blocked.audit_record["audit_id"]

# Step 3: Operator review — accept override with documented reason
override_verdict = {
    "status": "accept",
    "reason_codes": ["QLT001", "OVR001"],
    "review_id": result_blocked.review_id + "_override",
    "policy_context_supplied": True,
}
result_override = evaluate_gate_with_verdict(
    verdict=override_verdict,
    reviewed_artifact_ref=result_blocked.reviewed_artifact_ref,
    review_id=result_blocked.review_id + "_override",
)
assert result_override.passed is True
assert result_override.decision == "pass"
assert "OVR001" in result_override.reason_codes
assert result_override.audit_record is not None
assert result_override.audit_record["decision"] == "pass"
assert result_override.audit_record["reviewed_artifact_ref"] == result_blocked.reviewed_artifact_ref

# Step 4: Replay — verify override is reproducible
# (see TestF3EndToEndOverride::test_override_replay_deterministic)
```

---

## 5 — DRK / Evidence / Gate Alignment

F3 operates on the output of the DRK pipeline and feeds into the Integration Gate:

```
Artifact → DRK Pipeline (A2+A3) → DRK Verdict
                                → Audit Trace (A4)
                                → Evidence Artifacts (C4)
                                        ↓
                              Operator Review (F3)
                              /        |        \
                        Accept    Reject    Override
                            \         |         /
                             Integration Gate (E4)
                                     |
                            pass → downstream
                            block → quarantined
```

| Workflow | DRK Stage | Output | F3 Action |
|----------|-----------|--------|-----------|
| Review | A2 verdict + A4 audit trace | `verdict`, `trace_entries` | Inspect reason codes, decide |
| Replay | A2 determinism | `replay()` returns bool | Verify prior verdict |
| Escalate/Override | E4 gate | `GateResult` + audit record | Override verdict, new audit |

---

## Run / Verify Commands

```bash
# Run targeted F3 governance/operator flow checks (runbook + override + gate)
cd ortus
pytest tests/test_f3_runbook.py::TestF3GuardedOperatorFlow tests/test_override_guard.py tests/test_e4_integration_gate.py -v

# Run full F3 runbook tests (end-to-end override + review + replay)
pytest tests/test_f3_runbook.py -v

# Run DRK pipeline tests (verdict correctness)
pytest tests/test_drk_pipeline.py -v

# Run E4 integration gate tests
pytest tests/test_e4_integration_gate.py -v

# Run all three together
pytest tests/test_f3_runbook.py tests/test_e4_integration_gate.py tests/test_drk_pipeline.py -v

# NSF cleanliness preflight (blocks on cache/tmp noise)
python3 automation/nsf_preflight.py --strict

# Full suite (all Ortus tests)
python3 -m pytest tests/ -v --ignore=tests/test_f1_replay.py
```

---

## Known Gaps (F3 Stage 1 MVP)

1. ~~No override approval workflow~~ — **Addressed by H3 (MiniMax lane B)**. See `src/f3_override_guard.py`:
   dual-approval required: `ops_approver` + `governance_approver` fields in
   `OverrideRecord`. Emergency bypass via `bypass_cooldown=True` is flagged
   with `F3G003` in the governance artifact but permitted.
2. ~~No override cooldown~~ — **Addressed by H3 (MiniMax lane B)**. See
   `check_override_cooldown()` in `src/f3_override_guard.py`. Configurable via
   `cooldown_seconds` (default: 24 hours). Same-artifact re-overrides within
   the window are blocked with `F3G002`. Emergency bypass sets `F3G003`.
3. **~~No audit log persistence~~ — Addressed by H15 (MiniMax lane B refill)**.**
   Every `guard_override()` invocation (pass or fail) is now written to the H7
   append-only audit log via an optional `audit_writer` parameter. Backward-compatible
   default (`audit_writer=None`) skips persistence. See `_write_audit_event()` and
   `guard_override(..., audit_writer=writer)` in `src/f3_override_guard.py`. Persisted
   entries carry `override_id`, `guard_passed`, `guard_codes`, `gate_audit_id`,
   revocation status (when available), and the full override record fingerprint.
4. ~~No notification~~ — **Addressed by H3 (MiniMax lane B)**. See
   `emit_governance_notification()` in `src/f3_override_guard.py`. Emits a
   structured `governance.override.applied` event artifact with dual-approval
   metadata, cooldown status, and `gate_audit_id` linkage. Stub only; no
   external delivery integrated.
5. **~~No override revocation~~ — Addressed by H12 (MiniMax lane B refill)**.**
   See `check_revocation_guard()` and `guard_override()` with `revocation_store`
   parameter in `src/f3_override_guard.py`. Revoked overrides are blocked with
   `F3G004`. Expired revocation bundles are not enforced (H7 grace period).
6. **DRK pipeline is the only reviewer** — the gate depends entirely on DRK; no
   pluggable reviewer interface yet (E4 known gap).

### H3 — Override Governance Hardening Pack

Added in MiniMax lane B refill (Ortus H3):

| Guard | File | Function | Codes Emitted |
|-------|------|----------|---------------|
| Dual-approval | `src/f3_override_guard.py` | `validate_dual_approval()` | `F3G001_OPS_MISSING`, `F3G001_GOV_MISSING` |
| Cooldown | `src/f3_override_guard.py` | `check_override_cooldown()` | `F3G002` (blocked), `F3G003` (bypass+flagged) |
| Revocation (H12) | `src/f3_override_guard.py` | `check_revocation_guard()` | `F3G004` (override revoked) |
| Governance notification | `src/f3_override_guard.py` | `emit_governance_notification()` | `governance.override.applied` event artifact |
| Full guard | `src/f3_override_guard.py` | `guard_override()` | All of the above |

Run the new guard tests:
```
pytest tests/test_override_guard.py -v
```

### H12 — Revocation Guard Integration (MiniMax lane B refill)

Added in Ortus H12: revocation check wired into `guard_override()`.

**What changed:** `guard_override()` now accepts an optional `revocation_store` parameter (an instantiated `RevocationStore` from `h7_revocation`). When provided, the guard checks whether the override_id is currently revoked before permitting the override. Revoked overrides are blocked with reason code `F3G004`. Expired revocation bundles (past `expires_at`) are not enforced.

**Usage:**
```python
from f3_override_guard import guard_override, OverrideRecord
from h7_revocation import RevocationStore

store = RevocationStore()   # or RevocationStore(root_dir="...")
record = OverrideRecord(
    override_id="ovr_abc123",
    reviewed_artifact_ref="artifacts/my-doc.json",
    ops_approver="ops@example.com",
    governance_approver="gov@example.com",
    override_reason="Business critical.",
)
# revocation_store=None → backward-compatible (no revocation check)
result = guard_override(record, [], revocation_store=store)
```

**Backward compatibility:** `revocation_store=None` (the default) skips the revocation check entirely — all existing call sites continue to work without changes.

**Guard codes emitted:**

| Code | Meaning | Trigger |
|------|---------|---------|
| `F3G001_OPS_MISSING` | Missing ops approver | dual-approval guard |
| `F3G001_GOV_MISSING` | Missing governance approver | dual-approval guard |
| `F3G002` | Override within cooldown window | cooldown guard |
| `F3G003` | Override bypassed cooldown | cooldown guard |
| `F3G004` | Override has been revoked | revocation guard (H12) |

**Run H12 tests:**
```
pytest tests/test_override_guard.py::TestRevocationConstants -v
pytest tests/test_override_guard.py::TestCheckRevocationGuard -v
pytest tests/test_override_guard.py::TestGuardOverrideWithRevocation -v
pytest tests/test_override_guard.py tests/test_h7_revocation.py -v
```

Run the full F3 preflight:
```
python3 automation/nsf_preflight.py --strict && pytest tests/test_override_guard.py tests/test_f3_runbook.py tests/test_h7_revocation.py -v
```

### H15 — Audit Log Persistence (MiniMax lane B refill)

Added in Ortus H15: every `guard_override()` invocation (pass or fail) is persisted
to the H7 append-only override audit log via an optional `audit_writer` parameter.

**What changed:** `guard_override()` now accepts an optional `audit_writer` parameter
(an instantiated `OverrideAuditLog` from `h7_override_audit_log`). When provided,
a `guard_pass` or `guard_fail` entry is written to the log before the function
returns or raises. Entry contains `override_id`, `guard_passed`, `guard_codes`,
`gate_audit_id`, full override record fields, and revocation status (when available).

**Usage:**
```python
from f3_override_guard import guard_override, OverrideRecord
from h7_override_audit_log import OverrideAuditLog

writer = OverrideAuditLog()   # writes to artifacts/H7/override_audit_log/
record = OverrideRecord(
    override_id="ovr_abc123",
    reviewed_artifact_ref="artifacts/my-doc.json",
    ops_approver="ops@example.com",
    governance_approver="gov@example.com",
    override_reason="Business critical.",
)
# audit_writer=None → backward-compatible (no log write)
result = guard_override(record, [], audit_writer=writer)

# Read persisted entries
entries = writer.read_by_override_id("ovr_abc123")
log_stats = writer.stats()
writer.verify_integrity()  # tamper-evidence check
```

**Backward compatibility:** `audit_writer=None` (the default) skips persistence — all
existing call sites continue to work without changes. Audit log write errors are
caught and silenced so they never block the guard path.

**Log entry shape (guard_pass):**
```json
{
  "entry_type": "guard_pass",
  "entry_hash": "...",
  "prior_entry_hash": "...",
  "emitted_at": "2026-03-26T22:00:00Z",
  "log_version": "1.0.0",
  "override_id": "ovr_abc123",
  "reviewed_artifact_ref": "artifacts/my-doc.json",
  "review_id": "...",
  "original_verdict_status": "needs_review",
  "original_reason_codes": ["QLT001"],
  "ops_approver": "ops@example.com",
  "governance_approver": "gov@example.com",
  "override_reason": "Business critical.",
  "override_reason_code": "OVR001",
  "bypass_cooldown": false,
  "cooldown_seconds": 86400,
  "override_record_fingerprint": "sha256:...",
  "guard_passed": true,
  "guard_codes": [],
  "gate_audit_id": "aud_xyz",
  "revocation": { ... }   // present only when revocation_store is also provided
}
```

**Log entry shape (guard_fail):**
```json
{
  "entry_type": "guard_fail",
  "guard_passed": false,
  "guard_codes": ["F3G001_GOV_MISSING", "F3G002"],
  ...
}
```

**Run H15 tests:**
```
pytest tests/test_override_guard.py::TestGuardOverrideWithAuditLog -v
```

**Run the full H15 preflight (F3 + H7 + revocation):**
```
python3 automation/nsf_preflight.py --strict && pytest tests/test_override_guard.py tests/test_h7_override_audit_log.py tests/test_h7_revocation.py -v
```
