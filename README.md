# Project Ortus — Daily Artifact and Assurance Pipeline

Project Ortus is a controlled evidence-generation system designed for grant-grade traceability, governance oversight, and simulation reproducibility. It produces deterministic, schema-backed JSON artifacts across five evidence lanes, suitable for downstream compliance and auditing.

## Architecture

The pipeline generates five artifact bundles on a daily cadence. Each bundle has a dedicated JSON Schema, a standalone generator script, and an isolated output directory.

| Bundle | Purpose | Generator |
|---|---|---|
| **governance** | Policy snapshots, board controls, change decisions | Inline workflow template |
| **grading** | Rubric outcomes and cohort trend summaries | `scripts/grading_summary.py` |
| **validation** | Deterministic validation receipts for generated outputs | `scripts/validation_receipts.py` |
| **simulation** | Simulation traces with reproducibility metadata | `scripts/simulation_traces.py` |
| **integrity** | SHA-256 manifest and checksums spanning all bundles | `scripts/build_manifest.py` |

### Architecture Diagram

```mermaid
flowchart TD
    subgraph Triggers
        CRON["Cron Schedule<br/>(daily 05:15 UTC)"]
        MANUAL["Manual Dispatch"]
    end

    subgraph Generators ["Artifact Generators"]
        GOV["Governance Packet<br/><i>governance_packet.schema.json</i>"]
        GRD["Grading Summary<br/><i>grading_summary.py</i>"]
        VAL["Validation Receipts<br/><i>validation_receipts.py</i>"]
        SIM["Simulation Traces<br/><i>simulation_traces.py</i>"]
    end

    subgraph Integrity ["Integrity Sealing"]
        MAN["build_manifest.py"]
        CHK["manifest.json +<br/>checksums.sha256"]
    end

    subgraph Outputs ["artifacts/"]
        O_GOV["governance/"]
        O_GRD["grading/"]
        O_VAL["validation/"]
        O_SIM["simulation/"]
        O_INT["integrity/"]
    end

    CRON --> GOV & GRD & VAL & SIM
    MANUAL --> GOV & GRD & VAL & SIM

    GOV --> O_GOV
    GRD --> O_GRD
    VAL --> O_VAL
    SIM --> O_SIM

    O_GOV & O_GRD & O_VAL & O_SIM --> MAN
    MAN --> CHK --> O_INT

    subgraph Schemas ["schemas/"]
        S1["governance_packet.schema.json"]
        S2["grading_summary.schema.json"]
        S3["validation_receipts.schema.json"]
        S4["simulation_trace.schema.json"]
    end

    S1 -.->|validates| O_GOV
    S2 -.->|validates| O_GRD
    S3 -.->|validates| O_VAL
    S4 -.->|validates| O_SIM
```

### Design Principles

- **Separation of concerns:** each evidence lane has a dedicated schema and generator path.
- **Deterministic metadata:** every bundle includes a run ID, UTC timestamp, and sanitized data labels. Generators use fixed random seeds for reproducibility.
- **Integrity-first publication:** the manifest and checksums are produced last and cover all other generated files.
- **Lane isolation:** individual lane failures do not block the rest of the pipeline.

## Repository Layout

```
.
├── .github/workflows/
│   ├── ortus-daily-artifacts.yml   # Daily generation and upload
│   └── ortus-claude-lane.yml       # AI-augmented lane runs (weekdays)
├── schemas/                        # JSON Schema Draft 2020-12 definitions
│   ├── governance_packet.schema.json
│   ├── grading_summary.schema.json
│   ├── simulation_trace.schema.json
│   └── validation_receipts.schema.json
├── scripts/                        # Python artifact generators
│   ├── grading_summary.py
│   ├── validation_receipts.py
│   ├── simulation_traces.py
│   └── build_manifest.py
├── automation/                     # Claude Code lane orchestration
│   ├── run_claude_lane.sh
│   └── prompts/
├── examples/                       # Sanitized reference outputs for reviewers
├── artifacts/                      # Runtime output (created by pipeline)
└── docs/
    └── architecture-and-governance.md
```

## Quick Start

### Prerequisites

- Python 3.11+ (standard library only — no third-party dependencies)
- Git

### Setup

```bash
git clone <repo-url> && cd project-ortus

# Create output directories
mkdir -p artifacts/{governance,grading,validation,simulation,integrity}
```

### Generate Artifacts Locally

Run the generators in order. The integrity step must come last because it checksums the other outputs.

```bash
# 1. Grading summary
python3 scripts/grading_summary.py --out artifacts/grading/grading_summary.json

# 2. Validation receipts
python3 scripts/validation_receipts.py --out artifacts/validation/validation_receipts.json

# 3. Simulation traces
python3 scripts/simulation_traces.py --out artifacts/simulation/simulation_traces.json

# 4. Integrity manifest and checksums (must run after all other generators)
python3 scripts/build_manifest.py --root artifacts \
  --out artifacts/integrity/manifest.json \
  --checksums artifacts/integrity/checksums.sha256
```

Each script accepts `--run-id <id>` to tag outputs with a custom run identifier (defaults to a generated ID).

### Verify Outputs

Compare your local artifacts against the reference examples:

```bash
# Check that generated files match expected schema structure
diff <(python3 -m json.tool artifacts/grading/grading_summary.json) \
     <(python3 -m json.tool examples/grading/grading_summary.json)

# Verify checksums
cd artifacts && sha256sum -c integrity/checksums.sha256
```

### Run the Full Pipeline End-to-End

The governance packet is generated inline by the CI workflow. To simulate the complete pipeline locally, generate the governance artifact first, then run the four scripts above.

## CI / GitHub Actions

### Daily Pipeline (`ortus-daily-artifacts.yml`)

- **Schedule:** runs at 05:15 UTC daily and on manual dispatch.
- **Runner:** `ubuntu-latest` with Python 3.11.
- **Steps:** creates output directories → generates all five bundles sequentially → uploads each bundle as a separate GitHub Actions artifact.
- Artifacts are immutable per run — no overwrites.

### Claude Code Lane (`ortus-claude-lane.yml`)

- **Schedule:** weekdays at 11:10 UTC and on manual dispatch with lane selection (`governance`, `grading`, `validation`, `simulation`, or `all`).
- **Runner:** self-hosted macOS with Claude Code CLI.
- **Steps:** reads lane-specific prompts from `automation/prompts/` → executes via Claude CLI → auto-commits if artifacts change.
- Uses a concurrency group to prevent simultaneous runs.

## Governance Controls

The pipeline validates three control points per run:

| Control | Check |
|---|---|
| **CTRL-001** | Schema compatibility against JSON Schema Draft 2020-12 |
| **CTRL-002** | Artifact completeness via manifest file inventory |
| **CTRL-003** | Sanitization review — no PII in reference examples |

Both operations and governance roles must approve before a run's status transitions to `approved`.

## Compliance Notes

- Example payloads are sanitized and contain no PII.
- Schemas conform to JSON Schema Draft 2020-12.
- All generated outputs include provenance fields (`run_id`, `generated_at_utc`) for external audit.
- Checksum files use the `sha256sum`-compatible format for independent tamper detection.

## Contributing

1. Fork the repository and create a feature branch.
2. Run the full local pipeline (see Quick Start) and verify outputs before opening a PR.
3. Ensure any new artifact types include a corresponding JSON Schema in `schemas/` and a sanitized example in `examples/`.
4. See `docs/architecture-and-governance.md` for detailed design rationale.
