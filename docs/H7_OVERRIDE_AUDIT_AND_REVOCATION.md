# H7 — Override Audit Log and Revocation Baseline

**Stage:** Ortus H7 (MiniMax lane B — refill)
**Scope:** Append-only override audit log + revocation artifact baseline
**Modules:** `src/h7_override_audit_log.py`, `src/h7_revocation.py`
**Schema:** `schemas/h7_revocation.schema.json`
**Tests:** `tests/test_h7_override_audit_log.py`, `tests/test_h7_revocation.py`

---

## Overview

H7 closes two practical gaps in the F3 override governance story:

1. **Override audit log** — an append-only local log for every F3 guard invocation (pass or fail). Entries are hash-chained and tamper-evident. Once written, no log entry is ever modified or deleted.

2. **Revocation baseline** — structured revocation artifact and lookup store. When a prior override must be revoked, authorized governors create a `RevocationBundle` and the system can check whether an override is currently revoked before relying on it.

No external integrations (no OCSP, no CRL network calls, no messaging webhooks).

---

## 1 — Override Audit Log (`h7_override_audit_log`)

### Log Layout

```
artifacts/H7/override_audit_log/
  override_audit.log   # newline-delimited JSON (NDJ); append-only
  meta.json           # entry_count, last_entry_hash, last_entry_at
```

### Immutability Guarantees

- Entries are only ever appended; no existing line is ever modified or removed.
- Writes use a temp-file + atomic rename within the same directory.
- Each entry carries `prior_entry_hash` linking to the previous entry's hash (hash chain).
- `meta.json` records the `last_entry_hash`; any NDJ mutation is detectable by re-running `verify_integrity()`.
- Schema version in every entry (`log_version: "1.0.0"`).

### Usage

```python
from h7_override_audit_log import OverrideAuditLog, append_guard_event

# Default log (artifacts/H7/override_audit_log/)
log = OverrideAuditLog()

# Append a guard event (pass or fail)
entry = log.append_guard_event(
    override_record=override_record.to_dict(),
    guard_result=guard_result,   # None if no result yet
    event_type="guard_pass",    # or "guard_fail", "override_revoked"
)

# Read entries
for entry in log.read_all():
    print(entry["override_id"], entry["guard_passed"])

# Read by override_id or artifact_ref
events = log.read_by_override_id("ovr_abc123")
events = log.read_by_artifact_ref("artifacts/my-doc.json")

# Verify tamper-evidence
log.verify_integrity()  # raises ValueError on detection

# Stats
print(log.stats())
```

### Module-level Convenience

```python
from h7_override_audit_log import append_guard_event, read_all_guard_events, verify_override_log_integrity

append_guard_event(override_record=record_dict, guard_result=result_dict)
entries = read_all_guard_events()
verify_override_log_integrity()
```

---

## 2 — Revocation Baseline (`h7_revocation`)

### RevocationBundle Artifact

Each revocation produces a `RevocationBundle` — a structured artifact capturing:
- `bundle_id`: unique revocation ID (`rvb_<12hex>`)
- `override_id`: the revoked override
- `reviewed_artifact_ref`: artifact reference from the original override
- `revoked_by`: governance approver who authorized revocation
- `revocation_reason`: human-readable justification
- `original_override_fingerprint`: SHA-256 of the original override record
- `created_at` / `expires_at`: revocation lifetime (permanent if `expires_at` is None)
- `status`: `revoked` | `active` | `expired`

### Store Layout

```
artifacts/H7/revocations/
  index.json                   # override_id → bundle_id lookup
  {bundle_id}/
    bundle.json               # the revocation bundle artifact
```

### Usage

```python
from h7_revocation import (
    RevocationStore, check_revocation, is_revoked, create_revocation
)

store = RevocationStore()

# Check revocation status before relying on an override
status = store.check_status("ovr_abc123")
if status["revoked"]:
    raise RuntimeError("This override has been revoked")

# Boolean convenience
if is_revoked("ovr_abc123"):
    raise RuntimeError("Override revoked")

# Check all overrides for an artifact
if store.any_revoked_for_artifact("artifacts/my-doc.json"):
    raise RuntimeError("An override for this artifact has been revoked")

# Create a revocation (authorized governor action)
bundle = create_revocation(
    override_record=override_record_dict,
    revoked_by="gov@example.com",
    revocation_reason="Override was based on incorrect classification.",
    expires_at="2026-04-26T12:00:00Z",  # optional; None = permanent
)

# Schema validation
import jsonschema
from pathlib import Path
with open("schemas/h7_revocation.schema.json") as f:
    schema = json.load(f)
jsonschema.Draft202012Validator(schema).validate(bundle.to_dict())
```

---

## Run Commands

