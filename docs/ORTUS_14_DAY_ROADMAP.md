# Project Ortus — 14-Day Production Artifact Roadmap

> **Baseline date:** 2026-03-18
> **Scope:** Take Ortus from prototype (5 artifact lanes, schema-backed, CI-wired) to production-grade evidence system with full governance, testing, and operational maturity.

---

## Phase 1: Foundations / Legal / Docs (Days 1–3)

### Day 1 — Project Charter and Compliance Baseline

**Objective:** Establish project authority, scope boundaries, and compliance posture.

**Required Artifacts:**

1. `docs/PROJECT_CHARTER.md` — mission statement, stakeholder RACI, success criteria, out-of-scope boundaries
2. `docs/COMPLIANCE_MATRIX.md` — map each artifact lane to applicable compliance frameworks (SOC 2 Type II evidence, grant-reporting requirements, internal audit standards)
3. `schemas/meta/artifact_provenance.schema.json` — extend provenance model: add `pipeline_version`, `generator_commit_sha`, `environment_hash` fields to all lane schemas

**Definition of Done:**
- [ ] Charter reviewed and signed-off marker in governance packet
- [ ] Compliance matrix covers all 5 lanes with at least one framework mapping each
- [ ] Provenance schema draft validates against existing example artifacts (backwards-compatible)
- [ ] All docs committed to `ortus/docs/` with front-matter metadata

---

### Day 2 — Data Classification and Retention Policy

**Objective:** Codify what data Ortus handles, how it's classified, and how long artifacts are retained.

**Required Artifacts:**

1. `docs/DATA_CLASSIFICATION.md` — classify each artifact lane (public/internal/confidential), define PII boundary rules
2. `docs/RETENTION_POLICY.md` — artifact TTL per lane, archive strategy (cold storage after N days), deletion procedures
3. `schemas/meta/retention_labels.schema.json` — machine-readable retention metadata embedded in manifests

**Definition of Done:**
- [ ] Every lane has an explicit classification level assigned
- [ ] Retention periods defined with rationale (regulatory or operational)
- [ ] Retention labels schema integrates with `build_manifest.py` output
- [ ] No PII exists in any example or generated artifact (re-confirmed via grep sweep)

---

### Day 3 — Threat Model and Security Baseline

**Objective:** Document threat surface, establish security controls, define trust boundaries.

**Required Artifacts:**

1. `docs/THREAT_MODEL.md` — STRIDE-based threat model covering: artifact tampering, schema drift injection, CI pipeline compromise, unauthorized lane execution
2. `docs/SECURITY_CONTROLS.md` — control catalog extending CTRL-001/002/003 with new controls: CTRL-004 (provenance chain verification), CTRL-005 (generator integrity check via commit SHA)
3. `schemas/governance_packet.schema.json` (v2) — add `security_controls` array with `threat_ref` cross-links
4. `.github/workflows/security-scan.yml` — baseline CI job: schema validation + artifact sanitization check + SAST placeholder

**Definition of Done:**
- [ ] Threat model covers at least 8 specific threats with mitigations
- [ ] CTRL-004 and CTRL-005 have testable pass/fail criteria
- [ ] Governance schema v2 backwards-compatible with v1 packets
- [ ] Security scan workflow runs green on current artifact set

---

## Phase 2: Core Architecture (Days 4–6)

### Day 4 — Pipeline Orchestration Engine

**Objective:** Replace sequential script execution with a proper orchestration layer that supports dependency resolution, retry, and lane isolation.

**Required Artifacts:**

1. `src/orchestrator.py` — DAG-based pipeline runner: defines lane execution order, handles partial failures, emits structured run logs
2. `schemas/meta/run_log.schema.json` — schema for pipeline execution logs (step name, status, duration_ms, error detail)
3. `src/config.py` — centralized configuration: lane registry, output paths, retry policy, feature flags
4. `tests/test_orchestrator.py` — unit tests for DAG resolution, failure isolation, retry logic

**Definition of Done:**
- [ ] Orchestrator executes all 5 lanes in correct dependency order
- [ ] Single lane failure does not block other lanes (proven by test)
- [ ] Run log artifact generated on every execution, validates against schema
- [ ] Local execution produces identical output to current `scripts/` direct invocation

