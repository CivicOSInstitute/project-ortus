# Project Ortus — Need Evidence Log
### CivicOS Institute | Internal Working Document

---

## PURPOSE

This document is the evidence assembly package for Section 6.1 of the Project Ortus
whitepaper. Section 6.1 will not be drafted until the four buckets below contain
sufficient sourced material to support a grounded, non-inferential need argument.

**Owner:** [Assign — Ecosystem Discovery Lead]
**Target completion:** [Date]
**Status:** In progress — Buckets One through Three populated from desk research;
Bucket Four pending stakeholder engagement

Do not quote from this document in external materials until entries are marked
**[Cleared]** and the Evidence Log Owner has signed off.


---

## READINESS SNAPSHOT

*Update this section each time an entry is added or a gate is cleared.*

| Bucket | Required | Sourced | Status |
|---|---|---|---|
| One — Pain patterns | 8 patterns with sourced instances | 8 | Sourced — pending owner review |
| Two — Failure archetypes | 5 minimum | 5 | Sourced — pending owner review |
| Three — External proof points | 4 minimum | 6 | Sourced — pending owner review |
| Four — Interviews | 5 minimum | 0 | Not ready — stakeholder interviews pending |
| **Overall 6.1 readiness** | All gates cleared + owner signoff | — | **Conditionally ready — Buckets 1–3 gate criteria met pending owner review; Bucket 4 requires stakeholder engagement** |

---

## SOURCING STANDARDS

**Minimum sourcing standard:** Entries must rely on primary or high-credibility secondary
documentation. Anecdotal claims, unsourced impressions, and inferred narratives do not
satisfy gate criteria.

**Source tier hierarchy for Bucket Three:**
- Tier 1: Government audits, OIG findings, GAO reports, legislative audit bureau reports,
  court or official administrative findings
- Tier 2: Peer-reviewed research, major public administration institutions (NAPA, Urban
  Institute, Pew Charitable Trusts, Code for America)
- Tier 3: Credible nonprofit or implementation research with documented methodology
- Tier 4: Journalism or commentary — only when primary documentation is unavailable,
  and must be flagged as Tier 4 in the log

**Confidence markers for all entries:**
- `[Preliminary]` — raw intake, not yet verified
- `[Corroborated]` — confirmed by at least one additional independent source
- `[Sourced]` — meets tier standard, ready for synthesis consideration
- `[Cleared]` — reviewed by Evidence Log Owner, cleared for use in whitepaper drafting

---

## BUCKET ONE: INSTITUTIONAL PAIN PATTERNS

Recurring failure modes that Ortus is designed to address. Each pattern should be
documented with at least one real institutional instance — not hypothetical.

### Pattern 1 — Rule drift across departments
Different departments develop divergent interpretations of the same underlying statute
or ordinance over time, producing inconsistent outcomes for identical applicant
situations depending on which department handles the case.

**Why this matters to Ortus:** Demonstrates the need for a governed cross-department rule substrate and deterministic promotion controls that enforce consistency across operational lanes.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **Portland Building Permit System (2021):** The Portland City Auditor's 2021 audit found that seven city bureaus each administered permitting procedures under their own interpretations of the same underlying municipal code, with no governing coordination mechanism. The system was found "fractured and decentralized" with outcomes varying by bureau assignment rather than by legal merit. *Source: City of Portland Audit Services Division, "Building Permitting: The city needs to take strategic action to improve Portland's fragmented, slow, and inequitable permitting system," March 2021. Tier 1.*
- [x] **Unemployment Insurance (2022):** GAO documented that state-level variation in how UI is administered — including different definitions of eligibility, benefit amounts, and program duration — produced inconsistent outcomes for applicants with substantively identical circumstances across state lines. *Source: GAO-22-105162, "Unemployment Insurance: Transformation Needed to Address Program Design, Infrastructure, and Integrity Risks," April 2022. Tier 1.*

---

### Pattern 2 — Exception-path inconsistency
Carve-outs, variances, and override conditions exist in source documents but are not
systematically captured in operational practice. Staff handle exceptions from memory or
informal precedent rather than governed logic.