```bash
# 1. Run H7 tests
cd ortus
PYTHONPATH=src pytest tests/test_h7_override_audit_log.py tests/test_h7_revocation.py -v

# 2. Run nsf preflight
PYTHONPATH=src python3 automation/nsf_preflight.py --strict

# 3. Quick smoke test (import + basic usage)
PYTHONPATH=src python3 -c "
from h7_override_audit_log import OverrideAuditLog
from h7_revocation import RevocationStore, is_revoked, create_revocation
import tempfile, os
tmp = tempfile.mkdtemp()
log = OverrideAuditLog(root_dir=tmp)
rec = {'override_id': 'ovr_smoke', 'reviewed_artifact_ref': 'a.json'}
e = log.append_guard_event(override_record=rec)
print('log OK:', e['override_id'])
store = RevocationStore(root_dir=tmp)
bundle = create_revocation(override_record=rec, revoked_by='admin@test.com', revocation_reason='Test')
print('revocation OK:', bundle.bundle_id)
print('is_revoked:', is_revoked('ovr_smoke'))
"
```

---

## Test Summary

```
tests/test_h7_override_audit_log.py  — 26 tests
tests/test_h7_revocation.py          — 35 tests
Total: 61 passed ✅
```

### Override Audit Log Tests
- Construction, meta initialization, re-open persistence
- Single append, hash chain (prior_entry_hash unbroken)
- Override record fields embedded in entry
- Guard result fields embedded in entry
- Guard pass / fail events
- read_all, read_since, read_by_override_id, read_by_artifact_ref
- verify_integrity: clean log passes
- verify_integrity: broken hash chain detected
- verify_integrity: entry count mismatch detected
- verify_integrity: last_entry_hash mismatch detected
- Stats: entry count, pass/fail counts
- Append-only: existing entries never modified
- Module-level convenience functions

### Revocation Tests
- RevocationBundle construction, to_dict/from_dict roundtrip, fingerprint determinism
- Store: create, index update, FileExistsError, overwrite
- Lookup: by override_id (found / not found), by artifact_ref (found / multiple / empty)
- list_all sorted by created_at
- is_revoked: true / false (unknown / not-revoked / expired / not-yet-expired)
- check_status: all status fields present, STATUS_UNKNOWN/REVOKED/EXPIRED
- any_revoked_for_artifact: true / false
- Module convenience: check_revocation, is_revoked, create_revocation
- Schema validation: valid bundle passes, invalid bundle fails

---

## Known Gaps (out of H7 scope)

1. **No external revocation protocol** — no OCSP, CRL, or network-based revocation checking
2. **No revocation webhook/notification** — revoked events are stored locally; routing to external consumers is out of scope
3. **~~No expiration enforcement in override guard~~ — Addressed by H12 (MiniMax lane B refill).** F3 `guard_override()` now checks revocation status via `check_revocation_guard()` and blocks revoked overrides with `F3G004`. Expired bundles (past `expires_at`) are not enforced.
4. **Clock-skew sensitivity** — `expires_at` comparisons use system UTC clock; long-lived override sessions may need tighter bounds
5. **Log rotation** — no automatic log archival; large log files remain as single NDJ files
6. **~~F3 audit log persistence not wired~~ — Addressed by H15 (MiniMax lane B refill).**
   `guard_override()` now accepts an optional `audit_writer` (an `OverrideAuditLog`
   instance). When provided, every invocation (pass or fail) is written to the
   H7 append-only log before returning or raising. Backward-compatible default
   (`audit_writer=None`). See `src/f3_override_guard.py` and `docs/F3_OPERATOR_RUNBOOK.md`.

---

## Changed Files

```
src/h7_override_audit_log.py       — new (append-only override audit log)
src/h7_revocation.py               — new (revocation artifact + store)
schemas/h7_revocation.schema.json   — new (revocation bundle JSON schema)
tests/test_h7_override_audit_log.py — new (26 tests)
tests/test_h7_revocation.py         — new (35 tests)
docs/H7_OVERRIDE_AUDIT_AND_REVOCATION.md — new (this doc)
artifacts/H7/                      — new (runtime artifacts directory)
src/f3_override_guard.py           — modified (H15: audit_writer param + _write_audit_event)
tests/test_override_guard.py        — modified (H15: +14 audit log persistence tests)
docs/F3_OPERATOR_RUNBOOK.md         — modified (H15: audit log gap closed, H15 section added)
```

---

## Status

```
H7_STAGE1:  COMPLETE ✅
H12_STAGE1: COMPLETE ✅  (H7 revocation wired into F3 guard_override)
H15_STAGE1: COMPLETE ✅  (H7 audit log wired into F3 guard_override via audit_writer)
Date: 2026-03-26
H7 tests: 61/61 passed ✅
F3+H7 revocation tests: 81/81 passed ✅
H15 audit persistence tests: 14/14 passed ✅
F3 total tests: 61/61 passed ✅
Preflight: PASS ✅
```
