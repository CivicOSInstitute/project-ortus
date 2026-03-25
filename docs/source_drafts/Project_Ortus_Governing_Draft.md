# Project Ortus — Governing Draft
### CivicOS Institute | Internal Governing Document — Not for External Distribution

---

## STATUS NOTE

This is the governing internal document for Project Ortus. It synthesizes the current
architecture, resolves all previously identified inconsistencies, and establishes the
versioned build sequence, governance structure, and canonical terminology for the project.

All terminology in this document draws from the Canonical Language Appendix (Part Seven).
When in doubt about a term's definition or scope, the appendix governs. All prior
documents whose language conflicts with this document are superseded.

---

## PART ONE: WHAT ORTUS IS

### 1.1 Core Definition

Project Ortus is CivicOS Institute's open-source neuro-symbolic governance architecture
for public-sector implementation discipline and controlled operational execution.

Ortus is neuro-symbolic in the precise sense that probabilistic models handle candidate
interpretation while deterministic controls govern admissibility and promotion — neither
substitutes for the other. LLMs assist ingestion and extraction. The Deterministic
Reasoning Kernel governs what is admitted, validated, and promoted into live execution.
The architecture is designed so that the neural component feeds the symbolic component
without ever replacing it.

At the center of the Ortus Core System is a Deterministic Reasoning Kernel (DRK) that
acts as the gatekeeper for validation, traceability, readiness control, and governed
deployment across government services and departments. A separate Law-as-Code Compiler
module — upstream of and distinct from the core — creates the structured rule database
on which the Ortus core system operates, translating legal, policy, procedural, and
administrative logic into computable rule artifacts.

Ortus exists to reduce the gap between institutional intent and safe operational
implementation by combining deterministic reasoning, structured governance, documentation
discipline, change control, rollback readiness, and long-horizon institutional memory
into one coherent open-source architecture.

---

### 1.2 What Ortus Is Not

Project Ortus is not:

- A vague AI moonshot or general-purpose language model product
- A catch-all incubator or innovation-theater wrapper
- A loose software marketplace for public-sector tools
- A substitution for existing institutional legal or policy authority
- A holding bucket for unrelated open-source or closed-source project lanes

---

### 1.3 The Problem Ortus Addresses

Civic and public-interest institutions routinely face a structural gap between three
things that should be connected but rarely are:

1. **Legal and policy intent** — statutes, ordinances, procedures, eligibility rules
2. **Operational implementation** — how those rules are actually executed by departments and agencies
3. **Governance discipline** — the change control, auditability, traceability, and
   rollback readiness that allow institutions to stand behind their systems over time

In most environments, these three layers are fragmented. Rules live in documents.
Implementation lives in ad hoc workflows, disconnected tools, and organizational memory.
Governance lives in aspirational policy rather than enforced architecture. The result
is implementation drift, weak traceability, poor change control, duplicated effort, and
limited institutional memory.

This is not a speculative problem. Government audit findings and public administration
research document it consistently. The GAO's 2022 High Risk designation of the U.S.
Unemployment Insurance system cited fragmented state-level rule administration —
inconsistent eligibility definitions, inability to propagate policy changes to live
systems, and insufficient audit infrastructure — as the direct cause of operational
collapse under pandemic-era conditions. The Portland City Auditor's 2021 review of the
city's building permit system found seven bureaus administering the same underlying
code under divergent interpretations, with no governing mechanism to produce consistent
outcomes. The OECD's 2020 research on rules as code documented the same structural gap
at the international level: policy implementation requires "repeated interpretation and
translation" at every stage, with no governed mechanism to preserve intent across that
chain.

The failures are not caused by inadequate law or insufficient staff. They are caused by
the absence of architecture — a governed operational layer that connects legal intent
to consistent, traceable, institutionally accountable execution.

Ortus is designed to close that gap. The evidentiary treatment is maintained in full
in the Need Evidence Log (internal) and synthesized in Section 6.1 of this document.

---

### 1.4 Operating Principles

- Determinism before discretion
- Transparency as architecture, not decoration
- Documentation before scale
- Controlled deployment over improvisation
- Rollback readiness before operational trust
- Auditability over hand-waving
- Institutional memory over founder dependency
- Mission fidelity over technical drift
- Modularity over monolith confusion
- Discipline over noise

---

## PART TWO: ARCHITECTURE

### 2.1 Architectural Doctrine

The architecture of Project Ortus is governed by a single organizing principle:

> *Every layer earns its place by strengthening execution, citizen outcomes,
> transparency, or institutional trust — without weakening control.*

Layers are not added because they are technically interesting. Modules are not admitted
because they add functionality. Complexity is not a virtue. The governing standard is
whether an addition makes the system more useful to operators, more accessible to
citizens, and more trustworthy to institutions.

---

### 2.2 The Layer Stack

Project Ortus moves through a defined sequence from source authority to live operational
deployment:

```
Source Law / Policy / Procedure / Administrative Logic
                     ↓
     Format-Agnostic Intake and Normalization
                     ↓
             Law-as-Code Compiler
                     ↓
    Compiled Rule Database / Registry / Graph
                     ↓
           Synthetic Citizen Layer
                     ↓
             Ortus Core System
                     ↓
    Deterministic Reasoning Kernel (DRK)
                     ↓
Governance, Readiness, and Promotion Controls
                     ↓
         Service Integration Layer
                     ↓
         CivicOS Ecosystem Modules
                     ↓
  Government Services / Departments / Agencies
```

> **Architectural note — compiler positioning:** The Law-as-Code Compiler is a distinct
> upstream module. It is not a layer inside the Ortus core system. Its job is to ingest
> source material and produce the structured database on which the core operates. The
> core system does not compile — it governs and reasons over compiled artifacts. This
> distinction must be maintained consistently across all public-facing materials.

> **Architectural note — DRK positioning:** The DRK sits inside the Ortus Core System as
> its validation and execution-gating mechanism. It is the hard edge of control within
> the core — not the entirety of the core, and not a layer above it.

---

### 2.3 Layer Descriptions

**Source Law / Policy / Procedure / Administrative Logic**

The upstream input layer. Includes statutes, ordinances, regulations, departmental
procedures, agency policies, eligibility criteria, administrative workflows, and
public-service process requirements. Ortus begins with source authority and institutional
rules that already exist or are formally adopted — it does not invent governing logic.

**Format-Agnostic Intake and Normalization**

The system should be permissive about source format and strict about authority, structure,
provenance, and admissibility. A PDF is not a rule. A DOCX is not logic. These are
containers carrying source material that must be extracted, normalized, and validated
before compilation. The intake stack accepts authorized source materials in formats
including PDF, DOCX, Markdown, text, HTML, spreadsheets, forms, and policy manuals
without requiring manual reauthoring before intake.

