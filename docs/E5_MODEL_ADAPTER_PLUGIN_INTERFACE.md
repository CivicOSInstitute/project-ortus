# E5 — Model Adapter Plugin Interface

## Purpose

Provide a model-pluggable architecture for proposal-model adapters. Supports open-source first pass (local inference) and premium API second pass (OpenAI, Anthropic, MiniMax) without broad refactor.

## Architecture

```
Request (raw dict)
    │
    ▼
normalize_request()   ──►  ModelRequest  ──►  ModelAdapter.generate()
                                                       │
                                                       ▼
ModelResponse  ◄──  denormalize_response()  ◄──  ModelResponse
```

**ModelAdapter** is the interface contract. Two reference adapters ship in this module:

| Adapter | Provider | Use |
|---|---|---|
| `MockModelAdapter` | `mock` | Tests, offline dev, deterministic baselines |
| `LocalModelAdapter` | `local` | Ollama / llama.cpp local inference server |

## Interface Contract

```python
class ModelAdapter(ABC):
    @property
    def name(self) -> str: ...

    def generate(self, request: ModelRequest) -> ModelResponse: ...

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse: ...

    def normalize_request(self, raw: dict) -> ModelRequest: ...

    def denormalize_response(self, response: ModelResponse) -> dict: ...

    def capabilities(self) -> list[AdapterCapability]: ...

    def provider(self) -> ModelProvider: ...
```

### Normalized Schemas

**`ModelRequest`** — provider-agnostic input:
- `provider: ModelProvider` — canonical provider identifier
- `model: str` — model name
- `messages: list[ChatMessage]` — chat conversation turns
- `prompt: str | None` — non-chat completion prompt
- `temperature: float`, `max_tokens: int`, `seed: int | None`
- `timeout: float`, `tools: list[ToolDefinition]`
- `metadata: dict` — adapter-specific passthrough

**`ModelResponse`** — provider-agnostic output:
- `request_id: str`, `content: str`, `finish_reason: str | None`
- `usage: TokenUsage` (prompt/completion/total tokens)
- `model: str | None`, `provider: ModelProvider | None`
- `latency_ms: float`, `error: str | None`
- `raw: dict | None` — original provider response

**`ExtractionResponse`** — structured extraction output:
- `request_id: str`, `extracted: dict | None`
- `finish_reason: str | None`, `usage: TokenUsage`
- `provider: ModelProvider | None`, `error: str | None`

## H20 — Streaming Capability Baseline

**`StreamEventType`** — event discriminant enum:
- `CHUNK` — incremental text token
- `METADATA` — first-event metadata (model name, request id)
- `ERROR` — error during stream
- `DONE` — terminal marker with final usage and finish_reason

**`StreamEvent`** — normalized streaming event:
- `event_type: StreamEventType`
- `content: str` — token text (CHUNK), "" (METADATA/DONE/ERROR)
- `index: int` — 0-based sequence number (METADATA=0, CHUNK=1…, DONE=last)
- `request_id: str`, `model: str | None`
- `finish_reason: str | None` (DONE only)
- `usage: TokenUsage | None` (DONE only)
- `error: str | None` (ERROR only)
- `delta_ms: float` — ms elapsed since previous event

**`stream(request: ModelRequest) -> list[StreamEvent]`** — streaming interface:
- Returns a deterministic list of events (no network calls in baseline)
- Sequence: METADATA → N×CHUNK → DONE
- MockModelAdapter produces `[mock]`-prefixed chunk content
- OpenAI, Anthropic, and MiniMax adapters override with provider-prefixed
  canned output via `_canned_stream()` (H23). Chunk-join reconstructs the
  exact same string as `generate().content`. Live SSE is not yet implemented.
- Listed in `capabilities()` as `AdapterCapability.STREAM`

**Deterministic chunking** — content is split into 3 equal-length chunks using
integer division boundaries so the split points are stable across runs for the
same input.

## Run Commands

```bash
# All E5 tests (including H20/H23 streaming)
PYTHONPATH=src pytest tests/test_e5_model_adapter.py -v

# H20/H23 streaming tests only
python3 -m pytest tests/test_e5_model_adapter.py -q -k stream

# Preflight
python3 automation/nsf_preflight.py --strict

# Smoke (no server required)
PYTHONPATH=src python3 -c "
from src.e5_model_adapter import MockModelAdapter, ModelRequest, ModelProvider
a = MockModelAdapter(seed=42)
req = ModelRequest(provider=ModelProvider.MOCK, model='llama3', prompt='Hello world', seed=42)
resp = a.generate(req)
print('OK:', resp.content[:60])
"

# Streaming smoke
PYTHONPATH=src python3 -c "
from src.e5_model_adapter import MockModelAdapter, StreamEventType
a = MockModelAdapter(seed=42)
req = ModelRequest(provider=ModelProvider.MOCK, model='llama3', prompt='Hello world', seed=42)
events = a.stream(req)
for e in events:
    print(e.event_type.value, e.index, repr(e.content[:30]))
"
```

## Extending to Premium APIs

To add OpenAI, Anthropic, or MiniMax:

1. Subclass `ModelAdapter`
2. Implement `generate()` — map `ModelRequest` to provider API format, parse response to `ModelResponse`
3. Implement `extract()` — wrap schema in prompt, call `generate()`, parse JSON result
4. Register: `registry.register("openai", OpenAIModelAdapter(...))`
5. No changes needed to call sites — swap by adapter name in registry

Key design constraints enforced:
- **No provider-specific fields in `ModelRequest`/`ModelResponse`** — all adapters normalize to the same schema
- **Deterministic by default** — `seed` parameter propagates through all adapters
- **Reversible** — `normalize_request` / `denormalize_response` are round-trip safe
