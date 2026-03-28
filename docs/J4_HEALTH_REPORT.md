# J4 Health Report — Project Ortus

## Overview

The J4 health report is a machine-readable artifact (`artifacts/J4_HEALTH_REPORT.json`) produced by running the full Ortus test suite and capturing:

- **Suite summary**: total collected, passed, failed, skipped, wall-clock time
- **Module-level pass counts**: per-test-file counts with pass/fail breakdown
- **Drift signals**: modified source files, new untracked modules, schema changes
- **Preflight checks**: runtime, dependencies, collection sanity
- **Flaky/failure risk signals**: patterns indicating instability

## Producing the Report

```bash
cd /Users/AI-OPS/.openclaw/workspace-burt/ortus

# Full suite run (standard)
python3 -m pytest --tb=short -v

# Full suite run (quiet summary)
python3 -m pytest --tb=no -q

# With machine-readable output
python3 -m pytest --tb=no -q --json-report --json-report-file=artifacts/J4_HEALTH_REPORT.json
```

The curated artifact at `artifacts/J4_HEALTH_REPORT.json` is produced by the `scripts/j4_health_report.sh` generator and reviewed by a human before marking J4 complete.

## Reproduction Script

```bash
./scripts/j4_health_report.sh
```

Requires: `python3`, `pytest`.

## Current J4 Status

| Metric | Value |
|--------|-------|
| Total collected | 1716 |
| Total passed | 1716 |
| Total failed | 0 |
| Total skipped | 0 |
| Exit code | 0 |
| Wall clock | ~5.4s |
| Status | **GREEN** |

## Flaky Risk Signals

None detected. Determinism checks (`manifest_determinism`, `run_determinism`) clean across D1/D2/stress modules.

## Drift Signals

Schema files and source files have been modified since last commit. New modules (F4, H7, E5 adapters, seam validation) are untracked. Full diff in `artifacts/J4_HEALTH_REPORT.json` → `drift_signals`.
