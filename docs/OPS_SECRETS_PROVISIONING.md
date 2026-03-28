# OPS_SECRETS_PROVISIONING — ORTUS Production Secrets Provisioning Pack

## Purpose

This document is the authoritative provisioning contract between ORTUS operators and
the secret store. It defines exactly which environment variables must be provisioned
before ORTUS starts, which secret store backend owns each variable, the bootstrap
checklist that must pass before the first deployment, and the runbook for subsequent
rotation operations.

This document complements `OPS_SECRETS_AND_ROTATION.md`, which covers operational
runbooks. This document covers the initial provisioning and the mapping between
env vars and the underlying secret store.

---

## 1. Secret Store Topology

ORTUS supports two secret store backends. Only one is active per deployment.

| Backend   | Use When                                    | Tool / Service        |
|-----------|---------------------------------------------|-----------------------|
| OS Keychain | macOS / Linux workstations, local dev      | `security` CLI / `secret-tool` |
| HashiCorp Vault | Production servers, CI/CD, containerised | `vault` CLI           |

> **Gap 1 (closed):** Exact env → secret-store mappings are defined per variable in §2.
> **Gap 2 (closed):** Bootstrap checklist in §3 must pass before any ORTUS start.

---

## 2. Environment Variable to Secret Store Mapping

Format: `ENV_VAR` → `store:path#field` → `rotation_cadence` → `owner`

| Env Var | Secret Store | Path / Identifier | Field | Rotation | Owner |
|---------|-------------|--------------------|-------|----------|-------|
| `ORTUS_API_KEY` | Vault | `secret/ortus/primary` | `api_key` | 90 days | platform-ops |
| `ORTUS_API_KEY_AUDIT` | Vault | `secret/ortus/audit` | `api_key` | 180 days | platform-ops |
| `ORTUS_API_KEY_PROVISION` | Vault | `secret/ortus/provision` | `api_key` | 90 days | platform-ops |
| `ORTUS_API_KEY_REVOKE` | Vault | `secret/ortus/revoke` | `api_key` | 180 days | platform-ops |
| `OPENAI_API_KEY` | Keychain (macOS) or Vault | `ortus/openai` or `secret/ortus/provider/openai` | `api_key` | 90 days | platform-ops |
| `ANTHROPIC_API_KEY` | Keychain (macOS) or Vault | `ortus/anthropic` or `secret/ortus/provider/anthropic` | `api_key` | 90 days | platform-ops |
| `GOOGLE_API_KEY` | Keychain (macOS) or Vault | `ortus/google` or `secret/ortus/provider/google` | `api_key` | 90 days | platform-ops |
| `AZURE_OPENAI_API_KEY` | Vault | `secret/ortus/provider/azure` | `api_key` | 60 days | platform-ops |
| `E3_LEDGER_API_KEY` | Vault | `secret/ortus/internal/e3-ledger` | `api_key` | 180 days | platform-ops |
| `E4_GATE_API_KEY` | Vault | `secret/ortus/internal/e4-gate` | `api_key` | 180 days | platform-ops |
| `SEAM_ADAPTER_API_KEY` | Vault | `secret/ortus/internal/seam-adapter` | `api_key` | 180 days | platform-ops |

### macOS Keychain: CLI Equivalents

```bash
# Read
security find-generic-password -s "ortus/openai" -w

# Write (interactive — do not use -p flag with raw password on CLI)
security add-generic-password -s "ortus/openai" -a "api_key" -w
```

### Vault: CLI Equivalents

```bash
# Read
vault kv get -field=api_key secret/ortus/provider/openai

# Write
vault kv put secret/ortus/provider/openai api_key=<value>
```

---

## 3. Bootstrap Checklist

Complete all steps before the first ORTUS start in any environment.
Re-run the checklist after any infrastructure recovery.

### Pre-Requisites

- [ ] `vault` CLI ≥ 1.13 installed and on PATH (production)
- [ ] `security` CLI available (macOS keychain path)
- [ ] Python ≥ 3.10 with `pyyaml` installed
- [ ] Network access to Vault endpoint if using Vault backend
- [ ] Access credentials for Vault (root token or AppRole) — stored in CI secret, not repo
- [ ] ORTUS repo cloned at expected `ORTUS_ROOT`

### Step 1 — Generate Keys

Generate all required keys **before** provisioning. Never generate in-place.