---

### Day 5 — Schema Registry and Versioning

**Objective:** Formalize schema lifecycle — versioning, compatibility checks, migration path.

**Required Artifacts:**

1. `src/schema_registry.py` — loads, validates, and version-checks all schemas at pipeline startup; rejects incompatible schema changes
2. `schemas/SCHEMA_CHANGELOG.md` — version history for each schema with breaking/non-breaking annotations
3. `tests/test_schema_compat.py` — automated backward-compatibility tests: old examples must validate against new schemas
4. `schemas/meta/schema_manifest.json` — registry manifest listing schema ID, version, hash, lane binding

**Definition of Done:**
- [ ] All 4 lane schemas have explicit version tags (semver in `$id`)
- [ ] Breaking change to any schema is detected and rejected by CI
- [ ] All existing examples pass validation against updated schemas
- [ ] Schema manifest auto-generated and included in integrity bundle

---

### Day 6 — Artifact Storage Abstraction

**Objective:** Decouple artifact generation from storage destination. Support local filesystem + GitHub artifact upload + future cloud targets.

**Required Artifacts:**

1. `src/storage.py` — storage backend interface with `LocalStorage` and `GitHubArtifactStorage` implementations
2. `src/integrity.py` — refactored `build_manifest.py` as a library module with streaming SHA-256, storage-agnostic
3. `tests/test_storage.py` — tests for both backends: write, read-back, integrity verification round-trip

**Definition of Done:**
- [ ] `LocalStorage` produces byte-identical output to current `scripts/build_manifest.py`
- [ ] `GitHubArtifactStorage` adapter compiles and has interface parity (upload tested via mock)
- [ ] Integrity module produces identical checksums to current `checksums.sha256`
- [ ] Storage backend selectable via `config.py` without changing generator code

---

## Phase 3: Implementation Modules (Days 7–9)

### Day 7 — Generator Refactor and Lane SDK

**Objective:** Standardize generators into a common lane SDK so new evidence lanes can be added with minimal boilerplate.

**Required Artifacts:**

1. `src/lane_sdk.py` — base `Lane` class: `generate()`, `validate()`, `metadata()` contract; handles run_id injection, timestamp normalization, schema validation
2. `src/lanes/governance.py` — governance lane migrated to SDK (currently inline in CI YAML)
3. `src/lanes/grading.py` — grading lane migrated from `scripts/grading_summary.py`
4. `src/lanes/validation.py` — validation lane migrated from `scripts/validation_receipts.py`
5. `src/lanes/simulation.py` — simulation lane migrated from `scripts/simulation_traces.py`

**Definition of Done:**
- [ ] All 4 lane generators implement `Lane` base class
- [ ] Governance lane extracted from CI YAML into standalone module
- [ ] Each lane self-validates output against its schema before returning
- [ ] Output of migrated lanes is byte-identical to `scripts/` originals (given same seed + run_id)

---

### Day 8 — Claude Code Integration Layer

**Objective:** Formalize the AI-augmented lane execution path. Structure prompts, output parsing, and guardrails.

**Required Artifacts:**

1. `src/claude_lane.py` — wrapper: loads prompt template, invokes Claude Code CLI, captures output, validates against schema, commits if clean
2. `automation/prompts/` (v2) — rewritten prompts with explicit output schema references, role instructions, and safety boundaries
3. `src/guardrails.py` — post-generation checks: PII scan, schema validation, diff-size limits, anomaly detection on numeric fields
4. `tests/test_guardrails.py` — unit tests with known-bad payloads (PII injected, schema violations, oversized diffs)

**Definition of Done:**
- [ ] Claude lane wrapper produces schema-valid output for all 4 prompt types
- [ ] Guardrails reject payloads with synthetic PII (tested)
- [ ] Guardrails reject schema-invalid output (tested)
- [ ] Prompt v2 files include explicit `## Expected Output Schema` section

---

### Day 9 — Monitoring and Observability

**Objective:** Instrument the pipeline for operational visibility. Structured logging, health metrics, alerting hooks.

**Required Artifacts:**