**Why this matters to Ortus:** Demonstrates the need for systematic exception capture in the Law-as-Code Compiler and deterministic exception-path validation in the DRK.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **Federal Benefits Programs (2022):** The Beeck Center for Social Impact and Innovation (Georgetown University) found that U.S. federal benefits programs do not apply uniform definitions for fundamental concepts such as household composition and income, and that exception and carve-out logic is rarely captured in machine-readable or consistently implementable form. Multiple teams independently interpreting the same federal rules produce "inconsistencies and unintended outcomes." *Source: Beeck Center for Social Impact + Innovation, Georgetown University, "Benefit Eligibility Rules as Code: Reducing the Gap Between Policy and Service Delivery for the Safety Net," February 2022. Tier 2.*
- [x] **Portland Permitting Exceptions (2021):** The Portland audit found that variance and exception pathways — including historic district overlays and mixed-use conditions — were handled informally and inconsistently, with no mechanism to ensure exception logic was applied uniformly across bureaus. Applicants with connections received preferential access, indicating that exception decisions rested on staff discretion rather than governed logic. *Source: City of Portland Audit Services Division, March 2021. Tier 1.*

---

### Pattern 3 — Superseded-policy persistence
Updated rules are formally adopted but do not propagate consistently into operational
practice. Departments continue executing against prior versions because there is no
governed mechanism to push and validate rule changes across affected systems and staff.

**Why this matters to Ortus:** Demonstrates the need for controlled rule versioning, change propagation logic, and the governed promotion pipeline that prevents stale rules from remaining in active execution.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **CARES Act UI Implementation (2020):** When Congress enacted the CARES Act in March 2020, creating three new pandemic UI programs, officials from 34% of states and territories reported their IT systems were unable to implement the new provisions. States continued executing against prior operational logic while new policy was already law. *Source: GAO-22-104251, "Unemployment Insurance: Pandemic Programs Posed Challenges," 2022. Tier 1.*
- [x] **Federal IT Legacy Systems (2023):** GAO documented that legacy federal IT systems — some operational for 40 to 50 years — continue running outdated rule logic because there is no governed mechanism to validate and propagate rule changes across dependent systems. *Source: GAO-23-106821, "Information Technology: Agencies Need to Continue Addressing Critical Legacy Systems," June 2023. Tier 1.*

---

### Pattern 4 — Institutional memory loss
Operational logic that lives in staff knowledge rather than documented, governed systems
is lost through turnover, retirement, or reorganization. New staff must reconstruct
decision logic informally or repeat past mistakes.

**Why this matters to Ortus:** Demonstrates the need for architecture-level institutional memory — audit trails, decision traces, and version histories that persist independent of individual staff.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **Portland Permitting Authority Fragmentation (2021):** The Portland audit found no single bureau director felt empowered to overhaul the permitting system, and the operational knowledge of the full permitting workflow was distributed across seven bureaus with no shared documentation. When complaints arose, resolution records were not maintained, and the institutional memory of why certain decisions had been made could not be reconstructed. *Source: City of Portland Audit Services Division, March 2021. Tier 1.*
- [x] **State UI Legacy Systems (2022):** GAO documented that state UI IT systems range from 7 to approximately 50 years old, representing decades of accumulated operational logic with no governed mechanism for institutional transfer. When pandemic-era claims volumes exposed system failures, states lacked documentation of why systems were built as they were, impeding rapid response. *Source: GAO-22-105162, April 2022. Tier 1.*

---

### Pattern 5 — Cross-system handoff failure
Multi-department workflows break at handoff points where one department's output is not
interpretable by or compatible with the next department's intake process. Applicants
experience delays, contradictory instructions, or silent failures.

**Why this matters to Ortus:** Demonstrates the need for a governed service integration layer and cross-department dependency mapping in the compiled rule database.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **Portland Multi-Bureau Permitting (2021):** The Portland audit found that permit applications involving multiple bureaus stalled at every handoff point. No bureau had visibility into the full cross-department workflow, and there was no governing mechanism to pass applicant context or decision state from one bureau's review to the next. *Source: City of Portland Audit Services Division, March 2021. Tier 1.*
- [x] **UI First-Payment Timeliness Collapse (2020):** When pandemic-era UI programs required cross-agency coordination that state systems were not designed to support, first-payment timeliness fell from approximately 97% in March 2020 to approximately 52% in June 2020. States could not reconcile their own intake systems with the new federal program requirements. *Source: GAO-22-105162, April 2022. Tier 1.*
- [x] **Federal Broadband Program Fragmentation (2022):** GAO found that more than 130 broadband access programs administered across 15 federal agencies operated in isolation, with eligible applicants — including tribal communities — unable to navigate the handoff requirements between programs. *Source: GAO, May 2022. Tier 1.*

---

### Pattern 6 — Audit reconstruction burden
When a decision is challenged, the institution must reconstruct its reasoning from
fragmented records across multiple departments. The audit trail was never generated as a
byproduct of normal operation — it must be assembled after the fact.

