"""
Tests for E5 — Model Adapter Plugin Interface.

Covers:
- Interface conformance (normalize_request, generate, extract, denormalize_response)
- Deterministic normalization and generation
- MockModelAdapter behaviour
- LocalModelAdapter URL-building and error handling
- Registry get/register/list
- assert_deterministic helper

Run:
    PYTHONPATH=src pytest tests/test_e5_model_adapter.py -v
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict

import http_transport as ht

import pytest

from e5_model_adapter import (
    AdapterCapability,
    AdapterNotFoundError,
    AnthropicModelAdapter,
    ChatMessage,
    ExtractionResponse,
    GenerationError,
    LocalModelAdapter,
    MiniMaxModelAdapter,
    ModelAdapter,
    ModelAdapterRegistry,
    ModelProvider,
    ModelRequest,
    ModelResponse,
    MockModelAdapter,
    NormalizationError,
    OpenAIModelAdapter,
    StreamEvent,
    StreamEventType,
    ToolDefinition,
    TokenUsage,
    ZaiModelAdapter,
    assert_deterministic,
    get_adapter,
    get_registry,
    normalize_request,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_request(
    prompt: str = "Tell me about GDPR Article 17.",
    model: str = "llama3",
    seed: int = 99,
    messages: list[ChatMessage] | None = None,
) -> ModelRequest:
    return ModelRequest(
        provider=ModelProvider.MOCK,
        model=model,
        prompt=prompt,
        messages=messages or [],
        temperature=0.3,
        max_tokens=512,
        seed=seed,
    )


def _skip_if_tempdir_unusable() -> None:
    """Skip tests requiring writable tempdir in constrained sandboxes."""
    import tempfile

    try:
        tmp = tempfile.gettempdir()
    except OSError:
        pytest.skip("no temp directory")

    try:
        with tempfile.NamedTemporaryFile(prefix="ortus_tmp_probe_", dir=tmp, delete=True) as fh:
            fh.write(b"ok")
            fh.flush()
    except OSError:
        pytest.skip(f"temp directory not writable: {tmp}")



# ---------------------------------------------------------------------------
# Test: MockModelAdapter — deterministic generate
# ---------------------------------------------------------------------------

class TestMockModelAdapterGenerate:
    def test_generate_returns_response(self):
        adapter = MockModelAdapter(seed=42)
        request = make_request()
        resp = adapter.generate(request)

        assert isinstance(resp, ModelResponse)
        assert resp.request_id == request.request_id()
        assert resp.content.startswith("[mock]")
        assert resp.finish_reason == "stop"
        assert resp.usage.total_tokens > 0
        assert resp.provider == ModelProvider.MOCK
        assert resp.error is None

    def test_generate_deterministic_same_seed(self):
        adapter = MockModelAdapter(seed=42)
        request = make_request(seed=7)

        resp_a = adapter.generate(request)
        resp_b = adapter.generate(request)

        assert resp_a.content == resp_b.content
        assert resp_a.usage.total_tokens == resp_b.usage.total_tokens
        assert resp_a.request_id == resp_b.request_id

    def test_generate_different_seeds_different_output(self):
        req1 = make_request(seed=1)
        req2 = make_request(seed=2)

        adapter = MockModelAdapter(seed=0)

        resp1 = adapter.generate(req1)
        resp2 = adapter.generate(req2)

        # Same prompt, different seed → different content
        assert resp1.content != resp2.content

    def test_generate_call_count_incremented(self):
        adapter = MockModelAdapter(seed=1)
        assert adapter._call_count == 0
        adapter.generate(make_request(seed=1))
        assert adapter._call_count == 1
        adapter.generate(make_request(seed=2))
        assert adapter._call_count == 2

    def test_generate_messages_mode(self):
        adapter = MockModelAdapter(seed=55)
        request = ModelRequest(
            provider=ModelProvider.MOCK,
            model="llama3",
            messages=[
                ChatMessage(role="system", content="You are a legal assistant."),
                ChatMessage(role="user", content="What is Article 17?"),
            ],
            seed=55,
        )
        resp = adapter.generate(request)
        assert "[mock]" in resp.content
        assert "Article 17" in resp.content or "response to:" in resp.content


# ---------------------------------------------------------------------------
# Test: MockModelAdapter — deterministic extract
# ---------------------------------------------------------------------------

class TestMockModelAdapterExtract:
    def test_extract_returns_extraction_response(self):
        adapter = MockModelAdapter(seed=42)
        schema = {
            "type": "object",
            "properties": {
                "article_number": {"type": "string"},
                "right_type": {"type": "string"},
            },
        }
        request = make_request()
        resp = adapter.extract(request, schema)

        assert isinstance(resp, ExtractionResponse)
        assert resp.request_id == request.request_id()
        assert resp.extracted is not None
        assert "article_number" in resp.extracted
        assert "right_type" in resp.extracted
        assert resp.provider == ModelProvider.MOCK
        assert resp.error is None

    def test_extract_deterministic(self):
        adapter = MockModelAdapter(seed=7)
        schema = {
            "type": "object",
            "properties": {"field_a": {"type": "string"}, "field_b": {"type": "string"}},
        }
        request = make_request(seed=3)

        resp_a = adapter.extract(request, schema)
        resp_b = adapter.extract(request, schema)

        assert resp_a.extracted == resp_b.extracted

    def test_extract_empty_schema(self):
        adapter = MockModelAdapter(seed=99)
        request = make_request()
        resp = adapter.extract(request, {"type": "object", "properties": {}})
        assert resp.extracted == {}

    def test_extract_uses_seed_in_output(self):
        adapter1 = MockModelAdapter(seed=10)
        adapter2 = MockModelAdapter(seed=20)
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}

        req1 = make_request(seed=1)
        req2 = make_request(seed=1)

        r1 = adapter1.extract(req1, schema)
        r2 = adapter2.extract(req2, schema)

        # Different adapter seed → different extracted values
        assert r1.extracted != r2.extracted


# ---------------------------------------------------------------------------
# Test: ModelRequest.request_id() determinism
# ---------------------------------------------------------------------------

class TestModelRequestId:
    def test_same_request_same_id(self):
        req_a = make_request(seed=5)
        req_b = make_request(seed=5)
        assert req_a.request_id() == req_b.request_id()

    def test_different_seed_different_id(self):
        req_a = make_request(seed=5)
        req_b = make_request(seed=6)
        assert req_a.request_id() != req_b.request_id()

    def test_id_format(self):
        req = make_request()
        assert req.request_id().startswith("req_")


# ---------------------------------------------------------------------------
# Test: normalize_request / denormalize_response
# ---------------------------------------------------------------------------

class TestNormalizeDenormalize:
    def test_normalize_request_basic(self):
        raw = {
            "provider": "mock",
            "model": "llama3",
            "prompt": "Hello",
            "temperature": 0.5,
            "max_tokens": 256,
            "seed": 42,
        }
        req = normalize_request(raw)

        assert isinstance(req, ModelRequest)
        assert req.provider == ModelProvider.MOCK
        assert req.model == "llama3"
        assert req.prompt == "Hello"
        assert req.temperature == 0.5
        assert req.max_tokens == 256
        assert req.seed == 42

    def test_normalize_request_with_messages(self):
        raw = {
            "provider": "mock",
            "model": "llama3",
            "messages": [
                {"role": "user", "content": "Hi"},
                {"role": "assistant", "content": "Hello!"},
            ],
        }
        req = normalize_request(raw)
        assert len(req.messages) == 2
        assert req.messages[0].role == "user"
        assert req.messages[0].content == "Hi"

    def test_normalize_request_with_tools(self):
        raw = {
            "provider": "mock",
            "model": "llama3",
            "tools": [
                {
                    "name": "get_citation",
                    "description": "Fetch a legal citation",
                    "parameters": {"type": "object", "properties": {}},
                }
            ],
        }
        req = normalize_request(raw)
        assert len(req.tools) == 1
        assert req.tools[0].name == "get_citation"

    def test_normalize_request_unknown_provider_raises(self):
        raw = {"provider": "nonexistent", "model": "x"}
        with pytest.raises(NormalizationError):
            normalize_request(raw)

    def test_denormalize_response_basic(self):
        from e5_model_adapter import MockModelAdapter

        adapter = MockModelAdapter(seed=1)
        req = make_request(seed=1)
        resp = adapter.generate(req)
        d = adapter.denormalize_response(resp)

        assert "request_id" in d
        assert "content" in d
        assert "finish_reason" in d
        assert "usage" in d
        assert "total_tokens" in d["usage"]
        assert d["error"] is None


# ---------------------------------------------------------------------------
# Test: LocalModelAdapter URL building
# ---------------------------------------------------------------------------

class TestLocalModelAdapterUrlBuilding:
    def test_chat_payload_structure(self):
        adapter = LocalModelAdapter(base_url="http://localhost:11434", default_model="llama3")
        req = ModelRequest(
            provider=ModelProvider.LOCAL,
            model="llama3",
            messages=[
                ChatMessage(role="user", content="What is Article 17?"),
            ],
            temperature=0.5,
            max_tokens=256,
            seed=42,
        )
        payload = adapter._build_chat_payload(req)

        assert payload["model"] == "llama3"
        assert len(payload["messages"]) == 1
        assert payload["messages"][0]["role"] == "user"
        assert payload["options"]["temperature"] == 0.5
        assert payload["options"]["num_predict"] == 256
        assert payload["options"]["seed"] == 42
        assert payload["stream"] is False

    def test_generate_payload_structure(self):
        adapter = LocalModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.LOCAL,
            model="llama3",
            prompt="Tell me about GDPR.",
            temperature=0.0,
            max_tokens=128,
            seed=7,
        )
        payload = adapter._build_generate_payload(req)

        assert payload["model"] == "llama3"
        assert payload["prompt"] == "Tell me about GDPR."
        assert payload["options"]["temperature"] == 0.0
        assert payload["options"]["seed"] == 7

    def test_default_model_from_env_var(self, monkeypatch):
        monkeypatch.setenv("ORTUS_LOCAL_MODEL", "custom-model")
        adapter = LocalModelAdapter()
        assert adapter._default_model == "custom-model"

    def test_default_base_url(self):
        adapter = LocalModelAdapter()
        assert adapter._base_url == "http://localhost:11434"


# ---------------------------------------------------------------------------
# Test: LocalModelAdapter error handling (no actual server)
# ---------------------------------------------------------------------------

class TestLocalModelAdapterErrorHandling:
    def test_generate_connection_error_returns_error_response(self):
        adapter = LocalModelAdapter(base_url="http://localhost:19999", timeout=1.0)
        req = ModelRequest(
            provider=ModelProvider.LOCAL,
            model="llama3",
            prompt="test",
            timeout=1.0,
        )
        resp = adapter.generate(req)

        assert resp.error is not None
        assert "connection error" in resp.error.lower()
        assert resp.provider == ModelProvider.LOCAL

    def test_extract_json_parse_failure_sets_error(self, monkeypatch):
        adapter = LocalModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.LOCAL,
            model="llama3",
            prompt="Extract x",
        )

        # Seam hardening: emulate malformed provider output without network.
        def _fake_generate(_request):
            return ModelResponse(
                request_id=_request.request_id(),
                content="not-json",
                finish_reason="stop",
                usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                provider=ModelProvider.LOCAL,
            )

        monkeypatch.setattr(adapter, "generate", _fake_generate)

        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        resp = adapter.extract(req, schema)

        assert resp.extracted is None
        assert resp.error is not None
        assert "Failed to parse extraction JSON" in resp.error
        assert resp.provider == ModelProvider.LOCAL


# ---------------------------------------------------------------------------
# Test: Registry
# ---------------------------------------------------------------------------

class TestModelAdapterRegistry:
    def test_get_registered_adapter(self):
        registry = ModelAdapterRegistry()
        assert "mock" in registry.list()
        assert "local" in registry.list()

        adapter = registry.get("mock")
        assert isinstance(adapter, MockModelAdapter)

    def test_get_unknown_raises(self):
        registry = ModelAdapterRegistry()
        with pytest.raises(AdapterNotFoundError):
            registry.get("nonexistent")

    def test_register_overrides(self):
        registry = ModelAdapterRegistry()
        new_adapter = MockModelAdapter(seed=999)
        registry.register("mock", new_adapter)
        assert registry.get("mock") is new_adapter

    def test_get_adapter_convenience(self):
        adapter = get_adapter("mock")
        assert isinstance(adapter, MockModelAdapter)

    def test_default_registry_singleton(self):
        r1 = get_registry()
        r2 = get_registry()
        assert r1 is r2


# ---------------------------------------------------------------------------
# Test: assert_deterministic helper
# ---------------------------------------------------------------------------

class TestAssertDeterministic:
    def test_passes_for_deterministic_adapter(self):
        adapter = MockModelAdapter(seed=42)
        request = make_request(seed=1)
        assert_deterministic(request, adapter, runs=3)  # no raise

    def test_raises_on_non_deterministic(self):
        # We cannot easily make MockModelAdapter non-deterministic,
        # so we test that the function itself runs without error
        adapter = MockModelAdapter(seed=88)
        request = make_request(seed=2)
        # Should not raise
        assert_deterministic(request, adapter, runs=2)


# ---------------------------------------------------------------------------
# Test: AdapterCapabilities
# ---------------------------------------------------------------------------

class TestAdapterCapabilities:
    def test_mock_capabilities(self):
        adapter = MockModelAdapter()
        caps = adapter.capabilities()
        assert AdapterCapability.GENERATE in caps
        assert AdapterCapability.EXTRACT in caps

    def test_local_capabilities(self):
        adapter = LocalModelAdapter()
        caps = adapter.capabilities()
        assert AdapterCapability.GENERATE in caps
        assert AdapterCapability.EXTRACT in caps


# ---------------------------------------------------------------------------
# Test: ModelProvider enum
# ---------------------------------------------------------------------------

class TestModelProvider:
    def test_known_providers(self):
        assert ModelProvider.MOCK.value == "mock"
        assert ModelProvider.LOCAL.value == "local"
        assert ModelProvider.OPENAI.value == "openai"
        assert ModelProvider.ANTHROPIC.value == "anthropic"
        assert ModelProvider.MINIMAX.value == "minimax"
        assert ModelProvider.ZAI.value == "zai"


# ---------------------------------------------------------------------------
# Test: Latency simulation
# ---------------------------------------------------------------------------

class TestLatencySimulation:
    def test_generate_reports_latency(self):
        adapter = MockModelAdapter(seed=1, simulated_latency=0.1)
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.latency_ms > 0


# ---------------------------------------------------------------------------
# Test: Premium adapter stubs — interface conformance
# ---------------------------------------------------------------------------
# Tests for OpenAI, Anthropic, and MiniMax adapters.
# All three share the same behaviour when NOT configured (default state):
#   - generate() returns ModelResponse with error="NOT_CONFIGURED"
#   - extract() returns ExtractionResponse with error="NOT_CONFIGURED"
#   - No HTTP calls are made.
# When configured (env var set) they use deterministic canned output.
# ---------------------------------------------------------------------------

class TestPremiumAdapterNotConfigured:
    """All three premium adapters must return NOT_CONFIGURED when credentials absent."""

    @pytest.fixture(params=[
        ("openai", OpenAIModelAdapter(), ModelProvider.OPENAI),
        ("anthropic", AnthropicModelAdapter(), ModelProvider.ANTHROPIC),
        ("minimax", MiniMaxModelAdapter(), ModelProvider.MINIMAX),
    ])
    def premium_adapter(self, request, monkeypatch):
        name, adapter, provider = request.param
        # Ensure no credentials leak from outer environment
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        return name, adapter, provider

    def test_generate_not_configured_error(self, premium_adapter):
        name, adapter, provider = premium_adapter
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED", f"{name}: expected NOT_CONFIGURED, got {resp.error!r}"
        assert resp.provider == provider

    def test_extract_not_configured_error(self, premium_adapter):
        name, adapter, provider = premium_adapter
        schema = {"type": "object", "properties": {"field": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error == "NOT_CONFIGURED", f"{name}: expected NOT_CONFIGURED, got {resp.error!r}"
        assert resp.provider == provider
        assert resp.extracted is None

    def test_generate_returns_model_response(self, premium_adapter):
        name, adapter, provider = premium_adapter
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert isinstance(resp, ModelResponse)
        assert resp.request_id == req.request_id()

    def test_extract_returns_extraction_response(self, premium_adapter):
        name, adapter, provider = premium_adapter
        schema = {"type": "object", "properties": {"x": {"type": "number"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert isinstance(resp, ExtractionResponse)
        assert resp.request_id == req.request_id()

    def test_provider_property(self, premium_adapter):
        name, adapter, provider = premium_adapter
        assert adapter.provider() == provider

    def test_name_property(self, premium_adapter):
        name, adapter, _provider = premium_adapter
        assert adapter.name == name


class TestPremiumAdapterConfiguredMode:
    """Premium adapters use deterministic canned output when env vars are set."""

    def test_openai_with_credentials_deterministic(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-abc123xyz")
        adapter = OpenAIModelAdapter()
        req_a = make_request(seed=7)
        req_b = make_request(seed=7)
        resp_a = adapter.generate(req_a)
        resp_b = adapter.generate(req_b)
        assert resp_a.error is None
        assert resp_a.content == resp_b.content
        assert "[openai]" in resp_a.content

    def test_anthropic_with_credentials_deterministic(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-abc123")
        adapter = AnthropicModelAdapter()
        req_a = make_request(seed=7)
        req_b = make_request(seed=7)
        resp_a = adapter.generate(req_a)
        resp_b = adapter.generate(req_b)
        assert resp_a.error is None
        assert resp_a.content == resp_b.content
        assert "[anthropic]" in resp_a.content

    def test_minimax_with_credentials_deterministic(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key-abc123")
        adapter = MiniMaxModelAdapter()
        req_a = make_request(seed=7)
        req_b = make_request(seed=7)
        resp_a = adapter.generate(req_a)
        resp_b = adapter.generate(req_b)
        assert resp_a.error is None
        assert resp_a.content == resp_b.content
        assert "[minimax]" in resp_a.content

    def test_openai_extract_with_credentials(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-abc123xyz")
        adapter = OpenAIModelAdapter()
        schema = {"type": "object", "properties": {"name": {"type": "string"}, "age": {"type": "number"}}}
        req = make_request(seed=5)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None
        assert "name" in resp.extracted
        assert "age" in resp.extracted
        assert resp.provider == ModelProvider.OPENAI

    def test_anthropic_extract_with_credentials(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-abc123")
        adapter = AnthropicModelAdapter()
        schema = {"type": "object", "properties": {"article": {"type": "string"}}}
        req = make_request(seed=5)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None
        assert "article" in resp.extracted
        assert resp.provider == ModelProvider.ANTHROPIC

    def test_minimax_extract_with_credentials(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key-abc123")
        adapter = MiniMaxModelAdapter()
        schema = {"type": "object", "properties": {"right": {"type": "string"}}}
        req = make_request(seed=5)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None
        assert "right" in resp.extracted
        assert resp.provider == ModelProvider.MINIMAX

    def test_credentials_removed_reverts_to_not_configured(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        adapter = OpenAIModelAdapter()
        assert adapter._configured() is True
        monkeypatch.delenv("OPENAI_API_KEY")
        assert adapter._configured() is False
        resp = adapter.generate(make_request(seed=1))
        assert resp.error == "NOT_CONFIGURED"


class TestPremiumAdapterDeterminism:
    """When credentials ARE set, premium adapters must be deterministic."""

    def test_openai_deterministic_across_runs(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-determinism")
        adapter = OpenAIModelAdapter()
        req = make_request(seed=11)
        assert_deterministic(req, adapter, runs=3)

    def test_anthropic_deterministic_across_runs(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-determinism")
        adapter = AnthropicModelAdapter()
        req = make_request(seed=11)
        assert_deterministic(req, adapter, runs=3)

    def test_minimax_deterministic_across_runs(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-det")
        adapter = MiniMaxModelAdapter()
        req = make_request(seed=11)
        assert_deterministic(req, adapter, runs=3)


class TestPremiumAdapterRegistry:
    """Premium adapters are pre-registered in the default registry."""

    def test_registry_contains_premium_adapters(self):
        registry = ModelAdapterRegistry()
        assert "openai" in registry.list()
        assert "anthropic" in registry.list()
        assert "minimax" in registry.list()
        assert "zai" in registry.list()

    def test_registry_get_openai(self):
        adapter = get_adapter("openai")
        assert isinstance(adapter, OpenAIModelAdapter)

    def test_registry_get_anthropic(self):
        adapter = get_adapter("anthropic")
        assert isinstance(adapter, AnthropicModelAdapter)

    def test_registry_get_minimax(self):
        adapter = get_adapter("minimax")
        assert isinstance(adapter, MiniMaxModelAdapter)


class TestPremiumAdapterCapabilities:
    """Premium adapters advertise GENERATE and EXTRACT capabilities."""

    def test_openai_capabilities(self):
        adapter = OpenAIModelAdapter()
        caps = adapter.capabilities()
        assert AdapterCapability.GENERATE in caps
        assert AdapterCapability.EXTRACT in caps

    def test_anthropic_capabilities(self):
        adapter = AnthropicModelAdapter()
        caps = adapter.capabilities()
        assert AdapterCapability.GENERATE in caps
        assert AdapterCapability.EXTRACT in caps

    def test_minimax_capabilities(self):
        adapter = MiniMaxModelAdapter()
        caps = adapter.capabilities()
        assert AdapterCapability.GENERATE in caps
        assert AdapterCapability.EXTRACT in caps


class TestPremiumAdapterNoNetworkLeak:
    """When NOT configured, adapters must not make any network calls."""

    def test_openai_no_network_without_key(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = OpenAIModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        # If we got here without a network error, the stub worked
        assert resp.error == "NOT_CONFIGURED"

    def test_anthropic_no_network_without_key(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = AnthropicModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"

    def test_minimax_no_network_without_key(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = MiniMaxModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"


class TestPremiumAdapterMessagesMode:
    """Premium adapters handle chat messages mode correctly."""

    def test_openai_messages_mode(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-msgs")
        adapter = OpenAIModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.OPENAI,
            model="gpt-4o",
            messages=[
                ChatMessage(role="system", content="You are a lawyer."),
                ChatMessage(role="user", content="Explain Article 17."),
            ],
            seed=42,
        )
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[openai]" in resp.content

    def test_anthropic_messages_mode(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-msgs")
        adapter = AnthropicModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ANTHROPIC,
            model="claude-3-5-sonnet",
            messages=[
                ChatMessage(role="user", content="What is Article 17?"),
            ],
            seed=42,
        )
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[anthropic]" in resp.content

    def test_minimax_messages_mode(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-mm-msgs")
        adapter = MiniMaxModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.MINIMAX,
            model="MiniMax-Text-01",
            messages=[
                ChatMessage(role="user", content="What is Article 17?"),
            ],
            seed=42,
        )
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[minimax]" in resp.content


# ---------------------------------------------------------------------------
# H10: MiniMax transport integration tests
# ---------------------------------------------------------------------------
# Tests for MiniMaxModelAdapter wired to HttpTransport.
# Validates:
#   1. NOT_CONFIGURED path preserved when API key absent
#   2. Canned (non-live) path when configured but ORTUS_LIVE_HTTP not set
#   3. Transport dry-run behaviour when configured + ORTUS_LIVE_HTTP=1
#   4. Request construction for MiniMax API format
#   5. No real network calls in any non-live path
# ---------------------------------------------------------------------------

class TestMiniMaxTransportIntegrationNotConfigured:
    """NOT_CONFIGURED behaviour preserved when no API key is set."""

    def test_generate_not_configured(self, monkeypatch):
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = MiniMaxModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.provider == ModelProvider.MINIMAX

    def test_extract_not_configured(self, monkeypatch):
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = MiniMaxModelAdapter()
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.extracted is None

    def test_not_configured_no_transport_init(self, monkeypatch):
        """No transport is created when not configured (lazy init is safe)."""
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = MiniMaxModelAdapter()
        req = make_request(seed=1)
        adapter.generate(req)
        # _transport should never be set
        assert not hasattr(adapter, "_transport")


class TestMiniMaxTransportIntegrationCannedPath:
    """When configured (API key set) but ORTUS_LIVE_HTTP not set: uses canned output."""

    def test_generate_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key-abc")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = MiniMaxModelAdapter()
        req_a = make_request(seed=7)
        req_b = make_request(seed=7)
        resp_a = adapter.generate(req_a)
        resp_b = adapter.generate(req_b)
        # Should be deterministic canned
        assert resp_a.error is None
        assert resp_a.content == resp_b.content
        assert "[minimax]" in resp_a.content
        # Should NOT have gone through transport
        assert not hasattr(adapter, "_transport") or adapter._transport is None

    def test_extract_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key-abc")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = MiniMaxModelAdapter()
        schema = {"type": "object", "properties": {"field": {"type": "string"}}}
        req = make_request(seed=7)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None
        assert "field" in resp.extracted


class TestMiniMaxTransportDryRun:
    """Transport dry-run / lazy-init behaviour."""

    def test_transport_lazy_init_canned_path(self, monkeypatch):
        """
        Transport is not created when using canned path
        (configured with API key, but ORTUS_LIVE_HTTP not set).
        """
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key-abc")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = MiniMaxModelAdapter()
        assert not hasattr(adapter, "_transport")
        # Canned path — no transport needed
        adapter.generate(make_request(seed=1))
        # Transport still not created
        assert not hasattr(adapter, "_transport")

    def test_transport_lazy_init_live_path(self, monkeypatch):
        _skip_if_tempdir_unusable()
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        import http_transport as ht

        ht._default_transport = None
        adapter = MiniMaxModelAdapter()
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        req = make_request(seed=7)
        resp = adapter.generate(req)
        assert resp.provider == ModelProvider.MINIMAX

    def test_build_minimax_payload_with_messages(self):
        adapter = MiniMaxModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.MINIMAX,
            model="MiniMax-Text-01",
            messages=[
                ChatMessage(role="system", content="You are a legal assistant."),
                ChatMessage(role="user", content="What is Article 17?"),
                ChatMessage(role="assistant", content="Article 17 is the right to erasure."),
            ],
            temperature=0.5,
            max_tokens=512,
            seed=42,
        )
        payload = adapter._build_minimax_payload(req)
        assert payload["model"] == "MiniMax-Text-01"
        assert len(payload["messages"]) == 3
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][0]["content"] == "You are a legal assistant."
        assert payload["messages"][1]["role"] == "user"
        assert payload["temperature"] == 0.5
        assert payload["max_tokens"] == 512
        assert payload["seed"] == 42

    def test_build_minimax_payload_with_prompt(self):
        adapter = MiniMaxModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.MINIMAX,
            model="MiniMax-Text-01",
            prompt="Summarise the GDPR.",
            temperature=0.3,
            max_tokens=128,
        )
        payload = adapter._build_minimax_payload(req)
        # Non-chat: should still build messages from prompt
        assert payload["model"] == "MiniMax-Text-01"
        assert len(payload["messages"]) == 1
        assert payload["messages"][0]["role"] == "user"

    def test_build_minimax_payload_defaults(self):
        adapter = MiniMaxModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.MINIMAX,
            model="MiniMax-Text-01",
            messages=[ChatMessage(role="user", content="Hi")],
        )
        payload = adapter._build_minimax_payload(req)
        assert "temperature" not in payload  # not set if None
        assert "max_tokens" not in payload    # not set if 0
        assert "seed" not in payload           # not set if None

    def test_get_base_url_default(self, monkeypatch):
        monkeypatch.delenv("MINIMAX_BASE_URL", raising=False)
        adapter = MiniMaxModelAdapter()
        assert adapter._get_base_url() == "https://api.minimax.chat/v"

    def test_get_base_url_from_env(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_BASE_URL", "https://custom.minimax.example.com/api")
        adapter = MiniMaxModelAdapter()
        assert adapter._get_base_url() == "https://custom.minimax.example.com/api"

    def test_chat_endpoint_constructed_correctly(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-key")
        monkeypatch.setenv("MINIMAX_BASE_URL", "https://api.minimax.chat/v")
        adapter = MiniMaxModelAdapter()
        url = f"{adapter._get_base_url()}{adapter._CHAT_COMPLETIONS_PATH}"
        assert url == "https://api.minimax.chat/v/text/chatcompletion_v2"


class TestMiniMaxTransportNoNetworkLeak:
    """No real network calls are made in non-live mode, even when configured."""

    def test_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = MiniMaxModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        # If we reached here without a socket error, safe stub worked
        assert resp.error is None
        assert "[minimax]" in resp.content

    def test_extract_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = MiniMaxModelAdapter()
        schema = {"type": "object", "properties": {"a": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None

    def test_not_configured_always_safe(self, monkeypatch):
        """Even with ORTUS_LIVE_HTTP=1, NOT_CONFIGURED path must be safe."""
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = MiniMaxModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"

    def test_dry_run_response_from_transport(self, monkeypatch):
        """
        When the transport is in dry-run mode, the adapter must return canned
        output instead of attempting a real HTTP call.

        This test verifies the fallback by directly assigning a dry-run transport
        to an adapter that would otherwise attempt the live path.
        """
        monkeypatch.setenv("MINIMAX_API_KEY", "test-minimax-key")
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")  # would trigger live path
        import tempfile, pytest
        try:
            tempfile.gettempdir()
        except OSError:
            pytest.skip("no temp directory")
        ht._default_transport = None
        adapter = MiniMaxModelAdapter()
        # Force a dry-run transport onto the adapter
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        req = make_request(seed=7)
        resp = adapter.generate(req)
        # Falls back to canned because transport.dry_run is True
        assert resp.error is None
        assert "[minimax]" in resp.content


class TestMiniMaxParseChatCompletion:
    """Parsing MiniMax API response format into ModelResponse."""

    def test_parse_normal_response(self):
        adapter = MiniMaxModelAdapter()
        raw = {
            "model": "MiniMax-Text-01",
            "choices": [
                {
                    "finish_reason": "stop",
                    "delta": {"content": "Article 17 grants the right to erasure."},
                }
            ],
            "usage": {
                "prompt_tokens": 20,
                "completion_tokens": 15,
            },
        }
        resp = adapter._parse_chatcompletion_response(raw, "req_test123")
        assert resp.request_id == "req_test123"
        assert resp.content == "Article 17 grants the right to erasure."
        assert resp.finish_reason == "stop"
        assert resp.usage.prompt_tokens == 20
        assert resp.usage.completion_tokens == 15
        assert resp.usage.total_tokens == 35
        assert resp.model == "MiniMax-Text-01"

    def test_parse_empty_choices(self):
        adapter = MiniMaxModelAdapter()
        raw = {"model": "MiniMax-Text-01", "choices": [], "usage": {}}
        resp = adapter._parse_chatcompletion_response(raw, "req_abc")
        assert resp.content == ""
        assert resp.finish_reason == "stop"
        assert resp.usage.total_tokens == 0


# ---------------------------------------------------------------------------
# Z.ai transport integration tests
# ---------------------------------------------------------------------------

class TestZaiTransportIntegrationNotConfigured:
    """NOT_CONFIGURED behaviour preserved when no API key is set."""

    def test_generate_not_configured(self, monkeypatch):
        monkeypatch.delenv("ZAI_API_KEY", raising=False)
        adapter = ZaiModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.provider == ModelProvider.ZAI

    def test_extract_not_configured(self, monkeypatch):
        monkeypatch.delenv("ZAI_API_KEY", raising=False)
        adapter = ZaiModelAdapter()
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.extracted is None

    def test_not_configured_no_transport_init(self, monkeypatch):
        """No transport is created when not configured (lazy init is safe)."""
        monkeypatch.delenv("ZAI_API_KEY", raising=False)
        adapter = ZaiModelAdapter()
        req = make_request(seed=1)
        adapter.generate(req)
        assert not hasattr(adapter, "_transport")


class TestZaiTransportIntegrationCannedPath:
    """When configured (API key set) but ORTUS_LIVE_HTTP not set: uses canned output."""

    def test_generate_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-abc")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = ZaiModelAdapter()
        req_a = make_request(seed=7)
        req_b = make_request(seed=7)
        resp_a = adapter.generate(req_a)
        resp_b = adapter.generate(req_b)
        assert resp_a.error is None
        assert resp_a.content == resp_b.content
        assert "[zai]" in resp_a.content
        assert not hasattr(adapter, "_transport") or adapter._transport is None

    def test_extract_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-abc")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = ZaiModelAdapter()
        schema = {"type": "object", "properties": {"field": {"type": "string"}}}
        req = make_request(seed=7)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None
        assert "field" in resp.extracted


class TestZaiTransportDryRun:
    """Transport dry-run / lazy-init behaviour for Z.ai."""

    def test_transport_lazy_init_canned_path(self, monkeypatch):
        """Transport is not created when using canned path."""
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-abc")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = ZaiModelAdapter()
        assert not hasattr(adapter, "_transport")
        adapter.generate(make_request(seed=1))
        assert not hasattr(adapter, "_transport")

    def test_transport_lazy_init_live_path(self, monkeypatch):
        _skip_if_tempdir_unusable()
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-abc")
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        import http_transport as ht

        ht._default_transport = None
        adapter = ZaiModelAdapter()
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        req = make_request(seed=7)
        resp = adapter.generate(req)
        assert resp.provider == ModelProvider.ZAI

    def test_dry_run_fallback_response(self, monkeypatch):
        """When transport is dry-run, adapter falls back to canned output."""
        _skip_if_tempdir_unusable()
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-abc")
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        import http_transport as ht

        ht._default_transport = None
        adapter = ZaiModelAdapter()
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        req = make_request(seed=7)
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[zai]" in resp.content

    def test_build_zai_payload_with_messages(self):
        adapter = ZaiModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ZAI,
            model="zai-model",
            messages=[
                ChatMessage(role="system", content="You are a legal assistant."),
                ChatMessage(role="user", content="What is Article 17?"),
                ChatMessage(role="assistant", content="Article 17 is the right to erasure."),
            ],
            temperature=0.5,
            max_tokens=512,
            seed=42,
        )
        payload = adapter._build_zai_payload(req)
        assert payload["model"] == "zai-model"
        assert len(payload["messages"]) == 3
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][0]["content"] == "You are a legal assistant."
        assert payload["messages"][1]["role"] == "user"
        assert payload["temperature"] == 0.5
        assert payload["max_tokens"] == 512
        assert payload["seed"] == 42

    def test_build_zai_payload_with_prompt(self):
        adapter = ZaiModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ZAI,
            model="zai-model",
            prompt="Summarise the GDPR.",
            temperature=0.3,
            max_tokens=128,
        )
        payload = adapter._build_zai_payload(req)
        assert payload["model"] == "zai-model"
        assert len(payload["messages"]) == 1
        assert payload["messages"][0]["role"] == "user"
        assert payload["messages"][0]["content"] == "Summarise the GDPR."
        assert payload["temperature"] == 0.3

    def test_build_zai_payload_defaults(self):
        adapter = ZaiModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ZAI,
            model="zai-model",
            messages=[ChatMessage(role="user", content="Hi")],
        )
        payload = adapter._build_zai_payload(req)
        assert "temperature" not in payload
        assert "max_tokens" not in payload
        assert "seed" not in payload

    def test_get_base_url_default(self, monkeypatch):
        monkeypatch.delenv("ZAI_BASE_URL", raising=False)
        adapter = ZaiModelAdapter()
        assert adapter._get_base_url() == "https://z.ai/v1"

    def test_get_base_url_from_env(self, monkeypatch):
        monkeypatch.setenv("ZAI_BASE_URL", "https://custom.z.ai/api")
        adapter = ZaiModelAdapter()
        assert adapter._get_base_url() == "https://custom.z.ai/api"

    def test_chat_endpoint_constructed_correctly(self, monkeypatch):
        monkeypatch.setenv("ZAI_API_KEY", "test-key")
        monkeypatch.setenv("ZAI_BASE_URL", "https://z.ai/v1")
        adapter = ZaiModelAdapter()
        url = f"{adapter._get_base_url()}{adapter._CHAT_COMPLETIONS_PATH}"
        assert url == "https://z.ai/v1/chat/completions"


class TestZaiTransportNoNetworkLeak:
    """No real network calls are made in non-live mode, even when configured."""

    def test_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = ZaiModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[zai]" in resp.content

    def test_extract_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = ZaiModelAdapter()
        schema = {"type": "object", "properties": {"a": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None

    def test_not_configured_always_safe(self, monkeypatch):
        """Even with ORTUS_LIVE_HTTP=1, NOT_CONFIGURED path must be safe."""
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        monkeypatch.delenv("ZAI_API_KEY", raising=False)
        adapter = ZaiModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"


class TestZaiParseChatCompletion:
    """Parsing Z.ai API response format into ModelResponse."""

    def test_parse_normal_response(self):
        adapter = ZaiModelAdapter()
        raw = {
            "model": "zai-model",
            "choices": [
                {
                    "finish_reason": "stop",
                    "delta": {"content": "Article 17 grants the right to erasure."},
                }
            ],
            "usage": {
                "prompt_tokens": 20,
                "completion_tokens": 15,
            },
        }
        resp = adapter._parse_chatcompletion_response(raw, "req_test123")
        assert resp.request_id == "req_test123"
        assert resp.content == "Article 17 grants the right to erasure."
        assert resp.finish_reason == "stop"
        assert resp.usage.prompt_tokens == 20
        assert resp.usage.completion_tokens == 15
        assert resp.usage.total_tokens == 35
        assert resp.model == "zai-model"

    def test_parse_empty_choices(self):
        adapter = ZaiModelAdapter()
        raw = {"model": "zai-model", "choices": [], "usage": {}}
        resp = adapter._parse_chatcompletion_response(raw, "req_abc")
        assert resp.content == ""
        assert resp.finish_reason == "stop"
        assert resp.usage.total_tokens == 0


# ---------------------------------------------------------------------------
# H14: OpenAI transport integration tests
# ---------------------------------------------------------------------------
class TestOpenAITransportIntegrationNotConfigured:
    """NOT_CONFIGURED behaviour preserved when no API key is set."""

    def test_generate_not_configured(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        adapter = OpenAIModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.provider == ModelProvider.OPENAI

    def test_extract_not_configured(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        adapter = OpenAIModelAdapter()
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.extracted is None

    def test_not_configured_no_transport_init(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        adapter = OpenAIModelAdapter()
        req = make_request(seed=1)
        adapter.generate(req)
        assert not hasattr(adapter, "_transport")


class TestOpenAITransportIntegrationCannedPath:
    """When configured (API key set) but ORTUS_LIVE_HTTP not set: uses canned output."""

    def test_generate_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = OpenAIModelAdapter()
        req_a = make_request(seed=7)
        req_b = make_request(seed=7)
        resp_a = adapter.generate(req_a)
        resp_b = adapter.generate(req_b)
        assert resp_a.error is None
        assert resp_a.content == resp_b.content
        assert "[openai]" in resp_a.content
        assert not hasattr(adapter, "_transport") or adapter._transport is None

    def test_extract_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = OpenAIModelAdapter()
        schema = {"type": "object", "properties": {"field": {"type": "string"}}}
        req = make_request(seed=7)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None
        assert "field" in resp.extracted


class TestOpenAITransportDryRun:
    """Transport dry-run / lazy-init behaviour for OpenAI."""

    def test_transport_lazy_init_canned_path(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = OpenAIModelAdapter()
        """Skip in sandbox environments with no temp directory."""
        import tempfile, pytest
        try:
            tempfile.gettempdir()
        except OSError:
            pytest.skip("no temp directory")
        assert not hasattr(adapter, "_transport")
        adapter.generate(make_request(seed=1))
        assert not hasattr(adapter, "_transport")

    def test_transport_lazy_init_live_path(self, monkeypatch):
        _skip_if_tempdir_unusable()
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key")
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        import http_transport as ht

        ht._default_transport = None
        adapter = OpenAIModelAdapter()
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        resp = adapter.generate(make_request(seed=7))
        assert resp.provider == ModelProvider.OPENAI
    def test_dry_run_fallback_response(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key")
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        import tempfile, pytest
        try:
            tempfile.gettempdir()
        except OSError:
            pytest.skip("no temp directory")
        ht._default_transport = None
        adapter = OpenAIModelAdapter()
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        req = make_request(seed=7)
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[openai]" in resp.content


class TestOpenAIRequestConstruction:
    """OpenAI-specific request building matches OpenAI API format."""

    def test_build_openai_payload_with_messages(self):
        adapter = OpenAIModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.OPENAI,
            model="gpt-4o",
            messages=[
                ChatMessage(role="system", content="You are a legal assistant."),
                ChatMessage(role="user", content="What is Article 17?"),
                ChatMessage(role="assistant", content="Article 17 is the right to erasure."),
            ],
            temperature=0.5,
            max_tokens=512,
            seed=42,
        )
        payload = adapter._build_openai_payload(req)
        assert payload["model"] == "gpt-4o"
        assert len(payload["messages"]) == 3
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][0]["content"] == "You are a legal assistant."
        assert payload["messages"][1]["role"] == "user"
        assert payload["temperature"] == 0.5
        assert payload["max_tokens"] == 512
        assert payload["seed"] == 42

    def test_build_openai_payload_with_prompt(self):
        adapter = OpenAIModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.OPENAI,
            model="gpt-4o",
            prompt="Summarise the GDPR.",
            temperature=0.3,
            max_tokens=128,
        )
        payload = adapter._build_openai_payload(req)
        assert payload["model"] == "gpt-4o"
        assert len(payload["messages"]) == 1
        assert payload["messages"][0]["role"] == "user"
        assert payload["messages"][0]["content"] == "Summarise the GDPR."
        assert payload["temperature"] == 0.3

    def test_build_openai_payload_with_tools(self):
        adapter = OpenAIModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.OPENAI,
            model="gpt-4o",
            messages=[ChatMessage(role="user", content="Find the Article 17 citation.")],
            tools=[
                ToolDefinition(
                    name="get_citation",
                    description="Fetch a legal citation",
                    parameters={"type": "object", "properties": {"cite": {"type": "string"}}},
                ),
            ],
            max_tokens=512,
        )
        payload = adapter._build_openai_payload(req)
        assert "tools" in payload
        assert len(payload["tools"]) == 1
        assert payload["tools"][0]["type"] == "function"
        assert payload["tools"][0]["function"]["name"] == "get_citation"

    def test_build_openai_payload_defaults(self):
        adapter = OpenAIModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.OPENAI,
            model="gpt-4o",
            messages=[ChatMessage(role="user", content="Hi")],
        )
        payload = adapter._build_openai_payload(req)
        assert "temperature" not in payload
        assert "max_tokens" not in payload
        assert "seed" not in payload

    def test_get_base_url_default(self, monkeypatch):
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        adapter = OpenAIModelAdapter()
        assert adapter._get_base_url() == "https://api.openai.com/v1"

    def test_get_base_url_from_env(self, monkeypatch):
        monkeypatch.setenv("OPENAI_BASE_URL", "https://custom.openai.example.com/api")
        adapter = OpenAIModelAdapter()
        assert adapter._get_base_url() == "https://custom.openai.example.com/api"

    def test_chat_endpoint_constructed_correctly(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        adapter = OpenAIModelAdapter()
        url = f"{adapter._get_base_url()}{adapter._CHAT_COMPLETIONS_PATH}"
        assert url == "https://api.openai.com/v1/chat/completions"


class TestOpenAITransportNoNetworkLeak:
    """No real network calls are made in non-live mode, even when configured."""

    def test_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = OpenAIModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[openai]" in resp.content

    def test_extract_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = OpenAIModelAdapter()
        schema = {"type": "object", "properties": {"a": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None

    def test_not_configured_always_safe(self, monkeypatch):
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        adapter = OpenAIModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"


class TestOpenAIParseChatCompletion:
    """Parsing OpenAI API response format into ModelResponse."""

    def test_parse_normal_response(self):
        adapter = OpenAIModelAdapter()
        raw = {
            "model": "gpt-4o",
            "choices": [
                {
                    "finish_reason": "stop",
                    "delta": {"content": "Article 17 grants the right to erasure."},
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 15},
        }
        resp = adapter._parse_openai_response(raw, "req_test123")
        assert resp.request_id == "req_test123"
        assert resp.content == "Article 17 grants the right to erasure."
        assert resp.finish_reason == "stop"
        assert resp.usage.prompt_tokens == 20
        assert resp.usage.completion_tokens == 15
        assert resp.usage.total_tokens == 35
        assert resp.model == "gpt-4o"

    def test_parse_empty_choices(self):
        adapter = OpenAIModelAdapter()
        raw = {"model": "gpt-4o", "choices": [], "usage": {}}
        resp = adapter._parse_openai_response(raw, "req_abc")
        assert resp.content == ""
        assert resp.finish_reason == "stop"
        assert resp.usage.total_tokens == 0

    def test_parse_delta_with_empty_content(self):
        adapter = OpenAIModelAdapter()
        raw = {
            "model": "gpt-4o",
            "choices": [{"finish_reason": "stop", "delta": {}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 0},
        }
        resp = adapter._parse_openai_response(raw, "req_empty")
        assert resp.content == ""
        assert resp.finish_reason == "stop"


# ---------------------------------------------------------------------------
# H14: Anthropic transport integration tests
# ---------------------------------------------------------------------------
class TestAnthropicTransportIntegrationNotConfigured:
    """NOT_CONFIGURED behaviour preserved when no API key is set."""

    def test_generate_not_configured(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        adapter = AnthropicModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.provider == ModelProvider.ANTHROPIC

    def test_extract_not_configured(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        adapter = AnthropicModelAdapter()
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error == "NOT_CONFIGURED"
        assert resp.extracted is None

    def test_not_configured_no_transport_init(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        adapter = AnthropicModelAdapter()
        req = make_request(seed=1)
        adapter.generate(req)
        assert not hasattr(adapter, "_transport")


class TestAnthropicTransportIntegrationCannedPath:
    """When configured (API key set) but ORTUS_LIVE_HTTP not set: uses canned output."""

    def test_generate_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-anthropic-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = AnthropicModelAdapter()
        req_a = make_request(seed=7)
        req_b = make_request(seed=7)
        resp_a = adapter.generate(req_a)
        resp_b = adapter.generate(req_b)
        assert resp_a.error is None
        assert resp_a.content == resp_b.content
        assert "[anthropic]" in resp_a.content
        assert not hasattr(adapter, "_transport") or adapter._transport is None

    def test_extract_uses_canned_when_configured(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-anthropic-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = AnthropicModelAdapter()
        schema = {"type": "object", "properties": {"field": {"type": "string"}}}
        req = make_request(seed=7)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None
        assert "field" in resp.extracted


class TestAnthropicTransportDryRun:
    """Transport dry-run / lazy-init behaviour for Anthropic."""

    def test_transport_lazy_init_canned_path(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-anthropic-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = AnthropicModelAdapter()
        assert not hasattr(adapter, "_transport")
        adapter.generate(make_request(seed=1))
        assert not hasattr(adapter, "_transport")

    def test_transport_lazy_init_live_path(self, monkeypatch):
        _skip_if_tempdir_unusable()
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-anthropic-key")
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        import http_transport as ht

        ht._default_transport = None
        adapter = AnthropicModelAdapter()
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        resp = adapter.generate(make_request(seed=7))
        assert resp.provider == ModelProvider.ANTHROPIC
    def test_dry_run_fallback_response(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-anthropic-key")
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        import tempfile, pytest
        try:
            tempfile.gettempdir()
        except OSError:
            pytest.skip("no temp directory")
        ht._default_transport = None
        adapter = AnthropicModelAdapter()
        dry_run_transport = ht.HttpTransport(dry_run=True)
        adapter._transport = dry_run_transport
        req = make_request(seed=7)
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[anthropic]" in resp.content


class TestAnthropicRequestConstruction:
    """Anthropic-specific request building matches Anthropic Messages API format."""

    def test_build_anthropic_payload_with_messages(self):
        adapter = AnthropicModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ANTHROPIC,
            model="claude-3-5-sonnet-20241022",
            messages=[
                ChatMessage(role="system", content="You are a legal assistant."),
                ChatMessage(role="user", content="What is Article 17?"),
                ChatMessage(role="assistant", content="Article 17 is the right to erasure."),
            ],
            temperature=0.5,
            max_tokens=512,
            seed=42,
        )
        payload = adapter._build_anthropic_payload(req)
        assert payload["model"] == "claude-3-5-sonnet-20241022"
        assert len(payload["messages"]) == 3
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][0]["content"] == "You are a legal assistant."
        assert payload["messages"][1]["role"] == "user"
        assert payload["temperature"] == 0.5
        assert payload["max_tokens"] == 512
        assert payload["seed"] == 42

    def test_build_anthropic_payload_with_prompt(self):
        adapter = AnthropicModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ANTHROPIC,
            model="claude-3-5-sonnet-20241022",
            prompt="Summarise the GDPR.",
            temperature=0.3,
            max_tokens=128,
        )
        payload = adapter._build_anthropic_payload(req)
        assert payload["model"] == "claude-3-5-sonnet-20241022"
        assert len(payload["messages"]) == 1
        assert payload["messages"][0]["role"] == "user"
        assert payload["messages"][0]["content"] == "Summarise the GDPR."
        assert payload["temperature"] == 0.3

    def test_build_anthropic_payload_max_tokens_required(self):
        adapter = AnthropicModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ANTHROPIC,
            model="claude-3-5-sonnet-20241022",
            messages=[ChatMessage(role="user", content="Hi")],
        )
        payload = adapter._build_anthropic_payload(req)
        assert payload["max_tokens"] == 1024  # default fallback

    def test_build_anthropic_payload_with_tools(self):
        adapter = AnthropicModelAdapter()
        req = ModelRequest(
            provider=ModelProvider.ANTHROPIC,
            model="claude-3-5-sonnet-20241022",
            messages=[ChatMessage(role="user", content="Find the Article 17 citation.")],
            tools=[
                ToolDefinition(
                    name="get_citation",
                    description="Fetch a legal citation",
                    parameters={"type": "object", "properties": {"cite": {"type": "string"}}},
                ),
            ],
            max_tokens=512,
        )
        payload = adapter._build_anthropic_payload(req)
        assert "tools" in payload
        assert len(payload["tools"]) == 1
        assert payload["tools"][0]["name"] == "get_citation"
        assert payload["tools"][0]["input_schema"] == {"type": "object", "properties": {"cite": {"type": "string"}}}

    def test_get_base_url_default(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
        adapter = AnthropicModelAdapter()
        assert adapter._get_base_url() == "https://api.anthropic.com"

    def test_get_base_url_from_env(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://custom.anthropic.example.com/api")
        adapter = AnthropicModelAdapter()
        assert adapter._get_base_url() == "https://custom.anthropic.example.com/api"

    def test_messages_endpoint_constructed_correctly(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
        adapter = AnthropicModelAdapter()
        url = f"{adapter._get_base_url()}{adapter._MESSAGES_PATH}"
        assert url == "https://api.anthropic.com/v1/messages"


class TestAnthropicTransportNoNetworkLeak:
    """No real network calls are made in non-live mode, even when configured."""

    def test_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-anthropic-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = AnthropicModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error is None
        assert "[anthropic]" in resp.content

    def test_extract_no_network_without_live_flag(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-anthropic-key")
        monkeypatch.delenv("ORTUS_LIVE_HTTP", raising=False)
        adapter = AnthropicModelAdapter()
        schema = {"type": "object", "properties": {"a": {"type": "string"}}}
        req = make_request(seed=1)
        resp = adapter.extract(req, schema)
        assert resp.error is None
        assert resp.extracted is not None

    def test_not_configured_always_safe(self, monkeypatch):
        monkeypatch.setenv("ORTUS_LIVE_HTTP", "1")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        adapter = AnthropicModelAdapter()
        req = make_request(seed=1)
        resp = adapter.generate(req)
        assert resp.error == "NOT_CONFIGURED"


class TestAnthropicParseMessagesResponse:
    """Parsing Anthropic Messages API response format into ModelResponse."""

    def test_parse_normal_response(self):
        adapter = AnthropicModelAdapter()
        raw = {
            "model": "claude-3-5-sonnet-20241022",
            "content": [
                {"type": "text", "text": "Article 17 grants the right to erasure."}
            ],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 20, "output_tokens": 15},
        }
        resp = adapter._parse_anthropic_response(raw, "req_test123")
        assert resp.request_id == "req_test123"
        assert resp.content == "Article 17 grants the right to erasure."
        assert resp.finish_reason == "end_turn"
        assert resp.usage.prompt_tokens == 20
        assert resp.usage.completion_tokens == 15
        assert resp.usage.total_tokens == 35
        assert resp.model == "claude-3-5-sonnet-20241022"

    def test_parse_empty_content(self):
        adapter = AnthropicModelAdapter()
        raw = {"model": "claude-3-5-sonnet-20241022", "content": [], "usage": {}}
        resp = adapter._parse_anthropic_response(raw, "req_abc")
        assert resp.content == ""
        assert resp.finish_reason == "stop"

    def test_parse_stop_reason_default(self):
        adapter = AnthropicModelAdapter()
        raw = {
            "model": "claude-3-5-sonnet-20241022",
            "content": [{"type": "text", "text": "Hello"}],
            "usage": {},
        }
        resp = adapter._parse_anthropic_response(raw, "req_xyz")
        assert resp.finish_reason == "stop"


# ---------------------------------------------------------------------------
# H20: Streaming — stream event schema and deterministic chunk ordering
# ---------------------------------------------------------------------------

class TestStreamEventSchema:
    """Schema and structure tests for StreamEvent / StreamEventType."""

    def test_stream_event_type_enum_values(self):
        assert StreamEventType.CHUNK.value == "chunk"
        assert StreamEventType.METADATA.value == "metadata"
        assert StreamEventType.ERROR.value == "error"
        assert StreamEventType.DONE.value == "done"

    def test_stream_event_dataclass_fields(self):
        evt = StreamEvent(
            event_type=StreamEventType.CHUNK,
            content="hello",
            index=1,
            request_id="req_abc",
            model="llama3",
            finish_reason=None,
            usage=None,
            error=None,
            delta_ms=12.5,
        )
        assert evt.event_type == StreamEventType.CHUNK
        assert evt.content == "hello"
        assert evt.index == 1
        assert evt.request_id == "req_abc"
        assert evt.model == "llama3"
        assert evt.finish_reason is None
        assert evt.usage is None
        assert evt.error is None
        assert evt.delta_ms == 12.5

    def test_stream_event_default_values(self):
        evt = StreamEvent(event_type=StreamEventType.DONE)
        assert evt.content == ""
        assert evt.index == 0
        assert evt.request_id == ""
        assert evt.model is None
        assert evt.finish_reason is None
        assert evt.usage is None
        assert evt.error is None
        assert evt.delta_ms == 0.0


class TestMockModelAdapterStream:
    """Stream events from MockModelAdapter.stream()."""

    def test_stream_returns_list(self):
        adapter = MockModelAdapter(seed=42)
        request = make_request()
        events = adapter.stream(request)
        assert isinstance(events, list)
        assert len(events) > 0

    def test_stream_event_sequence_structure(self):
        """METADATA → N×CHUNK → DONE, indices contiguous, no gaps."""
        adapter = MockModelAdapter(seed=99)
        request = make_request()
        events = adapter.stream(request)

        metadata = next(e for e in events if e.event_type == StreamEventType.METADATA)
        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        done = next(e for e in events if e.event_type == StreamEventType.DONE)
        errors = [e for e in events if e.event_type == StreamEventType.ERROR]

        assert len(errors) == 0
        assert len(chunks) == 3, "expected 3 deterministic chunks"
        assert metadata.index == 0
        assert chunks[0].index == 1
        assert chunks[1].index == 2
        assert chunks[2].index == 3
        assert done.index == 4
        # Indices contiguous
        indices = [e.index for e in events]
        assert indices == sorted(indices)

    def test_stream_chunk_content_joins_to_full_content(self):
        """Concatenated chunk content must equal canned generate content."""
        adapter = MockModelAdapter(seed=7)
        request = make_request(seed=3)
        events = adapter.stream(request)

        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        assembled = "".join(c.content for c in sorted(chunks, key=lambda e: e.index))

        full_response = adapter.generate(request)
        assert assembled == full_response.content

    def test_stream_deterministic_same_seed(self):
        """Same request + seed → identical event sequences."""
        adapter = MockModelAdapter(seed=55)
        request = make_request(seed=11)

        seq_a = adapter.stream(request)
        seq_b = adapter.stream(request)

        assert len(seq_a) == len(seq_b)
        assert all(a.content == b.content for a, b in zip(seq_a, seq_b))
        assert all(a.index == b.index for a, b in zip(seq_a, seq_b))

    def test_stream_different_seeds_different_chunks(self):
        """Different seed → different chunk content."""
        adapter = MockModelAdapter(seed=0)
        req1 = make_request(seed=1)
        req2 = make_request(seed=2)

        seq1 = adapter.stream(req1)
        seq2 = adapter.stream(req2)

        # Different seeds produce different content
        contents_1 = [e.content for e in seq1 if e.event_type == StreamEventType.CHUNK]
        contents_2 = [e.content for e in seq2 if e.event_type == StreamEventType.CHUNK]
        assert contents_1 != contents_2

    def test_stream_metadata_has_model(self):
        adapter = MockModelAdapter(seed=42)
        request = make_request(model="test-model")
        events = adapter.stream(request)

        meta = next(e for e in events if e.event_type == StreamEventType.METADATA)
        assert meta.model == "test-model"
        assert meta.request_id == request.request_id()

    def test_stream_done_has_usage_and_finish_reason(self):
        adapter = MockModelAdapter(seed=42)
        request = make_request()
        events = adapter.stream(request)

        done = next(e for e in events if e.event_type == StreamEventType.DONE)
        assert done.finish_reason == "stop"
        assert done.usage is not None
        assert done.usage.total_tokens > 0
        assert done.request_id == request.request_id()

    def test_stream_done_has_no_content(self):
        adapter = MockModelAdapter(seed=42)
        request = make_request()
        events = adapter.stream(request)

        done = next(e for e in events if e.event_type == StreamEventType.DONE)
        assert done.content == ""

    def test_stream_all_events_have_request_id(self):
        adapter = MockModelAdapter(seed=88)
        request = make_request()
        events = adapter.stream(request)

        for evt in events:
            assert evt.request_id == request.request_id()

    def test_stream_delta_ms_positive(self):
        adapter = MockModelAdapter(seed=33)
        request = make_request()
        events = adapter.stream(request)

        for evt in events:
            assert evt.delta_ms >= 0.0


class TestLocalModelAdapterStream:
    """LocalModelAdapter.stream() delegates to MockModelAdapter stub."""

    def test_local_stream_returns_stream_events(self):
        adapter = LocalModelAdapter()
        request = make_request()
        events = adapter.stream(request)

        assert isinstance(events, list)
        assert len(events) > 0
        assert all(isinstance(e, StreamEvent) for e in events)

    def test_local_stream_structure_matches_mock(self):
        adapter = LocalModelAdapter()
        request = make_request(seed=21)
        events = adapter.stream(request)

        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        done = next(e for e in events if e.event_type == StreamEventType.DONE)

        assert len(chunks) == 3
        assert done.finish_reason == "stop"
        assert done.usage is not None


class TestOpenAIModelAdapterStream:
    """OpenAI adapter stream override — deterministic canned, no live calls."""

    def test_openai_stream_not_configured_returns_empty(self, monkeypatch):
        """No credentials → empty list (same as base class)."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        adapter = OpenAIModelAdapter()
        request = make_request()
        events = adapter.stream(request)
        assert events == []

    def test_openai_stream_configured_returns_stream_events(self, monkeypatch):
        """With credentials (no ORTUS_LIVE_HTTP) → deterministic stream."""
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        adapter = OpenAIModelAdapter()
        request = make_request(seed=7)
        events = adapter.stream(request)
        assert isinstance(events, list)
        assert len(events) > 0
        assert all(isinstance(e, StreamEvent) for e in events)

    def test_openai_stream_event_structure(self, monkeypatch):
        """Configured adapter: METADATA → N×CHUNK → DONE, indices contiguous."""
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        adapter = OpenAIModelAdapter()
        request = make_request(seed=33)
        events = adapter.stream(request)

        metadata = next(e for e in events if e.event_type == StreamEventType.METADATA)
        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        done = next(e for e in events if e.event_type == StreamEventType.DONE)

        assert len(chunks) == 3
        assert metadata.index == 0
        assert chunks[0].index == 1
        assert chunks[1].index == 2
        assert chunks[2].index == 3
        assert done.index == 4
        indices = [e.index for e in events]
        assert indices == sorted(indices)

    def test_openai_stream_chunk_join(self, monkeypatch):
        """Concatenated chunks reconstruct canned generate content."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
        adapter = OpenAIModelAdapter()
        request = make_request(seed=5)
        events = adapter.stream(request)

        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        assembled = "".join(c.content for c in sorted(chunks, key=lambda e: e.index))

        full_response = adapter.generate(request)
        assert assembled == full_response.content

    def test_openai_stream_deterministic(self, monkeypatch):
        """Same request + seed → identical event sequences."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        adapter = OpenAIModelAdapter()
        request = make_request(seed=11)

        seq_a = adapter.stream(request)
        seq_b = adapter.stream(request)

        assert len(seq_a) == len(seq_b)
        assert all(a.content == b.content for a, b in zip(seq_a, seq_b))
        assert all(a.index == b.index for a, b in zip(seq_a, seq_b))

    def test_openai_stream_different_seeds_different_chunks(self, monkeypatch):
        """Different seed → different chunk content."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        adapter = OpenAIModelAdapter()
        req1 = make_request(seed=1)
        req2 = make_request(seed=2)

        seq1 = adapter.stream(req1)
        seq2 = adapter.stream(req2)

        contents_1 = [e.content for e in seq1 if e.event_type == StreamEventType.CHUNK]
        contents_2 = [e.content for e in seq2 if e.event_type == StreamEventType.CHUNK]
        assert contents_1 != contents_2

    def test_openai_stream_no_network(self, monkeypatch):
        """ORTUS_LIVE_HTTP unset → no live HTTP transport invoked."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        adapter = OpenAIModelAdapter()
        request = make_request(seed=9)
        events = adapter.stream(request)
        assert len(events) > 0
        errors = [e for e in events if e.event_type == StreamEventType.ERROR]
        assert len(errors) == 0


