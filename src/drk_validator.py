"""
A1 — DRK verdict validator and reason code taxonomy checker.

Provides:
  - validate_verdict(obj)      : validates a verdict dict against drk_verdict.schema.json
  - load_taxonomy(path)        : loads the reason code taxonomy from JSON
  - validate_reason_codes(codes, taxonomy) : checks reason codes against taxonomy
  - ReasonCodeNotFound         : raised when a code is not in the taxonomy
  - VerdictValidationError      : raised when verdict fails schema validation
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import jsonschema
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ReasonCodeNotFound(ValueError):
    """A reason code in the verdict is not present in the taxonomy."""

    def __init__(self, code: str, taxonomy_codes: list[str]):
        self.code = code
        self.taxonomy_codes = taxonomy_codes
        super().__init__(
            f"Reason code {code!r} not found in taxonomy. "
            f"Available: {sorted(taxonomy_codes)}"
        )


class VerdictValidationError(ValueError):
    """Raised when a verdict object fails schema validation."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__(f"Verdict validation failed: {'; '.join(errors)}")


# ---------------------------------------------------------------------------
# Strict verdict validation (v1.1.0+)
# ---------------------------------------------------------------------------

def _strict_validate_verdict(verdict: dict[str, Any], schema: dict) -> list[jsonschema.exceptions.ValidationError | str]:
    """
    Strict DRK verdict validation against schema v1.1.0+.

    Runs standard jsonschema Draft202012Validator validation, then applies an
    explicit post-check to preserve core gate logic: reject/needs_review verdicts
    MUST have at least one reason code.  This post-check is necessary because
    the schema's anyOf disjunction (minItems:1 | maxItems:0) allows the
    reject+empty combination to pass schema validation incorrectly.

    Accept verdicts with empty reason_codes are valid in strict mode (clean pass).
    Compatibility mode bypasses the post-check, allowing legacy accept+empty
    verdicts to validate without triggering an error.

    Returns a list of ErrorBundle objects or strings (empty list = valid).
    Callers should format each item with ``f"{e.json_path}: {e.message}"`` if
    it is an ErrorBundle, or use the string directly.
    """
    validator = jsonschema.Draft202012Validator(schema)
    errors: list[jsonschema.exceptions.ValidationError | str] = list(validator.iter_errors(verdict))

    # Explicit post-check: reject/needs_review verdicts must have at least one reason code.
    # This is the core gate logic that the schema's anyOf cannot fully capture alone.
    status = verdict.get("status")
    codes = verdict.get("reason_codes")
    if status in ("reject", "needs_review"):
        if not isinstance(codes, list) or len(codes) == 0:
            errors.append(
                "reason_codes: reject/needs_review verdict must have at least one "
                "reason code; received empty list (core gate rule)"
            )

    return errors


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def _load_schema(schema_path: str | Path | None = None) -> dict:
    """Load the DRK verdict schema. Uses local path if provided, else bundled."""
    if schema_path:
        with open(schema_path) as f:
            return json.load(f)
    # Attempt to load from same directory as this module
    local = Path(__file__).parent.parent / "schemas" / "drk_verdict.schema.json"
    if local.exists():
        with open(local) as f:
            return json.load(f)
    raise FileNotFoundError(
        f"drk_verdict.schema.json not found at {local} and no schema_path supplied"
    )


# ---------------------------------------------------------------------------
# Taxonomy
# ---------------------------------------------------------------------------

def load_taxonomy(taxonomy_path: str | Path | None = None) -> dict:
    """
    Load the DRK reason code taxonomy.

    Parameters
    ----------
    taxonomy_path : str or Path, optional
        Path to the taxonomy JSON file. If not provided, uses the bundled artifact.

    Returns
    -------
    dict
        Parsed taxonomy dict with ``codes`` mapping.
    """
    if taxonomy_path:
        path = Path(taxonomy_path)
    else:
        path = Path(__file__).parent.parent / "artifacts" / "reason_code_taxonomy.json"

    if not path.exists():
        raise FileNotFoundError(f"Taxonomy not found at {path}")

    with open(path) as f:
        taxonomy = json.load(f)

    if "codes" not in taxonomy:
        raise ValueError("Taxonomy must contain a 'codes' mapping")

    return taxonomy


# ---------------------------------------------------------------------------
# Reason code validation
# ---------------------------------------------------------------------------

