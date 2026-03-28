Here are the templates for Days 4–14 plus the script specs:

---

## Project Ortus — Day 4–14 Artifact Templates

---

### Day 4 — Pipeline Orchestration Engine

**`src/orchestrator.py`**
```python
"""DAG-based pipeline runner for Ortus artifact lanes."""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Callable

@dataclass
class LaneResult:
    lane: str
    status: str  # "success" | "failed" | "skipped"
    duration_ms: int = 0
    error: str | None = None

class Orchestrator:
    def __init__(self, config): ...
    def register(self, name: str, fn: Callable, deps: list[str] = []): ...
    def run(self, run_id: str) -> list[LaneResult]: ...
    def _resolve_dag(self) -> list[str]: ...
```

**`schemas/meta/run_log.schema.json`**
```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "run_log/v1.0.0",
  "type": "object",
  "required": ["run_id", "started_at", "lanes"],
  "properties": {
    "run_id": {"type": "string"},
    "started_at": {"type": "string", "format": "date-time"},
    "duration_ms": {"type": "integer"},
    "lanes": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["lane", "status", "duration_ms"],
        "properties": {
          "lane": {"type": "string"},
          "status": {"enum": ["success", "failed", "skipped"]},
          "duration_ms": {"type": "integer"},
          "error": {"type": "string"}
        }
      }
    }
  }
}
```

**`tests/test_orchestrator.py`**
```python
"""Tests for DAG resolution, failure isolation, retry logic."""
import pytest
from src.orchestrator import Orchestrator

def test_dag_respects_dependency_order(): ...
def test_single_lane_failure_does_not_block_others(): ...
def test_run_log_validates_against_schema(): ...
```

---

### Day 5 — Schema Registry and Versioning

**`src/schema_registry.py`**
```python
"""Loads, validates, and version-checks all schemas at startup."""
from pathlib import Path
import json

class SchemaRegistry:
    def __init__(self, schema_dir: Path): ...
    def load_all(self) -> dict: ...
    def check_compatibility(self, schema_id: str, old_hash: str) -> bool: ...
    def validate(self, data: dict, schema_id: str) -> list[str]: ...  # returns errors
```

**`schemas/SCHEMA_CHANGELOG.md`**
```markdown
---
title: Schema Changelog
last_updated: YYYY-MM-DD
---

# Schema Changelog

## governance_packet — v2.0.0 (YYYY-MM-DD)
- **Breaking:** added required `security_controls` array
- **Non-breaking:** added optional `pipeline_version`

## grading_summary — v1.1.0 (YYYY-MM-DD)
- **Non-breaking:** added optional `cohort_tags`
```

**`schemas/meta/schema_manifest.json`**
```json
{
  "generated_at": "YYYY-MM-DDTHH:MM:SSZ",
  "schemas": [
    {
      "id": "governance_packet/v2.0.0",
      "file": "schemas/governance_packet.schema.json",
      "sha256": "...",
      "lane": "governance",
      "breaking_from": "v1.0.0"
    }
  ]
}
```

---

### Day 6 — Artifact Storage Abstraction

**`src/storage.py`**
```python
"""Storage backend interface: Local and GitHub Artifact implementations."""
from abc import ABC, abstractmethod
from pathlib import Path

class StorageBackend(ABC):
    @abstractmethod
    def write(self, lane: str, filename: str, data: bytes) -> str: ...
    @abstractmethod
    def read(self, path: str) -> bytes: ...
    @abstractmethod
    def list(self, lane: str) -> list[str]: ...

class LocalStorage(StorageBackend): ...
class GitHubArtifactStorage(StorageBackend): ...
```

**`src/integrity.py`**
```python
"""Storage-agnostic SHA-256 manifest builder (replaces build_manifest.py)."""
import hashlib
from pathlib import Path

def compute_sha256(data: bytes) -> str: ...
def build_manifest(artifact_paths: list[Path]) -> dict: ...
def write_checksums(manifest: dict, output_path: Path) -> None: ...
```

---

### Day 7 — Lane SDK

**`src/lane_sdk.py`**
```python
"""Base Lane class — all evidence lanes implement this contract."""
from abc import ABC, abstractmethod
from dataclasses import dataclass

@dataclass
class LaneContext:
    run_id: str
    timestamp: str
    config: dict

class Lane(ABC):
    schema_id: str  # override in subclass

    @abstractmethod
    def generate(self, ctx: LaneContext) -> dict: ...

    def validate(self, artifact: dict) -> list[str]: ...  # returns schema errors
    def metadata(self) -> dict: ...
```

