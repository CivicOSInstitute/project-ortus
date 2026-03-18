# Project Ortus

[![CI](https://github.com/CivicOSInstitute/project-ortus/actions/workflows/ci.yml/badge.svg)](https://github.com/CivicOSInstitute/project-ortus/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)

> **Deterministic governance infrastructure for civic institutions.**

Project Ortus closes the gap between legal/policy intent and safe operational implementation by combining deterministic reasoning, structured governance, documentation discipline, change control, rollback readiness, and long-horizon institutional memory into one coherent open-source architecture.

---

## What is Ortus?

At the center of the Ortus Core System is a **Deterministic Reasoning Kernel (DRK)** that acts as the gatekeeper for validation, traceability, readiness control, and governed deployment across government services and departments.

### Core Components

| Component | Purpose | Status |
|-----------|---------|--------|
| **DRK Engine** | Deterministic reasoning kernel | 🚧 In Development |
| **Law-as-Code Compiler** | Translate legal/policy to computable rules | 🚧 In Development |
| **Synthetic Citizen Layer** | Simulation and validation environment | 🚧 In Development |
| **Governance Controls** | Promotion, readiness, and rollback management | 🚧 In Development |
| **Service Integration** | Connect to CivicOS ecosystem modules | 📋 Planned |

---

## Architecture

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

---

## Operating Principles

- **Determinism before discretion**
- **Transparency as architecture, not decoration**
- **Documentation before scale**
- **Controlled deployment over improvisation**
- **Rollback readiness before operational trust**
- **Auditability over hand-waving**
- **Institutional memory over founder dependency**

---

## Quick Start

### Prerequisites
- Python 3.10+
- Docker (for local development)
- Git

### Installation

```bash
# Clone the repository
git clone https://github.com/CivicOSInstitute/project-ortus.git
cd project-ortus

# Install dependencies
pip install -r requirements.txt

# Run tests
pytest tests/ -v

# Start local development environment
docker-compose up -d
```

### Usage

```python
from ortus.core import DRKEngine

# Initialize the Deterministic Reasoning Kernel
drk = DRKEngine()

# Process a rule through the kernel
result = drk.reason(
    rule_id="eligibility_check_v1",
    context={"income": 45000, "household_size": 3}
)
```

---

## Documentation

- **[White Paper](docs/Whitepaper.md)** — Full architecture and design principles
- **[Governing Draft](docs/Governing_Draft.md)** — Governance framework and controls
- **[14-Day Roadmap](docs/ORTUS_14_DAY_ROADMAP.md)** — Development timeline
- **[Contributing](CONTRIBUTING.md)** — How to contribute
- **[Security](SECURITY.md)** — Security policy and vulnerability reporting

---

## Project Status

**Current Phase:** Core Architecture (Days 4-6 of 14-Day Roadmap)

Recent updates:
- ✅ Foundation: Legal, docs, governance established
- ✅ Architecture: System design and schemas defined
- 🚧 DRK Engine: Deterministic reasoning kernel in development
- 📋 Synthetic Citizen: Simulation layer planned
- 📋 Governance Controls: Promotion and readiness controls planned

---

## Daily Development

This repository is under active development. Key artifacts are produced daily:

- **Governance artifacts** — Compliance and audit documentation
- **Core modules** — DRK Engine, Compiler, Synthetic Citizen implementations
- **Validation artifacts** — Test results, simulation traces, quality reports
- **Integration artifacts** — API contracts, service integration specs

See [automation/](automation/) for daily artifact generation workflows.

---

## Contributing

We welcome contributions! Please see [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

All contributors must adhere to our [Code of Conduct](CODE_OF_CONDUCT.md).

---

## License

Project Ortus is licensed under the Apache License 2.0. See [LICENSE](LICENSE) for details.

---

## Contact

- **Project Lead:** CivicOS Institute
- **Security Issues:** See [SECURITY.md](SECURITY.md)
- **General Inquiries:** Open a GitHub Discussion

---

*Last updated: 2026-03-18*