The practical doctrine:

> *Format agnostic at intake. Structure aware in normalization.
> Authority disciplined at compilation.*

**Law-as-Code Compiler**

The transformation layer. Takes source material and converts it into structured,
machine-usable rule artifacts while preserving traceability back to the source. Produces
structured rule sets, dependency trees, eligibility logic, process sequences, exception
pathways, trigger and validation conditions, source citations and trace links, conflict
flags, and change-control metadata. The compiler must not become a hidden policy author.

**Compiled Rule Database / Registry / Graph**

The governed substrate in which compiled logic lives, is queried, versioned, and
validated. Contains compiled rule packages, version history, provenance and source
mapping, inter-rule dependencies, exception hierarchies, readiness metadata, validation
receipts, governance flags, and simulation history.

**Synthetic Citizen Layer**

The simulation and governance-readiness layer. Sits between the compiled rule substrate
and the live operational core. Tests whether compiled rule packages are actually fit for
real-world use before they are promoted into governed execution. A rule set can be
technically valid and still fail horribly in real public use. This layer asks not just
"Can this run?" but "Should this be trusted in practice?"

**Ortus Core System**

The governed operational center of the architecture. Where validated and
governance-ready logic is admitted for controlled use. Responsible for rule-package
admission, environment controls, operational state management, deployment discipline,
trace generation, workflow orchestration, access-controlled execution, institutional
memory, rollback and release controls, and governance enforcement.

**Deterministic Reasoning Kernel (DRK)**

The gatekeeper for validation, traceability, readiness control, and governed execution.
Sits at the center of controlled decision logic inside the core system. Performs
deterministic rule validation, dependency checking, execution gating, decision trace
generation, readiness enforcement, escalation triggers, rollback compatibility checks,
exception-path control, output verification, and promotion control for governed
workflows. The part of the system that prevents live deployment from becoming sloppy,
stochastic, or unaccountable.

**Governance, Readiness, and Promotion Controls**

The control fabric responsible for institutional discipline. Readiness thresholds,
promotion gates, rollback policies, release discipline, incident review, SOP conformance
checks, chain-of-custody logging, audit review, access and role controls, environment
separation, and change management. Promotion into live use must be earned, documented,
and reversible.

**Service Integration Layer**

Connects the governed core to external systems through controlled and auditable
pathways. Allows Ortus to remain platform-agnostic at the center while being
integration-ready for identity systems, translation services, records systems, document
platforms, workflow tools, payments systems, GIS systems, notification systems, external
reporting systems, and agency software environments. Integrations are governed adapters,
not back doors into the core.

**CivicOS Ecosystem Modules**

Compatible modules that extend the operational usefulness of Ortus through governed
interfaces and shared rule infrastructure. Modules may support education workflows,
permit processing, emergency coordination, multilingual service delivery, compliance
tracking, case assistance, public information interfaces, analytics, and departmental
service extensions. Modules must extend the system without collapsing its architectural
boundaries.

---

### 2.4 Modular Integration Doctrine

Ortus modularity operates at two levels.

**Internal modularity:** distinct governed layers within the core architecture, each
with a defined role, controlled interfaces, and accountability to the governing
architecture.

**Ecosystem modularity:** CivicOS modules that plug into the system as interoperable
components, extending capability through governed interfaces without redefining or
replacing the core.

The governing boundary rule:

> *If a module increases complexity without improving execution, citizen outcomes,
> transparency, or institutional trust, it does not belong in the architecture.*

Module admission requires approved interfaces, shared rule infrastructure, and
controlled execution pathways. No module shall bypass governance controls or weaken
audit, readiness, or accountability standards.

The formal module admission procedure — including the admission committee, the six
required gates, decision outcomes, and the module registry — is defined in Section 5.2.

---

## PART THREE: END-TO-END WALKTHROUGH — BUILDING PERMIT PROCESSING

### 3.1 Overview

The following walkthrough traces a single, realistic public-sector workflow through the
full Ortus architecture. The scenario is a municipal building permit application — a
domain that is procedurally dense, cross-departmental, and representative of the kinds
of implementation problems Ortus is designed to solve.

This is not a demonstration of a finished product. It is a description of how the Ortus
architecture would function in V1 controlled pilot, with the V1 stack as defined in
Part Four.

---

### 3.2 The Problem This Scenario Illustrates

A mid-sized city issues building permits through a process that touches at minimum four
departments: Planning, Building and Safety, Fire Marshal, and Utilities. Each department
maintains its own interpretation of the underlying rules — zoning ordinances, municipal
code, fire code, utility connection requirements — in a combination of internal SOPs,
staff knowledge, and legacy software that does not share data across departments.

The result is a familiar institutional failure pattern:

- An applicant who satisfies Planning's requirements may still be denied by Building and
  Safety for a condition Planning was unaware of.
- Exception pathways — historic district overlays, variance requests, mixed-use zoning —
  are handled inconsistently because no single system captures the exception logic across
  all departments simultaneously.
- When rules change — a new zoning amendment, an updated fire code — there is no
  governed mechanism for propagating the change across all affected departments and
  validating that the updated logic is internally consistent before it reaches applicants.
- Audit trails are fragmented. When a permit decision is challenged, reconstructing the
  reasoning requires contacting multiple departments and relying on institutional memory
  that may have walked out the door.

Ortus does not replace the departments or the rules they administer. It creates the
governed operational layer that connects source rules to consistent, traceable execution
across all of them.

---

### 3.3 The Walkthrough

**Stage 1 — Source Intake**

The city's planning department, building department, fire marshal's office, and utilities
department each maintain authoritative rule documents: zoning ordinances, building code
sections, fire code chapters, utility connection standards, and internal SOPs for
exception handling. These documents exist in a mix of formats — PDFs from the city
clerk's office, DOCX files from departmental administrators, and HTML versions on the
city's public-facing website.

Ortus accepts these source materials through its format-agnostic intake stack. A PDF is
not a rule. A DOCX is not logic. These are containers. The intake layer extracts their
content, normalizes it into a common intermediate representation, and tags each element
with provenance metadata: which document, which version, which issuing authority, on
what date.

At this stage, the system is permissive about format and strict about provenance. Source
materials that cannot be traced to an authoritative issuing record are flagged for review
before they proceed.

---

**Stage 2 — Compilation**

The Law-as-Code Compiler receives the normalized source material and transforms it into
structured rule artifacts. For the building permit domain, this means producing:

- Eligibility conditions for each permit type, with dependencies mapped explicitly
- Required document checklists with conditional branches (a commercial permit in a
  historic district requires documents that a residential permit does not)
- Approval sequences across departments, with the order of review and any parallel
  tracks identified
- Exception pathways: variance request logic, overlay district conditions, and
  discretionary review triggers
- Cross-department dependency flags: conditions where Planning approval depends on a
  prior determination from Utilities, or where Fire Marshal sign-off must precede
  Building and Safety review

Each compiled rule element carries a source citation linking it back to the specific
section, clause, and version of the originating document. The compiler does not invent
logic. When source material is ambiguous or internally inconsistent, the compiler flags
the conflict rather than resolving it silently.

The output is a versioned rule package in the Compiled Rule Database, tagged with
provenance, dependency maps, conflict flags, and change-control metadata.

---

**Stage 3 — Synthetic Citizen Simulation**

Before the compiled permit logic is promoted into live use, it passes through the
Synthetic Citizen Layer. This layer runs structured simulations against the rule package
to identify failures that would not appear in a clean-path test.

For the building permit use case, simulations include:

- A residential applicant who submits a complete application in standard format —
  the clean path
- A commercial applicant in a mixed-use zone whose parcel triggers both standard
  commercial requirements and residential overlay conditions simultaneously
- An applicant who omits a required document midway through the process and attempts
  to continue
- A historic district applicant who meets standard criteria but whose parcel triggers a
  discretionary review threshold that creates a conditional hold
- An applicant whose project requires Utilities sign-off, but whose Utilities
  application references a parcel ID that does not match the Planning submission

Each simulation produces a trace — a record of the path taken, the rules applied, the
branch points encountered, and the outcome. Failed paths, dead ends, missing handoffs,
and contradictory outcomes are flagged as revision requirements. The layer generates a
governance-readiness score for the rule package.

A rule set that produces dead ends for a predictable class of applicants — applicants
who will certainly appear in real use — does not advance. It returns to the compiler
with a documented failure trace and specific revision requirements.

This is where the system asks not whether the permit logic compiles correctly, but
whether it holds up when actual human behavior encounters it.

---

**Stage 4 — Admissibility and Promotion**

The compiled and simulation-tested rule package is submitted to the deterministic
validation stack. The DRK checks:

- Schema conformity: all required structural fields are populated
- Source-span anchoring: every material rule element is linked to a source citation
- Dependency integrity: all prerequisite conditions, approval sequences, and
  cross-department dependencies are internally consistent
- Contradiction rules: no two rule elements produce conflicting outcomes for the same
  applicant condition
- Provenance and version integrity: the package references current, authoritative
  source versions, not superseded rules

A package that passes these checks is scored against promotion thresholds. If it clears,
it is promoted into the Ortus Core System for controlled deployment. If it does not, it
is recycled with a specific failure record or flagged for human exception review.

Promotion is documented. The record includes what was validated, which simulation
scenarios passed, which thresholds were cleared, and who holds accountability for the
release.

---

**Stage 5 — Governed Execution**

The promoted permit logic is now live within the Ortus Core System, accessible through
the service integration layer to the city's permit intake interface — whether that is a
city-operated portal, a departmental workflow tool, or a CivicOS module purpose-built
for permit processing.

When a citizen submits a permit application, the system:

- Routes the application through the applicable rule logic, in the correct departmental
  sequence
- Identifies missing documents and surfaces specific, source-grounded explanations —
  not generic error messages, but notices traceable to the code section that requires
  the document
- Flags exception conditions early — historic district status, mixed-use triggers,
  variance thresholds — before the applicant has completed a full submission that will
  fail downstream
- Generates a decision trace for every determination: what rule was applied, what the
  source was, what the outcome was, and what the next required step is
- Maintains a complete audit record that any department, reviewer, or appellant can
  consult without having to contact multiple offices and reconstruct events from memory

When a rule changes — a new zoning amendment takes effect — the change enters through
the same intake-to-compilation-to-simulation-to-promotion pipeline. The updated logic
does not go live until it has passed the same governance controls as the original. The
prior version is preserved with its full history.

---

### 3.4 What This Demonstrates

The building permit walkthrough illustrates five properties of the Ortus architecture
that are difficult to convey in the abstract:

**Separation of compilation from execution.** The Law-as-Code Compiler and the Ortus
Core System are distinct. The compiler builds the rule database. The core governs and
reasons over it. That separation is what makes the logic traceable and the governance
auditable. If the compiler were embedded in the execution layer, the system could not
distinguish between "what the law says" and "how the system interpreted the law."

**Pre-operational governance.** The Synthetic Citizen Layer catches failures before they
reach applicants. In current practice, a city typically discovers that its permit logic
has a dead end for mixed-use applicants when a mixed-use applicant hits it. Ortus finds
that failure in simulation before the rule package is promoted. The cost of fixing a
failure in simulation is a revision and a re-run. The cost of fixing it in production
is a constituent complaint, a corrected decision, and a potential legal challenge.

**Cross-department coherence.** The compiled rule database holds the logic for all
departments in one governed substrate. When a Planning determination depends on a prior
Utilities determination, that dependency is explicit in the rule graph — not stored in
a staff member's head or a memo that may or may not have been circulated.

**Auditability by design.** Every decision trace produced by the DRK is a record of
which rule was applied, from which source, under which version. An audit does not
require reconstruction. The record is generated as part of normal operation.

**Rollback as a standard feature.** When a rule changes and the new version is promoted,
the prior version is preserved and the promotion is documented. If the new version
produces unexpected failures in live use, the system can return to the prior known-good
baseline through a governed rollback. That capability is not an emergency patch — it is
part of the architecture from the start.

---

## PART FOUR: VERSIONED BUILD SEQUENCE

### 4.1 Why Versioning Matters

The full Ortus architecture — including the recursive LLM improvement loop, the agentic
perturbation sublayer, and production drift monitoring — is the right long-term design.
It is not necessarily the right v1 design.

The Foundation Memo's Maturity Ladder defines five stages for project readiness:
Concept, Internal Build, Controlled Pilot, Grant Deployment, Operational Baseline. This
whitepaper applies that same ladder to the *architecture itself* — staging which
components belong at which maturity level, and why.

The case for versioning is both technical and institutional:

- A versioned layout allows a credible v1 to be presented to grant reviewers and early
  partners — something simple enough to trust and audit.
- It preserves the full architecture as a documented roadmap rather than a deferred
  promise.
- It forces each added component to earn its place at the right stage rather than
  inheriting inclusion by default.
- It aligns with the core doctrine: every addition should strengthen execution without
  weakening control.

---

