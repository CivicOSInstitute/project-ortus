# Security Policy

## Supported Scope
All code and artifacts in this repository are in scope for security review.

## Reporting a Vulnerability
Submit a private report to maintainers with:
- affected component(s)
- reproduction steps
- impact assessment
- suggested remediation (if available)

## Secure Development Requirements
- No hardcoded secrets in repository artifacts
- Minimum-privilege assumptions for integrations
- Schema validation at system boundaries
- Audit trail for production-critical changes

## Pre-Merge Security Checks
- [ ] Dependency and supply-chain review for new runtime packages
- [ ] Input validation present for new interfaces
- [ ] Logging excludes sensitive payloads
- [ ] Threat surface updates documented in architecture notes