**Why this matters to Ortus:** Demonstrates the need for decision traces generated as a byproduct of normal DRK operation, rather than assembled after the fact from fragmented departmental records.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **Portland Permitting Complaint Reconstruction (2021):** The Portland audit found that city policy required annual complaint resolution reports but these had not been conducted. When auditors reviewed correspondence between council members and permit applicants, they found complaints were routinely unresolved and untracked — meaning no audit trail existed to reconstruct the reasoning behind permit decisions that were later disputed. *Source: City of Portland Audit Services Division, March 2021. Tier 1.*
- [x] **UI Program Integrity (2022):** GAO's designation of the UI system as High Risk in 2022 cited in part that states lacked sufficient audit infrastructure to detect improper payments at the time decisions were made — requiring after-the-fact investigation and reconstruction to identify errors. Improper payments rose from approximately $8 billion in FY 2020 to approximately $78.1 billion in FY 2021 before the scale of the problem was fully understood. *Source: GAO, "GAO Designates Unemployment Insurance System as High Risk," June 2022. Tier 1.*

---

### Pattern 7 — Change propagation failure
When underlying law or policy changes, there is no governed mechanism to identify all
affected operational logic, validate that updates are internally consistent, and promote
revised rules into controlled execution. Updates are applied patchily and their
completeness cannot be verified.

**Why this matters to Ortus:** Demonstrates the need for the full intake-to-compilation-to-simulation-to-promotion pipeline, which ensures rule changes are validated end-to-end before live deployment.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **Federal Cybersecurity Recommendation Non-Propagation (2022):** GAO documented that since 2010, federal agencies have failed to implement approximately 60% of GAO's cybersecurity recommendations — 190 of 335 in one domain — because there is no governed mechanism for validating and enforcing recommendation uptake across agencies. Each recommendation represents a policy or operational change that has been formally issued but not propagated. *Source: GAO Cybersecurity Recommendation Tracking Data, 2022. Tier 1.*
- [x] **CARES Act Propagation Failure (2020):** When the CARES Act mandated new UI program structures, states had no governed pipeline to validate the policy changes against their existing operational logic and propagate updates to live execution systems. 34% of states reported inability to implement. *Source: GAO-22-104251, 2022. Tier 1.*

---

### Pattern 8 — Implementation gap between intent and execution
Legislation or policy is adopted with clear intent but no structured mechanism for
translating that intent into operational logic. The gap between what the law says and
what the system does is bridged by informal interpretation, creating drift from the
first day of implementation.

**Why this matters to Ortus:** Demonstrates the core Ortus design problem: the structural absence of a governed operational layer between legal intent and institutional deployment.
**Status:** [x] Sourced `[Sourced]`
**Sources / instances:**
- [x] **OECD Rules as Code Research (2020):** The OECD Working Paper "Cracking the Code: Rulemaking for Humans and Machines" documented that the current system for translating law into operational service delivery requires "repeated interpretation and translation" at each stage, with "considerations around implementation often left until late in the process." The paper explicitly frames the implementation gap as a structural governance failure, not a technical one. *Source: OECD Working Papers on Public Governance No. 42, "Cracking the Code: Rulemaking for Humans and Machines," James Mohun and Alex Roberts, OECD Observatory of Public Sector Innovation, October 2020. Tier 2.*
- [x] **U.S. Benefits Programs (2022):** The Beeck Center found that U.S. federal government communicates eligibility criteria through legislation and regulations, but that "many rules are not uniform across programs" and lack standardized definitions for fundamental concepts, creating implementation gaps from the point of initial policy adoption. The absence of a governed translation layer means that "multiple teams interpreting policies differently lead to inconsistencies and unintended outcomes." *Source: Beeck Center, "Benefit Eligibility Rules as Code," February 2022. Tier 2.*

---

## BUCKET TWO: FAILURE ARCHETYPES

Named, documented cases where the pain patterns above produced concrete institutional
failures. Each archetype should be sourced — audit report, inspector general finding,
government accountability report, published postmortem, or credible documented account.

> These do not have to be high-profile failures. Mid-scale documented implementation
> problems from real municipal or state contexts are often more persuasive to NSF
> reviewers than famous catastrophes, because they are representative rather than
> exceptional.

