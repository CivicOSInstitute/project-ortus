# ops/runtime — ORTUS API Service Launch Profiles

> **Canonical deploy target: Docker Compose.**  
> All other launch profiles (systemd, direct uvicorn) are supported variants.  
> New operators should start with Docker Compose; it provides the fastest path
> to a running system with correct defaults, health checks, and resource
> constraints already applied.

## Contents

| File | Purpose |
|---|---|
| `ortus-api.service` | systemd unit template (one variant per strict-mode value) |
| `ortus-api.docker-compose.yml` | Docker Compose service profile (permissive + strict + dev) |
| `ortus-api.env.example` | Full env var contract — copy to `ortus-api.env` and fill in |
| `Dockerfile.api` | Multi-stage Docker image definition for `ortus-api` |

## Quick Start — Docker Compose (Canonical)

```bash
# Build the image first
docker compose -f ops/runtime/ortus-api.docker-compose.yml build

# Permissive mode (default — recommended for first run and CI)
docker compose -f ops/runtime/ortus-api.docker-compose.yml up api-permissive

# Strict mode (production governance surface)
docker compose -f ops/runtime/ortus-api.docker-compose.yml up api-strict

# Dev (hot reload, not for production)
docker compose -f ops/runtime/ortus-api.docker-compose.yml --profile dev up api-dev
```

> **Why Docker Compose?** It is the canonical deploy target because it ships secure
> defaults (read-only rootfs, no-new-privileges, tmpfs, resource limits, health
> checks) as a single file with no host-side setup. systemd and direct uvicorn
> profiles are supported variants for environments where Docker is not available.

### systemd (supported variant)

```bash
# Create the ortus user (run once)
sudo useradd -r -M -s /usr/sbin/nologin ortus

# Install unit files
sudo cp ops/runtime/ortus-api.service /etc/systemd/system/
sudo systemctl daemon-reload

# Enable and start permissive variant
sudo systemctl enable ortus-api@0 --now

# Enable and start strict variant
sudo systemctl enable ortus-api@1 --now

# View logs
journalctl -u ortus-api@0 -f
journalctl -u ortus-api@1 -f
```

## Environment Variables

See [`ortus-api.env.example`](./ortus-api.env.example) for the full contract.

Key variables:

| Variable | Default | Description |
|---|---|---|
| `ORTUS_HOST` | `127.0.0.1` | Bind address. Keep localhost unless you have network-level access control. |
| `PORT` | `8877` | TCP port. Explicit — no reliance on uvicorn default (8000). |
| `ORTUS_STRICT_MODE` | `0` | `1` enables strict governance: reasoning endpoints require a passing model diagnostic gate. |
| `ORTUS_API_KEY` | _(none)_ | **Required in production.** Bearer token sent as `ORTUS_API_KEY` header. |
| `ORTUS_API_KEY_ROLES` | _(insecure default)_ | Key-to-role map: `key1:operator,key2:reviewer` |

## Security Defaults

- **Binds localhost only** (`127.0.0.1`) by default. External exposure requires setting `ORTUS_HOST=0.0.0.0` **and** placing a firewall or reverse-proxy in front.
- Runs as non-root (user `ortus:ortus`).
- Docker: `read_only: true`, `no-new-privileges:true`, tmpfs for transient state.
- systemd: `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp`, `ProtectProc=invisible`.
- Auth key-to-role mapping has a known-insecure default. **Replace before production.**

## Strict Mode

When `ORTUS_STRICT_MODE=1`:

1. `AuthContext.strict` is `True` for all authenticated callers.
2. Reasoning endpoint (`POST /reason`) requires `operator` role **and** a passing model diagnostic gate.
3. Review endpoint (`POST /review`) requires `reviewer` or `operator` role **and** a passing gate.
4. Unauthenticated calls to `/health` and `/gate/status` remain permitted (read-only diagnostics).

## Relationship to Other Artifacts

- **API source**: `src/api_server.py`, `src/api_auth_gate.py`
- **Auth contract**: `src/api_auth_gate.py` (`ORTUS_API_KEY`, `ORTUS_API_KEY_ROLES`)
- **Gate logic**: `src/model_diagnostic_gate.py` — consulted when `ORTUS_STRICT_MODE=1`
- **E3 Evidence Ledger**: `src/e3_ledger/` — append-only artifact path (read by downstream services)
- **PRAESIDIUM runbook**: `docs/PRAESIDIUM_MVP_RUNBOOK.md`
- **Operator runbook**: `docs/F3_OPERATOR_RUNBOOK.md`
- **Security controls**: `docs/SECURITY_CONTROLS.md`

## Variant Strategy

Two service instances are intended to run side-by-side in production:

| Instance | `ORTUS_STRICT_MODE` | Port | Purpose |
|---|---|---|---|
| `ortus-api@0` / `api-permissive` | `0` | `8877` | Internal tooling, CI, pre-production gate |
| `ortus-api@1` / `api-strict` | `1` | `8878` | Production governance surface |
