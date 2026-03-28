# OPS_ALERTING — Alerting Hooks for ORTUS API Observability

**Owner:** ORTUS Platform / Operations  
**Status:** Implemented  
**Last updated:** 2026-03-28

---

## Overview

`scripts/ops_alert_watch.py` is a stateless, streaming log consumer that reads
`StructuredLogger` JSON events (one JSON object per line) from stdin or a log
file and emits `ALERT` or `WARN` lines when operator-defined thresholds are
breached.

It is designed to run as a sidecar or log-tap process alongside the ORTUS API
service — it does not modify events, does not maintain state between runs
(except within a single stream), and exits with code 1 if any alerts were
issued.

---

## Monitored Alert Conditions

| # | Condition | Level | Default threshold | Window |
|---|---|---|---|---|
| (a) | Repeated diagnostic BLOCK | `ALERT` | ≥ 3 BLOCK verdicts | 300 s |
| (b) | Rate-limit spike | `WARN` | ≥ 3 rate-limited events | 60 s |
| (c) | Gate failure burst | `ALERT` | ≥ 3 non-200 `/gate/*` responses | 300 s |

---

## Quick Start

### From a live Docker Compose stream

```bash
# In one terminal, run the API
docker compose -f ops/runtime/ortus-api.docker-compose.yml up api-permissive

# In another, pipe structured logs to the watcher
docker compose -f ops/runtime/ortus-api.docker-compose.yml logs -f \
  api-permissive 2>&1 \
  | python3 scripts/ops_alert_watch.py
```

### From a log file

```bash
python3 scripts/ops_alert_watch.py /var/log/ortus-api.log
```

### Stdin mode (piped)

```bash
cat /var/log/ortus-api.log | python3 scripts/ops_alert_watch.py
```

---

## Environment Variables

All are optional. Safe defaults are chosen so the watcher is immediately
usable with no configuration.

| Variable | Default | Description |
|---|---|---|
| `ORTUS_ALERT_BLOCK_THRESHOLD` | `3` | Min BLOCK verdicts to trigger ALERT |
| `ORTUS_ALERT_BLOCK_WINDOW_SECS` | `300` | Sliding window for BLOCK detection (seconds) |
| `ORTUS_ALERT_RATELIMIT_THRESHOLD` | `3` | Min rate-limited events to trigger WARN |
| `ORTUS_ALERT_RATELIMIT_WINDOW_SECS` | `60` | Sliding window for rate-limit spike (seconds) |
| `ORTUS_ALERT_GATEFAIL_THRESHOLD` | `3` | Min non-200 gate responses to trigger ALERT |
| `ORTUS_ALERT_GATEFAIL_WINDOW_SECS` | `300` | Sliding window for gate failure burst (seconds) |
| `ORTUS_ALERT_SUMMARY` | `1` | Print summary line on EOF (`0` to disable) |

### Tuning example

```bash
# Make the watcher noisier — alert after 2 BLOCKs in 2 minutes
ORTUS_ALERT_BLOCK_THRESHOLD=2 \
ORTUS_ALERT_BLOCK_WINDOW_SECS=120 \
python3 scripts/ops_alert_watch.py < /var/log/ortus-api.log
```

---

## Alert Output Format

Each alert is printed as a single line to stdout:

```
[ALERT] REPEATED_BLOCK — Repeated diagnostic BLOCK: 5 BLOCK verdicts in the last 300s (threshold: 3) | {"reason_code": "BLOCK", "count": 5, "window_secs": 300}
[WARN] RATE_LIMIT_SPIKE — Rate-limit spike: 4 rate-limited events for key-prefix 'ortus-op' endpoint '/reason' in the last 60s (threshold: 3) | {"api_key_prefix": "ortus-op", "endpoint": "/reason", "count": 4, "window_secs": 60}
[ALERT] GATE_FAILURE_BURST — Gate failure burst: 3 /gate/ responses with status=401 in the last 300s (threshold: 3) | {"status_code": 401, "count": 3, "window_secs": 300}
```

Exit codes:

| Code | Meaning |
|---|---|
| `0` | No alerts issued during this run |
| `1` | One or more ALERT or WARN lines were emitted |

---

## Event Schema

The watcher consumes `ApiEvent` JSON lines emitted by `src/api_observability.py`:

```json
{
  "timestamp": "2026-03-28T12:00:00.000Z",
  "request_id": "550e8400-e29b-41d4-a716-446655440000",
  "event": "request_end",
  "method": "POST",
  "path": "/reason",
  "status_code": 200,
  "client_ip": "192.168.1.1",
  "api_key_prefix": "ortus-op",
  "role": "operator",
  "endpoint": "/reason",
  "duration_ms": 14.3,
  "error": "",
  "rate_limited": false
}
```

The watcher also accepts the `rate_limited` event type:

```json
{
  "timestamp": "2026-03-28T12:00:00.000Z",
  "event": "rate_limited",
  "api_key_prefix": "ortus-op",
  "endpoint": "/reason"
}
```

---

## Operational Notes

### Integration with log aggregators

The watcher is stateless between runs. To use with a log aggregator:

- Run it as a sidecar container with a volume mount to the log file.
- Capture stdout → your log pipeline (Fluentd, Vector, Splunk, etc.).
- The alert lines are valid JSON per-event (so they can be parsed downstream) but
  the watcher itself does not emit structured JSON arrays.

### Docker Compose integration pattern

```yaml
# Add to ortus-api.docker-compose.yml services section
  alert-watch:
    build:
      context: ../..
      dockerfile: Dockerfile.alert-watch  # uses Python base image
    command: >
      python3 scripts/ops_alert_watch.py
      /var/log/ortus-api.log
    volumes:
      - ortus-logs:/var/log:ro   # bind-mount or volume
    depends_on:
      api-permissive:
        condition: service_healthy
    profiles:
      - ops  # enable with --profile ops
```

### Relationship to `src/api_observability.py`

- `api_observability.py` emits the raw event stream (one JSON line per event).
- `ops_alert_watch.py` consumes that stream and applies threshold logic.
- They are separate concerns: the observer does not know about alert thresholds,
  and the watcher does not know about internal API structures.

---

## Files

| File | Purpose |
|---|---|
| `scripts/ops_alert_watch.py` | Alerting hook implementation |
| `src/api_observability.py` | Structured event emitter (upstream producer) |
| `docs/OPS_OBSERVABILITY.md` | Event schema and middleware documentation |
| `tests/test_ops_alert_watch.py` | Unit and integration tests |
