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


# ---------------------------------------------------------------------------
# /test-console/ingest-compile endpoint
# ---------------------------------------------------------------------------

_SAMPLE_LEGAL_TEXT = """
§ 1981. Equal rights under the law.

(a) Statement of equal rights. All persons within the jurisdiction of the United States
shall be subject to the same legal protections and shall not be discriminated against on
the basis of race, color, or national origin. Data shall be retained for a minimum of
seven years. Upon expiration of the retention period, data must be securely deleted.
"""

_INGEST_COMPILE_PAYLOAD = {
    "raw_text": _SAMPLE_LEGAL_TEXT,
    "source_id": "usc-1981-test",
    "title": "Civil Rights Act of 1871 — 42 U.S.C. § 1981",
    "type": "statute",
    "country": "US",
    "region": "federal",
}


class TestIngestCompileEndpoint:
    """Tests for POST /test-console/ingest-compile."""

    def test_requires_auth(self, app_pass):
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post("/test-console/ingest-compile", json=_INGEST_COMPILE_PAYLOAD)
        assert resp.status_code == 401
        assert resp.json()["error"] == "unauthorized"

    def test_requires_operator_role(self, app_pass):
        """Reviewer key must be rejected."""
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_REVIEWER_KEY),
            json=_INGEST_COMPILE_PAYLOAD,
        )
        assert resp.status_code == 403
        assert resp.json()["error"] == "forbidden"

    def test_operator_success(self, app_pass):
        """Full pipeline: normalize → compile → return normalized_source + compiled_rules."""
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=_INGEST_COMPILE_PAYLOAD,
        )
        assert resp.status_code == 200
        data = resp.json()

        # Top-level structure
        assert "request_id" in data
        assert "normalized_source" in data
        assert "compiled_rules" in data
        assert "conversion_summary" in data

        # Normalized source fields
        ns = data["normalized_source"]
        assert ns["source_id"] == "usc-1981-test"
        assert ns["source_title"] == "Civil Rights Act of 1871 — 42 U.S.C. § 1981"
        assert ns["source_type"] == "statute"
        assert ns["jurisdiction"]["country"] == "US"
        assert ns["jurisdiction"]["region"] == "federal"
        assert "sections" in ns
        assert "raw_digest" in ns
        assert "normalizer_version" in ns

        # Compiled rules
        rules = data["compiled_rules"]
        assert isinstance(rules, list)
        assert len(rules) >= 1
        for rule in rules:
            assert "rule_id" in rule
            assert "rule_type" in rule
            assert "effect" in rule
            assert "provenance" in rule
            assert rule["provenance"]["source_id"] == "usc-1981-test"

        # Conversion summary
        summary = data["conversion_summary"]
        assert summary["source_id"] == "usc-1981-test"
        assert summary["rules_compiled"] == len(rules)
        assert isinstance(summary["effect_counts"], dict)
        assert isinstance(summary["rule_type_counts"], dict)
        assert "sections_ingested" in summary

    def test_missing_source_id(self, app_pass):
        """Missing source_id → 400 MISSING_REQUIRED."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        del payload["source_id"]
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 400
        err = resp.json()
        assert err["error"]["code"] == "MISSING_REQUIRED"
        assert "source_id" in err["error"]["field"]

    def test_missing_title(self, app_pass):
        """Missing title → 400 MISSING_REQUIRED."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        del payload["title"]
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "MISSING_REQUIRED"

    def test_missing_raw_text(self, app_pass):
        """Missing raw_text → 400 MISSING_REQUIRED."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        del payload["raw_text"]
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "MISSING_REQUIRED"

    def test_missing_country(self, app_pass):
        """Missing country → 400 MISSING_REQUIRED."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        del payload["country"]
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "MISSING_REQUIRED"

    def test_missing_type(self, app_pass):
        """Missing type → 400 MISSING_REQUIRED."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        del payload["type"]
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "MISSING_REQUIRED"

    def test_invalid_type(self, app_pass):
        """type not in allowed enum → 400 INVALID_REQUEST."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        payload["type"] = "not_a_valid_type"
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 400
        err = resp.json()
        assert err["error"]["code"] == "INVALID_REQUEST"
        assert "type" in err["error"]["field"]

    def test_invalid_key(self, app_pass):
        """Invalid API key → 401."""
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_INVALID_KEY),
            json=_INGEST_COMPILE_PAYLOAD,
        )
        assert resp.status_code == 401
        assert resp.json()["error"] == "unauthorized"

    def test_region_defaults_to_federal(self, app_pass):
        """When region is omitted it defaults to 'federal' in the normalized source."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        del payload["region"]
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 200
        assert resp.json()["normalized_source"]["jurisdiction"]["region"] == "federal"

    def test_cross_border_flag_passed_through(self, app_pass):
        """cross_border=True is accepted and reflected in normalized source."""
        payload = dict(_INGEST_COMPILE_PAYLOAD)
        payload["cross_border"] = True
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            json=payload,
        )
        assert resp.status_code == 200
        assert resp.json()["normalized_source"]["jurisdiction"]["cross_border"] is True

    def test_malformed_json(self, app_pass):
        """Non-JSON body → 400 MALFORMED_JSON."""
        client = TestClient(app_pass, raise_server_exceptions=False)
        resp = client.post(
            "/test-console/ingest-compile",
            headers=_headers(_OPERATOR_KEY),
            content=b"not json",
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "MALFORMED_JSON"
