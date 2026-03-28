"""
I3 — C3 → DRK Bridge: Decision Artifact Contract.

Provides:
  - C3DecisionArtifact : minimal schema for C3→DRK handoff artifacts
  - adapt_to_drk()      : map a C3 AdaptationResult or ProfileAdaptationResult
                          into a DRK-ingestible verdict-ready dict
  - map_reason_codes()  : resolve C3 reason codes against the DRK taxonomy,
                          preserving continuity and surfacing unknown codes
  - ReasonCodeGap       : raised when a C3 code has no DRK taxonomy entry

Minimal, reversible: no mutation of upstream state, no side effects.

Run tests:
  pytest tests/test_c3_decision_artifact.py -v
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ReasonCodeGap(ValueError):
    """
    Raised when one or more C3 reason codes have no entry in the DRK taxonomy.

    Attributes
    ----------
    unknown_codes : list[str]
        C3 reason codes with no taxonomy mapping.
    taxonomy_codes : list[str]
        All known DRK taxonomy codes.
    """

    def __init__(self, unknown_codes: list[str], taxonomy_codes: list[str]):
        self.unknown_codes = unknown_codes
        self.taxonomy_codes = taxonomy_codes
        super().__init__(
            f"C3 reason codes not found in DRK taxonomy: {unknown_codes}. "
            f"Known codes: {sorted(taxonomy_codes)}"
        )


# ---------------------------------------------------------------------------
# C3DecisionArtifact — minimal schema
# ---------------------------------------------------------------------------


@dataclass
class C3DecisionArtifact:
    """
    Minimal handoff artifact from C3 Behavioral Adapter to DRK pipeline.

    Designed to be:
      - Reversible  : no mutation of upstream C3 state
      - Minimal      : only fields required for DRK-ingestible handoff
      - Typed        : schema contract is explicit, not implicit

    Parameters
    ----------
    review_id : str
        Deterministic identifier for this review pass.
    profile_id : str
        Synthetic citizen profile under evaluation.
    status : C3Status
        C3 determination: compliant | violating | needs_review.
    reason_codes : list[str]
        DRK-aligned reason codes from the C3 evaluation.
        Codes must belong to the DRK reason_code_taxonomy.
    severity : str, optional
        Highest severity across all reason codes.
        Inferred from taxonomy if not provided.
    category : str, optional
        Primary category of the leading reason code.
        Inferred from taxonomy if not provided.
    adaptation_id : str, optional
        Stable ID tying this verdict to a specific (profile, rule_set).
        If not provided, generated deterministically from review_id.
    emitted_at : str, optional
        ISO-8601 UTC timestamp. Defaults to now.
    metadata : dict, optional
        Additional context for audit/replay (rule_ids, profile_version, etc.).
    drk_version : str, default "1.0.0"
        Target DRK schema version for ingestibility.
    """

    review_id: str
    profile_id: str
    status: "C3Status"
    reason_codes: list[str]
    severity: str | None = None
    category: str | None = None
    adaptation_id: str | None = None
    emitted_at: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    drk_version: str = "1.0.0"

    def __post_init__(self) -> None:
        if not self.reason_codes:
            raise ValueError("reason_codes must be non-empty")
        # Coerce string status to C3Status enum if needed
        if isinstance(self.status, str):
            self.status = C3Status(self.status)
        if self.emitted_at is None:
            self.emitted_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if self.adaptation_id is None:
            self.adaptation_id = self.review_id

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dict for DRK ingest."""
        return {
            "artifact_type": "c3_decision",
            "version": "1.0.0",
            "review_id": self.review_id,
            "profile_id": self.profile_id,
            "adaptation_id": self.adaptation_id,
            "c3_status": self.status.value if isinstance(self.status, C3Status) else self.status,
            "reason_codes": self.reason_codes,
            "severity": self.severity,
            "category": self.category,
            "metadata": self.metadata,
            "drk_version": self.drk_version,
            "emitted_at": self.emitted_at,
        }


