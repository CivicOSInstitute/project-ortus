# E5 — Premium Model Adapter Stubs

Three provider-agnostic premium adapter stubs ship with `src/e5_model_adapter.py`:
`OpenAIModelAdapter`, `AnthropicModelAdapter`, `MiniMaxModelAdapter`.

All three are **safe by default** — they return `NOT_CONFIGURED` error responses
when credentials are absent, and make zero outbound HTTP calls without a valid API key.

---

## Enabling real credentials

### OpenAI (H14 — transport-wired)

OpenAI follows the same transport-wired pattern as MiniMax (H10):

```bash
export OPENAI_API_KEY="sk-..."   # your OpenAI secret key
# optional: export OPENAI_BASE_URL="https://api.openai.com/v1"  # default
# to enable live HTTP calls (disabled by default):
export ORTUS_LIVE_HTTP=1
```

```python
from src.e5_model_adapter import OpenAIModelAdapter, get_adapter
adapter = get_adapter("openai")
```

#### OpenAI operational modes

| State | API key set | ORTUS_LIVE_HTTP | Behaviour |
|---|---|---|---|
| `NOT_CONFIGURED` | No | — | Returns `NOT_CONFIGURED` error. No network. |
| `Canned` | Yes | Not `1` | Deterministic fake output. No network. |
| `Live` | Yes | `1` | Real HTTP call via `HttpTransport`. Network required. |

#### Streaming (`stream()` — H20 baseline)

`OpenAIModelAdapter.stream()` is implemented as of H20. It returns a
deterministic sequence of `StreamEvent`s (METADATA → 3×CHUNK → DONE) with no
live network calls, matching the `MockModelAdapter` behaviour. When
`ORTUS_LIVE_HTTP=1` is set, the same canned stream is returned (live SSE is not
yet implemented).

### Anthropic (H14 — transport-wired)

Anthropic follows the same transport-wired pattern as MiniMax (H10):

```bash
export ANTHROPIC_API_KEY="sk-ant-..."   # your Anthropic secret key
# optional: export ANTHROPIC_BASE_URL="https://api.anthropic.com"  # default
# to enable live HTTP calls (disabled by default):
export ORTUS_LIVE_HTTP=1
```

```python
from src.e5_model_adapter import AnthropicModelAdapter, get_adapter
adapter = get_adapter("anthropic")
```

#### Anthropic operational modes

| State | API key set | ORTUS_LIVE_HTTP | Behaviour |
|---|---|---|---|
| `NOT_CONFIGURED` | No | — | Returns `NOT_CONFIGURED` error. No network. |
| `Canned` | Yes | Not `1` | Deterministic fake output. No network. |
| `Live` | Yes | `1` | Real HTTP call via `HttpTransport`. Network required. |

#### Streaming (`stream()` — H20 baseline)

`AnthropicModelAdapter.stream()` is implemented as of H20. It returns a
deterministic sequence of `StreamEvent`s (METADATA → 3×CHUNK → DONE) with no
live network calls, matching the `MockModelAdapter` behaviour. When
`ORTUS_LIVE_HTTP=1` is set, the same canned stream is returned (live SSE is not
yet implemented).

### MiniMax (H10 — transport-wired)

MiniMax is the first premium adapter with a full transport-wired implementation:

```bash
export MINIMAX_API_KEY="your-minimax-key"
# optional: export MINIMAX_BASE_URL="https://api.minimax.chat/v"   # default
# to enable live HTTP calls (disabled by default):
export ORTUS_LIVE_HTTP=1
```

```python
from src.e5_model_adapter import MiniMaxModelAdapter, get_registry
get_registry().register("minimax", MiniMaxModelAdapter())
adapter = get_adapter("minimax")
```

#### Three operational modes

| State | API key set | ORTUS_LIVE_HTTP | Behaviour |
|---|---|---|---|
| `NOT_CONFIGURED` | No | — | Returns `NOT_CONFIGURED` error. No network. |
| `Canned` | Yes | Not `1` | Deterministic fake output. No network. |
| `Live` | Yes | `1` | Real HTTP call via `HttpTransport`. Network required. |

#### Streaming (`stream()` — H20 baseline)

`MiniMaxModelAdapter.stream()` is implemented as of H20. It returns a
deterministic sequence of `StreamEvent`s (METADATA → 3×CHUNK → DONE) with no
live network calls, matching the `MockModelAdapter` behaviour. When
`ORTUS_LIVE_HTTP=1` is set, the same canned stream is returned (live SSE is not
yet implemented).

#### Transport integration (H10)

`MiniMaxModelAdapter` uses `src.http_transport.HttpTransport` for all HTTP
operations. The transport is lazily initialised and always defaults to
`dry_run=True` unless `ORTUS_LIVE_HTTP=1` is explicitly set — even when
credentials are present. This means:

- No live outbound calls are made without explicit opt-in.
- The transport's request/response is fully inspectable in tests.
- Swapping the transport (for metrics, retry logic, or a different HTTP client)
  requires only overriding `_get_transport()`.

#### Run MiniMax transport tests

```bash
cd ortus
PYTHONPATH=. pytest tests/test_e5_model_adapter.py -v -k "MiniMax"
# Run with live HTTP (requires real credentials + ORTUS_LIVE_HTTP=1):
#   PYTHONPATH=. ORTUS_LIVE_HTTP=1 pytest tests/test_e5_model_adapter.py -v -k "MiniMax"
```

---

## Swapping adapters at runtime

The registry pattern allows adapter swapping without refactoring call sites:

```python
from src.e5_model_adapter import get_adapter, get_registry

# Re-route all calls through a different provider
get_registry().register("mock", get_adapter("openai"))
```

---

## Determinism

When credentials ARE present but `ORTUS_LIVE_HTTP` is not set, adapters use
deterministic canned output (keyed on request content + seed) so tests remain
reproducible without real API calls. MiniMax additionally falls back to canned
output when the transport is in dry-run mode, ensuring a valid response even
when `ORTUS_LIVE_HTTP=1` is set but the transport was cached before the flag
was enabled.

---

## Run all E5 tests

```bash
cd ortus
PYTHONPATH=. pytest tests/test_e5_model_adapter.py tests/test_http_transport.py -v
```
