# OPS: Secrets and Rotation — ORTUS Runbook

## Overview

ORTUS manages external provider credentials and internal API keys. This document
covers key roles, rotation cadences, emergency revocation, and the startup
validation checklist.

---

## ORTUS_API_KEY_ROLES

| Role                  | Env Var                        | Purpose                                           |
|-----------------------|-------------------------------|---------------------------------------------------|
| Orchestration         | `ORTUS_API_KEY`               | Primary bearer token for ORTUS internal APIs      |
| Read-only audit       | `ORTUS_API_KEY_AUDIT`         | Audit and read-only ledger queries                |
| Provisioning         | `ORTUS_API_KEY_PROVISION`     | Provisioning new citizens, scenarios, artifacts   |
| Revocation            | `ORTUS_API_KEY_REVOKE`        | Emergency revoke and gate override                |

Each role follows least-privilege. The revocation key may only be used
during a declared incident.

---

## Provider Keys

ORTUS integrates with third-party model providers. Each provider key has its
own rotation schedule and storage constraint.

### Model Provider Keys

| Provider    | Env Var                  | Rotation Cadence | Storage         |
|-------------|-------------------------|------------------|-----------------|
| OpenAI      | `OPENAI_API_KEY`        | 90 days          | OS keychain     |
| Anthropic   | `ANTHROPIC_API_KEY`     | 90 days          | OS keychain     |
| Google      | `GOOGLE_API_KEY`        | 90 days          | OS keychain     |
| Azure OpenAI| `AZURE_OPENAI_API_KEY`  | 60 days          | Vault           |

Keys must never be committed to source control. Use environment injection or a
secrets manager at runtime.

### Internal Service Keys

| Service          | Env Var                          | Rotation Cadence |
|------------------|---------------------------------|------------------|
| Evidence Ledger  | `E3_LEDGER_API_KEY`             | 180 days         |
| Gate CLI         | `E4_GATE_API_KEY`                | 180 days         |
| Seam Adapter     | `SEAM_ADAPTER_API_KEY`           | 180 days         |

---

## Rotation Cadence

### Scheduled Rotation

| Key Type         | Frequency | Owner           | Procedure                        |
|------------------|-----------|-----------------|----------------------------------|
| Orchestration    | 90 days   | Platform-ops    | Generate → distribute → revoke  |
| Audit read-only  | 180 days  | Platform-ops    | Rotate with ledger key           |
| Provisioning     | 90 days   | Platform-ops    | Rotate with orchestration key    |
| Revocation       | 180 days  | Platform-ops    | Rotate with gate key             |
| Provider keys    | Per above | Platform-ops    | Rotate via provider dashboard    |
| Internal service | 180 days  | Platform-ops    | Rotate via ops scripts           |

Rotation must be logged in the Evidence Ledger (E3) with:
- Timestamp
- Key role
- Operator identity
- Confirmation of old-key revocation

### Off-Cycle Rotation

Trigger off-cycle rotation when:
- A key is suspected to have been logged or exposed
- A team member with key access leaves the organisation
- A provider issues a security advisory for the key type

---

## Emergency Revocation

### Trigger Conditions
- Active key exposure (git leak, log dump, shared-channel paste)
- Personnel departure under contested circumstances
- Provider-level compromise advisory

### Procedure

1. **Declare incident** — Note the incident ID and timestamp.
2. **Identify key role** — Which `ORTUS_API_KEY*` or provider key is affected.
3. **Revoke immediately** — Use the revocation key or provider dashboard.
   ```bash
   # Revoke via ORTUS revocation endpoint
   curl -X POST https://ortus.internal/revoke \
     -H "Authorization: Bearer $ORTUS_API_KEY_REVOKE" \
     -d '{"key_id": "<target-key-id>", "reason": "<incident-id>"}'
   ```
4. **Generate replacement** — Provision a new key through the approved channel.
5. **Update runtime environment** — Replace the old env var in all runtime
   contexts (keychain entries, CI secrets, deployment configs).
6. **Confirm revocation** — Re-call the revocation endpoint to confirm
   `key_status: revoked`.
7. **Log to E3** — Record the full incident in the Evidence Ledger.
8. **Notify** — Alert the security contacts listed in `SECURITY.md`.

### Fallback: No Revocation Key Available

If `ORTUS_API_KEY_REVOKE` is also compromised or unavailable:

1. Use provider dashboard to revoke the key directly.
2. File an incident immediately.
3. Rotate all dependent keys as a precaution.

---

## Startup Validation Checklist

Run `scripts/validate_runtime_env.py` on every ORTUS startup (local, CI, and
deployment). The script prints red/yellow/green status per variable.

### Required at Startup

- [ ] `ORTUS_API_KEY` is set and non-empty
- [ ] `OPENAI_API_KEY` is set and non-empty (if OpenAI adapter is enabled)
- [ ] `ANTHROPIC_API_KEY` is set and non-empty (if Anthropic adapter is enabled)
- [ ] `E3_LEDGER_API_KEY` is set and non-empty
- [ ] `E4_GATE_API_KEY` is set and non-empty
- [ ] No `ORTUS_API_KEY` value equals the string `"CHANGE_ME"`
- [ ] No `ORTUS_API_KEY` value equals the string `"${PLACEHOLDER}"`

### Optional / Conditional

- [ ] Provider keys present match the adapters configured in `src/`
- [ ] `ORTUS_API_KEY_REVOKE` is set if revocation procedures are enabled
- [ ] `ORTUS_API_KEY_AUDIT` is set if audit read-only mode is enabled

### Pre-Deployment Gate

Before deploying to any environment:

1. Run `scripts/validate_runtime_env.py`
2. Confirm zero RED rows in the output
3. Confirm all Yellow rows are reviewed and accepted
4. Record the validation output in the deployment artifact log

### Continuous Validation

In long-running processes, re-validate the environment periodically:

```bash
# Validate on a 6-hour cycle
while true; do
  python scripts/validate_runtime_env.py || { echo "FATAL: env validation failed"; exit 1; }
  sleep 21600
done
```

---

## Key Expiry Tracking

Maintain a key expiry table in `ops/KEY_EXPIRY_TRACKER.md` (create if absent).
Update it on every rotation with:
- Key role
- Expiry date
- Last rotated date
- Rotating operator

Review the tracker monthly. Send a reminder 14 days before any key expires.

---

*Last reviewed: 2026-03-28. Owner: platform-ops. Next review: 2026-06-28.*
