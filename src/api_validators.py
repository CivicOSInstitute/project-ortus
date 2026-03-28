"""
API Validators — Request/Response contract validation for Ortus API endpoints.

Provides:
- Schema-loading helpers for api/ JSON Schema files (using $rez sub-schemas)
- Request validators: validateDiagnosticRunRequest, validatePraesidiumRunRequest
- Response validators: validateDiagnosticRunResponse, validatePraesidiumRunResponse
- Deterministic structured error payloads: APIError, APIErrorPayload
- jsonschema compatibility shim (best-effort when jsonschema unavailable)

Usage:
    from api_validators import (
        validateDiagnosticRunRequest, validatePraesidiumRunRequest,
        validateDiagnosticRunResponse, validatePraesidiumRunResponse,
        APIError, APIErrorPayload,
    )
    errors = validateDiagnosticRunRequest(payload)
    if errors:
        raise APIError("VALIDATION_ERROR", "Request validation failed", errors)
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field as _field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# jsonschema availability
# ---------------------------------------------------------------------------
try:
    import jsonschema

    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def _repo_root() -> Path:
    return Path(__file__).parents[1]


def _schema_path(name: str) -> Path:
    return _repo_root() / "schemas" / "api" / name


# ---------------------------------------------------------------------------
# Schema loading — cached, thread-safe-ish
# ---------------------------------------------------------------------------

_loaded: dict[str, dict] = {}


def _load_schema(name: str) -> dict:
    if name not in _loaded:
        p = _schema_path(name)
        with open(p, encoding="utf-8") as fh:
            _loaded[name] = json.load(fh)
    return _loaded[name]


def _load_rez(schema_name: str, rez_key: str) -> dict:
    """
    Load a named $rez sub-schema from an api/ schema file.

    e.g. _load_rez("diagnostic_run.schema.json", "diagnostic_run_request")
    returns the embedded "diagnostic_run_request" sub-schema.
    """
    root = _load_schema(schema_name)
    rez = root.get("$rez", {})
    if rez_key not in rez:
        raise KeyError(
            f"Schema {schema_name!r} has no $rez entry {rez_key!r}. "
            f"Available: {list(rez.keys())}"
        )
    return rez[rez_key]


# ---------------------------------------------------------------------------
# Core validation
# ---------------------------------------------------------------------------

def _jsonschema_validate(
    instance: dict,
    schema: dict,
) -> list[str]:
    """
    Validate ``instance`` against ``schema`` using jsonschema Draft202012Validator.

    Returns a list of human-readable error messages (empty = valid).
    Best-effort (returns [] immediately) when jsonschema is not installed.
    """
    if not _HAS_JSONSCHEMA:
        return []

    validator = jsonschema.Draft202012Validator(schema)
    return [
        f"{e.json_path}: {e.message}" for e in validator.iter_errors(instance)
    ]


def validate_instance(
    instance: dict,
    schema: dict,
    allow_additional: bool = False,
) -> list[str]:
    """
    Validate an instance dict against a JSON Schema dict.

    Parameters
    ----------
    instance : dict
        Payload to validate.
    schema : dict
        JSON Schema (draft 2020-12) to validate against.
    allow_additional : bool
        If True, skip additionalProperties checks (useful for partial / extended payloads).

    Returns
    -------
    list[str]
        List of error messages. Empty list means valid.
    """
    errors = _jsonschema_validate(instance, schema)

    if allow_additional:
        # Filter out additionalProperties errors since caller explicitly asked to skip them.
        errors = [e for e in errors if "additionalProperties" not in e]

    return errors


# ---------------------------------------------------------------------------
# Diagnostic Run validators
# ---------------------------------------------------------------------------

DIAGNOSTIC_RUN_REQUEST_SCHEMA = "diagnostic_run_request.schema.json"
DIAGNOSTIC_RUN_RESPONSE_SCHEMA = "diagnostic_run_response.schema.json"
PRAESIDIUM_RUN_REQUEST_SCHEMA = "praesidium_run_request.schema.json"
PRAESIDIUM_RUN_RESPONSE_SCHEMA = "praesidium_run_response.schema.json"
REPLAY_CHECK_REQUEST_SCHEMA = "replay_check_request.schema.json"
REPLAY_CHECK_RESPONSE_SCHEMA = "replay_check_response.schema.json"
CROSS_ARTIFACTS_CHECK_REQUEST_SCHEMA = "cross_artifacts_check_request.schema.json"
CROSS_ARTIFACTS_CHECK_RESPONSE_SCHEMA = "cross_artifacts_check_response.schema.json"


def validateDiagnosticRunRequest(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an inbound diagnostic run request payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(DIAGNOSTIC_RUN_REQUEST_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


def validateDiagnosticRunResponse(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an outbound diagnostic run success response payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(DIAGNOSTIC_RUN_RESPONSE_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


# ---------------------------------------------------------------------------
# Praesidium Run validators
# ---------------------------------------------------------------------------


def validatePraesidiumRunRequest(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an inbound praesidium run request payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(PRAESIDIUM_RUN_REQUEST_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


def validatePraesidiumRunResponse(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an outbound praesidium run success response payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(PRAESIDIUM_RUN_RESPONSE_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


# ---------------------------------------------------------------------------
# Replay Check validators
# ---------------------------------------------------------------------------


def validateReplayCheckRequest(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an inbound replay-check request payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(REPLAY_CHECK_REQUEST_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


def validateReplayCheckResponse(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an outbound replay-check success response payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(REPLAY_CHECK_RESPONSE_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


# ---------------------------------------------------------------------------
# Cross-Artifact Check validators
# ---------------------------------------------------------------------------


def validateCrossArtifactsCheckRequest(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an inbound cross-artifact consistency check request payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(CROSS_ARTIFACTS_CHECK_REQUEST_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


def validateCrossArtifactsCheckResponse(
    payload: dict[str, Any],
) -> list[str]:
    """
    Validate an outbound cross-artifact consistency check success response payload.

    Returns a list of error messages (empty = valid).
    """
    try:
        schema = _load_schema(CROSS_ARTIFACTS_CHECK_RESPONSE_SCHEMA)
    except KeyError as e:
        return [str(e)]

    return validate_instance(payload, schema)


# ---------------------------------------------------------------------------
# Convenience validators returning APIError
# ---------------------------------------------------------------------------

def validate_or_raise_replay_request(
    payload: dict[str, Any],
    request_id: str | None = None,
) -> list[str]:
    """
    Validate a replay-check request.

    Returns [] if valid.
    Raises APIError (http_status 400) on validation failure.
    """
    errors = validateReplayCheckRequest(payload)
    if errors:
        raise APIError(
            code="INVALID_REQUEST",
            message="Replay check request validation failed",
            details=errors,
            request_id=request_id,
        )
    return errors


def validate_or_raise_cross_artifacts_request(
    payload: dict[str, Any],
    request_id: str | None = None,
) -> list[str]:
    """
    Validate a cross-artifact consistency check request.

    Returns [] if valid.
    Raises APIError (http_status 400) on validation failure.
    """
    errors = validateCrossArtifactsCheckRequest(payload)
    if errors:
        raise APIError(
            code="INVALID_REQUEST",
            message="Cross-artifact consistency check request validation failed",
            details=errors,
            request_id=request_id,
        )
    return errors


# ---------------------------------------------------------------------------
# Deterministic error payloads
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class APIErrorCode:
    """
    Immutable error code with machine-readable code, HTTP status hint, and
    deterministic ordering for stable payload serialization.
    """

    code: str
    http_status: int
    description: str

    def __lt__(self, other: Any) -> bool:
        if not isinstance(other, APIErrorCode):
            return NotImplemented
        return self.code < other.code


# Canonical error codes — ordered lexicographically by code for deterministic sort.
ERROR_CODES: tuple[APIErrorCode, ...] = tuple(sorted([
    APIErrorCode("INVALID_REQUEST",    400, "Request payload failed schema validation."),
    APIErrorCode("MISSING_REQUIRED",    400, "A required field is absent from the request."),
    APIErrorCode("MALFORMED_JSON",      400, "Request body is not valid JSON."),
    APIErrorCode("SCHEMA_NOT_FOUND",    500, "The requested schema resource could not be loaded."),
    APIErrorCode("SCHEMA_VALIDATION_FAILED", 500, "Server-side schema validation of the response failed."),
    APIErrorCode("UNEXPECTED_ERROR",    500, "An unexpected internal error occurred."),
    APIErrorCode("UPSTREAM_ERROR",      502, "An upstream dependency returned an error."),
    APIErrorCode("SERVICE_UNAVAILABLE", 503, "The service is temporarily unavailable."),
], key=lambda c: c.code))


_CODE_TO_ERROR: dict[str, APIErrorCode] = {c.code: c for c in ERROR_CODES}


@dataclass(frozen=True)
class APIErrorPayload:
    """
    Deterministic structured error payload returned on all API error responses.

    Fields
    ------
    code : str
        Machine-readable error code (one of ERROR_CODES codes).
    message : str
        Human-readable error description.
    details : tuple[str]
        Validation error messages from schema validation, if applicable.
        Always stored as a sorted tuple to guarantee deterministic
        serialization across hosts and construction orders.
    request_id : str | None
        Opaque request correlation identifier. Forwarded by the server when
        available; None signals the client should not assume a value.
    field : str | None
        Dot-path to the offending field in the request, when known.
        Used only for MISSING_REQUIRED / INVALID_REQUEST where a single
        field can be pinpointed.
    """

    code: str
    message: str
    details: tuple[str] = _field(default_factory=lambda: ())
    request_id: str | None = None
    field: str | None = None

    def __post_init__(self):
        # Always sort details and convert to tuple for deterministic output.
        # frozen=True blocks direct attribute assignment, so use object.__setattr__.
        if not isinstance(self.details, tuple):
            object.__setattr__(self, "details", tuple(sorted(self.details, key=str.lower)))
        elif self.details != tuple(sorted(self.details, key=str.lower)):
            # details is already a tuple but not sorted (e.g., passed unsorted to constructor)
            object.__setattr__(self, "details", tuple(sorted(self.details, key=str.lower)))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": list(self.details),
            }
        }
        if self.request_id is not None:
            out["error"]["request_id"] = self.request_id
        if self.field is not None:
            out["error"]["field"] = self.field
        return out

    def to_json_bytes(self) -> bytes:
        return json.dumps(
            self.to_dict(),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_code(
        cls,
        code: str,
        message: str | None = None,
        details: list[str] | None = None,
        request_id: str | None = None,
        field: str | None = None,
    ) -> APIErrorPayload:
        """
        Construct an APIErrorPayload from a known error code.

        ``message`` and ``details`` are accumulated on top of the canonical
        description stored in ERROR_CODES.
        ``details`` are always sorted lexicographically before storage.
        """
        if code not in _CODE_TO_ERROR:
            code = "UNEXPECTED_ERROR"
        err = _CODE_TO_ERROR[code]
        sorted_details: tuple[str] = tuple(sorted(details, key=str.lower)) if details else ()
        return cls(
            code=code,
            message=message or err.description,
            details=sorted_details,
            request_id=request_id,
            field=field,
        )


# ---------------------------------------------------------------------------
# Exception
# ---------------------------------------------------------------------------

class APIError(Exception):
    """
    Raised by API handlers when request validation fails or an expected
    business-logic error occurs that should produce a structured 4xx/5xx response.

    Attributes
    ----------
    payload : APIErrorPayload
        Structured error payload.
    http_status : int
        Recommended HTTP status code for this error.
    """

    def __init__(
        self,
        code: str,
        message: str,
        details: list[str] | None = None,
        request_id: str | None = None,
        field: str | None = None,
        http_status: int | None = None,
    ):
        self.payload = APIErrorPayload.from_code(
            code=code,
            message=message,
            details=details,
            request_id=request_id,
            field=field,
        )
        if http_status is None:
            err = _CODE_TO_ERROR.get(code)
            self.http_status = err.http_status if err else 500
        else:
            self.http_status = http_status
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        return self.payload.to_dict()

    def to_json_bytes(self) -> bytes:
        return self.payload.to_json_bytes()


# ---------------------------------------------------------------------------
# Convenience validators returning APIError
# ---------------------------------------------------------------------------

def validate_or_raise_diagnostic_request(
    payload: dict[str, Any],
    request_id: str | None = None,
) -> list[str]:
    """
    Validate a diagnostic run request.

    Returns [] if valid.
    Raises APIError (http_status 400) on validation failure.
    """
    errors = validateDiagnosticRunRequest(payload)
    if errors:
        raise APIError(
            code="INVALID_REQUEST",
            message="Diagnostic run request validation failed",
            details=errors,
            request_id=request_id,
        )
    return errors


def validate_or_raise_praesidium_request(
    payload: dict[str, Any],
    request_id: str | None = None,
) -> list[str]:
    """
    Validate a praesidium run request.

    Returns [] if valid.
    Raises APIError (http_status 400) on validation failure.
    """
    errors = validatePraesidiumRunRequest(payload)
    if errors:
        raise APIError(
            code="INVALID_REQUEST",
            message="Praesidium run request validation failed",
            details=errors,
            request_id=request_id,
        )
    return errors


def raise_validation_errors(
    errors: list[str],
    request_id: str | None = None,
    field: str | None = None,
) -> None:
    """
    Raise an APIError from a pre-built list of validation error messages.

    Use when you have already called a validator and want to raise the error.
    """
    if errors:
        raise APIError(
            code="INVALID_REQUEST",
            message="Request validation failed",
            details=sorted(errors),
            request_id=request_id,
            field=field,
        )
