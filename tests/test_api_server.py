"""
Tests for api_server.

Run with:
    PYTHONPATH=src pytest tests/test_api_server.py -v
"""

from __future__ import annotations

import pytest

# ---------------------------------------------------------------------------
# FastAPI required
# ---------------------------------------------------------------------------

try:
    from fastapi.testclient import TestClient
    from src.api_server import create_app
    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False
    pytestmark = pytest.mark.skip(reason="FastAPI not installed")


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_OPERATOR_KEY = "ortus-operator-key-001"
_REVIEWER_KEY = "ortus-reviewer-key-001"
_INVALID_KEY = "invalid-key-99999"


class MockDiagnosticGateResult:
    def __init__(
        self,
        allow_reasoning: bool = True,
        overall_status: str = "READY",
        summary: str = "mock=READY",
        strict_blocked: bool = False,
    ):
        self.allow_reasoning = allow_reasoning
        self.overall_status = type("S", (), {"value": overall_status})()
        self.summary = summary
        self.strict_blocked = strict_blocked


# ---------------------------------------------------------------------------
# App fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def app_blocking():
    """App with strict=True and a blocked diagnostic gate."""
    app = create_app(strict=True)
    # Override the gate on the app state
    from src.api_auth_gate import ApiAuthGate
    app.state.gate._diagnostic_gate_fn = lambda: MockDiagnosticGateResult(
        allow_reasoning=False,
        overall_status="BLOCKED",
        summary="mock=BLOCKED",
    )
    return app


@pytest.fixture
def app_pass():
    """App with strict=True but a passing diagnostic gate."""
    app = create_app(strict=True)
    app.state.gate._diagnostic_gate_fn = lambda: MockDiagnosticGateResult(
        allow_reasoning=True,
        overall_status="READY",
        summary="mock=READY",
    )
    return app


@pytest.fixture
def app_nonstrict():
    """App with strict=False (non-strict, advisory gate)."""
    app = create_app(strict=False)
    app.state.gate._diagnostic_gate_fn = lambda: MockDiagnosticGateResult(
        allow_reasoning=False,
        overall_status="BLOCKED",
        summary="mock=BLOCKED",
    )
    return app


def _headers(api_key: str) -> dict:
    return {"ORTUS_API_KEY": api_key}


# ---------------------------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------------------------

