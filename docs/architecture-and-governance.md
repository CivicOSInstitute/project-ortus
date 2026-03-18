# Ortus Architecture and Governance Reference

## Pipeline Design

Ortus operates as a daily evidence factory.

- **Input layer:** deterministic run metadata and controlled scenario catalogs
- **Generation layer:** lane-specific generators produce normalized JSON artifacts
- **Integrity layer:** manifest/checksum build locks output state and enables tamper checks
- **Distribution layer:** GitHub Actions artifact bundles preserve immutable daily records

## Governance Controls

The governance packet formalizes accountability for every run.

1. **Control evidence map**: each control cites concrete evidence paths.
2. **Dual-role approval**: operations and governance must both approve.
3. **Status codification**: approved/conditional/rejected states are machine-parseable.
4. **Audit replayability**: run_id links all lane outputs and integrity records.

## Threat and Risk Posture (Sanitized)

- schema drift is constrained by JSON schema validation policies
- output omission risk is reduced by artifact manifest file counting
- provenance ambiguity is reduced with UTC timestamps and explicit run IDs
- tampering risk is reduced via SHA-256 checksums emitted with manifests

## Operational Maturity Indicators

- daily automated cadence with on-demand reruns
- deterministic script outputs from pinned logic
- standalone examples for reviewer onboarding and red-team inspection
- lane isolation allowing targeted remediation without full pipeline failure
