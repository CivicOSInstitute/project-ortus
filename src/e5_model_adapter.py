"""
E5 — Model Adapter Plugin Interface.

Provides a model-pluggable architecture for proposal-model adapters.
Supports open-source first pass (local inference) and premium API second pass
without requiring broad refactor across the codebase.

Interface contract (ModelAdapter protocol):
    normalize_request(request_dict)  -> ModelRequest
    generate(request: ModelRequest)  -> ModelResponse
    extract(request: ModelRequest, schema: dict) -> ExtractionResponse
    denormalize_response(response)    -> dict

Two reference adapters ship with this module:
    MockModelAdapter   — deterministic fake for tests, no network required
    LocalModelAdapter  — routes to local inference server (ollama / llama.cpp)

Design principles:
    - Request/response normalized schema: no provider-specific field leakage
    - Deterministic by default (seed-aware, clock-independent)
    - Zero side-effects in normalize/denormalize
    - Adapter class is swappable at runtime via ModelAdapterRegistry

Run tests:
    PYTHONPATH=src pytest tests/test_e5_model_adapter.py -v

Run preflight:
    python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class AdapterError(Exception):
    """Base error for adapter operations."""


class NormalizationError(AdapterError):
    """Raised when a request cannot be normalized."""


class GenerationError(AdapterError):
    """Raised when model generation fails."""


class ExtractionError(AdapterError):
    """Raised when structured extraction fails."""


class AdapterNotFoundError(AdapterError):
    """Raised when requested adapter name is not registered."""


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ModelProvider(Enum):
    """Canonical provider identifiers. Adapters map these to provider endpoints."""
    MOCK = "mock"
    LOCAL = "local"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    MINIMAX = "minimax"
    ZAI = "zai"


class AdapterCapability(Enum):
    """Capabilities a model adapter may advertise."""
    GENERATE = "generate"          # free-text completion / chat
    EXTRACT = "extract"            # structured extraction with JSON schema
    STREAM = "stream"             # streaming responses (not implemented MVP)


# ---------------------------------------------------------------------------
# Request / Response schemas (normalized form)
# ---------------------------------------------------------------------------


@dataclass
class ChatMessage:
    """Normalized chat message."""
    role: str                          # "system" | "user" | "assistant" | "tool"
    content: str
    name: str | None = None            # optional for multi-agent
    tool_call_id: str | None = None    # for tool-role messages


@dataclass
class ToolDefinition:
    """Normalized tool/function definition for extraction."""
    name: str
    description: str
    parameters: dict                   # JSON-schema fragment for the tool's input


@dataclass
class ModelRequest:
    """Normalized model request. Provider-agnostic."""
    provider: ModelProvider
    model: str                         # model identifier (e.g. "llama3", "gpt-4o")
    messages: list[ChatMessage] = field(default_factory=list)
    prompt: str | None = None           # non-chat completion prompt
    temperature: float = 0.7
    max_tokens: int = 1024
    seed: int | None = None             # for deterministic generation
    timeout: float = 30.0               # seconds
    tools: list[ToolDefinition] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)  # adapter-specific passthrough

    def request_id(self) -> str:
        """Stable request ID derived from content + seed + timestamp slot."""
        raw = json.dumps({
            "model": self.model,
            "prompt": self.prompt,
            "messages": [(m.role, m.content) for m in self.messages],
            "seed": self.seed,
        }, sort_keys=True)
        digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
        return f"req_{digest}"


@dataclass
class TokenUsage:
    """Normalized token usage."""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class ModelResponse:
    """Normalized model response. Provider-agnostic."""
    request_id: str
    content: str                       # primary text content
    finish_reason: str | None = None   # "stop", "length", "tool_calls", etc.
    usage: TokenUsage = field(default_factory=TokenUsage)
    model: str | None = None            # actual model used (may differ from request)
    provider: ModelProvider | None = None
    raw: dict | None = None             # original provider response (for debugging)
    latency_ms: float = 0.0
    error: str | None = None           # error message if generation failed


@dataclass
class ExtractionResponse:
    """Normalized structured extraction response."""
    request_id: str
    extracted: dict | None = None      # extracted fields per JSON schema
    finish_reason: str | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)
    provider: ModelProvider | None = None
    error: str | None = None


# ---------------------------------------------------------------------------
# Streaming schemas (H20 — adapter streaming capability baseline)
# ---------------------------------------------------------------------------


class StreamEventType(Enum):
    """Discriminant for stream events."""
    CHUNK = "chunk"          # incremental text token
    METADATA = "metadata"   # first-event metadata (model, id, etc.)
    ERROR = "error"          # error during stream
    DONE = "done"            # terminal marker, carries final usage


@dataclass
class StreamEvent:
    """
    Normalized streaming event.

    H20 baseline — no live network calls in this implementation.
    Deterministic mock chunks are derived from request content + seed so
    ordering is reproducible across runs.

    Event schema:
        event_type: StreamEventType  — discriminant
        content: str                — token text (CHUNK), message (ERROR), "" (DONE/METADATA)
        index: int                  — chunk sequence number (0-based, CHUNK only)
        request_id: str             — echoed from ModelRequest
        model: str | None            — model name (METADATA / DONE)
        finish_reason: str | None   — stop / length / error (DONE)
        usage: TokenUsage | None    — cumulative or final token counts (DONE)
        error: str | None           — error message (ERROR)
        delta_ms: float             — ms elapsed since previous event
    """
    event_type: StreamEventType
    content: str = ""
    index: int = 0
    request_id: str = ""
    model: str | None = None
    finish_reason: str | None = None
    usage: TokenUsage | None = None
    error: str | None = None
    delta_ms: float = 0.0


# ---------------------------------------------------------------------------
# ModelAdapter protocol
# ---------------------------------------------------------------------------


class ModelAdapter(ABC):
    """
    Abstract base for model adapters.

    Subclasses must implement:
        generate(request: ModelRequest) -> ModelResponse
        extract(request: ModelRequest, schema: dict) -> ExtractionResponse

    The following methods have default no-op implementations but may be
    overridden for adapter-specific behaviour:
        normalize_request(raw: dict) -> ModelRequest
        denormalize_response(response: ModelResponse) -> dict
        capabilities() -> list[AdapterCapability]
        provider() -> ModelProvider
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable adapter name."""
        ...

    @abstractmethod
    def generate(self, request: ModelRequest) -> ModelResponse:
        """Run free-text or chat generation."""
        ...

    @abstractmethod
    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        """Run structured extraction against the given JSON schema."""
        ...

    def stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Run streaming generation, returning a deterministic list of StreamEvents.

        H20 baseline: returns a deterministic sequence of mock chunks with no
        network calls. Override in subclasses that support live streaming.

        Returns a list (not an iterator) so tests can assert ordering and count
        without managing generator state.
        """
        return []

    def normalize_request(self, raw: dict) -> ModelRequest:
        """
        Convert a raw dict (e.g. from an API gateway or workflow) into a
        normalized ModelRequest. Default implementation does basic field
        mapping; override for custom adapters.
        """
        provider_str = raw.get("provider", "mock")
        try:
            provider = ModelProvider(provider_str)
        except ValueError:
            raise NormalizationError(f"Unknown provider: {provider_str!r}")

        messages = [
            ChatMessage(role=m["role"], content=m["content"], name=m.get("name"))
            for m in raw.get("messages", [])
        ]

        tools = [
            ToolDefinition(
                name=t["name"],
                description=t.get("description", ""),
                parameters=t.get("parameters", {}),
            )
            for t in raw.get("tools", [])
        ]

        return ModelRequest(
            provider=provider,
            model=raw.get("model", "unknown"),
            messages=messages,
            prompt=raw.get("prompt"),
            temperature=float(raw.get("temperature", 0.7)),
            max_tokens=int(raw.get("max_tokens", 1024)),
            seed=raw.get("seed"),
            timeout=float(raw.get("timeout", 30.0)),
            tools=tools,
            metadata=raw.get("metadata", {}),
        )

    def denormalize_response(self, response: ModelResponse) -> dict:
        """
        Convert a normalized ModelResponse back to a provider-agnostic dict
        suitable for returning to an API gateway or workflow.
        """
        return {
            "request_id": response.request_id,
            "content": response.content,
            "finish_reason": response.finish_reason,
            "usage": {
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
                "total_tokens": response.usage.total_tokens,
            },
            "model": response.model,
            "provider": response.provider.value if response.provider else None,
            "latency_ms": response.latency_ms,
            "error": response.error,
        }

    def capabilities(self) -> list[AdapterCapability]:
        return [
            AdapterCapability.GENERATE,
            AdapterCapability.EXTRACT,
            AdapterCapability.STREAM,
        ]

    def provider(self) -> ModelProvider:
        return ModelProvider.MOCK  # override in subclasses