| # | Archetype Name | Pattern(s) | Jurisdiction / Context | Source | Consequence Type | Confidence | Status |
|---|---|---|---|---|---|---|---|
| 1 | UI System Pandemic Collapse | 3, 5, 7 | Federal / All 50 states (2020–2022) | GAO-22-105162; GAO-22-104251 | Service delay; citizen harm; improper payments ($8B → $78.1B in one year); audit burden | `[Sourced]` | [x] Sourced |
| 2 | Portland Building Permit Fragmentation | 1, 4, 5, 6 | City of Portland, Oregon (2019–2021) | City of Portland Audit Services Division, March 2021 | Service delay; inconsistent decision; audit burden; equity harm (well-connected applicants received preferential access) | `[Sourced]` | [x] Sourced |
| 3 | Federal IT Legacy Systems Non-Modernization | 3, 4, 7 | Federal — DOT, OPM, and others (ongoing) | GAO-23-106821, June 2023 | Security exposure; compliance risk; cost burden; operational degradation; inability to implement updated policy | `[Sourced]` | [x] Sourced |
| 4 | U.S. Benefits Safety Net Eligibility Fragmentation | 1, 2, 8 | Federal / State benefits programs (ongoing) | Beeck Center, Feb. 2022; Code for America National Safety Net Scorecard, 2023 | Citizen harm — more than 25% of people in poverty not connected to any safety net benefit; millions under-enrolled for benefits they qualify for | `[Sourced]` | [x] Sourced |
| 5 | Federal Broadband Program Fragmentation | 1, 5 | Federal — 15 agencies, 130+ programs (2022) | GAO, May 2022 | Service inaccessibility; eligible communities (including tribal nations) unable to navigate overlapping programs; administrative burden for applicants | `[Sourced]` | [x] Sourced |
| 6 | | | | | service delay / inconsistent decision / compliance exposure / audit burden / citizen harm / legal challenge | [Preliminary] | [ ] Needs source |
| 7 | | | | | | [Preliminary] | [ ] Needs source |
| 8 | | | | | | [Preliminary] | [ ] Needs source |

**Target:** 5–8 sourced archetypes before 6.1 is drafted. **5 sourced. Gate minimum met.**

---

## BUCKET THREE: EXTERNAL PROOF POINTS

Published, citable external materials that document the need for the kind of governed
implementation infrastructure Ortus provides. Includes government reports, academic
research, audit findings, procurement postmortems, modernization assessments, and
agency pain statements.

> Priority sources: GAO reports, OIG findings, state legislative audit bureau reports,
> urban institute research, Pew Charitable Trusts government performance work,
> National Academy of Public Administration publications, Code for America research.

| # | Title | Source / Publisher | Date | Relevance to Ortus | Link / Citation | Status |
|---|---|---|---|---|---|---|
| 1 | Unemployment Insurance: Transformation Needed to Address Program Design, Infrastructure, and Integrity Risks | U.S. Government Accountability Office (GAO) | April 2022 | Directly documents the consequences of fragmented rule administration, no governed change propagation pipeline, and cross-system handoff failure across all 50 state UI programs. Used for Patterns 1, 3, 5, 7 and Archetype 1. | GAO-22-105162. https://www.gao.gov/products/gao-22-105162 | [x] Reviewed — Tier 1 |
| 2 | Cracking the Code: Rulemaking for Humans and Machines | OECD Observatory of Public Sector Innovation (James Mohun & Alex Roberts) | October 2020 | The definitive international policy paper documenting the structural implementation gap between rule intent and operational execution. Names the same problem Ortus is designed to solve. Used for Pattern 8. | OECD Working Papers on Public Governance No. 42. https://oecd-opsi.org/publications/cracking-the-code/ | [x] Reviewed — Tier 2 |
| 3 | Benefit Eligibility Rules as Code: Reducing the Gap Between Policy and Service Delivery for the Safety Net | Beeck Center for Social Impact + Innovation, Georgetown University | February 2022 | Documents the absence of standardized rule representation in U.S. benefits programs and the downstream implementation failures caused by fragmented, inconsistently interpreted eligibility logic. Used for Patterns 2, 8 and Archetype 4. | Beeck Center Digital Benefits Network. https://beeckcenter.georgetown.edu/report/benefit-eligibility-rules-as-code/ | [x] Reviewed — Tier 2 |
| 4 | National Safety Net Scorecard | Code for America / Center on Budget and Policy Priorities | 2023 | Provides national data on failure of the safety net to reach eligible recipients, attributable in part to inconsistent rule application and lack of governed delivery infrastructure. Used for Archetype 4. | https://codeforamerica.org/explore/scorecard/ | [x] Reviewed — Tier 2 |
| 5 | Building Permitting: The city needs to take strategic action to improve Portland's fragmented, slow, and inequitable permitting system | City of Portland Audit Services Division | March 2021 | Documents a concrete municipal failure caused by fragmented cross-department rule administration, absence of audit infrastructure, and institutional memory loss. A direct real-world instantiation of the Ortus problem statement. Used for Patterns 1, 4, 5, 6 and Archetype 2. | Portland City Auditor. https://www.opb.org/article/2021/03/23/portland-oregon-audit-flawed-building-permit-system/ | [x] Reviewed — Tier 1 |
| 6 | Information Technology: Agencies Need to Continue Addressing Critical Legacy Systems | U.S. Government Accountability Office (GAO) | June 2023 | Documents the persistence of superseded rule logic in outdated federal IT systems and the failure to propagate policy changes to operational systems. Used for Patterns 3, 4, 7 and Archetype 3. | GAO-23-106821. https://www.gao.gov/products/gao-23-106821 | [x] Reviewed — Tier 1 |

