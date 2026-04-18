# Project Ortus White Paper
## Comprehensive Architecture Proposal for High-Assurance Public-Sector Deployment

**Version:** 2.0  
**Prepared for:** NSA grant review context  
**Repository path:** `ortus/docs/WHITEPAPER.md`

---

## Executive Summary
Project Ortus is a governance-first, architecture-driven framework for producing verifiable technical artifacts under strict institutional controls. Its design objective is not simply to accelerate output, but to make AI-assisted production *auditable, reproducible, and policy-safe* in environments where external review, legal defensibility, and operational continuity are mandatory.

At the center of Ortus is the **DRK Engine (Deterministic Review Kernel)**, a deterministic acceptance layer that enforces schema contracts, policy gates, provenance capture, and review artifacts before any output is eligible for integration. The broader system separates control-plane decisions from data-plane execution, captures evidence as a first-class product, and supports independent replay by auditors.

This paper defines the architecture in ten sections: principles, problem statement, strategic differentiation, system architecture, DRK internals, core components, integration model, governance and assurance, mission use cases, and implementation roadmap.

---

## 1) Principles

1. **Deterministic by default**  
   Equivalent inputs produce equivalent outputs. No hidden state, no probabilistic drift in governance decisions.

2. **Fail-safe by default**  
   Uncertain state, missing evidence, or policy ambiguity defaults to rejection. The system never guesses on behalf of the public.

3. **Deny-by-default integration**  
   The E4 Integration Gate blocks all inputs by default. Passage requires explicit, verifiable evidence.

4. **Provider-agnostic governance**  
   Any AI model or intelligence source may be connected. No source can bypass DRK and PRAESIDIUM controls. Governance remains invariant as models change.

5. **Evidence-bound outputs**  
   Every decision carries reason codes, deterministic traces, and audit artifacts. Auditability is structural, not optional.

6. **Controlled non-determinism**  
   Generative outputs are allowed for exploration and recommendation, but only deterministic, traceable, rule-bound outputs can be executed in public-service workflows.

7. **Build for scale**  
   The system is designed for concurrent operation across multiple municipalities with independent governance policies, high-volume decision throughput, independent layer scaling, long-term evidence growth, and zero-downtime model adapter swaps.

These principles supersede earlier versions. For the canonical text, see the project design principles document.

---

## 2) Problem Statement

AI-assisted engineering pipelines are now common, but most remain weak in institutional trust characteristics required by public-sector programs:

- weak provenance and poor replayability;
- inconsistent policy enforcement across teams;
- merged outputs with partial or missing validation evidence;
- opaque handoffs between generation, validation, and approval;
- limited ability to demonstrate deterministic control under audit.

In grant, defense, and regulatory settings, these gaps convert into unacceptable risk:

- inability to defend technical claims during review;
- legal/compliance exposure from undocumented decision paths;
- operational fragility when key operators are unavailable;
- low confidence in reproducibility across environments.

Project Ortus addresses this by binding generation, validation, governance, and evidence production into one governed lifecycle with explicit trust boundaries.

---

## 3) Strategic Differentiation

Ortus differs from typical CI/CD and generic “AI productivity” stacks in five material ways:

1. **Deterministic acceptance core**  
   DRK issues machine-readable verdicts (`accept`, `reject`, `needs-review`) based on fixed-stage evaluation.

2. **Evidence-native architecture**  
   Artifacts are incomplete until corresponding validation and governance evidence is emitted.

3. **Control-plane separation**  
   Policy decisions, approvals, and risk posture are isolated from artifact production logic.

4. **Schema-first interface discipline**  
   Integration contracts are explicit and versioned, reducing drift and hidden coupling.

5. **Governed extensibility**  
   Teams can extend domain adapters without bypassing mandatory baseline controls.

---

## 4) System Architecture

### 4.1 Layered Architecture

- **Control Plane:** policy definitions, approval workflows, risk levels, release gates.
- **Data Plane:** artifact generation, transformation, packaging, and delivery.
- **Validation Plane:** schema checks, tests, static analysis, determinism verification.
- **Evidence Plane:** immutable ledger objects, signed manifests, retention artifacts.

### 4.2 Logical Flow

```text
Ingress -> Normalization -> Generation -> DRK Review -> Governance Gate -> Integration -> Archive
                |                |             |               |               |
             Metadata         Artifacts      Verdicts       Approvals      Evidence bundle
```

### 4.3 Trust Boundaries

- **TB1 Human Intent Boundary:** operator requests and scoped authorization.
- **TB2 Generation Boundary:** all generated content treated as untrusted until DRK acceptance.
- **TB3 Integration Boundary:** only accepted, sealed artifacts can cross into downstream systems.
- **TB4 Evidence Boundary:** immutable records persist separately from mutable working state.

### 4.4 Resilience and Continuity

- idempotent pipeline stages with checkpointing;
- restart-safe execution contexts;
- deterministic rerun mode for audit replay;
- policy-safe degradation (hold instead of auto-merge under uncertainty).

### 4.5 Observability

- stage latency and queue depth;
- gate pass/fail rates by policy domain;
- reproducibility drift metrics;
- evidence completeness coverage;
- incident-oriented audit timelines.

---

## 5) DRK Engine

The **Deterministic Review Kernel (DRK)** is the acceptance authority for Ortus.

### 5.1 Responsibilities

- validate structure and semantics against active contracts;
- enforce mandatory policy gates;
- ensure provenance completeness;
- emit deterministic verdicts and reason codes;
- generate signed audit artifacts.

### 5.2 Pipeline Stages

1. **Ingress Canonicalization**  
   Normalize artifact payloads, metadata ordering, encoding, and environment descriptors.