class C3Status(Enum):
    """C3 determination values. Mapped to DRK status by adapt_to_drk()."""

    COMPLIANT = "compliant"
    VIOLATING = "violating"
    NEEDS_REVIEW = "needs_review"


# ---------------------------------------------------------------------------
# Taxonomy lookup
# ---------------------------------------------------------------------------

# Bundled taxonomy path — resolved relative to this module
_TAXONOMY_PATH = None  # override via load_taxonomy
_CACHED_TAXONOMY: dict[str, Any] | None = None


def load_taxonomy(path: str | None = None) -> dict[str, Any]:
    """
    Load the DRK reason code taxonomy.

    Parameters
    ----------
    path : str, optional
        Path to taxonomy JSON. If not provided, uses the bundled artifact
        at ``artifacts/reason_code_taxonomy.json`` relative to the ortus root.

    Returns
    -------
    dict
        Parsed taxonomy dict with ``codes`` mapping code → metadata.
    """
    global _CACHED_TAXONOMY
    import json
    from pathlib import Path

    if path:
        with open(path) as f:
            taxonomy = json.load(f)
        _CACHED_TAXONOMY = taxonomy
        return taxonomy

    if _CACHED_TAXONOMY is not None:
        return _CACHED_TAXONOMY

    # Default: resolve relative to ortus root
    ortus_root = Path(__file__).resolve().parents[1]
    default_path = ortus_root / "artifacts" / "reason_code_taxonomy.json"
    if default_path.exists():
        with open(default_path) as f:
            _CACHED_TAXONOMY = json.load(f)
            return _CACHED_TAXONOMY

    raise FileNotFoundError(
        f"reason_code_taxonomy.json not found at {default_path} "
        "and no path supplied"
    )


def _taxonomy_codes(taxonomy: dict[str, Any]) -> list[str]:
    """Extract sorted list of valid reason codes from taxonomy."""
    return sorted(taxonomy.get("codes", {}).keys())


# ---------------------------------------------------------------------------
# Core adapter
# ---------------------------------------------------------------------------

# Map C3Status → DRK status
_C3_TO_DRK_STATUS: dict[str, str] = {
    "compliant": "accept",
    "violating": "reject",
    "needs_review": "needs_review",
}


