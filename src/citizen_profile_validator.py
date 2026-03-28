"""
C1 — Synthetic citizen profile validator and contract checker.

Provides:
  - validate_profile(obj)       : validates a citizen profile dict against the schema
  - load_schema(path)           : loads the citizen profile schema from JSON
  - ProfileValidationError      : raised when profile fails schema validation
  - is_synthetic(profile)        : returns True only if synthetic flag is True
  - validate_synthetic_strict(profile) : raises if synthetic flag is absent or False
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

from datetime import datetime, timezone


def _is_datetime(value: str) -> bool:
    """Check if value is a valid ISO-8601 datetime."""
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except (ValueError, AttributeError):
        return False


def _is_date(value: str) -> bool:
    """Check if value is a valid ISO-8601 date."""
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
        return True
    except (ValueError, AttributeError):
        return False


def _parse_iso_datetime(value: str) -> datetime | None:
    """Parse ISO-8601 datetime and normalize to naive UTC for deterministic comparisons."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None

    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ProfileValidationError(ValueError):
    """Raised when a citizen profile object fails schema validation."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__(f"Citizen profile validation failed: {'; '.join(errors)}")


class SyntheticFlagError(ValueError):
    """Raised when a profile lacks the required synthetic: true marker."""

    def __init__(self, profile_id: str | None = None):
        self.profile_id = profile_id
        detail = f" (profile_id={profile_id})" if profile_id else ""
        super().__init__(
            f"Profile{detail} is missing or has synthetic=false. "
            "Synthetic citizen profiles must set synthetic: true."
        )


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def load_schema(schema_path: str | Path | None = None) -> dict:
    """Load the citizen profile JSON schema."""
    if schema_path:
        path = Path(schema_path)
    else:
        path = Path(__file__).parent.parent / "schemas" / "citizen_profile.schema.json"

    if not path.exists():
        raise FileNotFoundError(f"citizen_profile.schema.json not found at {path}")

    with open(path) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Synthetic flag checks
# ---------------------------------------------------------------------------


def is_synthetic(profile: dict) -> bool:
    """Return True if profile has synthetic: True."""
    return profile.get("synthetic") is True


def validate_synthetic_strict(profile: dict) -> None:
    """
    Validate that the synthetic flag is explicitly True.

    Raises
    ------
    SyntheticFlagError
        If synthetic is absent or False.
    """
    if not is_synthetic(profile):
        raise SyntheticFlagError(profile.get("profile_id"))


# ---------------------------------------------------------------------------
# Cross-field governance checks
# ---------------------------------------------------------------------------

_DOB_MIN = datetime(1900, 1, 1).date()


def _cross_field_checks(profile: dict) -> list[str]:
    """Run cross-field validations that JSON Schema cannot express."""
    errors: list[str] = []

    demographics = profile.get("demographics", {})
    created_at = _parse_iso_datetime(profile.get("created_at"))
    dob_str = demographics.get("date_of_birth")
    if dob_str:
        try:
            dob = datetime.fromisoformat(dob_str).date()
            # Deterministic reference date: prefer profile.created_at when available,
            # otherwise fall back to wall-clock date for non-profile ad hoc payloads.
            # This avoids run-date drift for synthetic profile reproducibility checks.
            reference_date = created_at.date() if created_at else datetime.now().date()
            if dob > reference_date:
                errors.append(
                    "demographics.date_of_birth: must not be in the future"
                )
            if dob < _DOB_MIN:
                errors.append(
                    "demographics.date_of_birth: must not be before 1900-01-01"
                )
        except ValueError:
            pass  # format already caught by schema

    updated_at = _parse_iso_datetime(profile.get("updated_at"))
    if created_at and updated_at and updated_at < created_at:
        errors.append(
            "updated_at: must be greater than or equal to created_at"
        )

    # household_id present → relationship_to_head should also be present
    edge = profile.get("edge_attributes", {})
    if edge.get("household_id") and not edge.get("relationship_to_head"):
        errors.append(
            "edge_attributes: household_id present without relationship_to_head"
        )

    # masked national_id should contain masking characters
    gov = profile.get("government_ids", {})
    nid = gov.get("national_id", {})
    if nid.get("masked") is True:
        value = nid.get("value", "")
        if "*" not in value and "X" not in value and "x" not in value:
            errors.append(
                "government_ids.national_id: masked=true but value contains no mask characters (*, X, x)"
            )

    # profile_name fields must not be whitespace-only
    name = profile.get("profile_name", {})
    for field in ("given", "family"):
        val = name.get(field)
        if isinstance(val, str) and len(val.strip()) == 0:
            errors.append(
                f"profile_name.{field}: must not be whitespace-only"
            )

    return errors


# ---------------------------------------------------------------------------
# Core validation
# ---------------------------------------------------------------------------


def validate_profile(
    profile: dict[str, Any],
    schema_path: str | Path | None = None,
    strict_synthetic: bool = True,
) -> dict[str, Any]:
    """
    Validate a synthetic citizen profile object against the schema.

    Parameters
    ----------
    profile : dict
        The citizen profile object to validate.
    schema_path : str or Path, optional
        Path to citizen_profile.schema.json.
    strict_synthetic : bool, default True
        If True, also checks that synthetic: True is set.

    Returns
    -------
    dict
        A result dict: ``{"valid": True, "profile": <normalized_profile>}``

    Raises
    ------
    ProfileValidationError
        When the profile fails schema validation.
    SyntheticFlagError
        When strict_synthetic is True and synthetic is not True.
    """
    if not _HAS_JSONSCHEMA:
        raise ImportError(
            "jsonschema is required for validate_profile. Install with: pip install jsonschema"
        )

    schema = load_schema(schema_path)

    # Strict synthetic check — run before schema validation so SyntheticFlagError
    # takes precedence over the const-true schema error for synthetic=false.
    if strict_synthetic:
        validate_synthetic_strict(profile)

    # JSON Schema validation with format checker (date-time and date enforced)
    format_checker = jsonschema.Draft202012Validator.FORMAT_CHECKER
    format_checker.checkers["date-time"] = (_is_datetime, ())
    format_checker.checkers["date"] = (_is_date, ())
    validator = jsonschema.Draft202012Validator(schema, format_checker=format_checker)
    errors = list(validator.iter_errors(profile))

    if errors:
        raise ProfileValidationError(
            [f"{e.json_path}: {e.message}" for e in errors]
        )

    # Cross-field governance checks (beyond JSON Schema expressiveness)
    cross_errors = _cross_field_checks(profile)
    if cross_errors:
        raise ProfileValidationError(cross_errors)

    return {"valid": True, "profile": profile}