class TestHealthEndpoint:
    def test_health_no_auth(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["service"] == "ortus-api"

    def test_health_strict_flag(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/health")
        assert resp.json()["strict"] is True


# ---------------------------------------------------------------------------
# Gate status endpoint (no auth)
# ---------------------------------------------------------------------------

class TestGateStatusEndpoint:
    def test_gate_status_no_auth(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/gate/status")
        assert resp.status_code == 200
        data = resp.json()
        assert "overall_status" in data
        assert "allow_reasoning" in data
        assert "summary" in data

    def test_gate_status_contains_strict_blocked(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/gate/status")
        assert "strict_blocked" in resp.json()


# ---------------------------------------------------------------------------
# Gate status auth endpoint
# ---------------------------------------------------------------------------

class TestGateStatusAuthEndpoint:
    def test_gate_status_auth_requires_auth(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/gate/status/auth")
        assert resp.status_code == 401
        assert resp.json()["error"] == "unauthorized"

    def test_gate_status_auth_operator_passes(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/gate/status/auth", headers=_headers(_OPERATOR_KEY))
        assert resp.status_code == 200
        data = resp.json()
        assert data["caller_role"] == "operator"
        assert data["caller_strict"] is True

    def test_gate_status_auth_reviewer_passes(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/gate/status/auth", headers=_headers(_REVIEWER_KEY))
        assert resp.status_code == 200
        data = resp.json()
        assert data["caller_role"] == "reviewer"

    def test_gate_status_auth_invalid_key(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/gate/status/auth", headers=_headers(_INVALID_KEY))
        assert resp.status_code == 401

    def test_gate_status_auth_blocked_for_caller_when_strict(self, app_blocking):
        """
        When strict=True and gate is blocked, /gate/status/auth returns 200
        with blocked_for_caller=True (status probe, not enforcement).
        The enforcement happens at /reason and /review, not here.
        """
        client = TestClient(app_blocking, raise_server_exceptions=False)
        resp = client.get("/gate/status/auth", headers=_headers(_OPERATOR_KEY))
        assert resp.status_code == 200
        data = resp.json()
        assert data["caller_strict"] is True
        assert data["blocked_for_caller"] is True
        assert data["overall_status"] == "BLOCKED"


# ---------------------------------------------------------------------------
# Scopes endpoint
# ---------------------------------------------------------------------------

class TestScopesEndpoint:
    def test_scopes_requires_auth(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/scopes")
        assert resp.status_code == 401

    def test_scopes_operator(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/scopes", headers=_headers(_OPERATOR_KEY))
        assert resp.status_code == 200
        data = resp.json()
        assert data["role"] == "operator"
        assert "reason" in data["scopes"]
        assert "admin" in data["scopes"]
        assert data["is_operator"] is True
        assert data["is_reviewer"] is False

    def test_scopes_reviewer(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/scopes", headers=_headers(_REVIEWER_KEY))
        assert resp.status_code == 200
        data = resp.json()
        assert data["role"] == "reviewer"
        assert "review" in data["scopes"]
        assert "reason" not in data["scopes"]
        assert data["is_reviewer"] is True


# ---------------------------------------------------------------------------
# /reason endpoint
# ---------------------------------------------------------------------------

class TestReasonEndpoint:
    def test_reason_requires_auth(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post("/reason", json={})
        assert resp.status_code == 401

    def test_reason_requires_operator(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/reason",
            headers=_headers(_REVIEWER_KEY),
            json={"prompt": "hello"},
        )
        assert resp.status_code == 403
        assert resp.json()["error"] == "forbidden"

    def test_reason_operator_blocked_by_gate(self, app_blocking):
        """Strict mode + blocked gate = 403 on /reason."""
        client = TestClient(app_blocking, raise_server_exceptions=False)
        resp = client.post(
            "/reason",
            headers=_headers(_OPERATOR_KEY),
            json={"prompt": "hello"},
        )
        assert resp.status_code == 403
        assert resp.json()["error"] == "diagnostic_gate_blocked"

    def test_reason_operator_allowed(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/reason",
            headers=_headers(_OPERATOR_KEY),
            json={"prompt": "test"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["endpoint"] == "reason"
        assert data["authenticated_as"] == "operator"
        assert data["diagnostic_gate_passed"] is True

    def test_reason_operator_nonstrict_with_blocked_gate(self, app_nonstrict):
        """Non-strict: blocked gate still allows /reason."""
        client = TestClient(app_nonstrict, raise_server_exceptions=False)
        resp = client.post(
            "/reason",
            headers=_headers(_OPERATOR_KEY),
            json={"prompt": "test"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["endpoint"] == "reason"

    def test_reason_invalid_key(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/reason",
            headers=_headers(_INVALID_KEY),
            json={},
        )
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# /review endpoint
# ---------------------------------------------------------------------------

class TestReviewEndpoint:
    def test_review_requires_auth(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post("/review", json={})
        assert resp.status_code == 401

    def test_review_operator_allowed(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/review",
            headers=_headers(_OPERATOR_KEY),
            json={"artifact": {"data": "test"}},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["endpoint"] == "review"
        assert data["authenticated_as"] == "operator"
        assert data["diagnostic_gate_passed"] is True

    def test_review_reviewer_allowed(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/review",
            headers=_headers(_REVIEWER_KEY),
            json={"artifact": {"data": "test"}},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated_as"] == "reviewer"

    def test_review_reviewer_blocked_by_gate_strict(self, app_blocking):
        client = TestClient(app_blocking, raise_server_exceptions=False)
        resp = client.post(
            "/review",
            headers=_headers(_REVIEWER_KEY),
            json={"artifact": {}},
        )
        assert resp.status_code == 403
        assert resp.json()["error"] == "diagnostic_gate_blocked"

    def test_review_reviewer_nonstrict(self, app_nonstrict):
        client = TestClient(app_nonstrict, raise_server_exceptions=False)
        resp = client.post(
            "/review",
            headers=_headers(_REVIEWER_KEY),
            json={"artifact": {}},
        )
        assert resp.status_code == 200

    def test_review_invalid_key(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/review",
            headers=_headers(_INVALID_KEY),
            json={"artifact": {}},
        )
        assert resp.status_code == 401

    def test_review_payload_parses_artifact_keys(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/review",
            headers=_headers(_OPERATOR_KEY),
            json={"artifact": {"id": "a1", "status": "pending"}, "policy_context": {}},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "id" in data["artifact_keys"]
        assert "status" in data["artifact_keys"]
        assert data["policy_context_supplied"] is True


# ---------------------------------------------------------------------------
# Root endpoint
# ---------------------------------------------------------------------------

class TestRootEndpoint:
    def test_root(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.get("/")
        assert resp.status_code == 200
        data = resp.json()
        assert data["service"] == "ortus-api"
        assert data["version"] == "1.0.0"