### 4.2 V1 — Concept through Controlled Pilot

**Design objective:** A disciplined, auditable core that institutional partners can
understand, trust, and deploy in a controlled setting.

**What V1 includes:**

- Format-agnostic intake and normalization stack
- Law-as-Code Compiler (single-pass, with conservative confidence thresholds)
- Compiled rule database with version control and provenance tracking
- Synthetic Citizen Layer — structured simulation (not agentic perturbation)
- Ortus Core System with DRK as execution gatekeeper
- Governance and readiness controls
- Service integration layer
- Human exception queue for outputs that do not clear admissibility thresholds

**What V1 defers:**

- Recursive LLM improvement loop (extractor, critic, reviser, scorer)
- Agentic perturbation sublayer
- Production drift monitoring and bounded self-improvement

**Why defer the recursive loop:**

The recursive loop's purpose is to improve throughput by reducing human review in the
ordinary ingestion path. But before beta, there is no real failure data to tune the
rubric weights, calibrate the critic's behavior, or set meaningful cycle limits. The
Updated Memo explicitly acknowledges that beta *teaches* the loops. Building the loop
before the teaching data exists adds maintenance cost and instrumentation burden without
proportional benefit.

V1's answer to throughput is a well-tuned single-pass LLM extraction with a hard
admissibility gate and a managed exception queue. This is simpler to audit, easier to
explain to institutional partners, and produces the empirical failure data needed to
build a well-calibrated loop in V2.

**V1 layer flow:**

```
Source Law / Policy / Procedure / Administrative Logic
                     ↓
     Format-Agnostic Intake and Normalization
                     ↓
     Law-as-Code Compiler (single-pass, conservative thresholds)
                     ↓
    Compiled Rule Database (versioned, provenance-tagged)
                     ↓
           Synthetic Citizen Layer (structured simulation)
                     ↓
             Ortus Core System
                     ↓
    Deterministic Reasoning Kernel (DRK)
                     ↓
  Governance, Readiness, and Promotion Controls
         [Human exception queue at this stage]
                     ↓
         Service Integration Layer
                     ↓
  Government Services / Departments / Agencies
```

The V1 stack deliberately excludes the recursive LLM improvement loop and agentic
perturbation sublayer. The human exception queue handles cases that do not clear
admissibility thresholds, producing the real-world failure data that makes those
components meaningful in V2.

---

### 4.3 V2 — Grant Deployment

**Design objective:** Introduce governed autonomous improvement now that real failure
data from beta has seeded the loop.

**What V2 adds:**

- Recursive LLM improvement loop (extractor, critic, reviser, scorer)
- Rubric weights calibrated against observed failure patterns from V1 beta
- Automated recycle logic with cycle limits
- Tightened promotion thresholds informed by real-world simulation results

**Why V2 is the right moment for the loop:**

By V2, the system has processed real documents, encountered real edge cases, and
generated real failure traces. The critic model has patterns to critique. The rubric
has empirical grounding. The cycle limits can be set against observed recycling
behavior rather than assumption.

The loop earns its complexity because you can demonstrate what it is correcting and
show the improvement in admissibility rates and simulation pass rates.

**V2 recursive improvement loop flow:**

```
Source Material (intake-normalized)
          ↓
    Extractor (LLM — first-pass extraction)
          ↓
    Critic (LLM — evaluates extraction against rubric)
          ↓
  [If below threshold] → Reviser (LLM — targeted revision)
          ↓
    Scorer (LLM — rescores revised output)
          ↓
  [Cycle limit check] → Recycle or escalate to human queue
          ↓
  [If above threshold] → Admissibility gate (DRK)
          ↓
  Compiled Rule Database
```

Rubric categories are calibrated against failure patterns observed in V1 beta.
Cycle limits are set against observed recycling behavior rather than assumption.
The human exception queue remains active; the loop reduces its volume rather than
replacing it.

---

### 4.4 V3 — Operational Baseline

**Design objective:** Full architecture at production scale, with continuous governed
improvement and ecosystem expansion.

**What V3 adds:**

- Agentic perturbation sublayer within the Synthetic Citizen Layer
- Production drift monitoring
- Bounded continuous recursive improvement under strict admissibility controls
- Expanded CivicOS ecosystem module framework

**Governing production doctrine:**

Production loops must not silently lower admissibility thresholds, redefine authority
doctrine, bypass deterministic validation, or mutate governance criteria without
control. The recursive loop improves candidates. The deterministic controls decide
admissibility. The Synthetic Citizen Layer stress-tests governance readiness. Promotion
gates remain non-negotiable.

> *Project Ortus should treat beta testing as the training ground for recursive
> governance-support loops and production deployment as the governed continuation of
> those loops under stricter admissibility, drift-monitoring, and promotion controls.*

---

### 4.5 Version Summary Table

| Component | V1 | V2 | V3 |
|---|---|---|---|
| Format-agnostic intake | ✓ | ✓ | ✓ |
| Law-as-Code Compiler (single-pass) | ✓ | ✓ | ✓ |
| Compiled rule database | ✓ | ✓ | ✓ |
| Human exception queue | ✓ | ✓ | ✓ |
| Synthetic Citizen Layer (structured) | ✓ | ✓ | ✓ |
| DRK / Core System / Governance controls | ✓ | ✓ | ✓ |
| Service integration layer | ✓ | ✓ | ✓ |
| Recursive LLM improvement loop | — | ✓ | ✓ |
| Agentic perturbation sublayer | — | — | ✓ |
| Production drift monitoring | — | — | ✓ |
| Bounded continuous self-improvement | — | — | ✓ |
| Full CivicOS ecosystem module framework | Partial | Partial | ✓ |

---

## PART FIVE: GOVERNANCE AND INSTITUTIONAL POSITIONING

### 5.1 Open-Source Governance Model

**License**

Project Ortus is released under the Apache License 2.0. Apache 2.0 is a permissive
open-source license that allows government agencies, institutional partners, and
contributors to deploy, modify, and integrate Ortus without requiring open-sourcing of
downstream modifications. It includes explicit patent grants, attribution requirements,
and license-notice preservation, which provide meaningful protections while maximizing
adoption in public-sector environments where copyleft obligations can create procurement
and legal friction.

Apache 2.0 is consistent with NSF open-source requirements and with CivicOS Institute's
primary objective: that Ortus reaches the widest possible institutional audience without
governance or licensing complexity becoming a barrier to adoption.

CivicOS Institute retains the right to publish subsequent versions of the Ortus core under
Apache 2.0 or a compatible successor license approved through the project's governance
process. Ecosystem modules may carry their own compatible
licenses subject to the module admission process defined in Section 5.2.