1. `src/telemetry.py` — structured JSON logger: pipeline start/end, lane timing, error classification, artifact counts
2. `schemas/meta/health_report.schema.json` — daily health report schema: lane statuses, timing percentiles, failure rates, drift indicators
3. `src/health_reporter.py` — generates daily health report as an artifact (becomes the 6th lane)
4. `automation/alerts.yml` — alert rule definitions: lane failure > 2 consecutive, integrity mismatch, schema drift detected

**Definition of Done:**
- [ ] Every pipeline run produces a `health_report.json` in `artifacts/monitoring/`
- [ ] Health report validates against its schema
- [ ] Telemetry logs are JSON-structured and parseable by standard log aggregators
- [ ] Alert rules cover the top 5 failure modes from threat model

---

## Phase 4: Validation / Testing (Days 10–12)

### Day 10 — End-to-End Test Suite

**Objective:** Prove the complete pipeline works as a unit, not just individual lanes.

**Required Artifacts:**

1. `tests/e2e/test_full_pipeline.py` — orchestrator → all lanes → integrity seal → health report; asserts all artifacts present and valid
2. `tests/e2e/test_partial_failure.py` — inject failures into 1-2 lanes, verify remaining lanes complete and integrity manifest reflects partial state
3. `tests/e2e/test_idempotency.py` — run pipeline twice with same seed/run_id, assert byte-identical output
4. `tests/conftest.py` — shared fixtures: temp artifact directories, mock storage backends, deterministic seeds

**Definition of Done:**
- [ ] Full pipeline E2E test passes in < 30 seconds
- [ ] Partial failure test proves lane isolation
- [ ] Idempotency test proves determinism
- [ ] All tests runnable with `python -m pytest tests/` (zero external dependencies)

---

### Day 11 — Schema Conformance and Fuzz Testing

**Objective:** Validate schemas are robust and generators handle edge cases.

**Required Artifacts:**

1. `tests/schema/test_conformance.py` — validate every example file against its schema; validate every generated artifact against its schema
2. `tests/schema/test_edge_cases.py` — boundary values: empty cohorts, zero-count grades, maximum trace arrays, unicode in string fields
3. `tests/fuzz/test_generator_fuzz.py` — property-based tests (hypothesis-style with stdlib random): random seeds, random run IDs, verify output always validates
4. `scripts/validate_all.py` — standalone validation script: point at any `artifacts/` directory and get pass/fail per lane

**Definition of Done:**
- [ ] 100% of example files pass schema conformance
- [ ] Edge case tests cover at least 3 boundary conditions per lane
- [ ] Fuzz tests run 100 iterations per lane with zero schema violations
- [ ] `validate_all.py` works as a standalone audit tool

---

### Day 12 — Governance Simulation and Audit Dry Run

**Objective:** Simulate a real audit scenario. Generate a full evidence package and walk through it as an auditor would.

**Required Artifacts:**

1. `tests/audit/test_audit_trail.py` — verify every artifact links back to run_id, verify integrity checksums match, verify governance packet references correct controls
2. `docs/AUDIT_RUNBOOK.md` — step-by-step guide for an auditor: how to verify a day's output, where to find each evidence type, how to validate checksums independently
3. `artifacts/audit-simulation/` — complete artifact set from a simulated "audit day" run with all lanes producing data

**Definition of Done:**
- [ ] Audit trail test follows a run_id through all 6 artifacts and finds consistent references
- [ ] Checksums independently verifiable with `sha256sum -c`
- [ ] Audit runbook is self-contained (an external auditor could follow it without Ortus knowledge)
- [ ] Simulated audit day artifacts committed as reference baseline

---

## Phase 5: Integration / Polish (Days 13–14)

### Day 13 — CI/CD Hardening and Deployment

**Objective:** Production-grade CI configuration. Branch protections, test gates, artifact promotion workflow.

**Required Artifacts:**

1. `.github/workflows/ortus-ci.yml` — unified CI: lint → schema compat → unit tests → E2E tests → artifact generation → integrity verification
2. `.github/workflows/ortus-promote.yml` — artifact promotion: daily artifacts pass validation → tagged release → archive to long-term storage path
3. `docs/RUNBOOK.md` — operational runbook: how to trigger manual runs, how to debug lane failures, how to roll back a bad artifact day, escalation contacts
4. `scripts/ci_preflight.sh` — pre-commit/pre-push checks: schema validation, Python syntax, artifact directory structure