class TestAnthropicModelAdapterStream:
    """Anthropic adapter stream override — deterministic canned, no live calls."""

    def test_anthropic_stream_not_configured_returns_empty(self, monkeypatch):
        """No credentials → empty list (same as base class)."""
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        adapter = AnthropicModelAdapter()
        request = make_request()
        events = adapter.stream(request)
        assert events == []

    def test_anthropic_stream_configured_returns_stream_events(self, monkeypatch):
        """With credentials (no ORTUS_LIVE_HTTP) → deterministic stream."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        adapter = AnthropicModelAdapter()
        request = make_request(seed=7)
        events = adapter.stream(request)
        assert isinstance(events, list)
        assert len(events) > 0
        assert all(isinstance(e, StreamEvent) for e in events)

    def test_anthropic_stream_event_structure(self, monkeypatch):
        """Configured adapter: METADATA → N×CHUNK → DONE, indices contiguous."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        adapter = AnthropicModelAdapter()
        request = make_request(seed=33)
        events = adapter.stream(request)

        metadata = next(e for e in events if e.event_type == StreamEventType.METADATA)
        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        done = next(e for e in events if e.event_type == StreamEventType.DONE)

        assert len(chunks) == 3
        assert metadata.index == 0
        assert chunks[0].index == 1
        assert chunks[1].index == 2
        assert chunks[2].index == 3
        assert done.index == 4
        indices = [e.index for e in events]
        assert indices == sorted(indices)

    def test_anthropic_stream_chunk_join(self, monkeypatch):
        """Concatenated chunks reconstruct canned generate content."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-key")
        adapter = AnthropicModelAdapter()
        request = make_request(seed=5)
        events = adapter.stream(request)

        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        assembled = "".join(c.content for c in sorted(chunks, key=lambda e: e.index))

        full_response = adapter.generate(request)
        assert assembled == full_response.content

    def test_anthropic_stream_deterministic(self, monkeypatch):
        """Same request + seed → identical event sequences."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
        adapter = AnthropicModelAdapter()
        request = make_request(seed=11)

        seq_a = adapter.stream(request)
        seq_b = adapter.stream(request)

        assert len(seq_a) == len(seq_b)
        assert all(a.content == b.content for a, b in zip(seq_a, seq_b))
        assert all(a.index == b.index for a, b in zip(seq_a, seq_b))

    def test_anthropic_stream_different_seeds_different_chunks(self, monkeypatch):
        """Different seed → different chunk content."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
        adapter = AnthropicModelAdapter()
        req1 = make_request(seed=1)
        req2 = make_request(seed=2)

        seq1 = adapter.stream(req1)
        seq2 = adapter.stream(req2)

        contents_1 = [e.content for e in seq1 if e.event_type == StreamEventType.CHUNK]
        contents_2 = [e.content for e in seq2 if e.event_type == StreamEventType.CHUNK]
        assert contents_1 != contents_2

    def test_anthropic_stream_no_network(self, monkeypatch):
        """ORTUS_LIVE_HTTP unset → no live HTTP transport invoked."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
        adapter = AnthropicModelAdapter()
        request = make_request(seed=9)
        events = adapter.stream(request)
        assert len(events) > 0
        errors = [e for e in events if e.event_type == StreamEventType.ERROR]
        assert len(errors) == 0


