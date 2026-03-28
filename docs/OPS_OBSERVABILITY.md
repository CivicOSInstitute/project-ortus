# OPS_OBSERVABILITY — API Observability & Abuse Controls

**Owner:** ORTUS Platform  
**Status:** Implemented  
**Last updated:** 2026-03-28

---

## Overview

`src/api_observability.py` provides three lightweight observability and abuse-control components for the ORTUS HTTP API (`src/api_server.py`):

| Component | Responsibility |
|---|---|
| `StructuredLogger` | One-JSON-line-per-event audit log with a fixed `ApiEvent` schema |
| `RequestIdMiddleware` | Extract-or-generate `X-Request-ID` propagated to response headers |
| `RateLimiter` | In-memory token-bucket rate limit per `(API key prefix, endpoint)` |

These are composed into `observability_middleware`, which is registered as an ASGI middleware on the FastAPI app.

---

## StructuredLogger

### Schema (`ApiEvent`)

```json
{
  "timestamp": "2026-03-28T12:00:00.000Z",
  "request_id": "550e8400-e29b-41d4-a716-446655440000",
  "event": "request_start | request_end | rate_limited",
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

### Usage

```python
from src.api_observability import StructuredLogger, ApiEvent

logger = StructuredLogger("my.logger")
ev = logger.request_start(
    request_id="req-001",
    method="POST",
    path="/reason",
    client_ip="1.2.3.4",
    api_key_prefix="ortus-op",
    role="operator",
    endpoint="/reason",
)
# ... handle request ...
logger.request_end(ev, status_code=200, duration_ms=12.5)
```

For one-off events, construct `ApiEvent` directly and call `logger.event(ev)`.

### Output

One JSON object per line written to `stdout` (or any handler attached to the `ortus.observability` logger). Pipeline-compatible with `jq`, Splunk, Datadog, etc.

```
{"timestamp": "2026-03-28T12:00:00.000Z", "request_id": "req-001", "event": "request_start", ...}
{"timestamp": "2026-03-28T12:00:00.014Z", "request_id": "req-001", "event": "request_end", ...}
```

---

## RequestIdMiddleware

### Behaviour

1. Reads `X-Request-ID` from incoming request headers (case-insensitive).
2. If absent, generates a new UUID4.
3. Stores the value in `scope["state"]["request_id"]` for downstream access.
4. Sets `X-Request-ID` response header on every response.

### Downstream access

```python
from fastapi import Request

@app.post("/reason")
async def reason(request: Request):
    request_id = request.state.request_id  # populated by middleware
    ...
```

### Registration

```python
from api_observability import observability_middleware

app = FastAPI(...)
app.add_middleware(observability_middleware)
```

---

## RateLimiter

### Algorithm

Token-bucket with a **fixed-window refill**: each window is refilled entirely after `window_s` seconds elapse. This is a simple, O(1) check with no background cleanup thread.

### Limits

| Setting | Env var | Default |
|---|---|---|
| Requests per window | `ORTUS_RATE_LIMIT_REQUESTS` | 60 |
| Window duration (seconds) | `ORTUS_RATE_LIMIT_WINDOW` | 60 |

Override per-instance:

```python
from api_observability import RateLimiter

limiter = RateLimiter(requests=30, window_s=30)
```

### Per-key, per-endpoint scoping

Each `(api_key_prefix, endpoint)` tuple has an independent bucket. Exceeding the limit on `/reason` does not affect `/review`.

### API

```python
allowed: bool
retry_after: int  # seconds until window refills

allowed, retry_after = limiter.check(api_key_prefix="ortus-op", endpoint="/reason")
if not allowed:
    raise HTTPException(429, headers={"Retry-After": str(retry_after)})
```

### Instrospection

```python
state = limiter.get_state(api_key_prefix, endpoint)
# → RateLimitState(tokens=59.0, last_refill=1743187200.0, count=1)
# or None if no request has been made for this bucket
```

### Clearing

```python
limiter.clear()  # removes all state; intended for testing
```

---

## observability_middleware

Composes `RequestIdMiddleware` → `RateLimitMiddleware` into a single ASGI app, outermost so `X-Request-ID` is available to all downstream layers.

### Automatic bypasses

Rate limiting is **not applied** when:
- The path is in the public set: `/health`, `/gate/status`, `/`, `/docs`, `/openapi.json`
- No `ORTUS_API_KEY` header is present (unauthenticated — auth gate handles this)

### Registration with custom limiter

```python
from api_observability import observability_middleware, RateLimiter

limiter = RateLimiter(requests=30, window_s=30)
app.add_middleware(observability_middleware, limiter=limiter)
```

---

## Events Reference

| Event name | When emitted |
|---|---|
| `request_start` | At the start of each HTTP request (inside `StructuredLogger.request_start`) |
| `request_end` | After the response is sent, with `status_code`, `duration_ms`, and any error |
| `rate_limited` | When `RateLimitMiddleware` returns a 429 |

---

## Operational Notes

### Multi-worker deployments

The rate limiter is **in-memory**. When running uvicorn with multiple workers, each worker maintains its own counter. For true per-key limits across workers, replace `RateLimiter` with a Redis-backed equivalent (e.g. a sliding-window log in Redis).

### Retention

Structured log lines written to `stdout` should be captured by your log aggregator. No internal event store is maintained by this module.

### Security considerations

- API key is logged as only the **first 8 characters** (prefix only) — the full key is never written to logs.
- `X-Request-ID` is accepted from the client. If your deployment has untrusted upstream proxies, generate rather than trust the incoming header. The middleware as written accepts the client-supplied value; add a trusted-proxy check if that is a concern.
- Rate limiting is a best-effort abuse control, not a security boundary. Determined attackers can exhaust limits; combine with auth-layer controls and upstream CDN rate limiting for harder enforcement.

---

## Files

| File | Purpose |
|---|---|
| `src/api_observability.py` | Implementation |
| `tests/test_api_observability.py` | Unit tests |
| `src/api_server.py` | Registers `observability_middleware` |