def adapt_to_drk(
    artifact: C3DecisionArtifact | dict[str, Any],
    taxonomy: dict[str, Any] | None = None,
    *,
    _skip_reason_code_validation: bool = False,
) -> dict[str, Any]:
    """
    Adapt a C3DecisionArtifact (or dict equivalent) into a DRK-ingestible
    verdict-ready payload.

    The output conforms to the DRK verdict contract and can be passed directly
    to ``drk_validator.validate_verdict()``.

    Parameters
    ----------
    artifact : C3DecisionArtifact or dict
        The C3 handoff artifact.
    taxonomy : dict, optional
        DRK reason code taxonomy. Loaded automatically if not provided.
    _skip_reason_code_validation : bool
        Dev-only flag to skip taxonomy validation. Do not use in production.

    Returns
    -------
    dict
        DRK-ingestible artifact with keys: ``review_id``, ``status``,
        ``reason_codes``, ``severity``, ``category``, ``emitted_at``,
        ``reviewed_artifact_ref``, ``drk_version``.

    Raises
    ------
    ReasonCodeGap
        If any reason code in the artifact is absent from the DRK taxonomy
        and ``_skip_reason_code_validation`` is False.
    """
    if taxonomy is None:
        taxonomy = load_taxonomy()

    # Normalize input to dict
    if hasattr(artifact, "to_dict"):
        artifact_dict = artifact.to_dict()
    else:
        artifact_dict = dict(artifact)

    reason_codes: list[str] = artifact_dict.get("reason_codes", [])

    # Resolve reason codes against taxonomy (raises ReasonCodeGap on unknown)
    _validate_reason_codes(reason_codes, taxonomy, _skip_reason_code_validation)

    # Determine severity and category from taxonomy if not set
    severity = artifact_dict.get("severity")
    category = artifact_dict.get("category")

    if severity is None or category is None:
        taxonomy_codes: dict[str, Any] = taxonomy.get("codes", {})
        # Use the first (highest-priority) reason code for severity/category inference
        primary_code = reason_codes[0] if reason_codes else None
        if primary_code and primary_code in taxonomy_codes:
            code_meta = taxonomy_codes[primary_code]
            if severity is None:
                severity = code_meta.get("severity", "info")
            if category is None:
                category = code_meta.get("category", "unknown")

    c3_status = artifact_dict.get("c3_status", artifact_dict.get("status", ""))
    drk_status = _C3_TO_DRK_STATUS.get(c3_status, "needs_review")

    return {
        "review_id": artifact_dict.get("review_id", str(uuid.uuid4())),
        "status": drk_status,
        "reason_codes": reason_codes,
        "severity": severity,
        "category": category,
        "remediation_hint": _build_remediation_hint(reason_codes, taxonomy),
        "reviewed_artifact_ref": _build_artifact_ref(artifact_dict),
        "evidence_refs": artifact_dict.get("metadata", {}).get("evidence_refs", []),
        "drk_version": artifact_dict.get("drk_version", "1.0.0"),
        "emitted_at": artifact_dict.get(
            "emitted_at",
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    }


def _validate_reason_codes(
    reason_codes: list[str],
    taxonomy: dict[str, Any],
    skip: bool = False,
) -> None:
    """Raise ReasonCodeGap if any code is unknown and validation is not skipped."""
    if skip:
        return
    taxonomy_codes_list = _taxonomy_codes(taxonomy)
    unknown = [c for c in reason_codes if c not in taxonomy_codes_list]
    if unknown:
        raise ReasonCodeGap(unknown, taxonomy_codes_list)


def _build_remediation_hint(reason_codes: list[str], taxonomy: dict[str, Any]) -> str | None:
    """Build a remediation hint from the primary reason code."""
    if not reason_codes:
        return None
    codes_meta = taxonomy.get("codes", {})
    code = reason_codes[0]
    if code in codes_meta:
        return codes_meta[code].get("remediation")
    return None


def _build_artifact_ref(artifact_dict: dict[str, Any]) -> str:
    """Build a reviewed_artifact_ref URI from available fields."""
    profile_id = artifact_dict.get("profile_id", "")
    adaptation_id = artifact_dict.get("adaptation_id", "")
    if adaptation_id:
        return f"c3://adaptation/{adaptation_id}"
    if profile_id:
        return f"c3://profile/{profile_id}"
    return "c3://unknown"


# ---------------------------------------------------------------------------
# Reason-code continuity mapping
# ---------------------------------------------------------------------------


def map_reason_codes(
    c3_codes: list[str],
    taxonomy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Map C3 reason codes to DRK taxonomy entries and surface continuity gaps.

    This helper is the primary tool for reason-code continuity audits.
    It resolves each C3 code against the taxonomy and returns:
      - ``resolved``    : codes that map cleanly to the DRK taxonomy
      - ``unmapped``    : C3 codes with no DRK taxonomy entry
      - ``metadata``    : per-code taxonomy entries for resolved codes

    Use this to:
      - Audit drift between C3 reason codes and DRK taxonomy
      - Build a continuity report before running adapt_to_drk()
      - Identify which codes need manual mapping decisions

    Parameters
    ----------
    c3_codes : list[str]
        List of C3 reason codes (from AdaptationResult or ProfileAdaptationResult).
    taxonomy : dict, optional
        DRK reason code taxonomy. Loaded automatically if not provided.

    Returns
    -------
    dict
        Keys: ``resolved`` (list), ``unmapped`` (list), ``metadata`` (dict).
        ``unmapped`` is empty when all codes are taxonomy members.

    Example
    -------
    >>> result = map_reason_codes(["POL001", "POL003"], taxonomy)
    >>> result["resolved"]      # ["POL001", "POL003"]
    >>> result["unmapped"]       # []  (both are in taxonomy)
    >>> result["metadata"]["POL001"]["severity"]  # "critical"
    """
    if taxonomy is None:
        taxonomy = load_taxonomy()

    codes_meta = taxonomy.get("codes", {})
    taxonomy_codes_set = set(_taxonomy_codes(taxonomy))

    resolved: list[str] = []
    unmapped: list[str] = []
    metadata: dict[str, Any] = {}

    for code in c3_codes:
        if code in taxonomy_codes_set:
            resolved.append(code)
            metadata[code] = codes_meta[code]
        else:
            unmapped.append(code)

    return {
        "resolved": resolved,
        "unmapped": unmapped,
        "metadata": metadata,
    }


# ---------------------------------------------------------------------------
# Convenience: build C3DecisionArtifact from ProfileAdaptationResult
# ---------------------------------------------------------------------------

def from_profile_result(
    result: Any,
    review_id: str | None = None,
    profile_id: str | None = None,
) -> C3DecisionArtifact:
    """
    Construct a C3DecisionArtifact from a ProfileAdaptationResult.

    This bridges the C3 behavioral adapter output to the DRK ingest layer
    without any mutation of the result object.

    Parameters
    ----------
    result : ProfileAdaptationResult
        Output from ``c3_behavior_adapter.evaluate_profile()``.
    review_id : str, optional
        Override for the review_id. Defaults to a stable ID derived from
        the result's adaptation_id.
    profile_id : str, optional
        Override for the profile_id. Taken from result.profile_id if absent.

    Returns
    -------
    C3DecisionArtifact

    Raises
    ------
    TypeError
        If ``result`` does not have the expected attributes.
    """
    try:
        adaptation_id = result.adaptation_id
        profile_id_val = profile_id or getattr(result, "profile_id", "unknown")
    except AttributeError as exc:
        raise TypeError(
            f"result must be a ProfileAdaptationResult; got {type(result)!r}"
        ) from exc

    # ProfileAdaptationResult uses overall_status (str), not status enum
    c3_status_raw = str(getattr(result, "overall_status", "") or "")

    # Map C3 overall_status strings to C3Status
    status_map: dict[str, C3Status] = {
        "compliant": C3Status.COMPLIANT,
        "violating": C3Status.VIOLATING,
        "needs_review": C3Status.NEEDS_REVIEW,
    }
    c3_status = status_map.get(c3_status_raw, C3Status.NEEDS_REVIEW)

    reason_codes = list(result.reason_codes) if result.reason_codes else []
    if not reason_codes:
        reason_codes = ["UNK001"]

    severity: str | None = None
    category: str | None = None
    if reason_codes:
        taxonomy = load_taxonomy()
        codes_meta = taxonomy.get("codes", {})
        primary = reason_codes[0]
        if primary in codes_meta:
            severity = codes_meta[primary].get("severity")
            category = codes_meta[primary].get("category")

    metadata: dict[str, Any] = {}
    if result.rule_verdicts:
        metadata["rule_verdicts"] = len(result.rule_verdicts)

    return C3DecisionArtifact(
        review_id=review_id or adaptation_id,
        profile_id=profile_id_val,
        status=c3_status,
        reason_codes=reason_codes,
        severity=severity,
        category=category,
        adaptation_id=adaptation_id,
        metadata=metadata,
    )


# ---------------------------------------------------------------------------
# Module-level preflight check
# ---------------------------------------------------------------------------

def preflight_check() -> dict[str, Any]:
    """
    Run a self-check to verify the module is correctly wired to its dependencies.

    Returns
    -------
    dict
        Keys: ``taxonomy_loaded`` (bool), ``taxonomy_version`` (str),
        ``reason_codes_count`` (int), ``c3_to_drk_status_map`` (dict).
    """
    taxonomy = load_taxonomy()
    codes = taxonomy.get("codes", {})
    return {
        "taxonomy_loaded": True,
        "taxonomy_version": taxonomy.get("taxonomy_version", "unknown"),
        "reason_codes_count": len(codes),
        "c3_to_drk_status_map": _C3_TO_DRK_STATUS,
    }
