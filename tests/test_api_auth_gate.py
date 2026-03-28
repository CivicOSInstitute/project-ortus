"""
Tests for api_auth_gate.

Run with:
    PYTHONPATH=src pytest tests/test_api_auth_gate.py -v
"""

from __future__ import annotations

import os
import pytest

from api_auth_gate import (
    ApiAuthGate,
    AuthContext,
    ApiAuthError,
    ApiForbiddenError,
    DiagnosticGateBlockedError,
    Role,
    _parse_key_roles,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Pre-defined test keys (mirroring the defaults in api_auth_gate)
_OPERATOR_KEY = "ortus-operator-key-001"
_REVIEWER_KEY = "ortus-reviewer-key-001"
_INVALID_KEY = "invalid-key-99999"


class MockDiagnosticGateResult:
    """Minimal stand-in for model_diagnostic_gate.DiagnosticGateResult."""
    def __init__(
        self,
        *,
        allow_reasoning: bool = True,
        overall_status: str = "READY",
        summary: str = "mock=READY",
        strict_blocked: bool = False,
    ):
        self.allow_reasoning = allow_reasoning
        self.overall_status = type("Status", (), {"value": overall_status})()
        self.summary = summary
        self.strict_blocked = strict_blocked


class TestParseKeyRoles:
    """Unit tests for _parse_key_roles helper."""

    def test_single_entry_with_role(self):
        m = _parse_key_roles("key1:operator")
        assert m == {"key1": "operator"}

    def test_multiple_entries(self):
        m = _parse_key_roles("k1:operator,k2:reviewer,k3:operator")
        assert m["k1"] == "operator"
        assert m["k2"] == "reviewer"
        assert m["k3"] == "operator"

    def test_key_without_role_defaults_to_reviewer(self):
        m = _parse_key_roles("keyonly")
        assert m == {"keyonly": "reviewer"}

    def test_empty_string_returns_empty_dict(self):
        assert _parse_key_roles("") == {}
        assert _parse_key_roles("  ,  , ") == {}

    def test_whitespace_stripped(self):
        m = _parse_key_roles("  key1 : operator , key2 : reviewer  ")
        assert m["key1"] == "operator"
        assert m["key2"] == "reviewer"


class TestRole:
    def test_role_values(self):
        assert Role.OPERATOR.value == "operator"
        assert Role.REVIEWER.value == "reviewer"

    def test_role_enum_count(self):
        assert len(Role) == 2


class TestAuthContext:
    def test_default_context(self):
        ctx = AuthContext()
        assert ctx.role == Role.REVIEWER
        assert ctx.is_reviewer is True
        assert ctx.is_operator is False
        assert ctx.diagnostic_gate_passed is False

    def test_operator_context(self):
        ctx = AuthContext(api_key="test***test", role=Role.OPERATOR)
        assert ctx.is_operator is True
        assert ctx.is_reviewer is False

    def test_has_scope_operator(self):
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason", "admin", "review"])
        assert ctx.has_scope("reason") is True
        assert ctx.has_scope("admin") is True
        assert ctx.has_scope("read") is True
        assert ctx.has_scope("delete") is False

    def test_has_scope_reviewer(self):
        ctx = AuthContext(role=Role.REVIEWER, scopes=["read", "review"])
        assert ctx.has_scope("review") is True
        assert ctx.has_scope("reason") is False

    def test_mask_key(self):
        gate = ApiAuthGate()
        assert gate._mask_key("12345678") == "***"
        assert gate._mask_key("1234567890") == "1234***7890"
        assert gate._mask_key("abcd") == "***"


# ---------------------------------------------------------------------------
# Authentication tests
# ---------------------------------------------------------------------------

class TestAuthenticate:
    def test_missing_api_key_raises(self):
        gate = ApiAuthGate()
        with pytest.raises(ApiAuthError, match="Missing"):
            gate.authenticate(None)
        with pytest.raises(ApiAuthError, match="Missing"):
            gate.authenticate("")

    def test_invalid_api_key_raises(self):
        gate = ApiAuthGate()
        with pytest.raises(ApiAuthError, match="Invalid"):
            gate.authenticate("not-a-valid-key")

    def test_valid_operator_key(self):
        gate = ApiAuthGate()
        ctx = gate.authenticate(_OPERATOR_KEY)
        assert ctx.role == Role.OPERATOR
        assert ctx.is_operator is True
        assert "reason" in ctx.scopes
        assert "admin" in ctx.scopes

    def test_valid_reviewer_key(self):
        gate = ApiAuthGate()
        ctx = gate.authenticate(_REVIEWER_KEY)
        assert ctx.role == Role.REVIEWER
        assert ctx.is_reviewer is True
        assert "review" in ctx.scopes
        assert "reason" not in ctx.scopes

    def test_strict_mode_carried_through(self):
        gate = ApiAuthGate(strict=True)
        ctx = gate.authenticate(_OPERATOR_KEY)
        assert ctx.strict is True
        assert ctx.diagnostic_gate_passed is False

    def test_strict_override_per_request(self):
        gate = ApiAuthGate(strict=False)
        ctx = gate.authenticate(_OPERATOR_KEY, strict=True)
        assert ctx.strict is True

    def test_authenticate_optional_returns_none_for_no_key(self):
        gate = ApiAuthGate()
        ctx = gate.authenticate_optional(None)
        assert ctx is None
        ctx = gate.authenticate_optional("")
        assert ctx is None

    def test_authenticate_optional_raises_on_invalid_key(self):
        gate = ApiAuthGate()
        with pytest.raises(ApiAuthError):
            gate.authenticate_optional("bad-key")


# ---------------------------------------------------------------------------
# Role/scope enforcement tests
# ---------------------------------------------------------------------------

class TestRequireRole:
    def test_operator_passes_operator_role_check(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason"])
        gate.require_role(ctx, Role.OPERATOR)  # no raise

    def test_reviewer_fails_operator_role_check(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.REVIEWER, scopes=["read", "review"])
        with pytest.raises(ApiForbiddenError, match="insufficient"):
            gate.require_role(ctx, Role.OPERATOR)

    def test_reviewer_passes_reviewer_role_check(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.REVIEWER, scopes=["read", "review"])
        gate.require_role(ctx, Role.REVIEWER)  # no raise

    def test_operator_string_role(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason"])
        gate.require_role(ctx, "operator")  # no raise

    def test_reviewer_string_role(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.REVIEWER, scopes=["read", "review"])
        gate.require_role(ctx, "reviewer")  # no raise

    def test_operator_string_role_fails_for_reviewer(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.REVIEWER, scopes=["read", "review"])
        with pytest.raises(ApiForbiddenError):
            gate.require_role(ctx, "operator")


class TestRequireScope:
    def test_has_scope_passes(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason"])
        gate.require_scope(ctx, "reason")  # no raise

    def test_missing_scope_raises(self):
        gate = ApiAuthGate()
        ctx = AuthContext(role=Role.REVIEWER, scopes=["read"])
        with pytest.raises(ApiForbiddenError, match="Scope 'reason' is required"):
            gate.require_scope(ctx, "reason")


# ---------------------------------------------------------------------------
# Diagnostic gate enforcement tests
# ---------------------------------------------------------------------------

class TestRequireDiagnosticGate:
    def test_non_strict_does_not_raise(self):
        gate = ApiAuthGate(strict=False)
        mock_result = MockDiagnosticGateResult(
            allow_reasoning=True,
            overall_status="READY",
        )
        gate._diagnostic_gate_fn = lambda: mock_result
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason"], strict=False)
        gate.require_diagnostic_gate(ctx)  # no raise
        assert ctx.diagnostic_gate_passed is True

    def test_strict_allows_when_gate_passed(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(
            allow_reasoning=True,
            overall_status="READY",
        )
        gate._diagnostic_gate_fn = lambda: mock_result
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason"], strict=True)
        gate.require_diagnostic_gate(ctx)  # no raise
        assert ctx.diagnostic_gate_passed is True

    def test_strict_blocks_when_gate_degraded(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(
            allow_reasoning=False,
            overall_status="DEGRADED",
            summary="mock=DEGRADED",
        )
        gate._diagnostic_gate_fn = lambda: mock_result
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason"], strict=True)
        with pytest.raises(DiagnosticGateBlockedError, match="Diagnostic gate blocked"):
            gate.require_diagnostic_gate(ctx)

    def test_strict_blocks_when_gate_blocked(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(
            allow_reasoning=False,
            overall_status="BLOCKED",
            summary="mock=BLOCKED",
        )
        gate._diagnostic_gate_fn = lambda: mock_result
        ctx = AuthContext(role=Role.OPERATOR, scopes=["read", "reason"], strict=True)
        with pytest.raises(DiagnosticGateBlockedError):
            gate.require_diagnostic_gate(ctx)

    def test_already_passed_skips_check(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(
            allow_reasoning=False,
            overall_status="BLOCKED",
        )
        gate._diagnostic_gate_fn = lambda: mock_result
        ctx = AuthContext(
            role=Role.OPERATOR,
            scopes=["read", "reason"],
            strict=True,
            diagnostic_gate_passed=True,  # already confirmed
        )
        # Should not raise even though mock gate is blocked
        gate.require_diagnostic_gate(ctx)


# ---------------------------------------------------------------------------
# End-to-end gate integration tests
# ---------------------------------------------------------------------------

class TestApiAuthGateIntegration:
    """
    Full auth pipeline tests: authenticate → require_role → require_diagnostic_gate.
    These mirror the call sequence used in api_server.py endpoints.
    """

    def test_operator_full_pipeline_non_strict(self):
        gate = ApiAuthGate(strict=False)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        ctx = gate.authenticate(_OPERATOR_KEY)
        gate.require_role(ctx, "operator")
        gate.require_diagnostic_gate(ctx)

        assert ctx.is_operator
        assert ctx.diagnostic_gate_passed is True

    def test_operator_full_pipeline_strict(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        ctx = gate.authenticate(_OPERATOR_KEY)
        gate.require_role(ctx, "operator")
        gate.require_diagnostic_gate(ctx)

        assert ctx.is_operator
        assert ctx.strict is True
        assert ctx.diagnostic_gate_passed is True

    def test_reviewer_blocked_from_reasoning_strict(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        ctx = gate.authenticate(_REVIEWER_KEY)
        # Reviewer cannot access reason endpoint (requires operator)
        with pytest.raises(ApiForbiddenError):
            gate.require_role(ctx, "operator")

    def test_reviewer_can_access_review_endpoint(self):
        gate = ApiAuthGate(strict=False)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        ctx = gate.authenticate(_REVIEWER_KEY)
        gate.require_role(ctx, "reviewer")      # reviewer can access review
        gate.require_diagnostic_gate(ctx)

        assert ctx.is_reviewer
        assert ctx.diagnostic_gate_passed is True

    def test_anonymous_request_raises_auth_error(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        with pytest.raises(ApiAuthError):
            gate.authenticate(None)

    def test_invalid_key_raises_auth_error(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        with pytest.raises(ApiAuthError):
            gate.authenticate(_INVALID_KEY)

    def test_reasoning_blocked_when_strict_gate_fails(self):
        gate = ApiAuthGate(strict=True)
        mock_result = MockDiagnosticGateResult(
            allow_reasoning=False,
            overall_status="BLOCKED",
            summary="openai=BLOCKED,anthropic=BLOCKED",
        )
        gate._diagnostic_gate_fn = lambda: mock_result

        ctx = gate.authenticate(_OPERATOR_KEY)
        gate.require_role(ctx, "operator")
        with pytest.raises(DiagnosticGateBlockedError):
            gate.require_diagnostic_gate(ctx)

    def test_reasoning_allowed_when_nonstrict_gate_fails(self):
        """Non-strict: gate failures are logged/warned but do not block."""
        gate = ApiAuthGate(strict=False)
        mock_result = MockDiagnosticGateResult(
            allow_reasoning=False,
            overall_status="BLOCKED",
            summary="openai=BLOCKED",
        )
        gate._diagnostic_gate_fn = lambda: mock_result

        ctx = gate.authenticate(_OPERATOR_KEY)
        gate.require_role(ctx, "operator")
        gate.require_diagnostic_gate(ctx)  # no raise
        assert ctx.diagnostic_gate_passed is False  # recorded as not passed


# ---------------------------------------------------------------------------
# FastAPI dependency helper tests
# ---------------------------------------------------------------------------

class TestGetAuthContext:
    def test_get_ctx_extracts_header(self):
        gate = ApiAuthGate(strict=False)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        from api_auth_gate import get_auth_context

        class DummyRequest:
            def __init__(self, headers: dict):
                self.headers = headers

        req = DummyRequest(headers={"ORTUS_API_KEY": _OPERATOR_KEY})
        ctx = get_auth_context(req, gate, required_role="operator", require_gate=True)

        assert ctx.role == Role.OPERATOR
        assert ctx.diagnostic_gate_passed is True

    def test_get_ctx_requires_role(self):
        gate = ApiAuthGate(strict=False)
        mock_result = MockDiagnosticGateResult(allow_reasoning=True, overall_status="READY")
        gate._diagnostic_gate_fn = lambda: mock_result

        from api_auth_gate import get_auth_context

        class DummyRequest:
            def __init__(self, headers: dict):
                self.headers = headers

        req = DummyRequest(headers={"ORTUS_API_KEY": _REVIEWER_KEY})
        with pytest.raises(ApiForbiddenError):
            get_auth_context(req, gate, required_role="operator", require_gate=False)

    def test_get_ctx_skips_gate_when_require_gate_false(self):
        gate = ApiAuthGate(strict=True)
        # Intentionally broken gate fn
        gate._diagnostic_gate_fn = lambda: (_ for _ in ()).throw(
            RuntimeError("gate should not be called")
        )

        from api_auth_gate import get_auth_context

        class DummyRequest:
            def __init__(self, headers: dict):
                self.headers = headers

        req = DummyRequest(headers={"ORTUS_API_KEY": _OPERATOR_KEY})
        ctx = get_auth_context(req, gate, required_role="operator", require_gate=False)

        assert ctx.role == Role.OPERATOR
        assert ctx.diagnostic_gate_passed is False
