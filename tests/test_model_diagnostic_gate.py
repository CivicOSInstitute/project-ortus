"""
Tests for model_diagnostic_gate.

Run with:
    PYTHONPATH=src pytest tests/test_model_diagnostic_gate.py -v
"""

from __future__ import annotations

import pytest

from model_diagnostic_gate import (
    CheckResult,
    CheckType,
    DEFAULT_ERROR_RATE_BLOCK,
    DEFAULT_ERROR_RATE_WARN,
    DEFAULT_LATENCY_BLOCK_MS,
    DEFAULT_LATENCY_WARN_MS,
    DiagnosticGateResult,
    GateStatus,
    ProviderGateResult,
    ProviderHealth,
    _provider_gate_status,
    _run_checks,
    format_gate_status_line,
    format_gate_verbose,
    run_diagnostic_gate,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def healthy_mock_health() -> ProviderHealth:
    return ProviderHealth(
        provider="mock",
        auth_present=True,
        transport_live=True,
        contract_generate_ok=True,
        determinism_ok=True,
        latency_ms=50.0,
        error_rate=0.0,
        configured=True,
        adapter_class="MockModelAdapter",
    )


@pytest.fixture
def degraded_health() -> ProviderHealth:
    """High latency but no critical failures — should be DEGRADED."""
    return ProviderHealth(
        provider="openai",
        auth_present=True,
        transport_live=True,
        contract_generate_ok=True,
        determinism_ok=True,
        latency_ms=8_000.0,    # exceeds warn but not block
        error_rate=0.07,        # 7% — exceeds 5% warn threshold but below 20% block
        configured=True,
        adapter_class="OpenAIModelAdapter",
    )


@pytest.fixture
def blocked_health() -> ProviderHealth:
    """Auth missing — critical failure, BLOCKED."""
    return ProviderHealth(
        provider="anthropic",
        auth_present=False,
        transport_live=False,
        contract_generate_ok=False,
        determinism_ok=False,
        latency_ms=None,
        error_rate=None,
        configured=False,
        adapter_class="AnthropicModelAdapter",
    )


@pytest.fixture
def high_error_rate_health() -> ProviderHealth:
    """Error rate exceeds block threshold — BLOCKED."""
    return ProviderHealth(
        provider="minimax",
        auth_present=True,
        transport_live=True,
        contract_generate_ok=True,
        determinism_ok=True,
        latency_ms=200.0,
        error_rate=0.30,   # 30% — exceeds 20% block threshold
        configured=True,
        adapter_class="MiniMaxModelAdapter",
    )


@pytest.fixture
def zai_health() -> ProviderHealth:
    """Z.ai provider fully configured with key — READY."""
    return ProviderHealth(
        provider="zai",
        auth_present=True,
        transport_live=True,
        contract_generate_ok=True,
        determinism_ok=True,
        latency_ms=300.0,
        error_rate=0.0,
        configured=True,
        adapter_class="ZaiModelAdapter",
    )


@pytest.fixture
def zai_not_configured_health() -> ProviderHealth:
    """Z.ai provider missing API key — BLOCKED."""
    return ProviderHealth(
        provider="zai",
        auth_present=False,
        transport_live=False,
        contract_generate_ok=False,
        determinism_ok=False,
        latency_ms=None,
        error_rate=None,
        configured=False,
        adapter_class="ZaiModelAdapter",
    )


# ---------------------------------------------------------------------------
# Test: ProviderHealth dataclass construction
# ---------------------------------------------------------------------------

class TestProviderHealth:
    def test_health_defaults(self):
        h = ProviderHealth(provider="test")
        assert h.provider == "test"
        assert h.auth_present is False
        assert h.transport_live is False
        assert h.contract_generate_ok is False
        assert h.determinism_ok is False
        assert h.latency_ms is None
        assert h.error_rate is None
        assert h.configured is False

    def test_health_full_constructor(self):
        h = ProviderHealth(
            provider="openai",
            auth_present=True,
            transport_live=True,
            contract_generate_ok=True,
            determinism_ok=True,
            latency_ms=1_200.0,
            error_rate=0.02,
            configured=True,
            adapter_class="OpenAIModelAdapter",
        )
        assert h.provider == "openai"
        assert h.auth_present is True
        assert h.latency_ms == 1_200.0
        assert h.error_rate == 0.02


# ---------------------------------------------------------------------------
# Test: _run_checks
# ---------------------------------------------------------------------------

class TestRunChecks:
    def test_all_checks_pass(self, healthy_mock_health):
        checks = _run_checks(healthy_mock_health)
        assert len(checks) == 6

        # All checks should pass for a healthy mock adapter
        for check in checks:
            assert check.passed is True, f"Check {check.check.value} failed: {check.message}"

    def test_auth_missing_is_critical(self, blocked_health):
        checks = _run_checks(blocked_health)
        auth_check = next(c for c in checks if c.check == CheckType.AUTH_PRESENT)
        assert auth_check.passed is False
        assert auth_check.severity == "critical"

    def test_transport_unreachable_is_critical(self, blocked_health):
        checks = _run_checks(blocked_health)
        transport_check = next(c for c in checks if c.check == CheckType.TRANSPORT_LIVE)
        assert transport_check.passed is False
        assert transport_check.severity == "critical"

    def test_contract_generate_fail_is_critical(self, blocked_health):
        checks = _run_checks(blocked_health)
        cg_check = next(c for c in checks if c.check == CheckType.CONTRACT_GENERATE)
        assert cg_check.passed is False
        assert cg_check.severity == "critical"

    def test_determinism_warn_not_critical(self, blocked_health):
        checks = _run_checks(blocked_health)
        det_check = next(c for c in checks if c.check == CheckType.DETERMINISM)
        assert det_check.passed is False
        assert det_check.severity == "warn"   # determinism failure is warn, not critical

    def test_latency_warn_threshold(self, degraded_health):
        """Latency above warn but below block → warn severity, still passed."""
        checks = _run_checks(degraded_health)
        lat_check = next(c for c in checks if c.check == CheckType.LATENCY)
        assert lat_check.passed is True          # still passes
        assert lat_check.severity == "warn"
        assert "WARN" in lat_check.message

    def test_latency_block_threshold(self):
        h = ProviderHealth(
            provider="test",
            auth_present=True,
            transport_live=True,
            contract_generate_ok=True,
            determinism_ok=True,
            latency_ms=20_000.0,   # exceeds 15 s block threshold
            error_rate=0.0,
            configured=True,
        )
        checks = _run_checks(h)
        lat_check = next(c for c in checks if c.check == CheckType.LATENCY)
        assert lat_check.passed is False
        assert lat_check.severity == "critical"
        assert "BLOCK threshold" in lat_check.message

    def test_error_rate_warn_threshold(self, degraded_health):
        checks = _run_checks(degraded_health)
        err_check = next(c for c in checks if c.check == CheckType.ERROR_RATE)
        assert err_check.passed is True
        assert err_check.severity == "warn"

    def test_error_rate_block_threshold(self, high_error_rate_health):
        checks = _run_checks(high_error_rate_health)
        err_check = next(c for c in checks if c.check == CheckType.ERROR_RATE)
        assert err_check.passed is False
        assert err_check.severity == "critical"
        assert "BLOCK threshold" in err_check.message

    def test_unknown_latency_warns(self):
        h = ProviderHealth(
            provider="test",
            auth_present=True,
            transport_live=True,
            contract_generate_ok=True,
            determinism_ok=True,
            latency_ms=None,
            error_rate=None,
            configured=True,
        )
        checks = _run_checks(h)
        lat_check = next(c for c in checks if c.check == CheckType.LATENCY)
        assert lat_check.passed is True
        assert lat_check.severity == "warn"
        assert "unknown" in lat_check.message

    def test_zai_health_all_pass(self, zai_health):
        checks = _run_checks(zai_health)
        assert len(checks) == 6
        for check in checks:
            assert check.passed is True, f"Check {check.check.value} failed: {check.message}"

    def test_zai_auth_missing_is_critical(self, zai_not_configured_health):
        checks = _run_checks(zai_not_configured_health)
        auth_check = next(c for c in checks if c.check == CheckType.AUTH_PRESENT)
        assert auth_check.passed is False
        assert auth_check.severity == "critical"


# ---------------------------------------------------------------------------
# Test: _provider_gate_status
# ---------------------------------------------------------------------------

class TestProviderGateStatus:
    def test_ready_all_pass(self, healthy_mock_health):
        checks = _run_checks(healthy_mock_health)
        status, allow = _provider_gate_status(checks)
        assert status == GateStatus.READY
        assert allow is True

    def test_blocked_on_critical_auth(self, blocked_health):
        checks = _run_checks(blocked_health)
        status, allow = _provider_gate_status(checks)
        assert status == GateStatus.BLOCKED
        assert allow is False

    def test_degraded_on_latency_warn(self, degraded_health):
        checks = _run_checks(degraded_health)
        status, allow = _provider_gate_status(checks)
        assert status == GateStatus.DEGRADED
        assert allow is True   # degraded still allows reasoning

    def test_blocked_on_latency_block(self):
        h = ProviderHealth(
            provider="test",
            auth_present=True,
            transport_live=True,
            contract_generate_ok=True,
            determinism_ok=True,
            latency_ms=20_000.0,
            error_rate=0.0,
            configured=True,
        )
        checks = _run_checks(h)
        status, allow = _provider_gate_status(checks)
        assert status == GateStatus.BLOCKED
        assert allow is False

    def test_blocked_on_error_rate_block(self, high_error_rate_health):
        checks = _run_checks(high_error_rate_health)
        status, allow = _provider_gate_status(checks)
        assert status == GateStatus.BLOCKED
        assert allow is False


# ---------------------------------------------------------------------------
# Test: run_diagnostic_gate
# ---------------------------------------------------------------------------

class TestRunDiagnosticGate:
    def test_run_gate_returns_result(self):
        result = run_diagnostic_gate(providers=["mock"])
        assert isinstance(result, DiagnosticGateResult)
        assert result.overall_status in (GateStatus.READY, GateStatus.DEGRADED, GateStatus.BLOCKED)
        assert "mock" in result.provider_results
        assert isinstance(result.allow_reasoning, bool)

    def test_default_providers(self):
        result = run_diagnostic_gate()
        assert set(result.provider_results.keys()) == {
            "openai", "anthropic", "minimax", "local", "zai", "mock"
        }

    def test_mock_provider_healthy_no_env(self, monkeypatch):
        """Mock is always ready even without env vars (local, no-network)."""
        # Ensure no env vars affect mock
        monkeypatch.delenv("MOCK_ADAPTER_ENABLED", raising=False)
        result = run_diagnostic_gate(providers=["mock"])
        pr = result.provider_results["mock"]
        assert pr.status == GateStatus.READY
        assert pr.allow_reasoning is True

    def test_openai_not_configured_is_blocked(self, monkeypatch):
        """OpenAI without API key is BLOCKED."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["openai"])
        pr = result.provider_results["openai"]
        assert pr.status == GateStatus.BLOCKED
        assert pr.allow_reasoning is False

    def test_anthropic_not_configured_is_blocked(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["anthropic"])
        pr = result.provider_results["anthropic"]
        assert pr.status == GateStatus.BLOCKED
        assert pr.allow_reasoning is False

    def test_minimax_not_configured_is_blocked(self, monkeypatch):
        monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["minimax"])
        pr = result.provider_results["minimax"]
        assert pr.status == GateStatus.BLOCKED
        assert pr.allow_reasoning is False

    def test_zai_not_configured_is_blocked(self, monkeypatch):
        """Z.ai without API key is BLOCKED."""
        monkeypatch.delenv("ZAI_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["zai"])
        pr = result.provider_results["zai"]
        assert pr.status == GateStatus.BLOCKED
        assert pr.allow_reasoning is False

    def test_zai_configured_is_degraded(self, monkeypatch):
        """Z.ai with API key is DEGRADED (latency unknown) but allow_reasoning=True."""
        monkeypatch.setenv("ZAI_API_KEY", "sk-zai-test-key-001")
        result = run_diagnostic_gate(providers=["zai"])
        pr = result.provider_results["zai"]
        # auth and transport pass; latency=unknown triggers warn → DEGRADED
        assert pr.status == GateStatus.DEGRADED
        assert pr.allow_reasoning is True

    def test_strict_true_blocks_any_blocked_provider(self, monkeypatch):
        """With strict=True, any BLOCKED provider makes overall allow_reasoning=False."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["mock", "openai"], strict=True)
        assert result.strict_blocked is True
        assert result.allow_reasoning is False

    def test_non_strict_allows_working_providers(self, monkeypatch):
        """Non-strict: blocked providers exist but at least one non-blocked
        provider keeps overall allow_reasoning=True."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["mock", "openai"], strict=False)
        assert result.strict_blocked is True          # blocked providers still flagged
        assert result.allow_reasoning is True          # but overall still allowed via mock

    def test_overall_status_worst_case(self, monkeypatch):
        """Overall status is worst-case across all providers."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["mock", "openai", "anthropic"])
        # mock=READY, openai=BLOCKED, anthropic=BLOCKED → overall BLOCKED
        assert result.overall_status == GateStatus.BLOCKED

    def test_custom_thresholds(self):
        """Custom thresholds are passed through to checks."""
        result = run_diagnostic_gate(
            providers=["mock"],
            latency_warn_ms=1.0,
            latency_block_ms=2.0,
            error_rate_warn=0.001,
            error_rate_block=0.005,
        )
        pr = result.provider_results["mock"]
        lat_check = next(c for c in pr.checks if c.check == CheckType.LATENCY)
        assert lat_check.detail["warn_ms"] == 1.0
        assert lat_check.detail["block_ms"] == 2.0

    def test_summary_contains_provider_labels(self):
        result = run_diagnostic_gate(providers=["mock"])
        assert "mock" in result.summary or "no providers" in result.summary
        assert isinstance(result.summary, str)

    def test_provider_gate_result_fields(self):
        result = run_diagnostic_gate(providers=["mock"])
        pr = result.provider_results["mock"]
        assert isinstance(pr, ProviderGateResult)
        assert pr.provider == "mock"
        assert pr.status in (GateStatus.READY, GateStatus.DEGRADED, GateStatus.BLOCKED)
        assert isinstance(pr.checks, list)
        assert len(pr.checks) == 6
        assert all(isinstance(c, CheckResult) for c in pr.checks)
        assert isinstance(pr.messages, list)
        assert all(isinstance(m, str) for m in pr.messages)


# ---------------------------------------------------------------------------
# Test: CheckResult dataclass
# ---------------------------------------------------------------------------

class TestCheckResult:
    def test_check_result_defaults(self):
        cr = CheckResult(check=CheckType.AUTH_PRESENT, passed=True, message="ok")
        assert cr.severity == "info"
        assert cr.detail is None

    def test_check_result_full(self):
        cr = CheckResult(
            check=CheckType.LATENCY,
            passed=False,
            message="latency too high",
            detail={"latency_ms": 30_000},
            severity="critical",
        )
        assert cr.check == CheckType.LATENCY
        assert cr.passed is False
        assert cr.detail["latency_ms"] == 30_000


# ---------------------------------------------------------------------------
# Test: format helpers
# ---------------------------------------------------------------------------

class TestFormatHelpers:
    def test_format_gate_status_line(self):
        result = run_diagnostic_gate(providers=["mock"])
        line = format_gate_status_line(result)
        assert "DRK_GATE" in line
        assert "overall=" in line
        assert "allow_reasoning=" in line
        assert "[" in line   # provider summary bracket

    def test_format_gate_verbose(self):
        result = run_diagnostic_gate(providers=["mock"])
        verbose = format_gate_verbose(result)
        assert "DRK Diagnostic Gate" in verbose
        assert "overall_status" in verbose
        assert "allow_reasoning" in verbose
        # Check for provider section
        assert "[mock]" in verbose


# ---------------------------------------------------------------------------
# Test: CheckType enum
# ---------------------------------------------------------------------------

class TestCheckType:
    def test_all_check_types_present(self):
        assert CheckType.AUTH_PRESENT.value == "auth_present"
        assert CheckType.TRANSPORT_LIVE.value == "transport_live"
        assert CheckType.CONTRACT_GENERATE.value == "contract_generate"
        assert CheckType.DETERMINISM.value == "determinism"
        assert CheckType.LATENCY.value == "latency"
        assert CheckType.ERROR_RATE.value == "error_rate"
        assert len(CheckType) == 6


# ---------------------------------------------------------------------------
# Test: GateStatus enum
# ---------------------------------------------------------------------------

class TestGateStatus:
    def test_all_gate_statuses(self):
        assert GateStatus.READY.value == "READY"
        assert GateStatus.DEGRADED.value == "DEGRADED"
        assert GateStatus.BLOCKED.value == "BLOCKED"
        assert len(GateStatus) == 3


# ---------------------------------------------------------------------------
# Test: DiagnosticGateResult dataclass
# ---------------------------------------------------------------------------

class TestDiagnosticGateResult:
    def test_result_fields(self):
        result = run_diagnostic_gate(providers=["mock"])
        assert isinstance(result.overall_status, GateStatus)
        assert isinstance(result.provider_results, dict)
        assert isinstance(result.summary, str)
        assert isinstance(result.allow_reasoning, bool)
        assert isinstance(result.strict_blocked, bool)

    def test_strict_blocked_flag(self, monkeypatch):
        """strict_blocked is True whenever any provider is BLOCKED."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        result = run_diagnostic_gate(providers=["openai", "mock"])
        assert result.strict_blocked is True