```bash
# Generate a 256-bit URL-safe token
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Run once per env var and record the output securely (password manager or vault).

### Step 2 — Populate Secret Store

**Vault backend (production / CI):**

```bash
# One-time population
vault kv put secret/ortus/primary api_key=<ORTUS_API_KEY>
vault kv put secret/ortus/audit api_key=<ORTUS_API_KEY_AUDIT>
vault kv put secret/ortus/provision api_key=<ORTUS_API_KEY_PROVISION>
vault kv put secret/ortus/revoke api_key=<ORTUS_API_KEY_REVOKE>
vault kv put secret/ortus/provider/openai api_key=<OPENAI_API_KEY>
vault kv put secret/ortus/provider/anthropic api_key=<ANTHROPIC_API_KEY>
vault kv put secret/ortus/provider/google api_key=<GOOGLE_API_KEY>
vault kv put secret/ortus/provider/azure api_key=<AZURE_OPENAI_API_KEY>
vault kv put secret/ortus/internal/e3-ledger api_key=<E3_LEDGER_API_KEY>
vault kv put secret/ortus/internal/e4-gate api_key=<E4_GATE_API_KEY>
vault kv put secret/ortus/internal/seam-adapter api_key=<SEAM_ADAPTER_API_KEY>
```

**Keychain backend (macOS workstation / local dev):**

```bash
security add-generic-password -s "ortus/primary"   -a "api_key" -w "<ORTUS_API_KEY>"
security add-generic-password -s "ortus/audit"     -a "api_key" -w "<ORTUS_API_KEY_AUDIT>"
security add-generic-password -s "ortus/provision" -a "api_key" -w "<ORTUS_API_KEY_PROVISION>"
security add-generic-password -s "ortus/revoke"    -a "api_key" -w "<ORTUS_API_KEY_REVOKE>"
security add-generic-password -s "ortus/openai"    -a "api_key" -w "<OPENAI_API_KEY>"
security add-generic-password -s "ortus/anthropic" -a "api_key" -w "<ANTHROPIC_API_KEY>"
security add-generic-password -s "ortus/google"    -a "api_key" -w "<GOOGLE_API_KEY>"
security add-generic-password -s "ortus/azure"     -a "api_key" -w "<AZURE_OPENAI_API_KEY>"
security add-generic-password -s "ortus/e3-ledger" -a "api_key" -w "<E3_LEDGER_API_KEY>"
security add-generic-password -s "ortus/e4-gate"   -a "api_key" -w "<E4_GATE_API_KEY>"
security add-generic-password -s "ortus/seam-adapter" -a "api_key" -w "<SEAM_ADAPTER_API_KEY>"
```

### Step 3 — Wire Runtime Delivery

ORTUS reads secrets at startup. The mechanism depends on the deployment target.

**Local / workstation:** export from keychain before running ORTUS.
```bash
export ORTUS_API_KEY=$(security find-generic-password -s "ortus/primary" -w)
export OPENAI_API_KEY=$(security find-generic-password -s "ortus/openai" -w)
# ... repeat per variable
python -m src.api_server
```

**Vault-backed production:** use `${VAR}` substitution in the systemd unit or
container entrypoint. Example:
```bash
export ORTUS_API_KEY=$(vault kv get -field=api_key secret/ortus/primary)
```

**Docker Compose:** use `.env` file (not committed) loaded by `env_file` directive.
```yaml
# ortus-api.docker-compose.yml (DO NOT commit ortus-api.env to source control)
env_file: ./ortus-api.env
```

### Step 4 — Validate

```bash
python scripts/validate_runtime_env.py
```

Expected: zero RED rows. Yellow rows must be reviewed and accepted.

```bash
# Run rotation reminder to confirm policy is loaded
python scripts/rotate_keys_reminder.py --policy ops/rotation_policy.example.yaml
```

Expected: reminder script exits 0 and lists any keys due within the warning window.

### Step 5 — Record in Evidence Ledger

Log bootstrap completion to E3:
```json
{
  "artifact_type": "ops_secrets_bootstrap",
  "timestamp": "<ISO8601>",
  "operator": "<operator identity>",
  "keys_provisioned": ["ORTUS_API_KEY","OPENAI_API_KEY","ANTHROPIC_API_KEY","..."],
  "secret_store": "vault|keychain",
  "environment": "<target-env>",
  "validation_passed": true
}
```

---

## 4. Deployment Environment Matrix

| Environment | Secret Store | Bootstrap Required | Revoke Drill Required |
|-------------|-------------|-------------------|----------------------|
| Local dev   | Keychain    | Yes (first time)  | Annually            |
| CI          | Vault       | Yes (per pipeline) | Annually            |
| Staging     | Vault       | Yes (first time)  | Annually            |
| Production  | Vault       | Yes (first time)  | Semi-annually       |

---

## 5. Secret Store Rotation Without Downtime

Rotation must be performed as a two-key overlap to avoid service interruption:

1. Generate new key and write to secret store (old key still active)
2. Update all runtime contexts with new key (old key still valid for grace period)
3. Wait one full health-check cycle confirming new key is operational
4. Revoke old key from secret store
5. Log rotation to E3

**Never delete the old key before the new key is confirmed operational.**

---

## 6. Off-boarding a Secret Store Backend

If migrating from Keychain to Vault (or vice versa):

1. Provision all keys in new backend (do not remove old yet)
2. Update runtime delivery mechanism (§3, Step 3)
3. Run `validate_runtime_env.py` — confirm all GREEN
4. Confirm ORTUS starts and health-checks pass
5. Delete old keychain entries / vault paths only after step 4 passes
6. Log migration to E3

---

*Owner: platform-ops. Review: quarterly or after any key incident.*
*Gap 1: exact env → secret-store mapping (this doc §2).*
*Gap 2: bootstrap checklist (this doc §3).*