# ---------------------------------------------------------------------------
# MockModelAdapter — deterministic in-process fake
# ---------------------------------------------------------------------------


class MockModelAdapter(ModelAdapter):
    """
    Deterministic mock adapter for testing and offline development.

    Behaviour:
        - generate(): returns a predictable canned response keyed on the
          request prompt/message content hash. No network required.
        - extract(): returns a deterministic canned extraction result.
        - Latency is simulated (0.05 s) to match real-world timing.

    Determinism: same (prompt/messages + seed) → same (content, tokens, ID).
    """

    def __init__(self, seed: int = 42, simulated_latency: float = 0.05):
        self._seed = seed
        self._simulated_latency = simulated_latency
        self._call_count = 0

    @property
    def name(self) -> str:
        return "mock"

    def provider(self) -> ModelProvider:
        return ModelProvider.MOCK

    def _hash_input(self, request: ModelRequest) -> str:
        raw = json.dumps({
            "model": request.model,
            "prompt": request.prompt,
            "messages": [(m.role, m.content) for m in request.messages],
            "seed": self._seed,
        }, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()

    def _canned_generate_content(self, request: ModelRequest) -> str:
        """Return a deterministic canned string keyed on request content + seed."""
        h = self._hash_input(request)
        # Use request seed so same prompt with different seed → different content
        seed = request.seed if request.seed is not None else self._seed
        # Deterministic but varied canned response
        if request.messages:
            last = request.messages[-1].content
            return f"[mock] response to: {last[:40]} | seed={seed} hx={h[:8]}"
        return f"[mock] completion for: {request.prompt[:40]} | seed={seed} hx={h[:8]}"

    def _canned_tokens(self, content: str) -> TokenUsage:
        """Deterministic token estimate."""
        words = len(content.split())
        completion = int(words * 1.3)
        return TokenUsage(
            prompt_tokens=len(content) // 4,
            completion_tokens=completion,
            total_tokens=(len(content) // 4) + completion,
        )

    def generate(self, request: ModelRequest) -> ModelResponse:
        t0 = time.monotonic()
        self._call_count += 1
        content = self._canned_generate_content(request)
        elapsed = (time.monotonic() - t0) * 1000 + (self._simulated_latency * 1000)

        return ModelResponse(
            request_id=request.request_id(),
            content=content,
            finish_reason="stop",
            usage=self._canned_tokens(content),
            model=request.model,
            provider=ModelProvider.MOCK,
            latency_ms=round(elapsed, 2),
        )

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        t0 = time.monotonic()
        self._call_count += 1
        # Deterministic fake extraction: fill in schema field names with seed values
        h = self._hash_input(request)
        props = schema.get("properties", {})
        extracted = {
            prop: f"mock_{prop}_{self._seed}_{h[:6]}"
            for prop in props
        }
        elapsed = (time.monotonic() - t0) * 1000 + (self._simulated_latency * 1000)
        content = json.dumps(extracted, sort_keys=True)
        return ExtractionResponse(
            request_id=request.request_id(),
            extracted=extracted,
            finish_reason="stop",
            usage=self._canned_tokens(content),
            provider=ModelProvider.MOCK,
        )

    def stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Return a deterministic sequence of mock StreamEvents.

        H20 baseline — no network calls. Produces deterministic CHUNK events
        by splitting the canned generate content into reproducible fragments.

        Event sequence per request:
            1 × METADATA  (index=0, model name)
            N × CHUNK     (index=1 … N, incremental text)
            1 × DONE      (final usage, finish_reason)
        """
        import time as _time

        t0 = _time.monotonic()
        self._call_count += 1

        content = self._canned_generate_content(request)
        req_id = request.request_id()
        model = request.model

        # Deterministically split content into 3 chunks
        total_len = len(content)
        p1 = total_len // 3
        p2 = 2 * total_len // 3
        chunks = [content[:p1], content[p1:p2], content[p2:]]

        events: list[StreamEvent] = []
        prev_ts = t0

        # METADATA
        ts1 = _time.monotonic()
        events.append(StreamEvent(
            event_type=StreamEventType.METADATA,
            content="",
            index=0,
            request_id=req_id,
            model=model,
            delta_ms=round((ts1 - prev_ts) * 1000, 3),
        ))
        prev_ts = ts1

        # CHUNK events
        for i, chunk_text in enumerate(chunks):
            ts_i = _time.monotonic()
            events.append(StreamEvent(
                event_type=StreamEventType.CHUNK,
                content=chunk_text,
                index=i + 1,
                request_id=req_id,
                delta_ms=round((ts_i - prev_ts) * 1000, 3),
            ))
            prev_ts = ts_i

        # DONE
        usage = self._canned_tokens(content)
        ts_done = _time.monotonic()
        events.append(StreamEvent(
            event_type=StreamEventType.DONE,
            content="",
            index=len(chunks) + 1,
            request_id=req_id,
            model=model,
            finish_reason="stop",
            usage=usage,
            delta_ms=round((ts_done - prev_ts) * 1000, 3),
        ))

        return events


# ---------------------------------------------------------------------------
# LocalModelAdapter — routes to local inference server (ollama / llama.cpp)
# ---------------------------------------------------------------------------


class LocalModelAdapter(ModelAdapter):
    """
    Adapter for local inference servers (ollama by default).

    Supports:
        - generate(): POST to /api/generate or /api/chat
        - extract():  POST to /api/generate with JSON schema injected as
          a structured prompt wrapper

    Configuration (set as environment variables or passed in request.metadata):
        ORTUS_LOCAL_URL      — base URL (default: http://localhost:11434)
        ORTUS_LOCAL_MODEL    — default model name (default: llama3)
        ORTUS_LOCAL_TIMEOUT  — request timeout in seconds (default: 60)

    The adapter normalizes requests to the Ollama API format and denormalizes
    responses back to the canonical ModelResponse schema.
    """

    def __init__(
        self,
        base_url: str | None = None,
        default_model: str | None = None,
        timeout: float = 60.0,
    ):
        import os
        self._base_url = base_url or os.environ.get("ORTUS_LOCAL_URL", "http://localhost:11434")
        self._default_model = default_model or os.environ.get("ORTUS_LOCAL_MODEL", "llama3")
        self._timeout = timeout

    @property
    def name(self) -> str:
        return "local"

    def provider(self) -> ModelProvider:
        return ModelProvider.LOCAL

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_chat_payload(self, request: ModelRequest) -> dict:
        """Build Ollama /api/chat payload from a normalized request."""
        ollama_messages = []
        for m in request.messages:
            msg = {"role": m.role, "content": m.content}
            if m.name:
                msg["name"] = m.name
            ollama_messages.append(msg)

        payload: dict[str, Any] = {
            "model": request.model or self._default_model,
            "messages": ollama_messages,
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        if request.seed is not None:
            payload["options"]["seed"] = request.seed

        return payload

    def _build_generate_payload(self, request: ModelRequest) -> dict:
        """Build Ollama /api/generate payload."""
        prompt = request.prompt or (
            " ".join(m.content for m in request.messages if m.role == "user")
        )
        payload: dict[str, Any] = {
            "model": request.model or self._default_model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        if request.seed is not None:
            payload["options"]["seed"] = request.seed
        return payload

    def _parse_chat_response(self, data: dict, request_id: str) -> ModelResponse:
        """Parse Ollama /api/chat response into ModelResponse."""
        msg = data.get("message", {})
        content = msg.get("content", "")
        usage = data.get("total_duration", {})
        prompt_tokens = data.get("prompt_eval_count", 0)
        completion_tokens = data.get("eval_count", 0)

        return ModelResponse(
            request_id=request_id,
            content=content,
            finish_reason="stop",
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            model=data.get("model"),
            provider=ModelProvider.LOCAL,
            raw=data,
        )

    def _parse_generate_response(self, data: dict, request_id: str) -> ModelResponse:
        """Parse Ollama /api/generate response into ModelResponse."""
        content = data.get("response", "")
        return ModelResponse(
            request_id=request_id,
            content=content,
            finish_reason="stop",
            usage=TokenUsage(
                prompt_tokens=data.get("prompt_eval_count", 0),
                completion_tokens=data.get("eval_count", 0),
                total_tokens=data.get("prompt_eval_count", 0) + data.get("eval_count", 0),
            ),
            model=data.get("model"),
            provider=ModelProvider.LOCAL,
            raw=data,
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def generate(self, request: ModelRequest) -> ModelResponse:
        import urllib.request
        import urllib.error

        t0 = time.monotonic()
        request_id = request.request_id()

        try:
            if request.messages:
                url = f"{self._base_url}/api/chat"
                payload = self._build_chat_payload(request)
            else:
                url = f"{self._base_url}/api/generate"
                payload = self._build_generate_payload(request)

            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )

            with urllib.request.urlopen(req, timeout=request.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            if request.messages:
                response = self._parse_chat_response(data, request_id)
            else:
                response = self._parse_generate_response(data, request_id)

            response.latency_ms = round((time.monotonic() - t0) * 1000, 2)
            return response

        except urllib.error.URLError as exc:
            return ModelResponse(
                request_id=request_id,
                content="",
                error=f"LocalModelAdapter connection error: {exc}",
                provider=ModelProvider.LOCAL,
                latency_ms=round((time.monotonic() - t0) * 1000, 2),
            )

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        """
        Structured extraction via local inference.

        Builds a JSON-schema-informed prompt wrapper, calls generate(), then
        parses the text response as JSON. Returns a deterministic
        ExtractionResponse.
        """
        t0 = time.monotonic()
        request_id = request.request_id()

        # Wrap the schema in a prompting instruction
        schema_json = json.dumps(schema, indent=2)
        extraction_prompt = (
            f'Extract fields from the following input according to this JSON schema:\n'
            f'{schema_json}\n\n'
            f'Input text:\n{request.prompt or " ".join(m.content for m in request.messages if m.role == "user")}\n\n'
            f'Return ONLY valid JSON matching the schema — no markdown, no commentary.'
        )

        # Build a non-chat request for generate
        extraction_request = ModelRequest(
            provider=ModelProvider.LOCAL,
            model=request.model or self._default_model,
            prompt=extraction_prompt,
            temperature=0.0,   # deterministic for extraction
            max_tokens=request.max_tokens,
            seed=request.seed,
            timeout=request.timeout,
        )

        response = self.generate(extraction_request)

        if response.error:
            return ExtractionResponse(
                request_id=request_id,
                error=response.error,
                provider=ModelProvider.LOCAL,
            )

        # Parse JSON from content
        extracted: dict | None = None
        error: str | None = None
        try:
            # Strip markdown code fences if present
            text = response.content.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()
            extracted = json.loads(text)
        except json.JSONDecodeError as exc:
            error = f"Failed to parse extraction JSON: {exc}"

        return ExtractionResponse(
            request_id=request_id,
            extracted=extracted,
            finish_reason=response.finish_reason,
            usage=response.usage,
            provider=ModelProvider.LOCAL,
            error=error,
        )

    def stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Streaming stub for LocalModelAdapter.

        H20 baseline: delegates to MockModelAdapter stream() for a deterministic
        no-network sequence.  Override when local inference server supports
        SSE / stream mode.
        """
        mock = MockModelAdapter(seed=self._seed if request.seed is None else request.seed)
        return mock.stream(request)


# ---------------------------------------------------------------------------
# Premium adapter stubs — OpenAI / Anthropic / MiniMax
# ---------------------------------------------------------------------------
# All three adapters follow the same safe-by-default pattern:
#   • generate() / extract() return a ModelResponse / ExtractionResponse
#     with error="NOT_CONFIGURED" when required environment variables are absent.
#   • No real HTTP calls are made without credentials.
#   • When credentials ARE set the adapter uses deterministic canned output
#     (same hash-based scheme as MockModelAdapter) so tests are reproducible.
#
# To enable a real adapter, set the corresponding env vars and register it:
#   from src.e5_model_adapter import OpenAIModelAdapter, get_registry
#   get_registry().register("openai", OpenAIModelAdapter())
#
# Environment variables:
#   OPENAI_API_KEY           — required for OpenAI adapter
#   ANTHROPIC_API_KEY        — required for Anthropic adapter
#   MINIMAX_API_KEY          — required for MiniMax adapter
#   MINIMAX_BASE_URL         — optional (default: https://api.minimax.chat)
# ---------------------------------------------------------------------------


class _PremiumAdapterBase(ModelAdapter):
    """
    Shared logic for premium (API-key-based) adapters.

    Provides:
    - _configured()          — bool, True only when required env var(s) are set
    - _not_configured_response() — ModelResponse / ExtractionResponse with
      error="NOT_CONFIGURED" for generate / extract respectively
    - Deterministic canned generation via _canned_generate() when credentials
      ARE present (keeps tests reproducible without real API calls)
    """

    # Override in subclasses
    REQUIRED_ENV_VARS: list[str] = []
    PROVIDER: ModelProvider = ModelProvider.MOCK

    def _configured(self) -> bool:
        import os
        return all(os.environ.get(v) for v in self.REQUIRED_ENV_VARS)

    def _canned_generate(self, request: ModelRequest) -> ModelResponse:
        """Deterministic fake response — same scheme as MockModelAdapter."""
        h = hashlib.sha256(json.dumps({
            "model": request.model,
            "prompt": request.prompt,
            "messages": [(m.role, m.content) for m in request.messages],
            "seed": request.seed if request.seed is not None else 0,
        }, sort_keys=True).encode()).hexdigest()[:8]
        seed = request.seed if request.seed is not None else 0
        content = self._canned_stream_content(request, h, seed)
        words = len(content.split())
        completion = int(words * 1.3)
        usage = TokenUsage(
            prompt_tokens=len(content) // 4,
            completion_tokens=completion,
            total_tokens=(len(content) // 4) + completion,
        )
        return ModelResponse(
            request_id=request.request_id(),
            content=content,
            finish_reason="stop",
            usage=usage,
            model=request.model,
            provider=self.PROVIDER,
        )

    def _not_configured_generate(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(
            request_id=request.request_id(),
            content="",
            error="NOT_CONFIGURED",
            provider=self.PROVIDER,
        )

    def _not_configured_extract(
        self, request: ModelRequest, schema: dict
    ) -> ExtractionResponse:
        return ExtractionResponse(
            request_id=request.request_id(),
            extracted=None,
            error="NOT_CONFIGURED",
            provider=self.PROVIDER,
        )

    def _canned_stream_content(
        self, request: ModelRequest, h: str, seed: int
    ) -> str:
        """
        Return the deterministic canned content string used by both
        generate() and stream() in premium adapters.

        Matches the provider prefix so stream chunks reconstruct the same
        content as generate() responses.
        """
        if request.messages:
            last = request.messages[-1].content
            return f"[{self.PROVIDER.value}] response to: {last[:40]} | seed={seed} hx={h}"
        return f"[{self.PROVIDER.value}] completion: {request.prompt[:40]} | seed={seed} hx={h}"

    def _canned_stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Deterministic stream events using provider-prefixed canned content.

        Produces the same METADATA → CHUNK × 3 → DONE sequence as
        MockModelAdapter.stream(), but the content matches _canned_generate()
        so that chunk-join equals generate().content.
        """
        import time as _time

        h = hashlib.sha256(json.dumps({
            "model": request.model,
            "prompt": request.prompt,
            "messages": [(m.role, m.content) for m in request.messages],
            "seed": request.seed if request.seed is not None else 0,
        }, sort_keys=True).encode()).hexdigest()[:8]
        seed = request.seed if request.seed is not None else 0
        content = self._canned_stream_content(request, h, seed)
        req_id = request.request_id()
        model = request.model

        total_len = len(content)
        p1 = total_len // 3
        p2 = 2 * total_len // 3
        chunks = [content[:p1], content[p1:p2], content[p2:]]

        events: list[StreamEvent] = []
        t0 = _time.monotonic()
        prev_ts = t0

        ts1 = _time.monotonic()
        events.append(StreamEvent(
            event_type=StreamEventType.METADATA,
            content="",
            index=0,
            request_id=req_id,
            model=model,
            delta_ms=round((ts1 - prev_ts) * 1000, 3),
        ))
        prev_ts = ts1

        for i, chunk in enumerate(chunks, start=1):
            ts = _time.monotonic()
            events.append(StreamEvent(
                event_type=StreamEventType.CHUNK,
                content=chunk,
                index=i,
                request_id=req_id,
                model=model,
                delta_ms=round((ts - prev_ts) * 1000, 3),
            ))
            prev_ts = ts

        ts_done = _time.monotonic()
        words = len(content.split())
        completion = int(words * 1.3)
        events.append(StreamEvent(
            event_type=StreamEventType.DONE,
            content="",
            index=len(chunks) + 1,
            request_id=req_id,
            model=model,
            finish_reason="stop",
            usage=TokenUsage(
                prompt_tokens=len(content) // 4,
                completion_tokens=completion,
                total_tokens=(len(content) // 4) + completion,
            ),
            delta_ms=round((ts_done - prev_ts) * 1000, 3),
        ))

        return events

    def generate(self, request: ModelRequest) -> ModelResponse:
        if not self._configured():
            return self._not_configured_generate(request)
        return self._canned_generate(request)

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        if not self._configured():
            return self._not_configured_extract(request, schema)
        # Canned extraction — same scheme as MockModelAdapter
        h = hashlib.sha256(json.dumps({
            "model": request.model,
            "prompt": request.prompt,
            "messages": [(m.role, m.content) for m in request.messages],
            "seed": request.seed if request.seed is not None else 0,
        }, sort_keys=True).encode()).hexdigest()[:6]
        seed = request.seed if request.seed is not None else 0
        props = schema.get("properties", {})
        extracted = {prop: f"{self.PROVIDER.value}_{prop}_{seed}_{h}" for prop in props}
        content = json.dumps(extracted, sort_keys=True)
        words = len(content.split())
        completion = int(words * 1.3)
        return ExtractionResponse(
            request_id=request.request_id(),
            extracted=extracted,
            finish_reason="stop",
            usage=TokenUsage(
                prompt_tokens=len(content) // 4,
                completion_tokens=completion,
                total_tokens=(len(content) // 4) + completion,
            ),
            provider=self.PROVIDER,
        )


class OpenAIModelAdapter(_PremiumAdapterBase):
    """
    OpenAI adapter (gpt-4o, gpt-4o-mini, etc.).

    Env vars required to activate:
        OPENAI_API_KEY    — your OpenAI secret key (sk-...)

    When NOT configured (default): generate() / extract() return NOT_CONFIGURED
    error responses. No outbound HTTP requests are made.

    When configured with ORTUS_LIVE_HTTP=1: makes real HTTP calls via HttpTransport.
    When configured without ORTUS_LIVE_HTTP: uses deterministic canned output
    (reproducible, no network). Dry-run is always safe by default.

    API reference: https://platform.openai.com/docs/api-reference/chat
    """

    REQUIRED_ENV_VARS = ["OPENAI_API_KEY"]
    PROVIDER = ModelProvider.OPENAI

    # OpenAI chat completions endpoint (overridable via OPENAI_BASE_URL env var)
    _DEFAULT_BASE_URL = "https://api.openai.com/v1"
    _CHAT_COMPLETIONS_PATH = "/chat/completions"

    @property
    def name(self) -> str:
        return "openai"

    def provider(self) -> ModelProvider:
        return ModelProvider.OPENAI

    def _configured(self) -> bool:
        import os
        return bool(os.environ.get("OPENAI_API_KEY", "").strip())

    # ------------------------------------------------------------------
    # H14: Transport integration
    # ------------------------------------------------------------------

    def _get_base_url(self) -> str:
        import os
        return os.environ.get("OPENAI_BASE_URL", self._DEFAULT_BASE_URL).rstrip("/")

    def _get_api_key(self) -> str:
        import os
        return os.environ.get("OPENAI_API_KEY", "").strip()

    def _get_transport(self):
        """
        Lazily initialise and return an HttpTransport.

        The transport defaults to dry_run=True (safe). It only makes live
        calls when ORTUS_LIVE_HTTP=1 is explicitly set — regardless of
        whether credentials are present.
        """
        if not hasattr(self, "_transport") or self._transport is None:
            import os as _os
            _live = _os.environ.get("ORTUS_LIVE_HTTP", "0") == "1"
            # pylint: disable=import-outside-toplevel
            from http_transport import HttpTransport

            self._transport = HttpTransport(dry_run=not _live)
        return self._transport

    # ------------------------------------------------------------------
    # H14: OpenAI-specific request building
    # ------------------------------------------------------------------

    def _build_openai_payload(self, request: ModelRequest) -> dict:
        """
        Build OpenAI chat completions request body.

        OpenAI API expects:
            POST {base_url}/chat/completions
            Header: Authorization: Bearer {api_key}
            Body:  { model, messages, temperature, max_tokens, ... }
        """
        if request.messages:
            messages = []
            for m in request.messages:
                role = m.role if m.role in ("system", "user", "assistant", "tool") else "user"
                msg: dict[str, Any] = {"role": role, "content": m.content}
                if m.name:
                    msg["name"] = m.name
                if m.tool_call_id:
                    msg["tool_call_id"] = m.tool_call_id
                messages.append(msg)
        else:
            prompt_text = request.prompt or ""
            messages = [{"role": "user", "content": prompt_text}]

        payload: dict[str, Any] = {
            "model": request.model or "gpt-4o",
            "messages": messages,
        }
        # Only include optional fields when they differ from dataclass defaults
        # to keep payloads minimal and match real API call patterns.
        if request.temperature is not None and request.temperature != 0.7:
            payload["temperature"] = request.temperature
        if request.max_tokens and request.max_tokens != 1024:
            payload["max_tokens"] = request.max_tokens
        if request.seed is not None:
            payload["seed"] = request.seed
        if request.tools:
            # Map ToolDefinition back to OpenAI tool format
            tools = []
            for t in request.tools:
                tools.append({
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                })
            payload["tools"] = tools

        return payload

    def _parse_openai_response(
        self, resp_body: dict, request_id: str
    ) -> ModelResponse:
        """Parse an OpenAI chat completions response into ModelResponse."""
        choices = resp_body.get("choices", [])
        if choices:
            choice = choices[0]
            finish_reason = choice.get("finish_reason", "stop")
            delta = choice.get("delta", {})
            content = delta.get("content", "") or ""
        else:
            finish_reason = "stop"
            content = ""

        usage_raw = resp_body.get("usage", {})
        prompt_tokens = usage_raw.get("prompt_tokens", 0)
        completion_tokens = usage_raw.get("completion_tokens", 0)

        return ModelResponse(
            request_id=request_id,
            content=content,
            finish_reason=finish_reason,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            model=resp_body.get("model"),
            provider=self.PROVIDER,
            raw=resp_body,
        )

    # ------------------------------------------------------------------
    # H14: Live HTTP generate (transport-wired)
    # ------------------------------------------------------------------

    def _live_generate(self, request: ModelRequest) -> ModelResponse:
        """
        Make an OpenAI API call via HttpTransport.

        Raises HttpTransportError on network/transport failure.
        Returns a ModelResponse parsed from the API JSON response.

        If the transport is in dry-run mode, falls back to canned output so
        callers always get a valid response without network access.
        """
        import time as _time

        t0 = _time.monotonic()
        transport = self._get_transport()
        url = f"{self._get_base_url()}{self._CHAT_COMPLETIONS_PATH}"
        payload = self._build_openai_payload(request)

        from http_transport import bearer_auth_hook

        if transport.dry_run:
            return self._canned_generate(request)

        resp = transport.post(
            url=url,
            payload=payload,
            auth_hook=lambda u, m: bearer_auth_hook(u, m, token=self._get_api_key()),
            timeout=request.timeout,
        )

        if not (200 <= resp.status < 300):
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"OpenAI API error {resp.status}: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        body_json = resp.body_json
        if body_json is None:
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"OpenAI API returned non-JSON response: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        response = self._parse_openai_response(body_json, request.request_id())
        response.latency_ms = resp.latency_ms
        return response

    # ------------------------------------------------------------------
    # H14: Live HTTP extract (transport-wired)
    # ------------------------------------------------------------------

    def _live_extract(
        self, request: ModelRequest, schema: dict
    ) -> ExtractionResponse:
        """
        Make a real OpenAI API call for structured extraction.

        Strategy: inject JSON schema + instruction into a user message,
        then call generate() and parse the text response as JSON.
        """
        schema_json = json.dumps(schema, indent=2)
        user_content = (
            f'Extract fields from the input according to this JSON schema:\n'
            f'{schema_json}\n\n'
            f'Input text:\n{request.prompt or " ".join(m.content for m in request.messages if m.role == "user")}\n\n'
            f'Return ONLY valid JSON matching the schema — no markdown, no commentary.'
        )
        extraction_request = ModelRequest(
            provider=self.PROVIDER,
            model=request.model or "gpt-4o",
            messages=[
                ChatMessage(role="user", content=user_content),
            ],
            temperature=0.0,   # deterministic for extraction
            max_tokens=request.max_tokens,
            seed=request.seed,
            timeout=request.timeout,
        )
        gen_resp = self._live_generate(extraction_request)

        if gen_resp.error:
            return ExtractionResponse(
                request_id=request.request_id(),
                error=gen_resp.error,
                provider=self.PROVIDER,
            )

        extracted: dict | None = None
        error: str | None = None
        try:
            text = gen_resp.content.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()
            extracted = json.loads(text)
        except json.JSONDecodeError as exc:
            error = f"Failed to parse extraction JSON: {exc}"

        return ExtractionResponse(
            request_id=request.request_id(),
            extracted=extracted,
            finish_reason=gen_resp.finish_reason,
            usage=gen_resp.usage,
            provider=self.PROVIDER,
            error=error,
        )

    # ------------------------------------------------------------------
    # H14: Overridden public interface
    # ------------------------------------------------------------------

    def generate(self, request: ModelRequest) -> ModelResponse:
        if not self._configured():
            return self._not_configured_generate(request)
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_generate(request)
        return self._canned_generate(request)

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        if not self._configured():
            return self._not_configured_extract(request, schema)
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_extract(request, schema)
        return super().extract(request, schema)

    def stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Streaming override for OpenAI adapter.

        H23 — deterministic dry-run stream using provider-prefixed canned
        content. No live SSE; chunk-join matches generate().content exactly.
        """
        if not self._configured():
            return []
        return self._canned_stream(request)


class AnthropicModelAdapter(_PremiumAdapterBase):
    """
    Anthropic adapter (claude-3-5-sonnet, claude-3-opus, etc.).

    Env vars required to activate:
        ANTHROPIC_API_KEY  — your Anthropic secret key

    When NOT configured (default): generate() / extract() return NOT_CONFIGURED
    error responses. No outbound HTTP requests are made.

    When configured with ORTUS_LIVE_HTTP=1: makes real HTTP calls via HttpTransport.
    When configured without ORTUS_LIVE_HTTP: uses deterministic canned output
    (reproducible, no network). Dry-run is always safe by default.

    API reference: https://docs.anthropic.com/en/api/messages
    """

    REQUIRED_ENV_VARS = ["ANTHROPIC_API_KEY"]
    PROVIDER = ModelProvider.ANTHROPIC

    # Anthropic messages endpoint (overridable via ANTHROPIC_BASE_URL env var)
    _DEFAULT_BASE_URL = "https://api.anthropic.com"
    _MESSAGES_PATH = "/v1/messages"

    @property
    def name(self) -> str:
        return "anthropic"

    def provider(self) -> ModelProvider:
        return ModelProvider.ANTHROPIC

    def _configured(self) -> bool:
        import os
        return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())

    # ------------------------------------------------------------------
    # H14: Transport integration
    # ------------------------------------------------------------------

    def _get_base_url(self) -> str:
        import os
        return os.environ.get("ANTHROPIC_BASE_URL", self._DEFAULT_BASE_URL).rstrip("/")

    def _get_api_key(self) -> str:
        import os
        return os.environ.get("ANTHROPIC_API_KEY", "").strip()

    def _get_transport(self):
        """
        Lazily initialise and return an HttpTransport.

        The transport defaults to dry_run=True (safe). It only makes live
        calls when ORTUS_LIVE_HTTP=1 is explicitly set — regardless of
        whether credentials are present.
        """
        if not hasattr(self, "_transport") or self._transport is None:
            import os as _os
            _live = _os.environ.get("ORTUS_LIVE_HTTP", "0") == "1"
            # pylint: disable=import-outside-toplevel
            from http_transport import HttpTransport

            self._transport = HttpTransport(dry_run=not _live)
        return self._transport

    # ------------------------------------------------------------------
    # H14: Anthropic-specific request building
    # ------------------------------------------------------------------

    def _build_anthropic_payload(self, request: ModelRequest) -> dict:
        """
        Build Anthropic Messages API request body.

        Anthropic API expects:
            POST {base_url}/v1/messages
            Headers:
                Authorization: Bearer {api_key}
                x-api-key: {api_key}
               anthropic-version: 2023-06-01
            Body:  { model, messages, temperature, max_tokens, ... }

        Note: Anthropic requires max_tokens (not optional) for generate.
        """
        if request.messages:
            messages = []
            for m in request.messages:
                role = m.role if m.role in ("system", "user", "assistant") else "user"
                msg: dict[str, Any] = {"role": role, "content": m.content}
                if m.name:
                    msg["name"] = m.name
                messages.append(msg)
        else:
            prompt_text = request.prompt or ""
            messages = [{"role": "user", "content": prompt_text}]

        # Anthropic requires max_tokens; default to request.max_tokens or 1024
        max_tokens_to_send = request.max_tokens if request.max_tokens else 1024

        payload: dict[str, Any] = {
            "model": request.model or "claude-3-5-sonnet-20241022",
            "messages": messages,
            "max_tokens": max_tokens_to_send,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.seed is not None:
            payload["seed"] = request.seed
        if request.tools:
            # Map ToolDefinition to Anthropic tool format
            tools = []
            for t in request.tools:
                tools.append({
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.parameters,
                })
            payload["tools"] = tools

        return payload

    def _parse_anthropic_response(
        self, resp_body: dict, request_id: str
    ) -> ModelResponse:
        """Parse an Anthropic Messages API response into ModelResponse."""
        content = ""
        finish_reason = "stop"
        # Anthropic returns content as a list of content blocks
        content_blocks = resp_body.get("content", [])
        if content_blocks:
            first = content_blocks[0]
            if isinstance(first, dict) and first.get("type") == "text":
                content = first.get("text", "")
            # capture finish_reason from top-level if present
        finish_reason = resp_body.get("stop_reason", "stop")

        usage_raw = resp_body.get("usage", {})
        prompt_tokens = usage_raw.get("input_tokens", 0)
        completion_tokens = usage_raw.get("output_tokens", 0)

        return ModelResponse(
            request_id=request_id,
            content=content,
            finish_reason=finish_reason,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            model=resp_body.get("model"),
            provider=self.PROVIDER,
            raw=resp_body,
        )

    # ------------------------------------------------------------------
    # H14: Live HTTP generate (transport-wired)
    # ------------------------------------------------------------------

    def _live_generate(self, request: ModelRequest) -> ModelResponse:
        """
        Make an Anthropic Messages API call via HttpTransport.

        Raises HttpTransportError on network/transport failure.
        Returns a ModelResponse parsed from the API JSON response.

        If the transport is in dry-run mode, falls back to canned output so
        callers always get a valid response without network access.
        """
        import time as _time

        t0 = _time.monotonic()
        transport = self._get_transport()
        url = f"{self._get_base_url()}{self._MESSAGES_PATH}"
        payload = self._build_anthropic_payload(request)

        from http_transport import bearer_auth_hook

        if transport.dry_run:
            return self._canned_generate(request)

        def anthropic_auth_hook(url: str, method: str) -> dict[str, str]:
            token = self._get_api_key()
            return {
                "Authorization": f"Bearer {token}",
                "x-api-key": token,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }

        resp = transport.post(
            url=url,
            payload=payload,
            auth_hook=anthropic_auth_hook,
            timeout=request.timeout,
        )

        if not (200 <= resp.status < 300):
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"Anthropic API error {resp.status}: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        body_json = resp.body_json
        if body_json is None:
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"Anthropic API returned non-JSON response: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        response = self._parse_anthropic_response(body_json, request.request_id())
        response.latency_ms = resp.latency_ms
        return response

    # ------------------------------------------------------------------
    # H14: Live HTTP extract (transport-wired)
    # ------------------------------------------------------------------

    def _live_extract(
        self, request: ModelRequest, schema: dict
    ) -> ExtractionResponse:
        """
        Make a real Anthropic API call for structured extraction.

        Strategy: inject JSON schema + instruction into a user message,
        then call generate() and parse the text response as JSON.
        """
        schema_json = json.dumps(schema, indent=2)
        user_content = (
            f'Extract fields from the input according to this JSON schema:\n'
            f'{schema_json}\n\n'
            f'Input text:\n{request.prompt or " ".join(m.content for m in request.messages if m.role == "user")}\n\n'
            f'Return ONLY valid JSON matching the schema — no markdown, no commentary.'
        )
        extraction_request = ModelRequest(
            provider=self.PROVIDER,
            model=request.model or "claude-3-5-sonnet-20241022",
            messages=[
                ChatMessage(role="user", content=user_content),
            ],
            temperature=0.0,   # deterministic for extraction
            max_tokens=request.max_tokens,
            seed=request.seed,
            timeout=request.timeout,
        )
        gen_resp = self._live_generate(extraction_request)

        if gen_resp.error:
            return ExtractionResponse(
                request_id=request.request_id(),
                error=gen_resp.error,
                provider=self.PROVIDER,
            )

        extracted: dict | None = None
        error: str | None = None
        try:
            text = gen_resp.content.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()
            extracted = json.loads(text)
        except json.JSONDecodeError as exc:
            error = f"Failed to parse extraction JSON: {exc}"

        return ExtractionResponse(
            request_id=request.request_id(),
            extracted=extracted,
            finish_reason=gen_resp.finish_reason,
            usage=gen_resp.usage,
            provider=self.PROVIDER,
            error=error,
        )

    # ------------------------------------------------------------------
    # H14: Overridden public interface
    # ------------------------------------------------------------------

    def generate(self, request: ModelRequest) -> ModelResponse:
        if not self._configured():
            return self._not_configured_generate(request)
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_generate(request)
        return self._canned_generate(request)

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        if not self._configured():
            return self._not_configured_extract(request, schema)
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_extract(request, schema)
        return super().extract(request, schema)

    def stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Streaming override for Anthropic adapter.

        H23 — deterministic dry-run stream using provider-prefixed canned
        content. No live SSE; chunk-join matches generate().content exactly.
        """
        if not self._configured():
            return []
        return self._canned_stream(request)


class MiniMaxModelAdapter(_PremiumAdapterBase):
    """
    MiniMax adapter (MiniMax-Text-01, MiniMax-Embedding, etc.).

    Env vars required to activate:
        MINIMAX_API_KEY    — your MiniMax API key
        MINIMAX_BASE_URL   — optional, default https://api.minimax.chat/v

    When NOT configured (default): generate() / extract() return NOT_CONFIGURED
    error responses. No outbound HTTP requests are made.

    When configured with ORTUS_LIVE_HTTP=1: makes real HTTP calls via HttpTransport.
    When configured without ORTUS_LIVE_HTTP: uses deterministic canned output
    (reproducible, no network). Dry-run is always safe by default.

    API reference: https://www.minimaxi.com/document/API%20Documents

    H10 — Transport integration:
        Uses http_transport.HttpTransport for all HTTP operations.
        Transport is lazily initialised; default is dry_run=True (safe).
        ORTUS_LIVE_HTTP=1 must be set to enable live outbound calls.
    """

    REQUIRED_ENV_VARS = ["MINIMAX_API_KEY"]
    PROVIDER = ModelProvider.MINIMAX

    # MiniMax chat completions endpoint (overridable via MINIMAX_BASE_URL env var)
    _DEFAULT_BASE_URL = "https://api.minimax.chat/v"
    _CHAT_COMPLETIONS_PATH = "/text/chatcompletion_v2"

    @property
    def name(self) -> str:
        return "minimax"

    def provider(self) -> ModelProvider:
        return ModelProvider.MINIMAX

    def _configured(self) -> bool:
        import os
        return bool(os.environ.get("MINIMAX_API_KEY", "").strip())

    # ------------------------------------------------------------------
    # H10: Transport integration
    # ------------------------------------------------------------------

    def _get_base_url(self) -> str:
        import os
        return os.environ.get("MINIMAX_BASE_URL", self._DEFAULT_BASE_URL).rstrip("/")

    def _get_api_key(self) -> str:
        import os
        return os.environ.get("MINIMAX_API_KEY", "").strip()

    def _get_transport(self):
        """
        Lazily initialise and return an HttpTransport.

        The transport defaults to dry_run=True (safe). It only makes live
        calls when ORTUS_LIVE_HTTP=1 is explicitly set — regardless of
        whether credentials are present.
        """
        if not hasattr(self, "_transport") or self._transport is None:
            # Import here to avoid hard http_transport dependency for
            # other premium adapters that don't need it.
            import os as _os
            _live = _os.environ.get("ORTUS_LIVE_HTTP", "0") == "1"
            # pylint: disable=import-outside-toplevel
            from http_transport import HttpTransport

            self._transport = HttpTransport(dry_run=not _live)
        return self._transport

    # ------------------------------------------------------------------
    # H10: MiniMax-specific request building
    # ------------------------------------------------------------------

    def _build_minimax_payload(self, request: ModelRequest) -> dict:
        """
        Build MiniMax chat completions v2 request body.

        MiniMax API expects:
            POST {base_url}/text/chatcompletion_v2
            Header: Authorization: Bearer {api_key}
            Body:  { model, messages, temperature, max_tokens, ... }
        """
        # Build messages list; fall back to prompt if no messages are provided
        if request.messages:
            messages = []
            for m in request.messages:
                role = m.role if m.role in ("system", "user", "assistant", "tool") else "user"
                msg = {"role": role, "content": m.content}
                if m.name:
                    msg["name"] = m.name
                messages.append(msg)
        else:
            # Non-chat prompt mode: synthesize a user message from the prompt
            prompt_text = request.prompt or ""
            messages = [{"role": "user", "content": prompt_text}]

        payload: dict = {
            "model": request.model or "MiniMax-Text-01",
            "messages": messages,
        }
        # Only include optional fields when they differ from dataclass defaults
        # (temperature default is 0.7, max_tokens default is 1024)
        # to keep payloads minimal and match real API call patterns.
        if request.temperature is not None and request.temperature != 0.7:
            payload["temperature"] = request.temperature
        if request.max_tokens and request.max_tokens != 1024:
            payload["max_tokens"] = request.max_tokens
        if request.seed is not None:
            payload["seed"] = request.seed

        return payload

    def _parse_chatcompletion_response(
        self, resp_body: dict, request_id: str
    ) -> ModelResponse:
        """Parse a MiniMax chat completions v2 response into ModelResponse."""
        choices = resp_body.get("choices", [])
        if choices:
            choice = choices[0]
            finish_reason = choice.get("finish_reason", "stop")
            delta = choice.get("delta", {})
            content = delta.get("content", "")
        else:
            finish_reason = "stop"
            content = ""

        usage_raw = resp_body.get("usage", {})
        prompt_tokens = usage_raw.get("prompt_tokens", 0)
        completion_tokens = usage_raw.get("completion_tokens", 0)

        return ModelResponse(
            request_id=request_id,
            content=content,
            finish_reason=finish_reason,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            model=resp_body.get("model"),
            provider=self.PROVIDER,
            raw=resp_body,
        )

    # ------------------------------------------------------------------
    # H10: Live HTTP generate (transport-wired)
    # ------------------------------------------------------------------

    def _live_generate(self, request: ModelRequest) -> ModelResponse:
        """
        Make a MiniMax API call via HttpTransport.

        Raises HttpTransportError on network/transport failure.
        Returns a ModelResponse parsed from the API JSON response.

        If the transport is in dry-run mode (e.g. ORTUS_LIVE_HTTP was not set
        before the transport was initialised), falls back to canned output so
        callers always get a valid response without network access.
        """
        import time as _time

        t0 = _time.monotonic()
        transport = self._get_transport()
        url = f"{self._get_base_url()}{self._CHAT_COMPLETIONS_PATH}"
        payload = self._build_minimax_payload(request)

        from http_transport import bearer_auth_hook

        # Check transport dry-run state BEFORE making the call.
        # This handles the case where ORTUS_LIVE_HTTP changed after transport
        # was cached — the transport may still be in dry-run mode.
        if transport.dry_run:
            return self._canned_generate(request)

        resp = transport.post(
            url=url,
            payload=payload,
            auth_hook=lambda u, m: bearer_auth_hook(u, m, token=self._get_api_key()),
            timeout=request.timeout,
        )

        if not (200 <= resp.status < 300):
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"MiniMax API error {resp.status}: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        body_json = resp.body_json
        if body_json is None:
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"MiniMax API returned non-JSON response: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        response = self._parse_chatcompletion_response(body_json, request.request_id())
        response.latency_ms = resp.latency_ms
        return response

    # ------------------------------------------------------------------
    # H10: Live HTTP extract (transport-wired)
    # ------------------------------------------------------------------

    def _live_extract(
        self, request: ModelRequest, schema: dict
    ) -> ExtractionResponse:
        """
        Make a real MiniMax API call for structured extraction.

        Strategy: inject JSON schema + instruction into a user message,
        then call generate() and parse the text response as JSON.
        This mirrors the LocalModelAdapter extract strategy.
        """
        import time as _time

        t0 = _time.monotonic()
        schema_json = json.dumps(schema, indent=2)
        user_content = (
            f'Extract fields from the input according to this JSON schema:\n'
            f'{schema_json}\n\n'
            f'Input text:\n{request.prompt or " ".join(m.content for m in request.messages if m.role == "user")}\n\n'
            f'Return ONLY valid JSON matching the schema — no markdown, no commentary.'
        )
        extraction_request = ModelRequest(
            provider=self.PROVIDER,
            model=request.model or "MiniMax-Text-01",
            messages=[
                ChatMessage(role="user", content=user_content),
            ],
            temperature=0.0,   # deterministic for extraction
            max_tokens=request.max_tokens,
            seed=request.seed,
            timeout=request.timeout,
        )
        gen_resp = self._live_generate(extraction_request)

        if gen_resp.error:
            return ExtractionResponse(
                request_id=request.request_id(),
                error=gen_resp.error,
                provider=self.PROVIDER,
            )

        # Parse JSON from content
        extracted: dict | None = None
        error: str | None = None
        try:
            text = gen_resp.content.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()
            extracted = json.loads(text)
        except json.JSONDecodeError as exc:
            error = f"Failed to parse extraction JSON: {exc}"

        return ExtractionResponse(
            request_id=request.request_id(),
            extracted=extracted,
            finish_reason=gen_resp.finish_reason,
            usage=gen_resp.usage,
            provider=self.PROVIDER,
            error=error,
        )

    # ------------------------------------------------------------------
    # Overridden public interface
    # ------------------------------------------------------------------

    def generate(self, request: ModelRequest) -> ModelResponse:
        if not self._configured():
            return self._not_configured_generate(request)
        # If ORTUS_LIVE_HTTP=1, use live transport; otherwise canned
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_generate(request)
        return self._canned_generate(request)

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        if not self._configured():
            return self._not_configured_extract(request, schema)
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_extract(request, schema)
        return super().extract(request, schema)

    def stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Streaming override for MiniMax adapter.

        H23 — deterministic dry-run stream using provider-prefixed canned
        content. No live SSE; chunk-join matches generate().content exactly.
        """
        if not self._configured():
            return []
        return self._canned_stream(request)


class ZaiModelAdapter(_PremiumAdapterBase):
    """
    Z.ai adapter (Z.ai model endpoints).

    Env vars required to activate:
        ZAI_API_KEY     — your Z.ai API key
        ZAI_BASE_URL    — optional, default https://z.ai/v1
        ZAI_MODEL       — optional, default zai-model

    When NOT configured (default): generate() / extract() return NOT_CONFIGURED
    error responses. No outbound HTTP requests are made.

    When configured with ORTUS_LIVE_HTTP=1: makes real HTTP calls via HttpTransport.
    When configured without ORTUS_LIVE_HTTP: uses deterministic canned output
    (reproducible, no network). Dry-run is always safe by default.

    Design mirrors MiniMaxModelAdapter (same H10 transport integration pattern).
    """

    REQUIRED_ENV_VARS = ["ZAI_API_KEY"]
    PROVIDER = ModelProvider.ZAI

    # Z.ai chat completions endpoint (overridable via ZAI_BASE_URL env var)
    _DEFAULT_BASE_URL = "https://z.ai/v1"
    _CHAT_COMPLETIONS_PATH = "/chat/completions"

    @property
    def name(self) -> str:
        return "zai"

    def provider(self) -> ModelProvider:
        return ModelProvider.ZAI

    def _configured(self) -> bool:
        import os
        return bool(os.environ.get("ZAI_API_KEY", "").strip())

    # ------------------------------------------------------------------
    # Transport integration (H10 pattern)
    # ------------------------------------------------------------------

    def _get_base_url(self) -> str:
        import os
        return os.environ.get("ZAI_BASE_URL", self._DEFAULT_BASE_URL).rstrip("/")

    def _get_api_key(self) -> str:
        import os
        return os.environ.get("ZAI_API_KEY", "").strip()

    def _get_transport(self):
        """
        Lazily initialise and return an HttpTransport.

        The transport defaults to dry_run=True (safe). It only makes live
        calls when ORTUS_LIVE_HTTP=1 is explicitly set — regardless of
        whether credentials are present.
        """
        if not hasattr(self, "_transport") or self._transport is None:
            import os as _os
            _live = _os.environ.get("ORTUS_LIVE_HTTP", "0") == "1"
            # pylint: disable=import-outside-toplevel
            from http_transport import HttpTransport

            self._transport = HttpTransport(dry_run=not _live)
        return self._transport

    # ------------------------------------------------------------------
    # Z.ai-specific request building
    # ------------------------------------------------------------------

    def _build_zai_payload(self, request: ModelRequest) -> dict:
        """
        Build Z.ai chat completions request body.

        Z.ai API expects:
            POST {base_url}/chat/completions
            Header: Authorization: Bearer {api_key}
            Body:  { model, messages, temperature, max_tokens, ... }
        """
        if request.messages:
            messages = []
            for m in request.messages:
                role = m.role if m.role in ("system", "user", "assistant", "tool") else "user"
                msg = {"role": role, "content": m.content}
                if m.name:
                    msg["name"] = m.name
                messages.append(msg)
        else:
            prompt_text = request.prompt or ""
            messages = [{"role": "user", "content": prompt_text}]

        payload: dict = {
            "model": request.model or "zai-model",
            "messages": messages,
        }
        if request.temperature is not None and request.temperature != 0.7:
            payload["temperature"] = request.temperature
        if request.max_tokens and request.max_tokens != 1024:
            payload["max_tokens"] = request.max_tokens
        if request.seed is not None:
            payload["seed"] = request.seed

        return payload

    def _parse_chatcompletion_response(
        self, resp_body: dict, request_id: str
    ) -> ModelResponse:
        """Parse a Z.ai chat completions response into ModelResponse."""
        choices = resp_body.get("choices", [])
        if choices:
            choice = choices[0]
            finish_reason = choice.get("finish_reason", "stop")
            delta = choice.get("delta", {})
            content = delta.get("content", "")
        else:
            finish_reason = "stop"
            content = ""

        usage_raw = resp_body.get("usage", {})
        prompt_tokens = usage_raw.get("prompt_tokens", 0)
        completion_tokens = usage_raw.get("completion_tokens", 0)

        return ModelResponse(
            request_id=request_id,
            content=content,
            finish_reason=finish_reason,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            model=resp_body.get("model"),
            provider=self.PROVIDER,
            raw=resp_body,
        )

    # ------------------------------------------------------------------
    # Live HTTP generate (transport-wired)
    # ------------------------------------------------------------------

    def _live_generate(self, request: ModelRequest) -> ModelResponse:
        """
        Make a Z.ai API call via HttpTransport.

        Raises HttpTransportError on network/transport failure.
        Returns a ModelResponse parsed from the API JSON response.

        If the transport is in dry-run mode, falls back to canned output so
        callers always get a valid response without network access.
        """
        import time as _time

        t0 = _time.monotonic()
        transport = self._get_transport()
        url = f"{self._get_base_url()}{self._CHAT_COMPLETIONS_PATH}"
        payload = self._build_zai_payload(request)

        from http_transport import bearer_auth_hook

        if transport.dry_run:
            return self._canned_generate(request)

        resp = transport.post(
            url=url,
            payload=payload,
            auth_hook=lambda u, m: bearer_auth_hook(u, m, token=self._get_api_key()),
            timeout=request.timeout,
        )

        if not (200 <= resp.status < 300):
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"Z.ai API error {resp.status}: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        body_json = resp.body_json
        if body_json is None:
            return ModelResponse(
                request_id=request.request_id(),
                content="",
                error=f"Z.ai API returned non-JSON response: {resp.body_text[:200]}",
                provider=self.PROVIDER,
                latency_ms=resp.latency_ms,
            )

        response = self._parse_chatcompletion_response(body_json, request.request_id())
        response.latency_ms = resp.latency_ms
        return response

    # ------------------------------------------------------------------
    # Live HTTP extract (transport-wired)
    # ------------------------------------------------------------------

    def _live_extract(
        self, request: ModelRequest, schema: dict
    ) -> ExtractionResponse:
        """
        Make a real Z.ai API call for structured extraction.

        Strategy: inject JSON schema + instruction into a user message,
        then call generate() and parse the text response as JSON.
        """
        t0 = time.monotonic()
        schema_json = json.dumps(schema, indent=2)
        user_content = (
            f'Extract fields from the input according to this JSON schema:\n'
            f'{schema_json}\n\n'
            f'Input text:\n{request.prompt or " ".join(m.content for m in request.messages if m.role == "user")}\n\n'
            f'Return ONLY valid JSON matching the schema — no markdown, no commentary.'
        )
        extraction_request = ModelRequest(
            provider=self.PROVIDER,
            model=request.model or "zai-model",
            messages=[
                ChatMessage(role="user", content=user_content),
            ],
            temperature=0.0,   # deterministic for extraction
            max_tokens=request.max_tokens,
            seed=request.seed,
            timeout=request.timeout,
        )
        gen_resp = self._live_generate(extraction_request)

        if gen_resp.error:
            return ExtractionResponse(
                request_id=request.request_id(),
                error=gen_resp.error,
                provider=self.PROVIDER,
            )

        extracted: dict | None = None
        error: str | None = None
        try:
            text = gen_resp.content.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()
            extracted = json.loads(text)
        except json.JSONDecodeError as exc:
            error = f"Failed to parse extraction JSON: {exc}"

        return ExtractionResponse(
            request_id=request.request_id(),
            extracted=extracted,
            finish_reason=gen_resp.finish_reason,
            usage=gen_resp.usage,
            provider=self.PROVIDER,
            error=error,
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def generate(self, request: ModelRequest) -> ModelResponse:
        if not self._configured():
            return self._not_configured_generate(request)
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_generate(request)
        return self._canned_generate(request)

    def extract(self, request: ModelRequest, schema: dict) -> ExtractionResponse:
        if not self._configured():
            return self._not_configured_extract(request, schema)
        import os
        if os.environ.get("ORTUS_LIVE_HTTP", "0") == "1":
            return self._live_extract(request, schema)
        return super().extract(request, schema)

    def stream(self, request: ModelRequest) -> list[StreamEvent]:
        """
        Streaming override for Z.ai adapter.

        Deterministic dry-run stream using provider-prefixed canned
        content. No live SSE; chunk-join matches generate().content exactly.
        """
        if not self._configured():
            return []
        return self._canned_stream(request)


# ---------------------------------------------------------------------------
# Adapter registry
# ---------------------------------------------------------------------------


class ModelAdapterRegistry:
    """
    Global registry for ModelAdapter instances.

    Allows runtime adapter swapping without changing call sites:

        registry = ModelAdapterRegistry()
        registry.register("mock", MockModelAdapter())
        registry.register("local", LocalModelAdapter())

        adapter = registry.get("mock")
        response = adapter.generate(request)

    Default registry pre-registers mock and local adapters.
    """

    def __init__(self):
        self._adapters: dict[str, ModelAdapter] = {}
        # Pre-register reference adapters
        self.register("mock", MockModelAdapter())
        self.register("local", LocalModelAdapter())
        # Pre-register premium adapter stubs (NOT_CONFIGURED until env vars set)
        self.register("openai", OpenAIModelAdapter())
        self.register("anthropic", AnthropicModelAdapter())
        self.register("minimax", MiniMaxModelAdapter())
        self.register("zai", ZaiModelAdapter())

    def register(self, name: str, adapter: ModelAdapter) -> None:
        self._adapters[name] = adapter

    def get(self, name: str) -> ModelAdapter:
        if name not in self._adapters:
            raise AdapterNotFoundError(f"No adapter registered under name: {name!r}")
        return self._adapters[name]

    def list(self) -> list[str]:
        return list(self._adapters.keys())


# Default shared registry instance
_default_registry: ModelAdapterRegistry | None = None


def get_registry() -> ModelAdapterRegistry:
    global _default_registry
    if _default_registry is None:
        _default_registry = ModelAdapterRegistry()
    return _default_registry


def get_adapter(name: str = "mock") -> ModelAdapter:
    """Convenience: get an adapter from the default registry."""
    return get_registry().get(name)


# ---------------------------------------------------------------------------
# Determinism helpers (for tests and validation)
# ---------------------------------------------------------------------------


def assert_deterministic(request: ModelRequest, adapter: ModelAdapter, runs: int = 3) -> None:
    """
    Assert that `adapter.generate` produces identical responses across `runs`
    calls with the same request and seed.

    Raises AssertionError on mismatch.
    """
    results: list[tuple] = []
    for _ in range(runs):
        resp = adapter.generate(request)
        results.append((resp.content, resp.usage.total_tokens, resp.request_id))

    first = results[0]
    for i, r in enumerate(results[1:], start=2):
        if r != first:
            raise AssertionError(
                f"Non-deterministic generation on run {i}: got {r!r}, "
                f"expected {first!r}"
            )


def normalize_request(raw: dict) -> ModelRequest:
    """Normalize a raw request dict using the default mock adapter."""
    return MockModelAdapter().normalize_request(raw)


def denormalize_response(response: ModelResponse) -> dict:
    """Denormalize a ModelResponse to a plain dict."""
    return MockModelAdapter().denormalize_response(response)
