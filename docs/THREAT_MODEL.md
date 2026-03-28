# Threat Model (Baseline)

Key threats:
1. Artifact tampering
2. Schema drift without review
3. Unauthorized commit injection
4. Pipeline script misuse
5. Accidental secret leakage

Mitigations include signed commits, schema checks, branch protection, and pre-merge review gates.