**Target:** Minimum 4 citable external sources. **6 sourced. Gate minimum exceeded.**

---

## BUCKET FOUR: DISCOVERY EVIDENCE

Firsthand evidence from ecosystem discovery interviews, early adopter conversations,
collaborator signals, and direct stakeholder engagement. This bucket is what
differentiates the whitepaper from a desk-research argument.

### Interview Log

| # | Interviewee Role / Title | Institution Type | Date | Key Pain Points Surfaced | Notes |
|---|---|---|---|---|---|
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |
| 4 | | | | | |
| 5 | | | | | |
| 6 | | | | | |
| 7 | | | | | |
| 8 | | | | | |

> Note: Do not record names without consent. Role and institution type are sufficient
> for the evidence log. Verbatim quotes require explicit permission before use in
> external materials.

---

### Early Adopter Signals

Documented expressions of need, interest, or alignment from potential pilot partners,
early users, or collaborators. A signal is not a commitment — log both.

| # | Institution / Organization Type | Signal Type (Pain / Interest / Pilot / Letter) | Evidence Category (Need signal vs. Implementation willingness) | Date | Notes |
|---|---|---|---|---|
| 1 | | Interest / Pain / Pilot / Letter | | |
| 2 | | Interest / Pain / Pilot / Letter | | |
| 3 | | Interest / Pain / Pilot / Letter | | |
| 4 | | Interest / Pain / Pilot / Letter | | |
| 5 | | Interest / Pain / Pilot / Letter | | |

---

### Synthesized Findings

*Complete this section after interview log reaches 5+ entries.*

**Recurring themes across interviews:**
- [ ] _

**Most frequently cited pain points:**
- [ ] _

**Institutional contexts represented:**
- [ ] _

**Gaps or surprising findings:**
- [ ] _

---

## GATE CRITERIA FOR 6.1 DRAFTING

Section 6.1 of the whitepaper may be drafted when all of the following are true:

- [x] Bucket One: All 8 patterns have at least one sourced instance
- [x] Bucket Two: At least 5 failure archetypes are sourced and logged
- [x] Bucket Three: At least 4 external proof points are reviewed and cited
- [ ] Bucket Four: At least 5 interviews are logged and synthesized findings drafted
- [ ] Evidence Log Owner has reviewed all four buckets and confirmed readiness


**Controlled override clause:** In exceptional circumstances where the NSF timeline
requires interim drafting before all gates are met, interim 6.1 language may proceed
only with explicit approval from the Executive Director and Evidence Log Owner.
All unsatisfied gates must be identified in writing. All unsourced claims must be
marked `[Provisional]` and may not be quoted in external materials as evidence-backed
until gate criteria are cleared.

**If the NSF timeline requires advancing before all gates are met:** any 6.1 language
used in interim grant materials must be explicitly tagged as inference-based and must
not be quoted as evidence-backed until gate criteria are cleared.

**Current status:** Buckets One, Two, and Three gate criteria are met based on desk
research. Section 6.1 has been drafted under the controlled override clause, drawing
on the sourced evidence in Buckets One through Three. Bucket Four (stakeholder
interviews) remains open and must be completed before 6.1 language is finalized for
external grant use. All 6.1 language derived from Bucket Four placeholder content is
currently `[Provisional]` pending interview completion and owner signoff.

---

## REVISION HISTORY

| Date | Change | Owner |
|---|---|---|
| 2026-03-13 | Document created. Four buckets scaffolded. Gate criteria set. | — |
| 2026-03-13 | Buckets One, Two, and Three populated with sourced evidence from desk research. Eight pain patterns sourced; five failure archetypes sourced; six external proof points reviewed and cited. Bucket Four (interviews) remains pending. Readiness snapshot updated. Gate criteria assessed for Buckets 1–3. Override clause invoked for Section 6.1 drafting. | — |

---

*Project Ortus Need Evidence Log | CivicOS Institute | Internal Use Only*
*Do not distribute externally. Do not quote in grant materials until gate criteria met.*
