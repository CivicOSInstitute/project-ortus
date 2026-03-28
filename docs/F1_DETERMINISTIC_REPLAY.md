# F1 — Deterministic Replay

**Stage:** Ortus F1 (MiniMax lane C)  
**Purpose:** Prove that equivalent input/context yields equivalent verdict and evidence hash set.  
**Scope:** F1 scope only — no cross-lane features.

---

## What This Is

F1 validates the determinism contract of the DRK pipeline (A2):

> Equivalent `(artifact, policy_context, schema_set, require_policy_context, require_evidence_refs)`  
> → equivalent `trace + verdict` across two independent runs.

Evidence hash set captured per run:
| Hash key | Source |
|---|---|
| `ingress_fingerprint` | Canonical input digest (Stage 1) |
| `chain_digest` | Hash chain (Stage 5) |
| `verdict_digest` | SHA-256 of stable verdict fields |

---

## Run Commands

```bash
# Run F1 replay tests only
cd ortus
pytest tests/test_f1_replay.py -v

# Run F1 + nsf preflight (blocks on cache/tmp noise)
python3 automation/nsf_preflight.py --strict && pytest tests/test_f1_replay.py -v

# Run all DRK pipeline tests
pytest tests/test_drk_pipeline.py tests/test_f1_replay.py -v
```

---

## Test Coverage

| Test class | What it proves |
|---|---|
| `TestF1IdenticalInputs` | Identical inputs → identical verdict, evidence hashes, replay=True |
| `TestF1ReplayMismatch` | Input divergence is detected (review_id, artifact, timestamp, policy) |
| `TestF1EdgeCases` | Determinism holds across unicode, empty, numeric, nested artifacts |
| `TestF1ReplayReport` | Replay report structure is valid and JSON-serializable |

---

## Replay Artifact Format

When replay is verified, the output report structure is:

```json
{
  "test": "F1 deterministic replay",
  "baseline_run": {
    "review_id": "rev_f1_baseline_001",
    "status": "accept",
    "reason_codes": ["UNK001"],
    "evidence_hashes": {
      "ingress_fingerprint": "<hex>",
      "chain_digest": "<hex>",
      "verdict_digest": "<hex>"
    }
  },
  "replay_run": { ... },
  "match": true,
  "mismatch_detail": null
}
```

---

## Verify Determinism Manually

```python
from drk_pipeline import DRKPipeline
import json, hashlib

artifact = {"title": "Test", "body": "Content", "version": "1.0.0"}
ts = "2026-03-26T12:00:00Z"

p1 = DRKPipeline(artifact=artifact, review_id="rev_manual", emitted_at=ts, policy_context={})
p2 = DRKPipeline(artifact=artifact, review_id="rev_manual", emitted_at=ts, policy_context={})

r1 = p1.run()
r2 = p2.run()

print("Match:", p1.replay(p2))  # True
print("Ingress fp:", r1["trace"][0]["fingerprint"])
print("Ingress fp:", r2["trace"][0]["fingerprint"])  # identical
```

---

## Files Changed

- `tests/test_f1_replay.py` — F1 replay test suite (new)
- `docs/F1_DETERMINISTIC_REPLAY.md` — This document

---

## Known Gaps (F1 Stage 1 MVP)

1. **No cross-process replay** — tests run in same Python process; distributed replay (separate workers, separate machines) not covered.
2. **No timestamp drift fuzzing** — deterministic input uses pinned `emitted_at`; real wall-clock drift scenarios not simulated.
3. **No schema evolution** — changing `schema_path` between runs with otherwise identical inputs not tested.
4. **No performance regression baseline** — F1 does not track execution time; a future F2 would establish latency SLOs.
5. **No long-chain hash verification** — chain_digest is computed but its cryptographic chaining (previous → current) is not independently verified.
6. **Evidence hashes limited to DRK pipeline** — other Ortus stages (B3, C4, D4) emit their own artifacts; cross-stage hash correlation is out of F1 scope.
