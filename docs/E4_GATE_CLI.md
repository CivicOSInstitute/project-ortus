# E4 Integration Gate — CLI Reference

## Overview

`scripts/e4_gate.py` is the standalone CLI entry point for the E4 Integration Gate.
It wraps `src/e4_integration_gate.evaluate_gate` and `evaluate_gate_with_verdict`
with a human-readable and machine-readable (JSON) output interface.

---

## Exit Codes

| Code | Meaning |
|------|---------|
| `0`  | Gate passed — `decision=pass` |
| `1`  | Gate blocked — `decision=block` |
| `2`  | Usage / input error |
| `3`  | Unexpected internal error |

---

## Subcommands

### `verdict` — Evaluate a Pre-Existing DRK Verdict

```
e4_gate.py verdict <VERDICT_JSON> [--ref <artifact-ref>] [--json-output]
```

Parses a DRK verdict (already emitted by the pipeline) and applies the gate
severity map. Does NOT re-run the DRK pipeline.

**Verdict JSON** must contain at minimum:
```json
{
  "status": "accept" | "reject" | "needs_review",
  "reason_codes": ["GVN001", ...],
  "review_id": "rev_..."
}
```

### `artifact` — Run Full DRK Pipeline + Gate

```
e4_gate.py artifact <ARTIFACT_JSON>
    [--ref <artifact-ref>]
    [--policy <POLICY_JSON>]
    [--require-policy-context]
    [--require-evidence-refs]
    [--json-output]
```

Runs the full 6-stage DRK pipeline (contract → quality → policy → provenance →
verdict emission) then applies the gate decision.

**Artifact JSON** must conform to `artifact.schema.json`:
```json
{
  "day": 1,
  "name": "foundation-day-01",
  "phase": "foundations",
  "status": "complete",
  "owner": "burt",
  "created_at": "2026-03-01T12:00:00Z"
}
```

---

## Global Flags

| Flag | Meaning |
|------|---------|
| `--json-output` | Emit machine-readable JSON to stdout; stderr suppressed |
| `--version` | Print `ortus-gate <ORTUS_VERSION> (gate <GATE_VERSION>)` and exit (exit 0) |
| `--help` | Show help for the overall CLI or a subcommand |

---

## `--validate-schema` — Self-Schema Validation Mode

For both `verdict` and `artifact` subcommands, the `--validate-schema` flag
causes the CLI to validate the input JSON against the appropriate schema
**before** running gate evaluation:

| Subcommand | Schema validated |
|-----------|-----------------|
| `verdict` | `drk_verdict.schema.json` |
| `artifact` | `artifact.schema.json` |

Validation is performed using `jsonschema` (ISO/IEC 11179 compatible).
If validation fails, the CLI exits with code `2` (usage error) and prints a
human-readable error message to stderr:

```
[ERROR] validate-schema: drk_verdict.schema.json validation failed: ...
```

In `--json-output` mode, the error is emitted as a JSON object:
```json
{"error": "...validation failed: <message>", "type": "usage"}
```

If the schema file itself is missing, the CLI also exits with code `2`.

> **When to use `--validate-schema`:**
> Use it in CI pipelines or when ingesting external verdict/artifact JSON
> to catch malformed payloads early, before they reach the gate logic.

---

## `--validate-schema` Examples

```bash
# Reject a verdict missing required fields (exit 2)
e4_gate.py --validate-schema verdict '{"status":"accept"}'
# → error: 'review_id' is a required property

# Pass a clean verdict
e4_gate.py --validate-schema verdict '{"status":"accept","reason_codes":[],"review_id":"rev_001"}'
# → gate evaluation runs normally

# Validate an artifact against artifact.schema.json
e4_gate.py --validate-schema artifact '{"day":1,"name":"test","phase":"foundations","status":"complete","owner":"ci","created_at":"2026-03-27T00:00:00Z"}'
# → gate evaluation runs normally
```

---

## Version Propagation

The CLI outputs two version fields in JSON output:

- `gate_version` — the gate engine version, sourced from `GATE_VERSION`
  in `src/e4_integration_gate.py`. This changes when gate logic changes.
- `ortus_version` — the overall Ortus release version, sourced from `ORTUS_VERSION`
  in `scripts/e4_gate.py`. This changes on formal releases.

Both are also emitted by `e4_gate.py --version`.

To upgrade the gate version across the project, change only `GATE_VERSION`
in `src/e4_integration_gate.py`. Both output paths (`--version` text and
`gate_version` in JSON) pick it up automatically.

---

## @file Input Behavior

All JSON arguments (`VERDICT`, `ARTIFACT`, `POLICY`) accept two forms:

