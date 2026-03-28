"""
Tests for API contract schemas and validator helpers.

Validates:
- diagnostic_run request/response schema structure and backward-safe optional fields
- praesidium_run request/response schema structure and backward-safe optional fields
- deterministic error payload serialization
- APIErrorCode ordering and APIErrorPayload sort stability
- Schema loading shim and KeyError behavior

Run:
    PYTHONPATH=src pytest tests/test_api_contracts.py -v
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api_validators import (
    validateDiagnosticRunRequest,
    validateDiagnosticRunResponse,
    validatePraesidiumRunRequest,
    validatePraesidiumRunResponse,
    validate_instance,
    APIError,
    APIErrorPayload,
    APIErrorCode,
    ERROR_CODES,
    _load_schema,
    raise_validation_errors,
)


# ---------------------------------------------------------------------------
# Schema fixture helpers
# ---------------------------------------------------------------------------

FIXTURE_NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def minimal_diagnostic_request() -> dict:
    return {}


def full_diagnostic_request() -> dict:
    return {
        "providers": ["openai", "anthropic"],
        "strict": True,
        "latency_warn_ms": 3000.0,
        "latency_block_ms": 10000.0,
        "error_rate_warn": 0.03,
        "error_rate_block": 0.15,
    }


def diagnostic_response_200() -> dict:
    return {
        "overall_status": "READY",
        "allow_reasoning": True,
        "strict_blocked": False,
        "summary": "READY=openai,anthropic",
        "provider_results": {
            "openai": {
                "status": "READY",
                "provider": "openai",
                "checks": [
                    {
                        "check": "auth_present",
                        "passed": True,
                        "message": "[openai] auth_present=True",
                        "detail": {"env_checked": True},
                        "severity": "info",
                    },
                    {
                        "check": "transport_live",
                        "passed": True,
                        "message": "[openai] transport_live=True",
                        "detail": None,
                        "severity": "info",
                    },
                ],
                "allow_reasoning": True,
                "messages": [
                    "[openai] auth_present=True",
                    "[openai] transport_live=True",
                ],
                "latency_ms": 1200.5,
                "error_rate": 0.01,
            }
        },
    }


def minimal_praesidium_request() -> dict:
    return {}


def full_praesidium_request() -> dict:
    return {
        "run_id": "a1b2c3d4",
        "run_label": "integration-run-001",
        "artifact": {
            "day": 3,
            "name": "sprint-3-architecture-review",
            "phase": "architecture",
            "status": "complete",
            "owner": "platform-team",
            "created_at": FIXTURE_NOW,
        },
        "verdict": {
            "review_id": "rev_abc12345",
            "status": "accept",
            "reason_codes": ["POL001", "QUAL002"],
            "severity": "minor",
            "category": "policy",
            "remediation_hint": None,
            "evidence_refs": ["art_001"],
            "reviewed_artifact_ref": "art_001",
            "drk_version": "1.0.0",
            "emitted_at": FIXTURE_NOW,
        },
        "gate_status": "pass",
        "gate_passed": True,
        "gate_reason_codes": ["GATE001"],
        "ledger_status": "inscribed",
        "ledger_content_hash": "a" * 64,
        "total_artifacts": 5,
        "artifacts_accepted": 4,
        "artifacts_rejected": 0,
        "artifacts_needs_review": 1,
        "pipeline_version": "1.0.0",
    }


def praesidium_response_200() -> dict:
    return {
        "run_id": "a1b2c3d4",
        "schema_version": "1.0.0",
        "stage": "PRAESIDIUM_MVP_RUN",
        "run_label": "integration-run-001",
        "run_at": FIXTURE_NOW,
        "pipeline_version": "1.0.0",
        "verdict": {
            "review_id": "rev_abc12345",
            "status": "accept",
            "reason_codes": ["POL001"],
            "severity": "minor",
            "category": "policy",
            "remediation_hint": None,
            "evidence_refs": None,
            "reviewed_artifact_ref": None,
            "drk_version": "1.0.0",
            "emitted_at": FIXTURE_NOW,
        },
        "audit_trace_digest": "a" * 64,
        "pipeline_integrity": {
            "stages_completed": [
                "ingress_canonicalization",
                "contract_evaluation",
                "quality_evaluation",
                "policy_evaluation",
                "provenance_synthesis",
                "verdict_emission",
            ],
            "stage_count": 6,
            "all_stages_passed": True,
            "early_termination": None,
            "fail_safe_triggered": False,
        },
        "gate_status": {
            "gate": "E4_INTEGRATION_GATE",
            "status": "pass",
            "passed": True,
            "gate_version": "1.0.0",
            "reason_codes": None,
            "digest_chain_valid": True,
        },
        "ledger_ref": {
            "review_id": "a1b2c3d4",
            "status": "inscribed",
            "ledger_version": "1.0.0",
            "inscribed_at": FIXTURE_NOW,
            "content_hash": "a" * 64,
        },
        "run_stats": {
            "total_artifacts_reviewed": 5,
            "artifacts_accepted": 4,
            "artifacts_rejected": 0,
            "artifacts_needs_review": 1,
            "run_duration_ms": 3200,
        },
    }


# ---------------------------------------------------------------------------
# Schema loading
# ---------------------------------------------------------------------------

class TestSchemaLoading:
    def test_diagnostic_run_request_schema_loads(self):
        s = _load_schema("diagnostic_run_request.schema.json")
        assert "$id" in s
        assert s["$id"] == "https://ortus.local/schemas/api/diagnostic_run_request.schema.json"

    def test_diagnostic_run_response_schema_loads(self):
        s = _load_schema("diagnostic_run_response.schema.json")
        assert "$id" in s

    def test_praesidium_run_request_schema_loads(self):
        s = _load_schema("praesidium_run_request.schema.json")
        assert "$id" in s

    def test_praesidium_run_response_schema_loads(self):
        s = _load_schema("praesidium_run_response.schema.json")
        assert "$id" in s

    def test_schema_cached(self):
        s1 = _load_schema("diagnostic_run_request.schema.json")
        s2 = _load_schema("diagnostic_run_request.schema.json")
        assert s1 is s2


# ---------------------------------------------------------------------------
# Diagnostic Run — request validation
# ---------------------------------------------------------------------------

class TestDiagnosticRunRequest:
    def test_minimal_request_valid(self):
        errors = validateDiagnosticRunRequest(minimal_diagnostic_request())
        assert errors == []

    def test_full_request_valid(self):
        errors = validateDiagnosticRunRequest(full_diagnostic_request())
        assert errors == []

    def test_invalid_provider_rejected(self):
        errors = validateDiagnosticRunRequest({"providers": ["unknown_provider"]})
        assert len(errors) >= 1
        assert "unknown_provider" in str(errors)

    def test_latency_out_of_range_rejected(self):
        errors = validateDiagnosticRunRequest({"latency_warn_ms": 100_000})
        assert len(errors) >= 1
        assert "latency_warn_ms" in str(errors)

    def test_error_rate_out_of_range_rejected(self):
        errors = validateDiagnosticRunRequest({"error_rate_warn": 1.5})
        assert len(errors) >= 1
        assert "error_rate_warn" in str(errors)

    def test_error_rate_negative_rejected(self):
        errors = validateDiagnosticRunRequest({"error_rate_block": -0.1})
        assert len(errors) >= 1

    def test_additional_property_rejected(self):
        errors = validateDiagnosticRunRequest({"unknown_field": "value"})
        assert len(errors) >= 1

    def test_null_providers_accepted(self):
        errors = validateDiagnosticRunRequest({"providers": None})
        assert errors == []

    def test_null_strict_accepted(self):
        errors = validateDiagnosticRunRequest({"strict": None})
        assert errors == []

    def test_null_latency_warn_accepted(self):
        errors = validateDiagnosticRunRequest({"latency_warn_ms": None})
        assert errors == []

    def test_mixed_null_and_values_accepted(self):
        errors = validateDiagnosticRunRequest({
            "providers": ["mock"],
            "strict": None,
            "latency_warn_ms": None,
            "error_rate_warn": None,
            "error_rate_block": None,
        })
        assert errors == []


# ---------------------------------------------------------------------------
# Diagnostic Run — response validation
# ---------------------------------------------------------------------------

class TestDiagnosticRunResponse:
    def test_valid_response(self):
        errors = validateDiagnosticRunResponse(diagnostic_response_200())
        assert errors == []

    def test_minimal_valid_response(self):
        minimal = {"overall_status": "READY", "allow_reasoning": True, "strict_blocked": False}
        errors = validateDiagnosticRunResponse(minimal)
        assert errors == []

    def test_invalid_status_rejected(self):
        r = dict(diagnostic_response_200())
        r["overall_status"] = "UNKNOWN"
        errors = validateDiagnosticRunResponse(r)
        assert len(errors) >= 1
        assert "overall_status" in str(errors)

    def test_allow_reasoning_not_boolean_rejected(self):
        r = dict(diagnostic_response_200())
        r["allow_reasoning"] = "yes"
        errors = validateDiagnosticRunResponse(r)
        assert len(errors) >= 1

    def test_strict_blocked_not_boolean_rejected(self):
        r = dict(diagnostic_response_200())
        r["strict_blocked"] = 1
        errors = validateDiagnosticRunResponse(r)
        assert len(errors) >= 1

    def test_provider_result_invalid_check_type_rejected(self):
        r = diagnostic_response_200()
        r["provider_results"]["openai"]["checks"][0]["check"] = "invalid_check"
        errors = validateDiagnosticRunResponse(r)
        assert len(errors) >= 1

    def test_provider_result_missing_required_field_rejected(self):
        r = diagnostic_response_200()
        del r["provider_results"]["openai"]["allow_reasoning"]
        errors = validateDiagnosticRunResponse(r)
        assert len(errors) >= 1


# ---------------------------------------------------------------------------
# Praesidium Run — request validation
# ---------------------------------------------------------------------------

class TestPraesidiumRunRequest:
    def test_minimal_request_valid(self):
        errors = validatePraesidiumRunRequest(minimal_praesidium_request())
        assert errors == []

    def test_full_request_valid(self):
        errors = validatePraesidiumRunRequest(full_praesidium_request())
        assert errors == []

    def test_invalid_run_id_format_rejected(self):
        errors = validatePraesidiumRunRequest({"run_id": "not-hex"})
        assert len(errors) >= 1
        assert "run_id" in str(errors)

    def test_invalid_verdict_status_rejected(self):
        errors = validatePraesidiumRunRequest({
            "verdict": {
                "review_id": "rev_abc12345",
                "status": "maybe",
                "reason_codes": ["POL001"],
                "emitted_at": FIXTURE_NOW,
            }
        })
        assert len(errors) >= 1

    def test_invalid_reason_code_format_rejected(self):
        errors = validatePraesidiumRunRequest({
            "verdict": {
                "review_id": "rev_abc12345",
                "status": "accept",
                "reason_codes": ["lowercase"],
                "emitted_at": FIXTURE_NOW,
            }
        })
        assert len(errors) >= 1

    def test_ledger_content_hash_nullable_allowed(self):
        # ledger_content_hash is nullable — absence of ledger_status=inscribed
        # means content_hash is allowed but not required (semantic consistency
        # is a higher-layer concern).
        errors = validatePraesidiumRunRequest({
            "ledger_status": "pending",
            "ledger_content_hash": "a" * 64,
        })
        assert errors == []

    def test_negative_artifacts_rejected(self):
        errors = validatePraesidiumRunRequest({"artifacts_accepted": -1})
        assert len(errors) >= 1
        assert "artifacts_accepted" in str(errors)

    def test_additional_property_rejected(self):
        errors = validatePraesidiumRunRequest({"unknown_field": True})
        assert len(errors) >= 1

    def test_all_optional_backward_safe_fields_nullable(self):
        payload = {
            "run_label": None,
            "verdict": None,
            "gate_status": None,
            "gate_passed": None,
            "gate_reason_codes": None,
            "ledger_status": None,
            "ledger_content_hash": None,
            "total_artifacts": None,
            "artifacts_accepted": None,
            "artifacts_rejected": None,
            "artifacts_needs_review": None,
            "pipeline_version": None,
            "policy_context": None,
        }
        errors = validatePraesidiumRunRequest(payload)
        assert errors == []


# ---------------------------------------------------------------------------
# Praesidium Run — response validation
# ---------------------------------------------------------------------------

class TestPraesidiumRunResponse:
    def test_valid_response(self):
        errors = validatePraesidiumRunResponse(praesidium_response_200())
        assert errors == []

    def test_minimal_required_fields_response(self):
        minimal = {
            "run_id": "a1b2c3d4",
            "schema_version": "1.0.0",
            "stage": "PRAESIDIUM_MVP_RUN",
            "run_label": "test",
            "run_at": FIXTURE_NOW,
            "verdict": {
                "review_id": "rev_test01",
                "status": "reject",
                "reason_codes": ["POL001"],
                "emitted_at": FIXTURE_NOW,
            },
            "pipeline_integrity": {
                "stages_completed": ["verdict_emission"],
                "stage_count": 1,
                "all_stages_passed": False,
            },
            "gate_status": {
                "gate": "E4_INTEGRATION_GATE",
                "status": "fail",
                "passed": False,
            },
        }
        errors = validatePraesidiumRunResponse(minimal)
        assert errors == []

    def test_wrong_stage_rejected(self):
        r = dict(praesidium_response_200())
        r["stage"] = "WRONG_STAGE"
        errors = validatePraesidiumRunResponse(r)
        assert len(errors) >= 1
        assert "stage" in str(errors)

    def test_invalid_schema_version_rejected(self):
        r = dict(praesidium_response_200())
        r["schema_version"] = "not-semver"
        errors = validatePraesidiumRunResponse(r)
        assert len(errors) >= 1

    def test_audit_trace_digest_wrong_length_rejected(self):
        r = dict(praesidium_response_200())
        r["audit_trace_digest"] = "short"
        errors = validatePraesidiumRunResponse(r)
        assert len(errors) >= 1

    def test_gate_must_be_e4_const(self):
        r = dict(praesidium_response_200())
        r["gate_status"] = {"gate": "OTHER_GATE", "status": "pass", "passed": True}
        errors = validatePraesidiumRunResponse(r)
        assert len(errors) >= 1

    def test_run_stats_all_nullable(self):
        r = dict(praesidium_response_200())
        r["run_stats"] = {
            "total_artifacts_reviewed": None,
            "artifacts_accepted": None,
            "artifacts_rejected": None,
            "artifacts_needs_review": None,
            "run_duration_ms": None,
        }
        errors = validatePraesidiumRunResponse(r)
        assert errors == []

    def test_verdict_optional_fields_all_nullable(self):
        r = dict(praesidium_response_200())
        r["verdict"] = {
            "review_id": "rev_test01",
            "status": "accept",
            "reason_codes": ["POL001"],
            "severity": None,
            "category": None,
            "remediation_hint": None,
            "evidence_refs": None,
            "reviewed_artifact_ref": None,
            "drk_version": None,
            "emitted_at": FIXTURE_NOW,
        }
        errors = validatePraesidiumRunResponse(r)
        assert errors == []


# ---------------------------------------------------------------------------
# Deterministic error payloads
# ---------------------------------------------------------------------------

class TestAPIErrorPayload:
    def test_details_sorted_lexicographically(self):
        payload = APIErrorPayload(
            code="INVALID_REQUEST",
            message="bad",
            details=["z_error", "a_error", "m_error"],
        )
        assert payload.details == ("a_error", "m_error", "z_error")

    def test_details_is_tuple_after_construction(self):
        payload = APIErrorPayload(
            code="INVALID_REQUEST",
            message="bad",
            details=["z", "a"],
        )
        # details is replaced with a tuple in __post_init__
        assert isinstance(payload.details, tuple)

    def test_to_dict_keys_ordered(self):
        payload = APIErrorPayload(
            code="INVALID_REQUEST",
            message="bad",
            details=["b", "a"],
            request_id=None,
            field=None,
        )
        d = payload.to_dict()
        assert "error" in d
        assert d["error"]["code"] == "INVALID_REQUEST"
        # details are sorted
        assert d["error"]["details"] == ["a", "b"]

    def test_to_dict_request_id_absent_when_none(self):
        payload = APIErrorPayload(code="INVALID_REQUEST", message="bad")
        d = payload.to_dict()
        assert "request_id" not in d["error"]

    def test_to_dict_request_id_present_when_set(self):
        payload = APIErrorPayload(
            code="INVALID_REQUEST",
            message="bad",
            request_id="req_123",
        )
        d = payload.to_dict()
        assert d["error"]["request_id"] == "req_123"

    def test_to_dict_field_absent_when_none(self):
        payload = APIErrorPayload(code="INVALID_REQUEST", message="bad")
        d = payload.to_dict()
        assert "field" not in d["error"]

    def test_to_dict_field_present_when_set(self):
        payload = APIErrorPayload(
            code="MISSING_REQUIRED",
            message="field required",
            field="verdict.reason_codes",
        )
        d = payload.to_dict()
        assert d["error"]["field"] == "verdict.reason_codes"

    def test_to_json_bytes_deterministic(self):
        payload1 = APIErrorPayload(
            code="INVALID_REQUEST",
            message="bad",
            details=["z", "a"],
        )
        payload2 = APIErrorPayload(
            code="INVALID_REQUEST",
            message="bad",
            details=["a", "z"],
        )
        assert payload1.to_json_bytes() == payload2.to_json_bytes()

    def test_from_code_known(self):
        payload = APIErrorPayload.from_code("INVALID_REQUEST", "custom message")
        assert payload.code == "INVALID_REQUEST"
        assert payload.message == "custom message"
        assert payload.details == ()

    def test_from_code_unknown_defaults_unexpected(self):
        payload = APIErrorPayload.from_code("DOES_NOT_EXIST")
        assert payload.code == "UNEXPECTED_ERROR"

    def test_from_code_accumulates_details(self):
        payload = APIErrorPayload.from_code(
            "INVALID_REQUEST",
            "custom",
            details=["error1", "error2"],
        )
        assert set(payload.details) == {"error1", "error2"}

    def test_from_code_request_id(self):
        payload = APIErrorPayload.from_code(
            "MISSING_REQUIRED",
            "missing",
            request_id="req_abc",
            field="artifact.name",
        )
        assert payload.request_id == "req_abc"
        assert payload.field == "artifact.name"

    def test_multiple_constructions_deterministic_order(self):
        """Multiple APIErrorPayload with same inputs produce identical serialized output."""
        results = []
        for _ in range(3):
            p = APIErrorPayload(
                code="SCHEMA_VALIDATION_FAILED",
                message="schema broken",
                details=["x", "a", "m"],
                request_id="req_xyz",
                field="gate_status.gate",
            )
            results.append(p.to_json_bytes())
        assert len(set(results)) == 1


class TestAPIErrorCodeOrdering:
    def test_error_codes_tuple_sorted_lexicographically(self):
        codes = [c.code for c in ERROR_CODES]
        assert codes == sorted(codes)

    def test_all_codes_unique(self):
        codes = [c.code for c in ERROR_CODES]
        assert len(codes) == len(set(codes))

    def test_http_statuses_in_range(self):
        for ec in ERROR_CODES:
            assert 100 <= ec.http_status < 600


class TestAPIErrorException:
    def test_api_error_constructs_payload(self):
        err = APIError(
            code="INVALID_REQUEST",
            message="bad input",
            details=["field x: must be string"],
            request_id="req_1",
            field="x",
        )
        assert err.payload.code == "INVALID_REQUEST"
        assert err.payload.message == "bad input"
        assert "field x" in str(err.payload.details)
        assert err.http_status == 400

    def test_api_error_http_status_from_code(self):
        err = APIError(code="SCHEMA_NOT_FOUND", message="schema missing")
        assert err.http_status == 500

    def test_api_error_http_status_override(self):
        err = APIError(code="INVALID_REQUEST", message="bad", http_status=422)
        assert err.http_status == 422

    def test_api_error_to_dict(self):
        err = APIError(
            code="MISSING_REQUIRED",
            message="field required",
            details=["verdict.status: required"],
            field="verdict.status",
            request_id="req_9",
        )
        d = err.to_dict()
        assert d["error"]["code"] == "MISSING_REQUIRED"
        assert d["error"]["field"] == "verdict.status"
        assert d["error"]["request_id"] == "req_9"

    def test_api_error_to_json_bytes(self):
        err = APIError(
            code="MALFORMED_JSON",
            message="not json",
            details=["Unexpected token at position 0"],
        )
        b = err.to_json_bytes()
        parsed = json.loads(b)
        assert parsed["error"]["code"] == "MALFORMED_JSON"

    def test_raise_validation_errors_reraises(self):
        errors = ["field a: type mismatch"]
        with pytest.raises(APIError) as exc_info:
            raise_validation_errors(errors, request_id="req_reraise")
        assert exc_info.value.http_status == 400
        assert exc_info.value.payload.details == ("field a: type mismatch",)

    def test_raise_validation_errors_no_error_if_empty(self):
        raise_validation_errors([])