**Contribution Policy**

Contributions to the Ortus core are accepted through a governed submission process.
All contributors must agree to the project's Contributor License Agreement (CLA), which
confirms that contributions are original, that the contributor holds the right to submit
them, and that CivicOS Institute may distribute them under Apache 2.0.

Contributions are reviewed by the maintainer authority and accepted only where they are
consistent with the project's architectural doctrine, scope boundaries, and governance
standards. Functionality alone is not sufficient grounds for acceptance.

**Maintainer Authority**

The Core Systems Lead holds primary maintainer authority over the Ortus core
architecture, the Deterministic Reasoning Kernel, and the core execution environment.
The Compiler Lead holds maintainer authority over the Law-as-Code Compiler and the
compiled rule database structure. The Governance and Readiness Lead holds maintainer
authority over governance controls, readiness scoring, and rollback doctrine.

The Program Lead coordinates across maintainer lanes and holds final authority over
release sequencing, version discipline, and roadmap decisions.

No merge, release, or architectural change may proceed without review and approval by
the relevant maintainer. Changes that touch more than one maintainer lane require
cross-lane review before promotion.

**Release and Modification Controls**

Releases are proposed, reviewed, and approved through a documented release process.
Every release candidate must pass:

- Technical validation against the current architectural doctrine
- Governance and readiness review
- Documentation completeness check
- Compatibility review against the existing Compiled Rule Database structure

Releases are versioned, dated, and accompanied by a changelog that identifies what
changed, why, and who approved it. Prior versions are preserved and accessible.

**Roadmap Decision Authority**

Roadmap decisions — new features, scope expansions, layer additions, deprecated
components — are made by the Program Lead in consultation with the Core Systems Lead
and Governance and Readiness Lead. Roadmap decisions that expand the project's scope
or architectural boundaries require Executive Director approval before they are
published or committed to.

The roadmap is not an open suggestion box. External input is welcome and tracked, but
admission to the roadmap is governed by architectural fit, mission alignment, and
resource discipline — not by volume of requests.

---

### 5.2 Module Admission Process

**Governing Principle**

A module earns admission into the Ortus ecosystem by demonstrating that it strengthens
execution, citizen outcomes, transparency, or institutional trust without weakening
core control, mission discipline, or architectural coherence. Technical functionality
alone is not sufficient grounds for admission. Every module must clear all six
requirements in the admission process.

**Admission Authority**

The module admission committee consists of the Core Systems Lead, the Governance and
Readiness Lead, and the Program Lead. All three must concur for a module to be admitted.
A single non-concurrence blocks admission and triggers a documented explanation and, if
appropriate, a revision pathway.

**The Six Admission Requirements**

*1. Technical Interface Conformance Review*

The module must demonstrate that it connects to Ortus exclusively through approved
interfaces, defined data contracts, controlled dependency boundaries, and authorized
execution pathways. A module that bypasses approved interfaces, reaches into the core
through undocumented pathways, or creates undeclared dependencies on internal state
does not pass this review regardless of its functional merits.

This is the first gate. If a module cannot pass interface conformance, the remaining
reviews are not conducted.

*2. Governance and Audit Standard Review*

The module must demonstrate traceability of its own operations, logging discipline
consistent with the core's audit standards, change-control compatibility, rollback
support, and clear accountability for its behavior in the governed environment.

Ortus is not a plugin ecosystem. A module operating inside the Ortus environment
inherits the same governance expectations as the core. A module that cannot produce
an audit trail, cannot support rollback, or whose accountability is ambiguous does
not belong in the architecture.

*3. Synthetic Citizen Layer Compatibility Test*

The module must be tested against the Synthetic Citizen Layer under realistic
public-use and edge-case conditions before admission. A technically conformant module
that creates dead ends, accessibility failures, or contradictory outcomes under
simulation does not advance.

This requirement is one of the distinguishing features of the Ortus admission process.
A module that functions correctly in a sterile technical environment but breaks under
realistic citizen behavior is not a governed module — it is an untested assumption
waiting to become a public failure.

*4. Security and Access Control Review*

The module must demonstrate disciplined identity handling, least-privilege access
enforcement, environment separation, and secure integration behavior. Vague permission
boundaries, over-privileged access claims, undocumented data handling, and fuzzy role
definitions are disqualifying.

No module is admitted with unresolved security ambiguity. A module that requires
clarification on security behavior must resolve that clarification before the review
resumes.

*5. Revocation Mechanism*

The submitting party must document a clear suspension and removal pathway for the
module before admission is granted. Admission without a defined revocation pathway is unenforceable.

If a module later fails governance standards, introduces security risk, bypasses
controls, drifts from approved interfaces, or is found to weaken core control in
practice, the revocation pathway must be executable without requiring the module
developer's cooperation. The admission committee retains the authority to suspend or
remove a module at any time upon documented finding of non-compliance.

*6. Mission-Scope and Architectural Fit Review*

Even a technically sound, secure, and governance-compliant module must be evaluated
against the project's mission boundaries and architectural discipline. A module is
rejected under this criterion if it:

- Creates mission drift by extending Ortus into territory outside public-sector
  governance, implementation discipline, and controlled operational execution
- Duplicates existing core or ecosystem capability without meaningful operational gain
- Adds architectural complexity without improving execution, citizen outcomes,
  transparency, or institutional trust
- Weakens the coherence of the governed architecture even while technically conforming
  to interface requirements

This is the policy filter that prevents ecosystem expansion from eroding mission
discipline or architectural coherence. Every module must make the system more useful to operators, more accessible to
citizens, and more trustworthy to institutions. If it cannot demonstrate that, it does
not belong — regardless of how well it is built.

**Admission Decision Outcomes**

Following completion of all six reviews, the admission committee issues one of four
determinations:

- **Admitted** — module is cleared for integration and published in the module registry
- **Admitted with conditions** — module may integrate subject to defined remediation
  items, with a deadline and re-review requirement
- **Deferred** — module is technically promising but not yet ready; specific revision
  requirements are documented and a re-submission pathway is provided
- **Rejected** — module does not meet admission standards and the determination is
  documented with specific findings

All admission decisions are recorded in the module registry with findings, the names of
reviewing committee members, and the date of determination.

---

### 5.3 Organizational Structure

```
Board / Oversight
        ↓
Founder / Executive Director
        ↓
Operations / Executive Administration
        ↓
Project Ortus Director / Program Lead
        ↓
Core Systems Architecture  |  Law-as-Code Compiler Development
Governance & Readiness     |  Grants / Compliance
Community / External Partnerships
```

**Role definitions:**

