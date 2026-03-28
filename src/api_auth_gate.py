"""
api_auth_gate — Lightweight API authentication and governance gate.

Provides:
  - ORTUS_API_KEY header validation
  - Role-scope checks: operator (full), reviewer (read + review only)
  - Strict-mode enforcement: reasoning endpoints require a passing
    model diagnostic gate check before they are callable

Integration:
    from api_auth_gate import (
        AuthContext,
        require_api_key,
        require_role,
        require_diagnostic_gate,
        ApiAuthGate,
    )

    gate = ApiAuthGate(strict=True)
    ctx = gate.authenticate(request)          # raises on auth failure
    gate.require_role(ctx, "operator")        # raises on forbidden
    gate.require_diagnostic_gate(ctx)        # raises if strict + gate blocked

Run tests:
    PYTHONPATH=src pytest tests/test_api_auth_gate.py -v
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Env / config
# ---------------------------------------------------------------------------

ORTUS_API_KEY = os.environ.get("ORTUS_API_KEY", "")

# Comma-separated list of valid operator keys: key->operator, key->reviewer
# Format: "key1:operator,key2:reviewer"
ORTUS_API_KEY_ROLES = os.environ.get(
    "ORTUS_API_KEY_ROLES",
    "ortus-operator-key-001:operator,ortus-reviewer-key-001:reviewer",
)


def _parse_key_roles(raw: str) -> dict[str, str]:
    """Parse ORTUS_API_KEY_ROLES into {key: role} dict."""
    mapping: dict[str, str] = {}
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        if ":" not in entry:
            mapping[entry] = "reviewer"
        else:
            key, role = entry.split(":", 1)
            mapping[key.strip()] = role.strip()
    return mapping


_KEY_ROLE_MAP = _parse_key_roles(ORTUS_API_KEY_ROLES)


# ---------------------------------------------------------------------------
# Role enum
# ---------------------------------------------------------------------------

class Role(Enum):
    """Role scope for API access."""
    OPERATOR = "operator"   # full access: reasoning + admin
    REVIEWER = "reviewer"   # read + review; cannot call reasoning endpoints in strict mode


# ---------------------------------------------------------------------------
# Auth context
# ---------------------------------------------------------------------------

@dataclass
class AuthContext:
    """
    Authenticated caller context — attached to each request after auth.

    Fields
    ------
    api_key   : str   — the API key used (masked in logs)
    role      : Role  — resolved role scope
    scopes    : list[str] — resolved scopes derived from role
    strict    : bool  — whether strict mode diagnostic gate is enforced
    diagnostic_gate_passed : bool — whether the diagnostic gate has been confirmed
                                      for the current session (set by require_diagnostic_gate)
    """
    api_key: str = ""
    role: Role = Role.REVIEWER
    scopes: list[str] = field(default_factory=list)
    strict: bool = False
    diagnostic_gate_passed: bool = False

    @property
    def is_operator(self) -> bool:
        return self.role == Role.OPERATOR

    @property
    def is_reviewer(self) -> bool:
        return self.role == Role.REVIEWER

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class ApiAuthError(Exception):
    """Raised when authentication fails (401)."""
    pass


class ApiForbiddenError(Exception):
    """Raised when the authenticated caller lacks required role/scope (403)."""
    pass


class DiagnosticGateBlockedError(Exception):
    """Raised when the diagnostic gate blocks reasoning endpoints (403)."""
    pass


# ---------------------------------------------------------------------------
# ApiAuthGate
# ---------------------------------------------------------------------------

class ApiAuthGate:
    """
    API authentication and governance gate.

    Parameters
    ----------
    strict           : bool
        If True, reasoning endpoints require a passing diagnostic gate.
        If False, diagnostic gate is advisory only (warn but allow).
    default_role     : Role
        Role to assign when ORTUS_API_KEY matches but no role is configured.
    diagnostic_gate_fn : callable | None
        Callable that returns DiagnosticGateResult (from model_diagnostic_gate).
        If None, the module-level run_diagnostic_gate is used.
    """

    def __init__(
        self,
        strict: bool = False,
        default_role: Role = Role.REVIEWER,
        diagnostic_gate_fn=None,
    ):
        self.strict = strict
        self.default_role = default_role
        self._diagnostic_gate_fn = diagnostic_gate_fn

    # ------------------------------------------------------------------
    # Core authentication
    # ------------------------------------------------------------------

    def authenticate(
        self,
        api_key: str | None,
        *,
        strict: bool | None = None,
    ) -> AuthContext:
        """
        Authenticate an incoming request by its API key.

        Parameters
        ----------
        api_key : str | None
            The ORTUS_API_KEY header value (may be None → anonymous).
        strict  : bool | None
            Override self.strict for this request. None → use self.strict.

        Returns
        -------
        AuthContext

        Raises
        ------
        ApiAuthError
            When the API key is present but invalid.
        """
        use_strict = strict if strict is not None else self.strict

        if not api_key:
            raise ApiAuthError("Missing ORTUS_API_KEY header")

        if api_key not in _KEY_ROLE_MAP:
            raise ApiAuthError("Invalid ORTUS_API_KEY")

        role_name = _KEY_ROLE_MAP[api_key]
        try:
            role = Role(role_name)
        except ValueError:
            role = self.default_role

        scopes = self._scopes_for_role(role)

        return AuthContext(
            api_key=self._mask_key(api_key),
            role=role,
            scopes=scopes,
            strict=use_strict,
            diagnostic_gate_passed=False,
        )

    def authenticate_optional(
        self,
        api_key: str | None,
        *,
        strict: bool | None = None,
    ) -> AuthContext | None:
        """
        Like authenticate, but returns None instead of raising ApiAuthError
        when no API key is provided (anonymous/guest access).
        """
        if not api_key:
            return None
        return self.authenticate(api_key, strict=strict)

    # ------------------------------------------------------------------
    # Role / scope enforcement
    # ------------------------------------------------------------------

    def require_role(self, ctx: AuthContext, role: Role | str) -> None:
        """
        Verify the caller has at least the specified role.

        Parameters
        ----------
        ctx  : AuthContext — authenticated caller context
        role : Role | str  — minimum required role ("operator" or Role.OPERATOR,
                             "reviewer" or Role.REVIEWER)

        Raises
        ------
        ApiForbiddenError
            When the caller's role is lower privilege than required.
        """
        if isinstance(role, str):
            role = Role(role)

        role_hierarchy = {Role.REVIEWER: 0, Role.OPERATOR: 1}

        required_level = role_hierarchy.get(role, 0)
        caller_level = role_hierarchy.get(ctx.role, 0)

        if caller_level < required_level:
            raise ApiForbiddenError(
                f"Role '{ctx.role.value}' is insufficient. "
                f"Required: '{role.value}' or higher."
            )

    def require_scope(self, ctx: AuthContext, scope: str) -> None:
        """
        Verify the caller holds a specific scope.

        Raises
        ------
        ApiForbiddenError
            When the caller does not hold the required scope.
        """
        if scope not in ctx.scopes:
            raise ApiForbiddenError(
                f"Scope '{scope}' is required. "
                f"Caller has: {ctx.scopes}"
            )

    # ------------------------------------------------------------------
    # Diagnostic gate enforcement
    # ------------------------------------------------------------------

    def require_diagnostic_gate(self, ctx: AuthContext) -> None:
        """
        Verify the model diagnostic gate allows reasoning endpoints.

        In strict mode: raises DiagnosticGateBlockedError if the gate
        overall status is BLOCKED or allow_reasoning is False.

        In non-strict mode: records whether the gate passed but does not block.

        Parameters
        ----------
        ctx : AuthContext

        Raises
        ------
        DiagnosticGateBlockedError
            When strict=True and the diagnostic gate is blocking.
        """
        if ctx.diagnostic_gate_passed:
            return  # already confirmed this session

        gate_result = self._run_diagnostic_gate()

        if ctx.strict:
            if not gate_result.allow_reasoning or gate_result.overall_status.value == "BLOCKED":
                raise DiagnosticGateBlockedError(
                    f"Diagnostic gate blocked: {gate_result.summary} "
                    f"(allow_reasoning={gate_result.allow_reasoning})"
                )

        ctx.diagnostic_gate_passed = gate_result.allow_reasoning

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _scopes_for_role(self, role: Role) -> list[str]:
        base = ["read"]
        if role == Role.OPERATOR:
            return base + ["reason", "admin", "review"]
        if role == Role.REVIEWER:
            return base + ["review"]
        return base

    def _mask_key(self, key: str) -> str:
        if len(key) <= 8:
            return "***"
        return key[:4] + "***" + key[-4:]

    def _run_diagnostic_gate(self):
        if self._diagnostic_gate_fn is not None:
            return self._diagnostic_gate_fn()
        # Lazy import to avoid circular dependency
        from model_diagnostic_gate import run_diagnostic_gate
        return run_diagnostic_gate(providers=["mock", "local"])


# ---------------------------------------------------------------------------
# Decorator helpers (FastAPI / framework agnostic)
# ---------------------------------------------------------------------------

def require_api_key(
    gate: ApiAuthGate,
    required_role: Role | str | None = None,
    require_gate: bool = True,
):
    """
    Decorator factory for endpoint-level auth enforcement.

    Usage (FastAPI):
        gate = ApiAuthGate(strict=True)

        @app.get("/reason")
        @require_api_key(gate, required_role="operator")
        def reason_endpoint(ctx: AuthContext, ...):
            ...

    Parameters
    ----------
    gate          : ApiAuthGate
    required_role : Role | str | None — if set, require this minimum role
    require_gate  : bool              — if True (default), enforce diagnostic gate in strict mode
    """
    def decorator(fn):
        fn._ortus_auth_required = True          # type: ignore[attr-defined]
        fn._ortus_gate = gate                    # type: ignore[attr-defined]
        fn._ortus_required_role = required_role  # type: ignore[attr-defined]
        fn._ortus_require_gate = require_gate    # type: ignore[attr-defined]
        return fn
    return decorator


# ---------------------------------------------------------------------------
# FastAPI dependency helpers
# ---------------------------------------------------------------------------

def get_auth_context(
    request,
    gate: ApiAuthGate,
    required_role: Role | str | None = None,
    require_gate: bool = True,
) -> AuthContext:
    """
    FastAPI Depends() helper — extracts ORTUS_API_KEY, authenticates,
    enforces role, and optionally enforces diagnostic gate.

    Usage:
        from fastapi import Depends

        @app.get("/reason", dependencies=[Depends(get_auth_context)])
        def reason_endpoint(ctx: AuthContext = Depends(get_auth_context_wrapper)):
            ...

    Note: Callers must use the wrapper below (get_auth_context_wrapper) to
    pass the gate as a default, because FastAPI Depends() calls must be
    parameterless functions.
    """
    api_key = request.headers.get("ORTUS_API_KEY")
    ctx = gate.authenticate(api_key)

    if required_role is not None:
        gate.require_role(ctx, required_role)

    if require_gate:
        gate.require_diagnostic_gate(ctx)

    return ctx


def get_auth_context_wrapper(
    request,
    gate: ApiAuthGate,
    required_role: Role | str | None = None,
    require_gate: bool = True,
) -> AuthContext:
    """Wrapper so FastAPI can inject gate as a default parameter."""
    return get_auth_context(request, gate, required_role, require_gate)