**`src/lanes/governance.py`**
```python
"""Governance lane — extracted from CI YAML, implements Lane SDK."""
from src.lane_sdk import Lane, LaneContext

class GovernanceLane(Lane):
    schema_id = "governance_packet/v2.0.0"

    def generate(self, ctx: LaneContext) -> dict:
        # TODO: migrate logic from run_claude_lane.sh governance path
        ...
```

---

### Day 8 — Claude Code Integration Layer

**`src/claude_lane.py`**
```python
"""Wrapper: prompt → Claude CLI → parse → guardrails → commit."""
import subprocess, json
from pathlib import Path

class ClaudeLane:
    def __init__(self, prompt_path: Path, schema_id: str): ...
    def run(self, ctx) -> dict: ...
    def _invoke_cli(self, prompt: str) -> str: ...
    def _parse_output(self, raw: str) -> dict: ...
```

**`src/guardrails.py`**
```python
"""Post-generation checks: PII, schema validity, diff size, anomalies."""
import re

PII_PATTERNS = [r"\b\d{3}-\d{2}-\d{4}\b", r"\b[\w.-]+@[\w.-]+\.\w+\b"]

def check_pii(artifact: dict) -> list[str]: ...
def check_schema(artifact: dict, schema_id: str) -> list[str]: ...
def check_diff_size(old: dict, new: dict, max_delta: float = 0.5) -> list[str]: ...
```

---

### Day 9 — Monitoring and Observability

**`src/telemetry.py`**
```python
"""Structured JSON logger for pipeline events."""
import json, logging, time
from dataclasses import dataclass, asdict

@dataclass
class PipelineEvent:
    event: str
    run_id: str
    lane: str | None = None
    duration_ms: int | None = None
    error: str | None = None

class Telemetry:
    def __init__(self, output_path): ...
    def emit(self, event: PipelineEvent): ...
    def flush(self): ...
```

**`automation/alerts.yml`**
```yaml
# Ortus alert rule definitions
alerts:
  - id: consecutive-lane-failures
    condition: "lane.failure_count >= 2 consecutive runs"
    lanes: [governance, grading, validation, simulation]
    action: notify

  - id: integrity-mismatch
    condition: "checksum_verify == false"
    action: block_promotion

  - id: schema-drift
    condition: "schema_hash != registry_hash"
    action: notify
```

---

### Day 10 — End-to-End Test Suite

**`tests/e2e/test_full_pipeline.py`**
```python
"""Full pipeline E2E: all lanes → integrity seal → health report."""
import pytest
from src.orchestrator import Orchestrator

def test_all_artifacts_present_and_valid(tmp_artifact_dir): ...
def test_pipeline_completes_under_30_seconds(tmp_artifact_dir): ...
def test_integrity_bundle_generated(tmp_artifact_dir): ...
```

**`tests/conftest.py`**
```python
"""Shared fixtures for all test suites."""
import pytest, tempfile
from pathlib import Path

@pytest.fixture
def tmp_artifact_dir():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)

@pytest.fixture
def deterministic_seed():
    return 42

@pytest.fixture
def mock_storage(tmp_artifact_dir):
    from src.storage import LocalStorage
    return LocalStorage(tmp_artifact_dir)
```

---

### Day 11 — Schema Conformance and Fuzz Testing

**`tests/schema/test_conformance.py`**
```python
"""Validate all example files and generated artifacts against schemas."""
import pytest
from pathlib import Path
from src.schema_registry import SchemaRegistry

EXAMPLE_DIR = Path("examples")

@pytest.mark.parametrize("lane", ["governance", "grading", "validation", "simulation"])
def test_example_validates(lane, schema_registry): ...

def test_all_generated_artifacts_valid(tmp_artifact_dir, run_pipeline): ...
```

**`scripts/validate_all.py`**
```python
"""Standalone audit tool: validate any artifacts/ directory."""
# Usage: python scripts/validate_all.py --dir artifacts/
import argparse, sys
from pathlib import Path

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    # validate each lane subdir, print pass/fail, exit 1 on any failure
```

---

### Day 12 — Governance Simulation and Audit Dry Run

**`tests/audit/test_audit_trail.py`**
```python
"""Verify every artifact traces back to run_id; checksums match."""
def test_run_id_consistent_across_all_artifacts(audit_day_dir): ...
def test_checksums_independently_verifiable(audit_day_dir): ...
def test_governance_packet_references_all_controls(audit_day_dir): ...
```