2. **Contract Evaluation**  
   Validate against schema set and compatibility rules; reject on breaking mismatch.

3. **Quality Evaluation**  
   Execute required tests and static checks; classify hard vs soft failures.

4. **Policy Evaluation**  
   Apply governance policies (security, retention, approvals, data handling, role constraints).

5. **Provenance Synthesis**  
   Bind hash chain, tool/runtime versions, source pointers, and operator authorization record.

6. **Verdict Emission**  
   Output deterministic verdict object with severity, reason codes, and remediation guidance.

### 5.3 Policy Evaluation Model

- policy packs are versioned and signed;
- ordered rule execution with deterministic precedence;
- explicit `deny` and `requires-human-review` semantics;
- no silent fallback on missing policy context.

### 5.4 Key Management Interfaces

- KMS-backed signing keys for evidence attestations;
- key rotation support with historical chain continuity;
- role-scoped signing permission;
- tamper-evident signature validation at replay time.

### 5.5 Audit Artifacts

For each review, DRK emits:

- canonical input digest;
- rule execution trace;
- schema/test/policy result bundle;
- signed verdict object;
- reviewer-ready summary manifest.

### 5.6 Fail-Safe Behavior

DRK defaults to non-acceptance when:

- required evidence is missing;
- policy set is unavailable or unverifiable;
- integrity signatures fail;
- environment attestation is incomplete;
- deterministic replay diverges beyond allowed tolerance.

---

## 6) Core Components

1. **Orchestration Controller**  
   Coordinates stage sequencing, retries, checkpointing, and release state.

2. **Schema Registry**  
   Stores versioned contracts and compatibility metadata.

3. **Validation Runner**  
   Executes test suites and quality checks under controlled runtime profiles.

4. **Policy Engine Adapter**  
   Resolves policy packs and exposes rule-evaluation interface to DRK.

5. **Evidence Ledger**  
   Persists immutable review artifacts and signed manifests.

6. **Integration Gateway**  
   Enforces outbound contract and acceptance preconditions for external systems.

7. **Ops Telemetry Stack**  
   Captures metrics, logs, traces, and operational alerts tied to review IDs.

---

## 7) Integration Model

### 7.1 Integration Modes

- **CI/CD mode:** DRK gates pull-request and pre-merge workflows.
- **Program review mode:** evidence bundles exported for independent evaluators.
- **Federated mode:** multiple teams share baseline policy while extending domain checks.

### 7.2 Interface Contracts

- JSON schema and typed manifest contracts for artifact exchange;
- stable verdict API (`review_id`, `status`, `reason_codes`, `evidence_uri`);
- backward-compatible adapter versioning.

### 7.3 Data Lifecycle

1. create draft artifact;  
2. run DRK review;  
3. emit signed evidence bundle;  
4. integrate accepted artifact;  
5. archive immutable records according to retention policy.

### 7.4 Reliability Controls

- retry-safe submission semantics;
- duplicate suppression by canonical digest;
- deterministic timeout and escalation behavior;
- integration deny-by-default for non-accepted artifacts.

---

## 8) Governance and Assurance

### 8.1 Governance Model

- role separation across author, reviewer, approver, and operator;
- least-privilege access to control-plane actions;
- explicit emergency override path with mandatory post-incident review.

### 8.2 Assurance Controls

- mandatory evidence completeness checks;
- scheduled replay audits for deterministic verification;
- policy drift monitoring and control attestation;
- versioned decision logs for legal defensibility.

### 8.3 Security Posture

- zero-trust assumptions between pipeline stages;
- signed artifacts and signed verdicts;
- controlled secret handling and key rotation;
- immutable audit record retention aligned with program requirements.

### 8.4 Measurable Targets

- 100% accepted artifacts include full evidence bundle;
- 0 critical-policy bypass at integration boundary;
- ≥99% deterministic replay equivalence for stable workloads;
- bounded mean verdict latency under production load profile.

---

## 9) Use Cases

1. **Grant-Funded Research Delivery**  
   Produce architecture, code, and compliance artifacts with auditable provenance for external reviewers.

2. **Defense/IC Technical Prototyping**  
   Support rapid iteration while preserving controlled acceptance and policy-safe integration.

3. **Regulated Infrastructure Documentation**  
   Generate and maintain controlled technical documentation with reproducible validation trails.

4. **Cross-Agency Collaboration**  
   Share artifacts through contract-bound interfaces while retaining local governance constraints.

5. **Incident Reconstruction and After-Action Review**  
   Replay decision lineage from immutable evidence objects to support root-cause and corrective planning.

---

## 10) Roadmap

### Phase 1 — Foundation (0–60 days)

- finalize core schemas and verdict contract;
- deploy baseline DRK stage pipeline;
- implement evidence ledger and signed manifests;
- establish policy pack v1 and governance roles.

### Phase 2 — Production Hardening (60–120 days)

- deterministic replay service;
- performance optimization and queue controls;
- expanded telemetry and operational runbooks;
- integration adapters for CI and review exports.

### Phase 3 — Assurance Expansion (120–210 days)

- federated policy model for multi-team operations;
- automated control attestation dashboards;
- red-team policy bypass testing and resilience drills;
- formal external evaluation package for grant/mission review.

### Phase 4 — Program Scale (210+ days)

- multi-environment deployment profile;
- advanced key management and rotation automation;
- long-term retention optimization and archival proofs;
- institutional onboarding kit for partner organizations.

---

## Closing Position
Project Ortus provides a credible architecture for high-assurance AI-enabled production: deterministic review, explicit trust boundaries, policy-safe integration, and independent auditability. In an NSA grant context, its core value is disciplined technical acceleration **without sacrificing governance, evidence integrity, or institutional control**.