1. **Literal JSON string** — paste the JSON directly on the command line:
   ```bash
   e4_gate.py verdict '{"status":"accept","reason_codes":[],"review_id":"rev_001"}'
   ```

2. **File path** — pass the path to a file containing JSON:
   ```bash
   e4_gate.py verdict /path/to/verdict.json
   ```
   The CLI first attempts to parse the argument as a literal JSON string.
   If that fails, it checks whether the argument is an existing file path
   and loads the JSON from that file. There is no `@` prefix required.

File paths are resolved relative to the current working directory.
Absolute paths work as well.

> **Note:** The `@file` syntax mentioned in some CLI tools (reading from stdin
> with an `@` prefix) is not used here. File detection is purely
> path-existence-based. To avoid accidental file reads, pass literal JSON or
> use an absolute path.

---

## JSON Output Schema

When `--json-output` is set, stdout is a single JSON object:

```json
{
  "decision": "pass" | "block",
  "passed": true | false,
  "verdict_status": "accept" | "reject" | "needs_review",
  "reason_codes": ["POL003", ...],
  "reason": "Gate blocked: DRK verdict is 'reject' ...",
  "reviewed_artifact_ref": "artifacts/doc.json",
  "review_id": "rev_...",
  "policy_context_supplied": true,
  "gate_action": "always_block" | "review_required" | "informational",
  "informational_route": true | false,
  "audit_record": { ... }
}
```

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `decision` | string | `"pass"` or `"block"` |
| `passed` | boolean | `true` iff `decision == "pass"` |
| `gate_version` | string | Gate engine version (single source: `GATE_VERSION` in `e4_integration_gate.py`) |
| `ortus_version` | string | Ortus release version (single source: `ORTUS_VERSION` in `e4_gate.py`) |
| `verdict_status` | string | DRK verdict status |
| `reason_codes` | string[] | Blocking reason codes |
| `reason` | string | Human-readable gate decision reason |
| `reviewed_artifact_ref` | string\|null | Artifact reference URI |
| `review_id` | string | Review session ID |
| `policy_context_supplied` | boolean | Whether policy context was supplied |
| `gate_action` | string | Severity-map action: `always_block`, `review_required`, `informational` |
| `informational_route` | boolean | `true` iff gate passed via informational (non-blocking) severity |
| `audit_record` | object | Full audit record (see below) |

### Audit Record Fields

| Field | Type | Description |
|-------|------|-------------|
| `audit_id` | string | Unique audit identifier |
| `audit_record_digest` | string | SHA-256 digest over canonical record content |
| `review_id` | string | Links to the review session |
| `decision` | string | `"pass"` or `"block"` |
| `verdict_status` | string | DRK verdict status |
| `reason_codes` | string[] | Reason codes that triggered the decision |
| `gate_action` | string | Severity-map action applied |
| `informational_route` | boolean | `true` iff informational pass |
| `reviewed_artifact_ref` | string\|null | Artifact reference |
| `emitted_at` | string | ISO-8601 UTC timestamp |
| `policy_context_supplied` | boolean | Whether policy context was supplied |
| `gate_version` | string | Gate engine version |

---

## Gate Action Semantics

The `gate_action` field is determined by the severity map for `needs_review`
(and unknown/None) verdict statuses:

| Action | Meaning |
|--------|---------|
| `always_block` | Blocks immediately — no exceptions |
| `review_required` | Blocks, but surfaces reason for operator review |
| `informational` | **Non-blocking** — gate opens, reason is logged |

> **Note:** `informational` verdicts do NOT represent a clean "accept" from the DRK
> pipeline. Downstream consumers MUST check `informational_route` to distinguish
> an accept-pass from an informational-pass.

`reject` verdicts always block regardless of individual reason-code severity-map
entries — the severity map is only consulted for `needs_review` and unknown/None
statuses.

---

## CI / Automation Invocation

### Local pytest run

```bash
cd ortus
python3 -m pytest tests/test_e4_gate_cli.py tests/test_e4_integration_gate.py -v
```

### Local strict preflight

```bash
cd ortus
python3 automation/nsf_preflight.py --strict
```

### Shell script / Makefile target

```bash
#!/bin/bash
# gates/check-e4.sh
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pytest tests/test_e4_gate_cli.py tests/test_e4_integration_gate.py -q
echo "E4 gate tests: PASS"
```

### CI YAML (GitHub Actions)

```yaml
- name: Run E4 Integration Gate tests
  run: |
    cd ortus
    python3 -m pytest tests/test_e4_gate_cli.py tests/test_e4_integration_gate.py -v --tb=short
```

### Version check

