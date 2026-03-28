# E2 — Policy Engine Adapter

**Stage:** E2 (Policy Engine Adapter — MVP)
**Module:** `src/e2_policy_adapter.py`
**Tests:** `tests/test_e2_policy_adapter.py`

---

## Purpose

Provides a signed, versioned policy pack abstraction that the DRK policy stage (`stage_policy_evaluation`) consumes instead of a raw `policy_context` dict.

The adapter layer ensures:
- **Authenticity:** pack signatures are verified via HMAC-SHA256 before any policy is applied
- **Version gating:** version range constraints reject unsupported pack versions
- **Deterministic precedence:** all policies across all packs are sorted by `(precedence, policy_id)` giving identical eval order on every run

---

## Key Concepts

### Policy Pack

A JSON file with this structure:

```json
{
  "pack_id": "gov_pack_001",
  "version": "1.0.0",
  "signature": "<hmac_sha256_hex>",
  "policies": [
    {
      "policy_id": "pii_strict",
      "precedence": 10,
      "rules": { ... }
    }
  ]
}
```

- `signature` is computed over the JSON with `signature` key removed (deterministic, canonical)
- `precedence` is an integer; lower = higher priority (evaluated first)
- Missing `precedence` defaults to `100`

### Precedence Tie-Breaking

When two policies share the same `precedence`, they are ordered by `policy_id` lexicographically. This is deterministic regardless of pack load order.

### PolicyPackAdapter

Wraps one or more packs and exposes two context-building methods:

- `get_policy_context_for_stage()` — returns policy-engine fields only (`policies`, `resolved_precedence`, `policy_count`).
- `build_effective_context()` — convenience method that chains `get_policy_context_for_stage()` with `build_effective_policy_context()` to produce a complete DRK-seam-ready context in one call (includes `required_classification`, `retention_ttl_days`, and all governance defaults).

The resolved precedence list is computed once on init and is immutable thereafter.

---

## Usage

### Loading a pack from disk

```python
from e2_policy_adapter import load_policy_pack

pack = load_policy_pack(
    pack_path="/path/to/gov_pack.json",
    secret="your_hmac_secret",       # required for signature verification
    min_version="1.0.0",
    max_version="2.0.0",
)
print(pack["resolved_precedence"])   # ["pol_a", "pol_b", ...]
```

### Using the adapter with DRKPipeline

```python
from e2_policy_adapter import PolicyPackAdapter
from drk_pipeline import DRKPipeline

adapter = PolicyPackAdapter(
    pack_paths=["/path/to/gov_pack.json"],
    secret="your_hmac_secret",
    precedence_hint="global",   # sort all policies across packs by (precedence, policy_id)
)

# Two-step approach (still fully supported):
policy_ctx = adapter.get_policy_context_for_stage()
# ... caller must still add required_classification, retention_ttl_days manually

# Preferred one-liner — all DRK seam fields in a single call (K2):
policy_ctx = adapter.build_effective_context(
    required_classification="confidential",
    retention_ttl_days=90,
    policy_context={"my_custom": "value"},
)

pipeline = DRKPipeline(
    artifact=my_artifact,
    policy_context=policy_ctx,
    require_policy_context=True,
)
result = pipeline.run()
```

### Computing a signature (for pack authors)

```python
from e2_policy_adapter import _compute_signature
import json

manifest = {
    "pack_id": "my_pack",
    "version": "1.0.0",
    "policies": [...],
}
# IMPORTANT: strip signature before signing
stripped = {k: v for k, v in manifest.items() if k != "signature"}
signable_bytes = json.dumps(stripped, sort_keys=True, separators=(",", ":")).encode()
sig = _compute_signature(signable_bytes, "your_hmac_secret")
manifest["signature"] = sig
# write manifest to disk
```

---

## Error Types

| Error | Raised When |
|---|---|
| `PolicyPackSignatureError` | Signature missing, invalid, or tampered |
| `PolicyPackVersionError` | Version missing, malformed, or outside [min, max] |
| `PolicyPackError` | Required manifest or policy fields missing |

---

## Run & Verify

```bash
# Run E2 tests
pytest tests/test_e2_policy_adapter.py -v

# Verify existing DRK pipeline tests still pass
pytest tests/test_drk_pipeline.py -v

# Preflight (no staged junk files)
python3 automation/nsf_preflight.py --strict
```

Expected output: **38 passed** for E2 tests; **75 passed** for DRK pipeline tests.

---

## Design Notes

- The adapter does **not** modify `stage_policy_evaluation`; it produces a `policy_context` dict that the existing stage already understands
- Signable payload is always the JSON with the `signature` key stripped, sorted keys, canonical separators — this ensures any conforming JSON serialization of the same logical manifest produces the same bytes
- All sorting is stable Python `sorted()` with a `(int, str)` tie-break key; this is fully deterministic across runs
- The adapter is pure in the sense that the same inputs always produce the same `resolved_precedence` list; no random state is used anywhere in the precedence resolution