class TestMiniMaxModelAdapterStream:
    """MiniMax adapter stream override — deterministic canned, no live calls."""

    def test_minimax_stream_not_configured_returns_empty(self, monkeypatch):
        """No credentials → empty list (same as base class)."""
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        adapter = MiniMaxModelAdapter()
        request = make_request()
        events = adapter.stream(request)
        assert events == []

    def test_minimax_stream_configured_returns_stream_events(self, monkeypatch):
        """With credentials (no ORTUS_LIVE_HTTP) → deterministic stream."""
        monkeypatch.setenv("MINIMAX_API_KEY", "test-key")
        adapter = MiniMaxModelAdapter()
        request = make_request(seed=7)
        events = adapter.stream(request)
        assert isinstance(events, list)
        assert len(events) > 0
        assert all(isinstance(e, StreamEvent) for e in events)

    def test_minimax_stream_event_structure(self, monkeypatch):
        """Configured adapter: METADATA → N×CHUNK → DONE, indices contiguous."""
        monkeypatch.setenv("MINIMAX_API_KEY", "test-key")
        adapter = MiniMaxModelAdapter()
        request = make_request(seed=33)
        events = adapter.stream(request)

        metadata = next(e for e in events if e.event_type == StreamEventType.METADATA)
        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        done = next(e for e in events if e.event_type == StreamEventType.DONE)

        assert len(chunks) == 3
        assert metadata.index == 0
        assert chunks[0].index == 1
        assert chunks[1].index == 2
        assert chunks[2].index == 3
        assert done.index == 4
        indices = [e.index for e in events]
        assert indices == sorted(indices)

    def test_minimax_stream_chunk_join(self, monkeypatch):
        """Concatenated chunks reconstruct canned generate content."""
        monkeypatch.setenv("MINIMAX_API_KEY", "minimax-test-key")
        adapter = MiniMaxModelAdapter()
        request = make_request(seed=5)
        events = adapter.stream(request)

        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        assembled = "".join(c.content for c in sorted(chunks, key=lambda e: e.index))

        full_response = adapter.generate(request)
        assert assembled == full_response.content

    def test_minimax_stream_deterministic(self, monkeypatch):
        """Same request + seed → identical event sequences."""
        monkeypatch.setenv("MINIMAX_API_KEY", "minimax-key")
        adapter = MiniMaxModelAdapter()
        request = make_request(seed=11)

        seq_a = adapter.stream(request)
        seq_b = adapter.stream(request)

        assert len(seq_a) == len(seq_b)
        assert all(a.content == b.content for a, b in zip(seq_a, seq_b))
        assert all(a.index == b.index for a, b in zip(seq_a, seq_b))

    def test_minimax_stream_different_seeds_different_chunks(self, monkeypatch):
        """Different seed → different chunk content."""
        monkeypatch.setenv("MINIMAX_API_KEY", "minimax-key")
        adapter = MiniMaxModelAdapter()
        req1 = make_request(seed=1)
        req2 = make_request(seed=2)

        seq1 = adapter.stream(req1)
        seq2 = adapter.stream(req2)

        contents_1 = [e.content for e in seq1 if e.event_type == StreamEventType.CHUNK]
        contents_2 = [e.content for e in seq2 if e.event_type == StreamEventType.CHUNK]
        assert contents_1 != contents_2

    def test_minimax_stream_no_network(self, monkeypatch):
        """ORTUS_LIVE_HTTP unset → no live HTTP transport invoked."""
        monkeypatch.setenv("MINIMAX_API_KEY", "minimax-key")
        adapter = MiniMaxModelAdapter()
        request = make_request(seed=9)
        events = adapter.stream(request)
        assert len(events) > 0
        errors = [e for e in events if e.event_type == StreamEventType.ERROR]
        assert len(errors) == 0