```bash
# Print version and exit (exit 0)
python3 scripts/e4_gate.py --version
# → ortus-gate 1.0.0 (gate 1.0.0)
```

### Single verdict check (shell)

```bash
# Pass case → exit 0
python3 scripts/e4_gate.py verdict '{"status":"accept","reason_codes":["UNK001"],"review_id":"rev_ci_001"}'
echo "Gate verdict: $?"   # expect 0

# Block case → exit 1
python3 scripts/e4_gate.py verdict '{"status":"reject","reason_codes":["POL003"],"review_id":"rev_ci_002"}'
echo "Gate verdict: $?"   # expect 1

# JSON output for parsing
python3 scripts/e4_gate.py --json-output verdict '{"status":"accept","reason_codes":["UNK001"],"review_id":"rev_ci_003"}' \
  | python3 -c "import sys,json; d=json.load(sys.stdin); exit(0 if d['passed'] else 1)"

# With self-schema validation (exit 2 if invalid)
python3 scripts/e4_gate.py --validate-schema verdict '{"status":"accept","reason_codes":["UNK001"],"review_id":"rev_ci_004"}'
```

### Single artifact check (shell)

```bash
ARTIFACT='{"day":1,"name":"ci-test","phase":"foundations","status":"complete","owner":"ci","created_at":"2026-03-01T00:00:00Z"}'

# Pass case
python3 scripts/e4_gate.py --json-output artifact "$ARTIFACT" | \
  python3 -c "import sys,json; d=json.load(sys.stdin); print('PASS' if d['passed'] else 'BLOCK')"

# With self-schema validation
python3 scripts/e4_gate.py --validate-schema --json-output artifact "$ARTIFACT" | \
  python3 -c "import sys,json; d=json.load(sys.stdin); print('gate_version:', d.get('gate_version'))"

# Invalid artifact (missing required fields) → exit 2
python3 scripts/e4_gate.py --validate-schema artifact '{"day":1}'
# → error: 'name' is a required property
```

---

## Smoke Runner

The **E4 Gate smoke runner** (`automation/e4_gate_smoke.py`) provides automated
CI smoke testing against a deterministic fixture set. It validates exit codes
and JSON structure for all `e4_gate.py` scenarios without requiring pytest.

```bash
# Human-readable smoke run
python3 automation/e4_gate_smoke.py

# Compact CI output (✓/✗ per fixture)
python3 automation/e4_gate_smoke.py --ci

# Verbose: show stdout/stderr on failure
python3 automation/e4_gate_smoke.py --verbose
```

**Exit codes:** `0` all pass · `1` one or more failures · `2` setup/invocation error

### Fixture index

| Fixture | Scenario | Expected |
|---------|----------|----------|
| `verdict_accept_clean.json` | `accept` + empty codes | PASS |
| `verdict_accept_with_codes.json` | `accept` + `UNK001` | PASS |
| `verdict_reject_pol003.json` | `reject` + `POL003` | BLOCK |
| `verdict_needs_review_gvn002.json` | `needs_review` + `GVN002` | BLOCK |
| `verdict_needs_review_qlt001.json` | `needs_review` + `QLT001` | informational PASS |
| `verdict_accept_invalid_status.json` | `status=UNKNOWN` | BLOCK |
| `artifact_clean.json` | Valid artifact | BLOCK (SCH001 — see known gaps) |
| `artifact_pii_notes.json` | Artifact + PII | BLOCK (SCH001 — see known gaps) |

### pytest smoke tests

```bash
# All smoke tests (recommended CI gate)
python3 -m pytest tests/test_e4_gate_smoke.py -v

# Smoke runner tests + fixture self-validation (40 cases)
python3 -m pytest tests/test_e4_gate_smoke.py -v --tb=short
```

---

## Files

| File | Role |
|------|------|
| `scripts/e4_gate.py` | CLI entry point |
| `src/e4_integration_gate.py` | Core gate logic |
| `src/drk_pipeline.py` | 6-stage DRK pipeline |
| `schemas/artifact.schema.json` | Artifact contract schema |
| `schemas/drk_verdict.schema.json` | Verdict contract schema |
| `artifacts/gate_policy_severity_map.json` | Severity map |
| `tests/test_e4_gate_cli.py` | CLI-level integration tests |
| `tests/test_e4_integration_gate.py` | Unit/integration gate tests |
| `tests/conftest.py` | Shared fixtures |
| `tests/fixtures/e4_gate/` | Deterministic smoke fixtures |
| `tests/test_e4_gate_smoke.py` | Smoke runner + fixture pytest tests |
| `automation/e4_gate_smoke.py` | Standalone CI smoke runner script |
| `docs/E4_INTEGRATION_GATE.md` | Gate design document |
