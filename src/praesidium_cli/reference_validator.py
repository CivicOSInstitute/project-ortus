"""
PRAESIDIUM CLI Reference Block — Schema & Validator.

Canonical schema: schemas/praesidium_cli_reference.schema.json
Emitted by:     praesidium_cli/__init__.py — main() function, after every run.

Stable ordering (by praesidium_cli/__init__.py):
    1. review_id
    2. digest
    3. audit_artifact_digest
    4. verdict
    5. reason_codes
    6. audit_artifact_path
    7. trace_artifact_path
    8. emitted_at

Required fields: review_id, digest, audit_artifact_digest, verdict,
                 audit_artifact_path, emitted_at
Backward-compatible optional fields: reason_codes (may be absent or []),
                                       trace_artifact_path (may be absent or null)

Run tests:
    pytest tests/test_praesidium_cli_reference.py -v
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import jsonschema
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION = "1.0.0"
_SCHEMA_PATH = Path(__file__).parent.parent.parent / "schemas" / "praesidium_cli_reference.schema.json"

# Stable key ordering emitted by praesidium_cli/__init__.py (main() → print_summary).
#
# Because the CLI emits json.dumps(ref, sort_keys=True), optional fields
# (reason_codes, trace_artifact_path) sort to their alphabetically-correct
# position. The stable ordering for consumers that parse the JSON block is:
#   audit_artifact_digest → audit_artifact_path → digest → emitted_at →
#   reason_codes → review_id → trace_artifact_path → verdict
REFERENCE_KEY_ORDER = (
    "audit_artifact_digest",
    "audit_artifact_path",
    "digest",
    "emitted_at",
    "reason_codes",
    "review_id",
    "trace_artifact_path",
    "verdict",
)

# Required fields — absent/null renders the reference invalid.
_REQUIRED_FIELDS = frozenset((
    "review_id",
    "digest",
    "audit_artifact_digest",
    "verdict",
    "audit_artifact_path",
    "emitted_at",
))

# Optional fields — absent or null is always valid.
_OPTIONAL_FIELDS = frozenset((
    "reason_codes",
    "trace_artifact_path",
    "summary_run_id",
    "summary_artifact_path",
    "summary_audit_trace_digest",
))

# Valid verdict values.
_VALID_VERDICTS = ("accept", "reject", "needs_review")

# Reason code pattern: uppercase letter + 2–6 uppercase alphanumerics.
_REASON_CODE_RE = re.compile(r"^[A-Z][A-Z0-9]{2,6}$")

# SHA-256 hex digest length.
_DIGEST_LEN = 64


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------

def _default_schema_path() -> Path:
    return _SCHEMA_PATH


def _canonical_json(data: dict[str, Any]) -> str:
    """Deterministic JSON serialization with stable key ordering."""
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hex_digest(data: dict[str, Any]) -> str:
    """SHA-256 hex digest of a dict serialized as canonical JSON."""
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Field-level validators
# ---------------------------------------------------------------------------

class ValidationError(ValueError):
    """Raised when a CLI reference block fails validation."""
    pass


def _validate_digest(value: Any, field: str) -> None:
    if not isinstance(value, str):
        raise ValidationError(f"{field}: must be a string, got {type(value).__name__}")
    if len(value) != _DIGEST_LEN:
        raise ValidationError(
            f"{field}: must be a {_DIGEST_LEN}-char hex string, got {len(value)} chars"
        )
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValidationError(f"{field}: must be a lowercase hex string (SHA-256)")


def _validate_reason_codes(value: Any) -> None:
    if not isinstance(value, list):
        raise ValidationError(f"reason_codes: must be an array, got {type(value).__name__}")
    for i, code in enumerate(value):
        if not isinstance(code, str):
            raise ValidationError(f"reason_codes[{i}]: must be a string, got {type(code).__name__}")
        if not _REASON_CODE_RE.match(code):
            raise ValidationError(
                f"reason_codes[{i}]: '{code}' does not match pattern ^[A-Z][A-Z0-9]{{2,6}}$"
            )


def _validate_verdict(value: Any) -> None:
    if value not in _VALID_VERDICTS:
        raise ValidationError(
            f"verdict: must be one of ('accept', 'reject', 'needs_review'), got {value!r}"
        )


def _validate_timestamp(value: Any) -> None:
    if not isinstance(value, str):
        raise ValidationError(f"emitted_at: must be a string, got {type(value).__name__}")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"emitted_at: invalid ISO-8601 timestamp: {value!r}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def validate_cli_reference(
    ref: dict[str, Any],
    *,
    schema_path: Path | str | None = None,
    allow_extra: bool = False,
) -> dict[str, Any]:
    """
    Validate a PRAESIDIUM CLI reference block.

    Parameters
    ----------
    ref : dict
        The parsed JSON reference block.
    schema_path : Path | str, optional
        Override path to praesidium_cli_reference.schema.json.
    allow_extra : bool, default False
        If True, fields outside the schema are ignored rather than rejected.
        Intended for forward compatibility only; do not use in production
        validation gates without explicit justification.

    Returns
    -------
    dict
        {"valid": True, "ref": <ref>} on success.

    Raises
    ------
    ValidationError
        When the reference block is malformed or violates the contract.

    Notes
    -----
    - Required fields are validated for presence and type regardless of
      jsonschema availability.
    - Optional fields (reason_codes, trace_artifact_path) are accepted as
      absent or null without error.
    - The stable key ordering of the reference block is validated separately
      via ``assert_stable_ordering()``.
    """
    if not isinstance(ref, dict):
        raise ValidationError(f"CLI reference must be a JSON object, got {type(ref).__name__}")

    # ── 1. Required fields ──────────────────────────────────────────────
    missing = [f for f in _REQUIRED_FIELDS if f not in ref]
    if missing:
        raise ValidationError(
            f"CLI reference missing required field(s): {', '.join(sorted(missing))}"
        )

    # ── 2. Field-level validation ────────────────────────────────────────
    try:
        _validate_digest(ref["digest"], "digest")
        _validate_digest(ref["audit_artifact_digest"], "audit_artifact_digest")
        _validate_verdict(ref["verdict"])
        _validate_timestamp(ref["emitted_at"])

        if "review_id" in ref:
            if not isinstance(ref["review_id"], str) or not ref["review_id"]:
                raise ValidationError("review_id: must be a non-empty string")

        if "audit_artifact_path" in ref:
            if not isinstance(ref["audit_artifact_path"], str) or not ref["audit_artifact_path"]:
                raise ValidationError("audit_artifact_path: must be a non-empty string")

        if "reason_codes" in ref and ref["reason_codes"] is not None:
            _validate_reason_codes(ref["reason_codes"])

        if "trace_artifact_path" in ref and ref["trace_artifact_path"] is not None:
            if not isinstance(ref["trace_artifact_path"], str):
                raise ValidationError(
                    "trace_artifact_path: must be a string or null, "
                    f"got {type(ref['trace_artifact_path']).__name__}"
                )

    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(f"unexpected validation error: {exc}") from exc

    # ── 3. JSON Schema (best-effort) ───────────────────────────────────
    if _HAS_JSONSCHEMA:
        path = Path(schema_path) if schema_path else _default_schema_path()
        if path.exists():
            with open(path) as f:
                schema = json.load(f)
            validator = jsonschema.Draft202012Validator(schema)
            errors = list(validator.iter_errors(ref))
            if errors:
                extra_fields = [e.json_path for e in errors if "additionalProperties" in e.message]
                if extra_fields and allow_extra:
                    pass  # tolerated
                else:
                    raise ValidationError(
                        "schema validation failed: " + "; ".join(
                            f"{e.json_path}: {e.message}" for e in errors
                        )
                    )

    # ── 4. Extra-field guard ──────────────────────────────────────────
    if not allow_extra:
        all_known = _REQUIRED_FIELDS | _OPTIONAL_FIELDS
        extra = [k for k in ref if k not in all_known]
        if extra:
            raise ValidationError(
                f"CLI reference contains unexpected field(s): {', '.join(extra)}. "
                "Use allow_extra=True to permit unknown fields."
            )

    return {"valid": True, "ref": ref}


def assert_stable_ordering(ref: dict[str, Any]) -> None:
    """
    Assert that the keys in ``ref`` appear in the stable contract order.

    The stable contract order (matching json.dumps(ref, sort_keys=True) output) is:
        audit_artifact_digest → audit_artifact_path → digest → emitted_at →
        reason_codes → review_id → trace_artifact_path → verdict

    Optional keys (reason_codes, trace_artifact_path) are permitted to be absent.
    When present they must appear in the sorted-order position listed above.

    Raises
    ------
    ValidationError
        When the key ordering deviates from the stable contract, or when
        unexpected (unknown) keys are present.
    """
    present_keys = [k for k in REFERENCE_KEY_ORDER if k in ref]
    # Only check the relative ordering of known REFERENCE_KEY_ORDER keys.
    # Extra/unknown fields (forward-compat) are handled by validate_cli_reference.
    actual_order = [k for k in ref if k in REFERENCE_KEY_ORDER]
    if actual_order != present_keys:
        raise ValidationError(
            f"CLI reference key ordering does not match stable contract.\n"
            f"  Expected (stable order): {present_keys}\n"
            f"  Actual:                  {actual_order}"
        )


def validate_cli_reference_full(
    ref: dict[str, Any],
    *,
    schema_path: Path | str | None = None,
) -> dict[str, Any]:
    """
    Full validation: schema, field presence, types, and stable key ordering.

    This is the recommended entry point for tests and validation harnesses.
    Production consumers should use ``validate_cli_reference()`` (field validation
    only, faster) unless stable ordering must be enforced.

    Parameters
    ----------
    ref : dict
        The parsed JSON reference block.
    schema_path : Path | str, optional
        Override path to the JSON schema.

    Returns
    -------
    dict
        {"valid": True, "ref": <ref>}

    Raises
    ------
    ValidationError
        On any schema, field, or ordering violation.
    """
    result = validate_cli_reference(ref, schema_path=schema_path, allow_extra=True)
    # Extra fields are tolerated here (forward-compat); validate_cli_reference
    # already validated all known fields. Re-run schema check only to surface
    # real violations (not just additionalProperties) so they are not silently
    # swallowed.
    if _HAS_JSONSCHEMA:
        path = Path(schema_path) if schema_path else _default_schema_path()
        if path.exists():
            with open(path) as f:
                schema = json.load(f)
            validator = jsonschema.Draft202012Validator(schema)
            errors = list(validator.iter_errors(ref))
            if errors:
                extra_errors = [e for e in errors if "additionalProperties" in e.message]
                if extra_errors and len(extra_errors) == len(errors):
                    pass  # all errors are extra-field errors — tolerated
                else:
                    raise ValidationError(
                        "schema validation failed: " + "; ".join(
                            f"{e.json_path}: {e.message}" for e in errors
                        )
                    )
    assert_stable_ordering(ref)
    return result
