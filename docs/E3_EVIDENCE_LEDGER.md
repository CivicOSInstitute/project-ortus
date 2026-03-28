# E3 — Evidence Ledger (MVP)

**Stage:** E3 (Evidence Ledger — MVP)
**Module:** `src/e3_ledger/`
**Tests:** `tests/test_e3_ledger.py`

---

## Purpose

Immutable persistence and retrieval of DRK review artifacts by `review_id` and `digest`. Every completed review can be stored, verified, and later retrieved for audit replay, compliance inspection, or dispute resolution.

---

## Key Concepts

### Immutability Guarantees

- **Atomic write**: artifact is written to a temp file in the same directory, then renamed over the target. No partial-file state possible.
- **Tamper-evident**: each stored artifact's content hash (SHA-256 of canonical JSON) is recorded in `meta.json`. Any modification to `artifact.json` after store is detectable.
- **No accidental overwrite**: attempting to store an artifact with a `review_id` that already exists raises `FileExistsError` unless `overwrite=True` is explicitly passed.
- **File mtime invariant**: without `overwrite=True`, the artifact file's modification time never changes after initial store.

### Storage Layout

```
{root_dir}/
  artifacts/
    {review_id}/
      artifact.json   # immutable — the stored audit trace artifact
      meta.json       # immutable — store metadata (content_hash, digest, stored_at)
```

### Content Hash vs. Digest

- **`digest`**: SHA-256 fingerprint of the canonical ingress payload (links to provenance chain). Set by the DRK pipeline at emit time.
- **`content_hash`**: SHA-256 of the serialized `artifact.json` file (i.e., of the audit trace artifact itself). Computed at store time and stored in `meta.json` for tamper detection.

---

## Usage

### Store an audit trace artifact

```python
from src.e3_ledger import ArtifactStore, store_artifact, load_artifact

# Explicit store
store = ArtifactStore(root_dir="artifacts/e3_ledger")
result = store.store(audit_trace_artifact)

# Module-level (uses default store under ortus/artifacts/e3_ledger/)
result = store_artifact(audit_trace_artifact)
```

### Retrieve by review_id or digest

```python
artifact = store.load(review_id="rev_abc123")
artifact = store.load(digest="abc123def456")
```

### Check existence

```python
exists = store.exists(review_id="rev_abc123")
exists = store.exists(digest="abc123def456")
```

### List all stored artifacts

```python
listing = store.list_all()
# [{review_id, digest, content_hash, stored_at}, ...]
```

### Verify integrity

```python
result = store.verify_integrity(review_id="rev_abc123")
# {"valid": True, "review_id": "rev_abc123", "checks": [...]}
# Raises ValueError if content_hash mismatch or artifact corrupted.
```

### Query with filters

```python
from src.e3_ledger import ArtifactStore, QueryFilter, query_artifacts

store = ArtifactStore(root_dir="artifacts/e3_ledger")

# Filter by verdict status
results = query_artifacts(store, statuses=["reject"])

# Filter by reason code
results = query_artifacts(store, reason_codes=["POL003", "SCH001"])

# Combined filters
results = query_artifacts(
    store,
    statuses=["reject", "needs_review"],
    reason_codes=["POL003"],
    min_stage_count=6,
    emitted_after="2026-03-01T00:00:00Z",
)

# Paginate
results = query_artifacts(store, limit=10, offset=20)
```

### Replay / audit lookup

```python
from src.e3_ledger import replay_audit_trace

# Retrieve and verify in one call
artifact = replay_audit_trace(store, review_id="rev_abc123")
# Returns verified artifact dict; raises FileNotFoundError or ValueError on integrity failure.
```

### Get audit history for a review

```python
from src.e3_ledger import get_artifact_history

history = get_artifact_history(store, review_id="rev_abc123")
# {
#   "review_id": "rev_abc123",
#   "digest": "...",
#   "verdict": {status, reason_codes, severity, category, remediation_hint},
#   "stages": [...],
#   "stage_count": 6,
#   "emitted_at": "...",
#   "stored_at": "...",
#   "trace_summary": [...],
#   "provenance": {...},
# }
```

### Query via the index (fast path)

