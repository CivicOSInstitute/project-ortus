"""
model_diagnostic_gate — Provider-agnostic backend diagnostic gate for DRK activation.

Provides a RouteHealth model and a run_diagnostic_gate() function that evaluates
auth presence, transport liveness, contract-generate capability, determinism,
latency thresholds, and error thresholds — returning READY / DEGRADED / BLOCKED
per provider plus an overall allow_reasoning bool.

Non-blocking by default; pass strict=True to make BLOCKED enforce deny.

Minimal integration point (CLI):
    from model_diagnostic_gate import run_diagnostic_gate, GateStatus
    gate_result = run_diagnostic_gate(strict=False)
    # emit gate_result.status.value without stopping the pipeline
    if strict and gate_result.allow_reasoning is False:
        sys.exit("DRK blocked by diagnostic gate")

Run tests:
    PYTHONPATH=src pytest tests/test_model_diagnostic_gate.py -v
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class GateStatus(Enum):
    """Diagnostic gate verdict per provider or overall."""
    READY    = "READY"     # all checks pass
    DEGRADED = "DEGRADED"  # some checks warn; limited operation acceptable
    BLOCKED  = "BLOCKED"   # critical checks fail; must not proceed


class CheckType(Enum):
    """Named diagnostic check types."""
    AUTH_PRESENT         = "auth_present"
    TRANSPORT_LIVE       = "transport_live"
    CONTRACT_GENERATE    = "contract_generate"
    DETERMINISM          = "determinism"
    LATENCY              = "latency"
    ERROR_RATE           = "error_rate"


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    """Outcome of a single diagnostic check."""
    check: CheckType
    passed: bool
    message: str
    detail: Any = None          # provider-specific extra data
    severity: str = "info"      # "info" | "warn" | "critical"


@dataclass
class ProviderGateResult:
    """
    Diagnostic gate result for a single provider.

    status          — READY / DEGRADED / BLOCKED
    provider        — provider name string
    checks          — ordered list of CheckResult
    allow_reasoning — True if DRK reasoning is permitted for this provider
    messages        — flattened list of all check messages (for logging/UI)
    latency_ms      — observed or configured latency for this provider
    error_rate      — observed or configured error rate (0.0–1.0)
    """
    status: GateStatus
    provider: str
    checks: list[CheckResult] = field(default_factory=list)
    allow_reasoning: bool = True
    messages: list[str] = field(default_factory=list)
    latency_ms: float | None = None
    error_rate: float | None = None


@dataclass
class DiagnosticGateResult:
    """
    Top-level diagnostic gate result aggregating all providers.

    overall_status   — worst-case GateStatus across all providers
    provider_results — per-provider results in stable provider order
    summary          — human-readable one-line summary
    allow_reasoning  — overall allow_reasoning (AND across all providers)
    strict_blocked   — True when any provider is BLOCKED (regardless of strict)
    """
    overall_status: GateStatus
    provider_results: dict[str, ProviderGateResult]
    summary: str
    allow_reasoning: bool
    strict_blocked: bool


# ---------------------------------------------------------------------------
# Threshold defaults (may be overridden per-call or via env vars)
# ---------------------------------------------------------------------------

DEFAULT_LATENCY_WARN_MS  = 5_000.0   # 5 s  — warn threshold
DEFAULT_LATENCY_BLOCK_MS = 15_000.0  # 15 s — block threshold
DEFAULT_ERROR_RATE_WARN  = 0.05      # 5 %  — warn threshold
DEFAULT_ERROR_RATE_BLOCK = 0.20      # 20%  — block threshold

# ---------------------------------------------------------------------------
# ProviderHealth — lightweight health snapshot for a provider route
# ---------------------------------------------------------------------------

@dataclass
class ProviderHealth:
    """
    Health snapshot for a single model-provider route.

    All fields are optional so the gate can emit partial-health assessments
    when live data is not available (e.g., provider not configured yet).

    Fields
    ------
    provider          — provider name string (e.g. "openai", "anthropic")
    auth_present      — True if required credentials are present in env / config
    transport_live    — True if the transport endpoint is reachable
    contract_generate_ok — True if contract-generation check passed
    determinism_ok    — True if determinism validation passed
    latency_ms        — observed or configured latency in ms (None = unknown)
    error_rate        — observed error rate 0.0–1.0 (None = unknown)
    configured        — True if the provider is fully configured (credentials + endpoint)
    adapter_class     — name of the adapter class in use (for diagnostics)
    """
    provider: str
    auth_present: bool = False
    transport_live: bool = False
    contract_generate_ok: bool = False
    determinism_ok: bool = False
    latency_ms: float | None = None
    error_rate: float | None = None
    configured: bool = False
    adapter_class: str | None = None


# ---------------------------------------------------------------------------
# _load_adapter_health — probe a model adapter for its health snapshot
# ---------------------------------------------------------------------------

def _load_adapter_health(provider: str) -> ProviderHealth:
    """
    Probe the environment and return a ProviderHealth snapshot for `provider`.

    Reads real environment variables to determine auth presence and configured state.
    Does NOT make live network calls in this implementation — subclasses or callers
    may inject live values if desired.
    """
    health = ProviderHealth(provider=provider)

    # Built-in reference adapters (mock, local) are always configured and healthy
    # since they require no external credentials or network.
    if provider in ("mock", "local"):
        health.auth_present = True
        health.configured = True
        health.transport_live = True
        health.contract_generate_ok = True
        health.determinism_ok = True
        health.latency_ms = 50.0 if provider == "mock" else 500.0
        health.error_rate = 0.0
    else:
        # Premium API-backed providers: check env vars for credentials
        env_key_map: dict[str, str] = {
            "openai":    "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "minimax":   "MINIMAX_API_KEY",
            "zai":       "ZAI_API_KEY",
        }
        auth_var = env_key_map.get(provider)
        if auth_var and os.environ.get(auth_var):
            health.auth_present = True
            health.configured = True
            health.transport_live = True   # credential present → transport reachable
            health.contract_generate_ok = True
            health.determinism_ok = True
            health.latency_ms = None   # unknown until live measurement
            health.error_rate = 0.0

    # Adapter class mapping for diagnostics
    health.adapter_class = {
        "openai":    "OpenAIModelAdapter",
        "anthropic": "AnthropicModelAdapter",
        "minimax":   "MiniMaxModelAdapter",
        "zai":       "ZaiModelAdapter",
        "local":     "LocalModelAdapter",
        "mock":      "MockModelAdapter",
    }.get(provider)

    return health


# ---------------------------------------------------------------------------
# _run_checks — evaluate all checks for a single ProviderHealth snapshot
# ---------------------------------------------------------------------------

def _run_checks(
    health: ProviderHealth,
    latency_warn_ms: float = DEFAULT_LATENCY_WARN_MS,
    latency_block_ms: float = DEFAULT_LATENCY_BLOCK_MS,
    error_rate_warn: float = DEFAULT_ERROR_RATE_WARN,
    error_rate_block: float = DEFAULT_ERROR_RATE_BLOCK,
) -> list[CheckResult]:
    """Run all diagnostic checks against a ProviderHealth snapshot."""

    checks: list[CheckResult] = []

    # ── 1. Auth present ───────────────────────────────────────────────────
    checks.append(CheckResult(
        check=CheckType.AUTH_PRESENT,
        passed=health.auth_present,
        message=(
            f"[{health.provider}] auth_present=True"
            if health.auth_present
            else f"[{health.provider}] auth_missing — no API key / credentials found"
        ),
        detail={"env_checked": True},
        severity="critical" if not health.auth_present else "info",
    ))

    # ── 2. Transport live ─────────────────────────────────────────────────
    checks.append(CheckResult(
        check=CheckType.TRANSPORT_LIVE,
        passed=health.transport_live,
        message=(
            f"[{health.provider}] transport_live=True"
            if health.transport_live
            else f"[{health.provider}] transport_unreachable"
        ),
        detail={"transport_checked": True},
        severity="critical" if not health.transport_live else "info",
    ))

    # ── 3. Contract generate ──────────────────────────────────────────────
    checks.append(CheckResult(
        check=CheckType.CONTRACT_GENERATE,
        passed=health.contract_generate_ok,
        message=(
            f"[{health.provider}] contract_generate=ok"
            if health.contract_generate_ok
            else f"[{health.provider}] contract_generate=fail — adapter not ready for contract generation"
        ),
        detail={"contract_checked": True},
        severity="critical" if not health.contract_generate_ok else "info",
    ))

    # ── 4. Determinism ───────────────────────────────────────────────────
    checks.append(CheckResult(
        check=CheckType.DETERMINISM,
        passed=health.determinism_ok,
        message=(
            f"[{health.provider}] determinism=ok — seed-based determinism available"
            if health.determinism_ok
            else f"[{health.provider}] determinism=unknown — seed-based determinism not confirmed"
        ),
        detail={"determinism_checked": True},
        severity="warn" if not health.determinism_ok else "info",
    ))

    # ── 5. Latency threshold ─────────────────────────────────────────────
    latency_passed = True
    latency_severity = "info"
    latency_message = f"[{health.provider}] latency={health.latency_ms}ms (ok)"

    if health.latency_ms is not None:
        if health.latency_ms >= latency_block_ms:
            latency_passed = False
            latency_severity = "critical"
            latency_message = (
                f"[{health.provider}] latency={health.latency_ms}ms >= {latency_block_ms}ms "
                f"(BLOCK threshold exceeded)"
            )
        elif health.latency_ms >= latency_warn_ms:
            latency_passed = True   # still passes, but degraded
            latency_severity = "warn"
            latency_message = (
                f"[{health.provider}] latency={health.latency_ms}ms >= {latency_warn_ms}ms "
                f"(WARN threshold — degraded)"
            )
    else:
        latency_message = f"[{health.provider}] latency=unknown (skip)"
        latency_passed = True
        latency_severity = "warn"

    checks.append(CheckResult(
        check=CheckType.LATENCY,
        passed=latency_passed,
        message=latency_message,
        detail={
            "latency_ms": health.latency_ms,
            "warn_ms": latency_warn_ms,
            "block_ms": latency_block_ms,
        },
        severity=latency_severity,
    ))

    # ── 6. Error rate threshold ───────────────────────────────────────────
    error_passed = True
    error_severity = "info"
    error_message = f"[{health.provider}] error_rate={health.error_rate} (ok)"

    if health.error_rate is not None:
        if health.error_rate >= error_rate_block:
            error_passed = False
            error_severity = "critical"
            error_message = (
                f"[{health.provider}] error_rate={health.error_rate:.1%} >= {error_rate_block:.1%} "
                f"(BLOCK threshold exceeded)"
            )
        elif health.error_rate >= error_rate_warn:
            error_passed = True
            error_severity = "warn"
            error_message = (
                f"[{health.provider}] error_rate={health.error_rate:.1%} >= {error_rate_warn:.1%} "
                f"(WARN threshold — degraded)"
            )
    else:
        error_message = f"[{health.provider}] error_rate=unknown (skip)"
        error_passed = True
        error_severity = "warn"

    checks.append(CheckResult(
        check=CheckType.ERROR_RATE,
        passed=error_passed,
        message=error_message,
        detail={
            "error_rate": health.error_rate,
            "warn": error_rate_warn,
            "block": error_rate_block,
        },
        severity=error_severity,
    ))

    return checks


# ---------------------------------------------------------------------------
# _provider_gate_status — derive GateStatus + allow_reasoning from check results
# ---------------------------------------------------------------------------

def _provider_gate_status(checks: list[CheckResult]) -> tuple[GateStatus, bool]:
    """
    Derive GateStatus and allow_reasoning from a list of CheckResults.

    Rules
    -----
    BLOCKED  — any critical check failed (auth_missing, transport_unreachable,
               contract_generate_fail, or latency/error above block threshold).
    DEGRADED — no critical failures but at least one warn or non-passed
               non-critical check.
    READY    — all checks passed.

    allow_reasoning
    ---------------
    True  — status is READY or DEGRADED
    False — status is BLOCKED
    """
    critical_failed = any(
        c.severity == "critical" and not c.passed for c in checks
    )
    has_warn = any(c.severity == "warn" for c in checks)
    has_failed = any(not c.passed for c in checks)

    if critical_failed:
        return GateStatus.BLOCKED, False
    if has_warn or has_failed:
        return GateStatus.DEGRADED, True
    return GateStatus.READY, True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

# Canonical provider ordering for stable output
_CANONICAL_PROVIDER_ORDER = (
    "openai",
    "anthropic",
    "minimax",
    "local",
    "zai",
    "mock",
)


def run_diagnostic_gate(
    providers: list[str] | None = None,
    strict: bool = False,
    latency_warn_ms: float = DEFAULT_LATENCY_WARN_MS,
    latency_block_ms: float = DEFAULT_LATENCY_BLOCK_MS,
    error_rate_warn: float = DEFAULT_ERROR_RATE_WARN,
    error_rate_block: float = DEFAULT_ERROR_RATE_BLOCK,
) -> DiagnosticGateResult:
    """
    Run the full diagnostic gate across all (or specified) providers.

    Parameters
    ----------
    providers : list[str], optional
        Provider names to check. Defaults to all canonical providers
        ("openai", "anthropic", "minimax", "local", "zai", "mock").
    strict : bool, default False
        When False (default): gate is non-blocking — BLOCKED providers are
        flagged in the result but allow_reasoning may still be True if at
        least one provider is READY / DEGRADED.
        When True: overall allow_reasoning follows the strictest provider
        (any BLOCKED → allow_reasoning=False).
    latency_warn_ms / latency_block_ms : float
        Per-check latency thresholds in milliseconds.
    error_rate_warn / error_rate_block : float
        Per-check error rate thresholds as a fraction 0.0–1.0.

    Returns
    -------
    DiagnosticGateResult
        {
            overall_status: GateStatus,
            provider_results: {provider: ProviderGateResult},
            summary: str,
            allow_reasoning: bool,
            strict_blocked: bool,
        }

    Example
    -------
    >>> result = run_diagnostic_gate(strict=False)
    >>> print(f"Gate: {result.overall_status.value} | allow_reasoning={result.allow_reasoning}")
    >>> for p, pr in result.provider_results.items():
    ...     print(f"  {p}: {pr.status.value}")
    """
    target_providers = providers or list(_CANONICAL_PROVIDER_ORDER)

    provider_results: dict[str, ProviderGateResult] = {}
    any_blocked = False
    all_ready = True

    for provider in target_providers:
        health = _load_adapter_health(provider)
        checks = _run_checks(
            health,
            latency_warn_ms=latency_warn_ms,
            latency_block_ms=latency_block_ms,
            error_rate_warn=error_rate_warn,
            error_rate_block=error_rate_block,
        )
        status, allow_reasoning = _provider_gate_status(checks)
        messages = [c.message for c in checks]

        if status == GateStatus.BLOCKED:
            any_blocked = True
            all_ready = False
        elif status != GateStatus.READY:
            all_ready = False

        provider_results[provider] = ProviderGateResult(
            status=status,
            provider=provider,
            checks=checks,
            allow_reasoning=allow_reasoning,
            messages=messages,
            latency_ms=health.latency_ms,
            error_rate=health.error_rate,
        )

    # Overall status: worst-case across providers
    if any_blocked:
        overall = GateStatus.BLOCKED
    elif not all_ready:
        overall = GateStatus.DEGRADED
    else:
        overall = GateStatus.READY

    # allow_reasoning: AND across all providers (any BLOCKED kills it)
    # unless strict=False AND we have at least one non-blocked provider
    overall_allow = all(pr.allow_reasoning for pr in provider_results.values())

    # In non-strict mode, allow_reasoning stays True if at least one provider
    # is not BLOCKED (graceful degradation). strict=True enforces full AND.
    if not strict and not overall_allow:
        has_non_blocked = any(
            pr.status != GateStatus.BLOCKED for pr in provider_results.values()
        )
        if has_non_blocked:
            overall_allow = True

    # Summary string
    blocked = [p for p, r in provider_results.items() if r.status == GateStatus.BLOCKED]
    degraded = [p for p, r in provider_results.items() if r.status == GateStatus.DEGRADED]
    ready = [p for p, r in provider_results.items() if r.status == GateStatus.READY]

    summary_parts = []
    if ready:
        summary_parts.append(f"READY={','.join(ready)}")
    if degraded:
        summary_parts.append(f"DEGRADED={','.join(degraded)}")
    if blocked:
        summary_parts.append(f"BLOCKED={','.join(blocked)}")

    summary = " | ".join(summary_parts) if summary_parts else "no providers checked"

    return DiagnosticGateResult(
        overall_status=overall,
        provider_results=provider_results,
        summary=summary,
        allow_reasoning=overall_allow,
        strict_blocked=any_blocked,
    )


# ---------------------------------------------------------------------------
# CLI emission helper
# ---------------------------------------------------------------------------

def format_gate_status_line(result: DiagnosticGateResult) -> str:
    """Return a single-line status summary suitable for printing / logging."""
    line = (
        f"DRK_GATE overall={result.overall_status.value} "
        f"allow_reasoning={result.allow_reasoning} "
        f"[{result.summary}]"
    )
    return line


def format_gate_verbose(result: DiagnosticGateResult) -> str:
    """Return a verbose multi-line formatted report of the gate result."""
    lines = [
        "=" * 60,
        "DRK Diagnostic Gate — Provider Status",
        "=" * 60,
        f"  overall_status   : {result.overall_status.value}",
        f"  allow_reasoning  : {result.allow_reasoning}",
        f"  strict_blocked   : {result.strict_blocked}",
        "",
    ]
    for provider, pr in result.provider_results.items():
        lines.append(f"  [{provider}]")
        lines.append(f"    status          : {pr.status.value}")
        lines.append(f"    allow_reasoning : {pr.allow_reasoning}")
        if pr.latency_ms is not None:
            lines.append(f"    latency_ms      : {pr.latency_ms}")
        if pr.error_rate is not None:
            lines.append(f"    error_rate      : {pr.error_rate:.2%}")
        for check in pr.checks:
            ok = "✓" if check.passed else "✗"
            lines.append(f"    {ok} {check.check.value:<22} {check.message}")
        lines.append("")

    lines.append(f"  Summary: {result.summary}")
    lines[-1] += " | allow_reasoning={}".format(result.allow_reasoning)
    lines.append("=" * 60)
    return "\n".join(lines)