**`docs/AUDIT_RUNBOOK.md`**
```markdown
---
title: Audit Runbook
audience: External Auditor
---

# Ortus Audit Runbook

## 1. Locate the Day's Artifact Bundle
Artifacts live in `artifacts/YYYY-MM-DD/` organized by lane.

## 2. Verify Integrity
```bash
sha256sum -c artifacts/YYYY-MM-DD/integrity/checksums.sha256
```

## 3. Validate Each Lane Against Schema
```bash
python scripts/validate_all.py --dir artifacts/YYYY-MM-DD/ --strict
```

## 4. Verify Governance Packet Controls
Cross-reference `governance_packet.json` `.controls[]` against `docs/SECURITY_CONTROLS.md`.
```

---

### Day 13 — CI/CD Hardening

**`.github/workflows/ortus-ci.yml`**
```yaml
name: Ortus CI
on: [push, pull_request]
jobs:
  pipeline:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: python -m pytest tests/ -x
      - run: python scripts/validate_all.py --dir artifacts/ --strict
      - run: bash scripts/ci_preflight.sh
```

**`scripts/ci_preflight.sh`**
```bash
#!/usr/bin/env bash
# Pre-commit checks: schema validation, syntax, artifact structure
set -euo pipefail
python -m py_compile src/*.py src/lanes/*.py
python scripts/validate_all.py --dir examples/
echo "preflight: OK"
```

---

### Day 14 — Documentation and Launch Readiness

**`docs/LAUNCH_CHECKLIST.md`**
```markdown
---
title: Launch Checklist
status: open
---

# Launch Go/No-Go Checklist

- [ ] All pytest suites passing (zero failures)
- [ ] All schemas have semver `$id` tags
- [ ] Schema manifest regenerated and committed
- [ ] `validate_all.py` passes on `artifacts/` directory
- [ ] Governance packet `status: approved`
- [ ] Retention policy active and labels embedded in manifests
- [ ] AUDIT_RUNBOOK.md reviewed by simulated external auditor
- [ ] CHANGELOG.md entries complete for Days 1–14
- [ ] CI pipeline green on `main`
- [ ] Promotion workflow tested with dry-run
```

**`CHANGELOG.md`**
```markdown
# Changelog

All notable changes to Project Ortus.

## [Unreleased]

## [0.14.0] — YYYY-MM-DD (Day 14)
### Added
- Launch checklist, operations guide, architecture doc

## [0.1.0] — YYYY-MM-DD (Day 1)
### Added
- Project charter, compliance matrix, provenance schema
```

---

## Python Script Specs

### `generate_artifact.py`

**Purpose:** CLI entry point to generate one or all lanes for a given run.

```
Usage: python generate_artifact.py [OPTIONS]

Options:
  --lane TEXT        Lane name to run: governance|grading|validation|
                     simulation|health|all  [required]
  --run-id TEXT      Unique run identifier (default: UTC timestamp ISO8601)
  --output-dir PATH  Artifact output directory  [default: artifacts/]
  --config PATH      Config file path  [default: config.yml]
  --dry-run          Generate but do not write to disk
  --strict           Exit non-zero if any guardrail fails
  --seed INT         Deterministic seed for reproducible output

Exit codes: 0=success, 1=lane failure, 2=guardrail rejection, 3=schema error
```

Internally: instantiates `Orchestrator`, registers requested lanes, calls `run(run_id)`, writes outputs via `StorageBackend`, prints JSON run summary to stdout.

---

### `commit_with_message.py`

**Purpose:** Stage and commit generated artifacts with a structured commit message.

```
Usage: python commit_with_message.py [OPTIONS]

Options:
  --run-id TEXT      Run ID to commit (used in message body)  [required]
  --artifact-dir PATH  Directory of artifacts to stage  [default: artifacts/]
  --lane TEXT        Limit staging to one lane subdir (default: all)
  --message TEXT     Override commit subject line
  --dry-run          Print git commands without executing
  --sign             GPG-sign the commit (requires git config)

Commit message format:
  ortus: daily artifacts {YYYY-MM-DD} [run_id={run_id}]

  Lanes: governance, grading, validation, simulation, health, integrity
  Schema versions: governance_packet/v2.0.0, ...
  Integrity: checksums.sha256 verified OK

Exit codes: 0=committed, 1=nothing to commit, 2=git error, 3=integrity check failed
```

Internally: runs `git add` scoped to `--artifact-dir`, verifies checksums via `integrity.py` before committing, aborts with exit code 3 if integrity fails.