| Role | Primary Responsibilities |
|---|---|
| Founder / Executive Director | Mission fidelity, external positioning, final institutional approvals, go/no-go on major commitments |
| Operations / Executive Administration | Execution cadence, dependency management, records flow, reporting discipline |
| Ortus Program Lead | Roadmap control, milestone execution, cross-lane integration, delivery accountability |
| Core Systems Lead | DRK architecture, core-system integrity, reasoning gate discipline, release-readiness standards |
| Compiler Lead | Law-as-Code ingestion, transformation logic, database integrity, source-to-rule fidelity |
| Governance / Readiness Lead | Change control, rollback doctrine, readiness scoring, incident review, SOP/runbook control |
| Grants / Compliance Lead | Budget controls, deliverable tracking, proposal discipline, allowability, documentation retention |
| Community / External Partnerships Lead | Contributor pipeline, external trust, collaboration letters, ecosystem evidence, partner relations |

---

### 5.4 NSF Positioning

**Program track**

NSF's Pathways to Enable Secure Open-Source Ecosystems (PESOSE) program — Track 1
(Scoping and Planning) — is the correct initial lane for Project Ortus. Track 1 funds
the early-stage work that responsible open-source ecosystem development requires before
a full build: ecosystem discovery, governance formation, risk planning, contributor
pipeline development, sustainability modeling, and open-source implementation
scaffolding. It is not a product deployment track. It is a disciplined preparation
track for teams that need to build the institutional foundation before they build the
system.

Project Ortus is at exactly this stage. The architecture is designed. The governance
framework is documented. The technology building blocks are identified. What the Track 1
grant period produces is the V1 build infrastructure and the beta seeding environment
that makes V2 achievable.

**Merit criteria alignment**

NSF evaluates PESOSE proposals against two primary merit criteria — intellectual merit
and broader impacts — supplemented by solicitation-specific criteria.

*Intellectual merit.* Project Ortus addresses an unsolved architectural problem in
public-sector technology: how to govern the translation of legal intent into
operational execution in a way that is deterministic, auditable, traceable, and
institutionally sustainable. The neuro-symbolic architecture — in which LLM-assisted
ingestion feeds a deterministic reasoning and governance core — represents a principled
response to a documented structural gap. The versioned build sequence demonstrates
methodological discipline. The Synthetic Citizen Layer introduces a novel governance-
readiness concept that has no direct equivalent in existing open-source or proprietary
systems.

*Broader impacts.* The direct beneficiaries of a successful Ortus deployment are the
institutions that cannot currently stand fully behind their rule-based systems, and the
residents who encounter inconsistent, untraceable, or ungoverned decisions as a result.
The documented failures — in unemployment insurance, building permitting, benefits
delivery — are not edge cases. They are the baseline. An open-source architecture that
closes the implementation gap at scale, available without licensing or procurement
friction, has the potential to change baseline performance across the public sector.

*Solicitation-specific criteria.* Project Ortus addresses a documented issue of national
importance (the implementation gap in public-sector rule execution). It has a credible
user base: any government institution that administers rules-based services faces the
problem this architecture is designed to solve. The governance framework in Part Five
provides the community-building and contribution infrastructure the program requires.
The versioned build sequence provides a sustainability arc — V1 produces the data that
makes V2 possible; V2 produces the track record that makes V3 and full ecosystem
expansion credible.

**Grant period framing**

The Track 1 grant period is the V1 build and beta seeding phase. Deliverables include:

- Completed ecosystem discovery (stakeholder interviews, early adopter engagement,
  practitioner research — tracked in the Need Evidence Log)
- Governance formation: CLA, repo governance, contribution process, module registry
  template
- V1 architecture scaffolding: intake stack, Law-as-Code Compiler (single-pass),
  Compiled Rule Database with version control, Synthetic Citizen Layer (structured
  simulation), Ortus Core System with DRK, governance and readiness controls, service
  integration layer, human exception queue
- Controlled pilot with at least one institutional partner
- Beta failure data — the empirical record that seeds the V2 recursive loop calibration

The output of the Track 1 period is not just working software. It is a governed
open-source ecosystem foundation: auditable code, documented architecture, operational
governance, trained maintainer authority, and the empirical failure data needed to build
V2 responsibly. That is the arc NSF is investing in.

---

## PART SIX: NEED, NOVELTY, AND DIFFERENTIATION

### 6.1 Need

The full evidentiary basis for the Ortus need argument is maintained in the Project
Ortus Need Evidence Log (internal). The summary below draws from that log. All claims
marked `[Provisional]` are pending completion of Bucket Four (stakeholder interviews)
and Evidence Log Owner signoff.

**The structural problem**

Civic and public-interest institutions face a consistent three-layer fragmentation
between legal intent, operational implementation, and governance accountability. Rules
are adopted in statute and policy. They are translated informally into operational
logic by staff, developers, and legacy systems. The translation is untracked,
ungoverned, and undocumented as a matter of architecture. When rules change, when
staff turn over, when decisions are challenged, or when cross-department workflows are
required, this fragmentation becomes institutional failure.

Eight recurring pain patterns define the problem space (documented in full in the
Need Evidence Log):

Rule drift across departments produces inconsistent outcomes for identically situated
applicants depending on which department or staff member handles the case.
Exception-path inconsistency means carve-outs, variances, and override conditions live
in staff memory rather than governed logic. Superseded-policy persistence occurs when
updated rules are formally adopted but not propagated consistently into operational
systems. Institutional memory loss results when operational logic embedded in staff
knowledge exits with those staff. Cross-system handoff failure breaks multi-department
workflows at every transition point. Audit reconstruction burden forces institutions to
assemble after-the-fact records they were never designed to generate in real time.
Change propagation failure means policy updates cannot be validated against live
execution systems before deployment. And the implementation gap — the core structural
failure — is the absence of any governed mechanism to translate legal intent into
traceable, accountable operational logic from the first day of implementation.

**Evidence base**

*Government audit findings.* The GAO designated the federal Unemployment Insurance
system as High Risk in June 2022, citing fragmented state-level rule administration,
inability to propagate CARES Act policy changes to live systems (34% of states could
not implement the new provisions), and insufficient audit infrastructure to detect
errors at decision time. First-payment timeliness fell from ~97% to ~52% in three
months. Improper payments rose from $8 billion in FY 2020 to $78.1 billion in FY 2021.
(GAO-22-105162; GAO-22-104251.)

The Portland City Auditor's 2021 review found seven bureaus administering the same
municipal code under divergent interpretations, with on-time review rates of 7% for
residential permits and 27% for commercial permits — failures that had not been measured
because required complaint resolution reports had not been conducted. The audit found
no single authority responsible for the system's coherence.