def validate_reason_codes(
    reason_codes: list[str],
    taxonomy: dict,
) -> list[str]:
    """
    Validate a list of reason codes against the taxonomy.

    Parameters
    ----------
    reason_codes : list[str]
        List of reason code strings from a verdict's ``reason_codes`` field.
    taxonomy : dict
        Loaded taxonomy from ``load_taxonomy``.

    Returns
    -------
    list[str]
        List of invalid (unknown) reason codes. Empty list means all valid.

    Raises
    ------
    ReasonCodeNotFound
        If any code is not present in the taxonomy.
    """
    known = set(taxonomy["codes"].keys())
    invalid = [c for c in reason_codes if c not in known]
    if invalid:
        raise ReasonCodeNotFound(invalid[0], sorted(known))
    return invalid


# ---------------------------------------------------------------------------
# Verdict severity/category derivation
# ---------------------------------------------------------------------------

_SEVERITY_ORDER = ["info", "minor", "major", "critical"]


def derive_severity(reason_codes: list[str], taxonomy: dict) -> str:
    """Return the highest severity across all reason codes."""
    severities = [
        taxonomy["codes"][c]["severity"]
        for c in reason_codes
        if c in taxonomy["codes"]
    ]
    if not severities:
        return "info"
    # Sort by _SEVERITY_ORDER index (max = highest severity)
    return max(severities, key=lambda s: _SEVERITY_ORDER.index(s))


def derive_category(reason_codes: list[str], taxonomy: dict) -> str:
    """Return the category of the first (primary) reason code."""
    if not reason_codes or reason_codes[0] not in taxonomy["codes"]:
        return "unknown"
    return taxonomy["codes"][reason_codes[0]]["category"]


# ---------------------------------------------------------------------------
# Main verdict validation
# ---------------------------------------------------------------------------

def validate_verdict(
    verdict: dict[str, Any],
    schema_path: str | Path | None = None,
    taxonomy_path: str | Path | None = None,
    skip_reason_code_check: bool = False,
    compatibility_mode: bool = False,
) -> dict[str, Any]:
    """
    Validate a DRK verdict object.

    Parameters
    ----------
    verdict : dict
        The verdict object to validate.
    schema_path : str or Path, optional
        Path to drk_verdict.schema.json.
    taxonomy_path : str or Path, optional
        Path to reason_code_taxonomy.json.
    skip_reason_code_check : bool, default False
        Skip the reason-code-in-taxonomy check.
    compatibility_mode : bool, default False
        When False (strict, default): enforce that reject/needs_review verdicts
        carry at least one reason code; accept verdicts may have empty codes.
        When True: allow accept verdicts with empty reason_codes by skipping
        the strict post-check; reject/needs_review+empty still raises.
        Use this to validate legacy verdicts emitted before the reason_codes
        field was consistently populated.

    Returns
    -------
    dict
        A result dict: ``{"valid": True, "verdict": <normalized_verdict>}``
        On failure raises ``VerdictValidationError``.

    Raises
    ------
    VerdictValidationError
        When the verdict fails schema validation.
    ReasonCodeNotFound
        When a reason code is not in the taxonomy (and check not skipped).
    """
    if not _HAS_JSONSCHEMA:
        raise ImportError(
            "jsonschema is required for validate_verdict. Install with: pip install jsonschema"
        )

    schema = _load_schema(schema_path)

    # Strict validation (v1.1.0+): use post-check validator to handle anyOf edge case
    # Compatibility mode bypasses the post-check so legacy accept+empty verdicts pass
    if compatibility_mode:
        validator = jsonschema.Draft202012Validator(schema)
        raw_errors = list(validator.iter_errors(verdict))
    else:
        raw_errors = _strict_validate_verdict(verdict, schema)

    # Format errors for VerdictValidationError (handles both ValidationError objects
    # from jsonschema and plain strings from the post-check)
    error_strings = []
    for e in raw_errors:
        if isinstance(e, str):
            error_strings.append(e)
        else:
            error_strings.append(f"{e.json_path}: {e.message}")

    if error_strings:
        raise VerdictValidationError(error_strings)

    # Reason code taxonomy check — validate_reason_codes raises ReasonCodeNotFound on unknown codes
    if not skip_reason_code_check:
        taxonomy = load_taxonomy(taxonomy_path)
        validate_reason_codes(verdict.get("reason_codes", []), taxonomy)

    return {"valid": True, "verdict": verdict}