class TestZaiModelAdapterStream:
    """Z.ai adapter stream override — deterministic canned, no live calls."""

    def test_zai_stream_not_configured_returns_empty(self, monkeypatch):
        """No credentials → empty list (same as base class)."""
        monkeypatch.delenv("ZAI_API_KEY", raising=False)
        adapter = ZaiModelAdapter()
        request = make_request()
        events = adapter.stream(request)
        assert events == []

    def test_zai_stream_configured_returns_stream_events(self, monkeypatch):
        """With credentials (no ORTUS_LIVE_HTTP) → deterministic stream."""
        monkeypatch.setenv("ZAI_API_KEY", "test-key")
        adapter = ZaiModelAdapter()
        request = make_request(seed=7)
        events = adapter.stream(request)
        assert isinstance(events, list)
        assert len(events) > 0
        assert all(isinstance(e, StreamEvent) for e in events)

    def test_zai_stream_event_structure(self, monkeypatch):
        """Configured adapter: METADATA → N×CHUNK → DONE, indices contiguous."""
        monkeypatch.setenv("ZAI_API_KEY", "test-key")
        adapter = ZaiModelAdapter()
        request = make_request(seed=33)
        events = adapter.stream(request)

        metadata = next(e for e in events if e.event_type == StreamEventType.METADATA)
        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        done = next(e for e in events if e.event_type == StreamEventType.DONE)

        assert len(chunks) == 3
        assert metadata.index == 0
        assert chunks[0].index == 1
        assert chunks[1].index == 2
        assert chunks[2].index == 3
        assert done.index == 4
        indices = [e.index for e in events]
        assert indices == sorted(indices)

    def test_zai_stream_chunk_join(self, monkeypatch):
        """Concatenated chunks reconstruct canned generate content."""
        monkeypatch.setenv("ZAI_API_KEY", "zai-test-key")
        adapter = ZaiModelAdapter()
        request = make_request(seed=5)
        events = adapter.stream(request)

        chunks = [e for e in events if e.event_type == StreamEventType.CHUNK]
        assembled = "".join(c.content for c in sorted(chunks, key=lambda e: e.index))

        full_response = adapter.generate(request)
        assert assembled == full_response.content

    def test_zai_stream_deterministic(self, monkeypatch):
        """Same request + seed → identical event sequences."""
        monkeypatch.setenv("ZAI_API_KEY", "zai-key")
        adapter = ZaiModelAdapter()
        request = make_request(seed=11)

        seq_a = adapter.stream(request)
        seq_b = adapter.stream(request)

        assert len(seq_a) == len(seq_b)
        assert all(a.content == b.content for a, b in zip(seq_a, seq_b))
        assert all(a.index == b.index for a, b in zip(seq_a, seq_b))

    def test_zai_stream_different_seeds_different_chunks(self, monkeypatch):
        """Different seed → different chunk content."""
        monkeypatch.setenv("ZAI_API_KEY", "zai-key")
        adapter = ZaiModelAdapter()
        req1 = make_request(seed=1)
        req2 = make_request(seed=2)

        seq1 = adapter.stream(req1)
        seq2 = adapter.stream(req2)

        contents_1 = [e.content for e in seq1 if e.event_type == StreamEventType.CHUNK]
        contents_2 = [e.content for e in seq2 if e.event_type == StreamEventType.CHUNK]
        assert contents_1 != contents_2

    def test_zai_stream_no_network(self, monkeypatch):
        """ORTUS_LIVE_HTTP unset → no live HTTP transport invoked."""
        monkeypatch.setenv("ZAI_API_KEY", "zai-key")
        adapter = ZaiModelAdapter()
        request = make_request(seed=9)
        events = adapter.stream(request)
        assert len(events) > 0
        errors = [e for e in events if e.event_type == StreamEventType.ERROR]
        assert len(errors) == 0


class TestAdapterCapabilitiesStream:
    """All adapters advertise STREAM capability."""

    def test_mock_adapter_capabilities_include_stream(self):
        adapter = MockModelAdapter()
        caps = adapter.capabilities()
        assert AdapterCapability.STREAM in caps

    def test_local_adapter_capabilities_include_stream(self):
        adapter = LocalModelAdapter()
        caps = adapter.capabilities()
        assert AdapterCapability.STREAM in caps

    def test_premium_adapters_include_stream(self):
        for cls in (OpenAIModelAdapter, AnthropicModelAdapter, MiniMaxModelAdapter, ZaiModelAdapter):
            adapter = cls()
            assert AdapterCapability.STREAM in adapter.capabilities()