GAO's 2023 legacy IT review documented federal systems — some 40 to 50 years old —
running outdated rule logic with no governed mechanism to validate policy changes before
propagating them to live execution systems. (GAO-23-106821.)

*Public administration and policy research.* The OECD's 2020 working paper *Cracking
the Code* is the authoritative international framing. It documented that implementing
law as operational service delivery requires "repeated interpretation and translation"
with no governed mechanism to preserve intent across that chain, and that
"considerations around implementation are often left until late in the process."
(OECD Working Papers on Public Governance No. 42.)

The Beeck Center's 2022 research on U.S. benefits programs found that the absence of
standardized rule representation "fundamentally limits the ability of benefits
administrators and delivery organizations," with multiple teams independently
interpreting the same rules producing "inconsistencies and unintended outcomes"
across the safety net.

*Service delivery evidence.* Code for America's National Safety Net Scorecard found
that more than 25% of people in poverty are not connected to any federally funded
safety net benefit, and that millions more are under-enrolled for benefits they legally
qualify for — a downstream consequence of fragmented, ungoverned rule administration.

*Discovery evidence.* `[Provisional — pending Bucket Four completion.]` Stakeholder
interviews and early adopter engagement are in progress. Findings will be integrated
into this section and the Need Evidence Log upon completion.

**The structural gap**

The evidence above consistently identifies the same root condition: the absence of a
governed operational layer between legal authority and institutional execution. No
existing tool addresses this gap end-to-end. Document management tools capture source
material but do not compile or govern it. Rules engines encode logic but do not
maintain traceability or change control. Workflow automation executes sequences but
does not test governance readiness before deployment. Advisory AI surfaces information
but does not produce auditable decision traces. Each addresses one layer. None
addresses the architecture.

---

### 6.2 Novelty

The novelty of Project Ortus lies not in a single isolated feature but in the
integration of multiple functions into one coherent system. Ortus is distinguished by:

- A Law-as-Code Compiler as a distinct upstream module, separate from the reasoning
  and governance core
- A Deterministic Reasoning Kernel that serves as the explicit gatekeeper for
  validation, traceability, and governed execution
- A Synthetic Citizen Layer that pressure-tests compiled rules against realistic citizen
  behavior before promotion into live use
- A format-agnostic intake doctrine that separates container format from governance
  relevance
- A versioned build sequence that stages complexity introduction against empirical
  readiness rather than assumed capability

---

### 6.3 Differentiation

Many adjacent systems address only one part of the problem: document structure, legal
publication, rules encoding, workflow automation, or advisory support. Ortus combines
structured compilation, deterministic reasoning, readiness control, traceability,
governance discipline, and cross-departmental unification into one open-source
architecture built for institutional deployment rather than demonstration alone.

Ortus is further distinguished by treating transparency, documentation discipline,
rollback readiness, change control, and institutional memory not as optional
enhancements but as architectural requirements.

---

## REVISION LOG — DECISIONS AND RESOLUTIONS

*This log records architectural and governance decisions made during the development
of the Project Ortus governing draft. It is the institutional memory of why calls
were made, who made them, and where they propagate. Updates require the same review
standard as the decisions they record.*

| # | Decision | Date | Deciding Authority | Resolution | Governing Implication | Affected Sections | Propagation Status |
|---|---|---|---|---|---|---|---|
| 1 | "Neuro-symbolic" identity — keep or retire | 2026-03-13 | Program Lead / Executive Director | Kept. Defined precisely: probabilistic models handle candidate interpretation; deterministic controls govern admissibility and promotion. | Term is now load-bearing and requires technical defense if challenged. | 1.1, Part Two, Appendix | Propagate to all public and internal documents. Foundation Memo to be updated. |
| 2 | DRK canonical positioning | 2026-03-13 | Program Lead / Core Systems Lead | DRK sits inside the Ortus Core System as its validation and execution-gating mechanism. Not the entirety of the core; not above it. | Resolves conflict between Foundation Memo and Layer Overview. | 1.1, 2.2, 2.3, Appendix | Propagate to Architecture One-Pager, Foundation Memo, all downstream technical documents. |
| 3 | Compiler canonical positioning | 2026-03-13 | Program Lead / Compiler Lead | Compiler is a distinct upstream module. Not a layer inside the core. Core governs and reasons over compiled artifacts; it does not compile. | Resolves conflict between Foundation Memo and Architecture One-Pager. | 1.1, 2.2, 2.3, Appendix | Propagate to Architecture One-Pager. Architecture One-Pager internal modularity list to be corrected. |
| 4 | Authoritative memo language | 2026-03-13 | Program Lead | Updated Memo Language supersedes Original. Includes ingestion pipeline, Synthetic Citizen Layer, format-agnostic intake, and recursive loop doctrine. | Original Memo Language is deprecated for architectural reference purposes. | 2.3 | Mark Original Memo as superseded in document management system. |
| 5 | Module admission process | 2026-03-13 | Governance Committee | Six-gate process. Admission committee: Core Systems Lead + Governance Lead + Program Lead, unanimous concurrence required. Four decision outcomes: Admitted, Admitted with conditions, Deferred, Rejected. All decisions logged in module registry. | Admission doctrine is now procedural, not aspirational. Module registry must be created before any module is considered. | 2.4, 5.2, Appendix | Propagate to open-source governance package. Module registry template required. |
| 6 | Licensing approach | 2026-03-13 | Executive Director | Apache 2.0. Permissive, patent grant included, maximizes adoption in public-sector environments. Compatible with NSF open-source requirements. | Legal package, CLA, and repo governance must be prepared under Apache 2.0. | 5.1 | Legal workstream to prepare CLA and repo governance artifacts under Apache 2.0. |
| 7 | Governing document completion | 2026-03-13 | Program Lead | All `[DRAFT]` and `[TBD]` sections resolved. Section 1.3 expanded with evidence-grounded problem statement. V1 and V2 layer diagrams added to Sections 4.2 and 4.3. Section 5.4 (NSF Positioning) fully drafted. Section 6.1 (Need) drafted under controlled override clause — Buckets 1–3 of Need Evidence Log sourced; Bucket 4 pending stakeholder interviews. STATUS NOTE updated to reflect document completion status. | Governing document now serves as complete internal reference. Public whitepaper Section 6.1 drafted in parallel. Need Evidence Log Buckets 1–3 populated. | All sections | No further propagation required at this stage. Bucket 4 completion will trigger 6.1 finalization in both documents. |

---

## PART SEVEN: CANONICAL LANGUAGE APPENDIX

### Purpose

