# Project Ortus — Daily Artifact and Assurance Pipeline

Project Ortus is a controlled evidence-generation system designed for grant-grade traceability, governance oversight, and simulation reproducibility.

## Architecture

The repository implements a daily artifact pipeline with five bundles:

1. **governance** — policy snapshots, board controls, change decisions
2. **grading** — rubric outcomes and trend summaries
3. **validation** — deterministic validation receipts for generated outputs
4. **simulation** — simulation traces with reproducibility metadata
5. **integrity** — manifest and SHA-256 checksums spanning all bundles

All generated artifacts are JSON and schema-backed to support downstream compliance and auditing.

## Governance and Control Model

- **Separation of concerns:** each evidence lane has a dedicated schema and generator path.
- **Deterministic metadata:** every bundle includes run id, UTC timestamp, and sanitized data labels.
- **Integrity-first publication:** manifest and checksums are produced last and include all generated files.
- **Operational cadence:** GitHub Actions runs daily and on demand with immutable workflow artifacts.

## Repository Layout

- `.github/workflows/ortus-daily-artifacts.yml` — daily generation and upload
- `schemas/` — JSON Schemas for governance, grading, validation, simulation
- `scripts/` — artifact generators and manifest/checksum tooling
- `examples/` — sanitized reference outputs for reviewers
- `artifacts/` — runtime output directories created by workflow/jobs

## Run Locally

```bash
python3 scripts/grading_summary.py --out artifacts/grading/grading_summary.json
python3 scripts/validation_receipts.py --out artifacts/validation/validation_receipts.json
python3 scripts/simulation_traces.py --out artifacts/simulation/simulation_traces.json
python3 scripts/build_manifest.py --root artifacts --out artifacts/integrity/manifest.json --checksums artifacts/integrity/checksums.sha256
```

## Compliance Notes

- Example payloads are sanitized and contain no PII.
- Schemas are draft 2020-12 compatible.
- All examples and generated outputs include provenance fields for external audit.