```python
from src.e3_ledger import ArtifactStore, rebuild_index, query_indexed

store = ArtifactStore("artifacts/e3_ledger")

# Build the query index (full scan — do this once or after bulk loads)
rebuild_index(store)

# Fast filtered query using the index (no artifact loading needed to filter)
results = query_indexed(store, statuses=["reject"], reason_codes=["POL003"])
```

### Index staleness detection

The query index is a sidecar file (`_e3_index.json`) maintained alongside stored artifacts. After `store()` is called without `update_index_after_store=True`, or after a process crash, the index may become stale — it no longer reflects all stored artifacts.

```python
from src.e3_ledger import ArtifactStore, get_index_staleness, update_index, rebuild_index, refresh_stale_index

store = ArtifactStore("artifacts/e3_ledger")

# Check staleness — does not modify the index
s = get_index_staleness(store)
print(s["state"], s["detail"])
# "fresh"   — index covers all N artifacts
# "stale"   — M artifact(s) not in index; s["stale_review_ids"] lists them
# "absent"  — no index file found
# "corrupt" — index file exists but is unreadable
```

**Explicit auto-refresh helper** — the single canonical way to bring a stale index up to date:

```python
# One-shot: detect staleness and refresh in one deterministic call.
# Uses incremental updates when possible, full rebuild only when needed.
result = refresh_stale_index(store)
print(result["action"], result["refreshed_count"])
# "incremental" 2  — 2 stale entries updated
# "full"         0  — no usable index existed, full rebuild performed
# "none"         0  — already fresh, no changes made

# Result dict is audit-friendly:
assert result["state"] == "fresh"          # always fresh on success
assert result["stale_review_ids"] == []   # nothing left behind
```

**Manual two-step refresh** (equivalent, for callers that need explicit control):

```python
s = get_index_staleness(store)
if s["state"] == "stale":
    for rid in s["stale_review_ids"]:
        update_index(store, rid)
elif s["state"] in ("absent", "corrupt"):
    rebuild_index(store)
```

`refresh_stale_index` is idempotent: calling it on an already-fresh index returns `{"action": "none", ...}` and makes zero changes.

**Index schema** (`_e3_index.json`):
```json
{
  "version": 1,
  "built_at": "2026-03-27T10:00:00Z",
  "indexed_review_ids": ["rev_001", "rev_002", ...],
  "entries": [
    {
      "review_id": "rev_001",
      "digest": "abc123...",
      "status": "accept",
      "severity": "info",
      "reason_codes": ["UNK001"],
      "stage_count": 2,
      "stages": ["ingress_canonicalization", "verdict_emission"],
      "emitted_at": "2026-03-27T09:00:00Z",
      "stored_at": "2026-03-27T09:00:05Z",
      "content_hash": "def456..."
    }
  ]
}
```

**Staleness states:**

| State | Meaning | Action |
|-------|---------|--------|
| `absent` | No `_e3_index.json` on disk | Call `rebuild_index()` |
| `corrupt` | Index file exists but is unreadable | Call `rebuild_index()` |
| `stale` | Index exists but is missing artifact entries | `update_index()` each `stale_review_id`, or `rebuild_index()` |
| `fresh` | All stored artifacts are in the index | No action needed |

---

## Run & Verify

```bash
# Run E3 index + staleness + K7 auto-refresh tests
pytest tests/test_e3_ledger_query_index.py tests/_staleness_tests.py tests/_refresh_stale_index_tests.py -v

# NSF preflight gate (strict)
python3 automation/nsf_preflight.py --strict
```

**Expected:** 49 passed for core index tests + 17 for staleness detection + 15 for K7 auto-refresh (81 total).

---

## Design Notes

- `ArtifactStore` is pure: given the same artifact dict, `store()` always writes the same bytes to the same path regardless of when it runs
- All JSON serialization uses canonical form (`sort_keys=True`, `separators=(",", ":")`) for determinism and content-addressing
- `digest_for_review(review_id)` is a fast path to look up the ingress digest for a known review_id without loading the full artifact
- Query filters are applied in-memory after loading artifact metadata; this is correct for MVP scale. For large stores, a real index would be needed.
- The module-level convenience functions (`store_artifact`, `load_artifact`, etc.) lazily initialize a singleton store pointing at `ortus/artifacts/e3_ledger/`