This appendix contains the locked definitions for all core Project Ortus terminology.
Every document in the Ortus ecosystem — architecture notes, grant materials, public
communications, governance documents, partner materials — draws from these definitions.

When a term appears in a document without a definition, this appendix governs. When a
document's language conflicts with this appendix, this appendix governs. Requests to
redefine these terms should be treated as architectural decisions, not editorial ones.

---

### Neuro-Symbolic Architecture

Ortus is neuro-symbolic in the precise sense that probabilistic models handle candidate
interpretation while deterministic controls govern admissibility and promotion — neither
substitutes for the other.

The neural component encompasses LLM-assisted ingestion, extraction, critique, and
revision. These passes are probabilistic, interpretive, and pattern-matching. They
improve throughput and reduce human review burden in the ordinary ingestion path.

The symbolic component encompasses the Deterministic Reasoning Kernel, admissibility
controls, validation stack, and promotion gates. These are rule-bound, traceable, and
auditable. They decide what enters governed execution.

The architecture is explicitly designed so that the neural component feeds the symbolic
component without replacing it. A probabilistic model may propose. A deterministic
control decides.

---

### Project Ortus

CivicOS Institute's open-source neuro-symbolic governance architecture for public-sector
implementation discipline and controlled operational execution. Its purpose is to reduce
the gap between institutional intent and safe operational implementation by combining
deterministic reasoning, structured governance, documentation discipline, change control,
rollback readiness, and long-horizon institutional memory into one coherent open-source
architecture.

Ortus is not a generic AI product, a catch-all incubator, a rules engine alone, or a
workflow automation tool. It is a governed core architecture in which public-sector logic
can be translated into reviewable, auditable, and controllable execution.

---

### Law-as-Code Compiler

A distinct upstream module — separate from and prior to the Ortus Core System — that
ingests source law, policy, procedure, and administrative logic and transforms that
material into structured, computable rule artifacts. The compiler builds the database.
The core system governs and reasons over it.

The compiler is not part of the Ortus Core System. It is not a layer within the core. It
is an upstream transformation environment whose output — the Compiled Rule Database —
serves as the substrate on which the core operates.

The compiler must preserve traceability back to source material at every step. It must
not become a hidden policy author.

---

### Compiled Rule Database

The governed substrate in which compiled law-as-code artifacts live, are queried,
versioned, and validated. Contains compiled rule packages, version history, provenance
and source mapping, inter-rule dependencies, exception hierarchies, readiness metadata,
validation receipts, governance flags, and simulation history.

The Compiled Rule Database is the output of the Law-as-Code Compiler and the input
substrate for the Ortus Core System and Synthetic Citizen Layer.

---

### Ortus Core System

The governed operational center of the architecture. The environment in which validated
and governance-ready logic is admitted for controlled use. Responsible for rule-package
admission, environment controls, operational state management, deployment discipline,
trace generation, workflow orchestration, access-controlled execution, institutional
memory, rollback and release controls, and governance enforcement.

The Ortus Core System is not the compiler. It does not compile rules — it governs and
reasons over compiled artifacts. The Deterministic Reasoning Kernel sits inside the core
as its validation and execution-gating mechanism.

---

### Deterministic Reasoning Kernel (DRK)

The gatekeeper for validation, traceability, readiness control, and governed execution.
The DRK sits inside the Ortus Core System as its hard edge of control. It is not the
entirety of the core and it is not above the core — it is the validation and
execution-gating mechanism within it.

The DRK performs deterministic rule validation, dependency checking, execution gating,
decision trace generation, readiness enforcement, escalation triggers, rollback
compatibility checks, exception-path control, output verification, and promotion control
for governed workflows.

The DRK is what prevents live deployment from becoming stochastic or unaccountable.

---

### Synthetic Citizen Layer

The simulation and governance-readiness layer that sits between the Compiled Rule
Database and the Ortus Core System. Its purpose is to test whether compiled rule packages
are fit for real-world use before they are promoted into governed execution.

The Synthetic Citizen Layer asks not only "Can this run?" but "Should this be trusted in
practice?" It produces friction reports, dead-end maps, fairness flags, failed-path
traces, simulation receipts, governance-readiness scores, revision requirements, and
promotion recommendations.

A rule set that does not meet governance-readiness thresholds must not advance into live
governed execution. The Synthetic Citizen Layer is not a QA harness. It is a
governance-readiness filter designed to protect the citizen, the operator, and the
institution simultaneously.

---

### Governance and Readiness Controls

The control fabric responsible for institutional discipline around and across the Ortus
Core System. Encompasses readiness thresholds, promotion gates, rollback policies,
release discipline, incident review, SOP conformance checks, chain-of-custody logging,
audit review, access and role controls, environment separation, and change management.

Governance and readiness controls are not optional enhancements. They are architectural
requirements. Promotion into live use must be earned, documented, and reversible.

---

### Module

A compatible CivicOS ecosystem component that connects to the Ortus system through
approved governed interfaces and shared rule infrastructure. Modules extend the
operational capability of Ortus. They do not redefine the core, bypass governance
controls, or weaken audit, readiness, or accountability standards.

A module must improve service delivery, usability, accessibility, transparency,
interoperability, or another legitimate public-service outcome to be admitted. Functional
addition alone is not sufficient justification.

The boundary rule: if a module increases complexity without improving execution, citizen
outcomes, transparency, or institutional trust, it does not belong in the architecture.

---

### Admissibility

The determination that a compiled rule package has passed deterministic validation
controls and is eligible to proceed to the next stage — Synthetic Citizen simulation,
and ultimately promotion into the governed core. Admissibility is a gate, not a
recommendation. It is enforced by the deterministic validation stack, not by probabilistic
model assessment.

A package that does not clear admissibility thresholds does not promote. It recycles,
is flagged for exception handling, or is rejected.

---

### Promotion

The formal advancement of a rule package from one stage to the next in the Ortus
pipeline — from compilation to simulation, from simulation to governed core execution.
Promotion requires clearing both deterministic admissibility controls and
governance-readiness thresholds. It must be documented, traceable, and reversible.

Promotion is earned. It is not automatic, it is not assumed, and it is not a matter of
elapsed time.

---

### Rollback

The controlled return of a deployed rule package or system state to a prior known-good
baseline. Rollback readiness is an architectural requirement, not an emergency measure.
The conditions that trigger rollback, the authority to order it, and the procedure for
execution must be documented before any deployment enters production.

---

*Canonical Language Appendix — Project Ortus | CivicOS Institute*
*This appendix supersedes conflicting terminology in all prior documents.*
*Updates to definitions require architectural review, not editorial approval.*
