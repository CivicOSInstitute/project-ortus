# OPS_BACKUP_RECOVERY_DRILL — Backup & Recovery Drill Procedure

**Stage:** Ortus Ops — Gap 6 Closure  
**Audience:** Operators, CI/CD pipelines, incident responders  
**Last updated:** 2026-03-28

---

## Purpose

The backup and recovery drill validates that Ortus can recover its evidence
ledger from stored artifacts. It replays each ledger entry through the DRK
pipeline and confirms the replay verdict matches the stored verdict bit-for-bit.

Running this drill regularly ensures:

1. Ledger artifacts are not corrupted
2. The DRK pipeline produces deterministic output (F1 contract)
3. Recovery paths are exercised and known to work
4. Degraded storage or pipeline changes are detected before they cause incidents

---

## Scope

| What is tested | What is NOT tested |
|---|---|
| Ledger artifact integrity via replay parity | Backup-to-external-storage copy/restore |
| DRK pipeline determinism contract | Full disaster recovery (separate runbook) |
| Drill automation and reporting | Cross-region replication |
| Artifact IDs and catalog completeness | Pipeline performance regression (see D3) |

---

## Prerequisites

- Python ≥ 3.10
- Ortus source mounted at `src/` (for DRKPipeline import)
- Ledger artifacts present at `artifacts/e3_ledger/artifacts/`
- Ledger index at `artifacts/e3_ledger/artifacts/_e3_index.json`
- No write access to the ledger is required (read-only drill)

---

## Running the Drill

### Full drill — all ledger artifacts

```bash
python scripts/run_recovery_drill.py --verbose
```

Report is written to `artifacts/ops/recovery_drill_report.json`.

### Single artifact drill

```bash
python scripts/run_recovery_drill.py --artifact-id rev_integ_01 --verbose
```

### Custom output path

```bash
python scripts/run_recovery_drill.py --output /tmp/drill_report.json
```

### Via shell wrapper (like J4 health report)

```bash
bash scripts/j4_health_report.sh   # J4 also runs the full test suite
```

---

## Report Schema

`artifacts/ops/recovery_drill_report.json`

```json
{
  "artifact": "recovery_drill_report",
  "version": 1,
  "drill_started_at": "2026-03-28T12:00:00Z",
  "drill_completed_at": "2026-03-28T12:00:43Z",
  "duration_s": 42.317,
  "pass": true,
  "replay_parity": true,
  "checked_artifact_ids": ["rev_integ_01"],
  "summary": {
    "total": 1,
    "passed": 1,
    "failed": 0
  },
  "results": [
    {
      "artifact_id": "rev_integ_01",
      "status": "pass",
      "parity": true,
      "mismatch_detail": null,
      "stored_verdict_digest": "<hex>",
      "replay_verdict_digest": "<hex>",
      "duration_ms": 31.4,
      "error": null
    }
  ]
}
```

### Field definitions

| Field | Type | Description |
|---|---|---|
| `pass` | bool | Top-level drill result. True only when ALL artifacts pass. |
| `replay_parity` | bool | Alias for `pass`. Indicates replay produced identical verdicts. |
| `checked_artifact_ids` | string[] | Ordered list of all `review_id`s inspected. |
| `duration_s` | float | Wall-clock seconds for the full drill. |
| `drill_started_at` | ISO 8601 | Timestamp the drill began (UTC). |
| `drill_completed_at` | ISO 8601 | Timestamp the drill completed (UTC). |
| `results` | object[] | Per-artifact results, newest first. |
| `results[].artifact_id` | string | `review_id` of the ledger entry. |
| `results[].status` | string | `pass` \| `fail` \| `error` |
| `results[].parity` | bool\|null | True when stored and replay verdicts match. |
| `results[].mismatch_detail` | string\|null | Human-readable parity failure detail. |
| `results[].stored_verdict_digest` | string\|null | SHA-256 hex of stable verdict fields at storage time. |
| `results[].replay_verdict_digest` | string\|null | SHA-256 hex of stable verdict fields from replay. |
| `results[].duration_ms` | float\|null | Milliseconds for this single-artifact replay. |
| `results[].error` | string\|null | Error message if status is `error`. |

---

## Parity Check Logic

The replay parity check compares stable verdict fields:

- `review_id` — must match exactly
- `status` — must match exactly (`accept` / `reject` / `needs_review`)
- `reason_codes` — sorted comparison; both must have identical sorted lists
- `severity` — must match exactly
- `category` — must match exactly

Digest computation:
```
stable = { review_id, status, reason_codes (sorted), severity, category }
digest = SHA-256(canonical_json(stable))
```

---

## Artifact Sources

Artifacts are loaded in priority order:

1. `artifacts/e3_ledger/artifacts/<review_id>/artifact.json` — ledger entry
2. `artifacts/e3_ledger/artifacts/<review_id>/meta.json` — metadata (emitted_at, content_hash)

If the ledger index (`_e3_index.json`) is present, its `entries[].review_id` list
is used as the catalog. If absent, the script falls back to scanning the
`artifacts/e3_ledger/artifacts/` directory.

---

## Adding New Artifacts to the Drill

1. Create the artifact JSON under `artifacts/e3_ledger/artifacts/<review_id>/artifact.json`
2. Add an entry to `artifacts/e3_ledger/artifacts/_e3_index.json`:

```json
{
  "review_id": "<review_id>",
  "digest": "<hex>",
  "status": "accept",
  "emitted_at": "2026-03-28T12:00:00Z",
  "stored_at": "2026-03-28T13:00:00Z"
}
```

The drill picks it up on the next run automatically.

---

## Exit Codes

| Code | Meaning |
|---|---|
| 0 | Drill passed — all artifacts replayed with parity |
| 1 | Drill failed — one or more artifacts failed parity or were missing |
| 2 | Usage or setup error |

---

## CI/CD Integration

Add to your pipeline after ledger artifact creation:

```yaml
- name: Backup Recovery Drill
  run: python scripts/run_recovery_drill.py --verbose
  artifacts:
    paths:
      - artifacts/ops/recovery_drill_report.json
```

Parse `pass` from the report JSON to gate the pipeline.

---

## Relationship to Other Artifacts

| Related document | Relationship |
|---|---|
| `docs/F1_DETERMINISTIC_REPLAY.md` | F1 establishes the determinism contract; this drill enforces it on stored artifacts |
| `docs/E3_EVIDENCE_LEDGER.md` | Describes ledger structure; drill operates on ledger artifacts |
| `scripts/j4_health_report.sh` | J4 runs the full test suite; drill can be run as a separate ops gate |
| `artifacts/J4_HEALTH_REPORT.json` | J4 output; drill output goes to `artifacts/ops/recovery_drill_report.json` |

---

## Known Limitations

1. **No external backup restore** — drill replays from live ledger artifacts only; it does not simulate a full restore from cold storage.
2. **Default policy_context** — artifacts without an embedded `policy_context` field use a permissive default; this does not reflect all real scenarios.
3. **Single-process replay** — all replays run in the same Python process; parallel/distributed replay is out of scope.
4. **Artifact body extraction** — the drill uses envelope-stripping heuristics; very unusual artifact structures may not parse correctly.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `artifact.json not found` | Ledger entry missing artifact file | Ensure `_e3_index.json` and artifact files are co-located |
| `no verdict found` | Corrupt artifact file | Re-emit the ledger entry via DRK pipeline |
| Parity mismatch on `reason_codes` | Policy_context drift or schema change | Pin schema version and policy_context in artifact |
| ImportError on `drk_pipeline` | `src/` not in PYTHONPATH | Run from repo root; script bootstraps its own path |