**Definition of Done:**
- [ ] CI pipeline runs all tests and blocks merge on failure
- [ ] Promotion workflow creates tagged releases with artifact bundles
- [ ] Runbook covers the 5 most common operational scenarios
- [ ] Pre-flight script runs in < 5 seconds and catches common errors

---

### Day 14 — Documentation, Handoff, and Launch Readiness

**Objective:** Ensure the system is fully documented, handoff-ready, and operational from day one.

**Required Artifacts:**

1. `docs/ARCHITECTURE.md` — comprehensive architecture doc: system context diagram, component boundaries, data flow, decision log
2. `docs/OPERATIONS_GUIDE.md` — day-to-day operations: monitoring dashboards, alert response, adding new lanes, schema update process
3. `CHANGELOG.md` — complete changelog from Day 1 through Day 14
4. `docs/LAUNCH_CHECKLIST.md` — go/no-go checklist: all tests passing, all schemas versioned, all docs reviewed, governance packet approved, retention policy active

**Definition of Done:**
- [ ] Architecture doc includes Mermaid diagrams for system context, component, and data flow views
- [ ] Operations guide covers adding a new lane end-to-end
- [ ] Launch checklist has zero open items
- [ ] Final governance packet generated with status `approved`

---

## Section 2: Architecture Baseline (Days 1–3)

### System Context

```mermaid
C4Context
    title Project Ortus — System Context

    Person(auditor, "Auditor", "External or internal reviewer")
    Person(ops, "Operations", "Pipeline operator, monitors daily runs")
    Person(gov, "Governance", "Approves evidence packets")

    System(ortus, "Project Ortus", "Daily evidence-generation pipeline producing schema-backed, integrity-sealed artifacts")

    System_Ext(github, "GitHub Actions", "CI/CD execution environment")
    System_Ext(claude, "Claude Code CLI", "AI-augmented generation for select lanes")
    System_Ext(storage, "Artifact Archive", "Long-term artifact storage")

    Rel(ops, ortus, "Triggers runs, monitors health")
    Rel(gov, ortus, "Reviews and approves governance packets")
    Rel(auditor, ortus, "Verifies evidence packages")
    Rel(ortus, github, "Executes via scheduled/manual workflows")
    Rel(ortus, claude, "AI-augmented lane execution")
    Rel(ortus, storage, "Archives daily artifact bundles")
```

### Component Boundaries

```
┌──────────────────────────────────────────────────────────────────┐
│                        ORCHESTRATION LAYER                       │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌────────────────┐  │
│  │  Config   │  │   DAG    │  │  Runner  │  │  Telemetry     │  │
│  │  Loader   │──│ Resolver │──│  Engine  │──│  + Health Rpt  │  │
│  └──────────┘  └──────────┘  └──────────┘  └────────────────┘  │
├──────────────────────────────────────────────────────────────────┤
│                         LANE SDK LAYER                           │
│  ┌─────────┐ ┌─────────┐ ┌──────────┐ ┌──────────┐ ┌────────┐ │
│  │Governanc│ │ Grading │ │Validation│ │Simulation│ │ Health │ │
│  │  Lane   │ │  Lane   │ │  Lane    │ │  Lane    │ │  Lane  │ │
│  └────┬────┘ └────┬────┘ └────┬─────┘ └────┬─────┘ └───┬────┘ │
│       │           │           │             │           │       │
│  Each lane: generate() → validate() → metadata()               │
├──────────────────────────────────────────────────────────────────┤
│                       SCHEMA REGISTRY                            │
│  ┌───────────────┐  ┌──────────────────┐  ┌──────────────────┐  │
│  │ Schema Loader  │  │ Version Checker  │  │ Compat Validator │  │
│  └───────────────┘  └──────────────────┘  └──────────────────┘  │
├──────────────────────────────────────────────────────────────────┤
│                       INFRASTRUCTURE                             │
│  ┌──────────────┐  ┌──────────────────┐  ┌──────────────────┐   │
│  │   Storage     │  │    Integrity     │  │   Guardrails     │   │
│  │  (Local/GH)   │  │ (SHA-256 Seal)  │  │  (PII/Schema)    │   │
│  └──────────────┘  └──────────────────┘  └──────────────────┘   │
└──────────────────────────────────────────────────────────────────┘
```

### Data Flow

```mermaid
sequenceDiagram
    participant Trigger as Trigger (Cron/Manual)
    participant Orch as Orchestrator
    participant Registry as Schema Registry
    participant Lane as Lane (×5)
    participant Guard as Guardrails
    participant Integrity as Integrity Sealer
    participant Storage as Storage Backend
    participant Gov as Governance Packet

    Trigger->>Orch: Start run (run_id, timestamp)
    Orch->>Registry: Load & validate all schemas
    Registry-->>Orch: Schema set (versioned)

    loop For each lane in DAG order
        Orch->>Lane: generate(run_id, config)
        Lane-->>Orch: Raw artifact JSON
        Orch->>Guard: validate(artifact, schema)
        Guard-->>Orch: pass/fail + findings
        alt Pass
            Orch->>Storage: store(lane, artifact)
        else Fail
            Orch->>Orch: Log failure, continue next lane
        end
    end

    Orch->>Integrity: seal(all stored artifacts)
    Integrity-->>Orch: manifest.json + checksums.sha256
    Orch->>Storage: store(integrity bundle)

    Orch->>Gov: generate governance packet (controls, approvals)
    Gov-->>Storage: store(governance packet)

    Orch->>Storage: store(health_report, run_log)
```

### Governance and Security Considerations

#### Trust Boundaries

| Boundary | Inside | Outside | Control |
|---|---|---|---|
| **Generator boundary** | Lane SDK code, schemas | Claude Code output, external data | Guardrails validate all output against schema + PII scan |
| **Integrity boundary** | Sealed artifacts with checksums | Pre-seal artifact state | SHA-256 manifest covers all files; tamper = checksum mismatch |
| **CI boundary** | GitHub Actions runners | Self-hosted runners, local dev | Workflow permissions scoped to repo; secrets via GitHub encrypted secrets |
| **Approval boundary** | Automated pipeline output | Human governance decisions | Dual-role approval required; machine-parseable status codes |

#### Security Controls (Baseline)

| ID | Control | Verification Method |
|---|---|---|
| CTRL-001 | Schema compatibility (JSON Schema Draft 2020-12) | Automated: `schema_registry.py` validates at startup |
| CTRL-002 | Artifact completeness (manifest file count) | Automated: `build_manifest.py` counts and lists |
| CTRL-003 | Sanitization (no PII in examples) | Automated: grep sweep + `guardrails.py` PII patterns |
| CTRL-004 | Provenance chain verification | Automated: `generator_commit_sha` matches HEAD at build time |
| CTRL-005 | Generator integrity (commit SHA) | Automated: diff between expected and actual generator hash |

#### Key Design Decisions for Days 1–3

1. **Zero external dependencies** — all generators use Python stdlib only. This eliminates supply chain risk and simplifies audit scope.
2. **Schema-first development** — every new artifact type starts with a schema before any generator code is written. Schemas are the contract.
3. **Immutable artifacts** — once sealed by the integrity layer, artifacts are never modified. New runs produce new artifacts. This simplifies audit trail and retention.
4. **Lane isolation** — a failure in one lane must not prevent other lanes from executing. The orchestrator continues and records partial state in the manifest.
5. **Backwards compatibility** — schema changes in Days 1–3 (provenance extension, retention labels) must be additive only. Existing artifacts must continue to validate.

#### Day 1–3 Deliverable Summary

| Day | Primary Output | Depends On |
|---|---|---|
| 1 | Charter + Compliance Matrix + Provenance Schema | — |
| 2 | Data Classification + Retention Policy + Retention Schema | Day 1 (provenance model) |
| 3 | Threat Model + Security Controls v2 + Governance Schema v2 + Security CI | Day 1–2 (controls, classification) |

After Day 3, the project has: documented authority, compliance mappings, classified data, retention rules, a threat model, 5 security controls, and a CI security baseline — ready for the architecture buildout in Days 4–6.
