"""
Seam Adapter — C3 stress_flags → D1/D2 harness scenario inputs.

Provides lightweight, reversible adapters between the C3 behavioral rule
evaluation layer (which emits stress_flags on violations) and the D1/D2
scenario harness layer (which drives adversarial DRK pipeline runs).

This module does NOT rewrite C3 or D1/D2 internals. It adds only
a translation layer that can be audited, removed, or replaced independently.

Run tests:
  PYTHONPATH=src pytest tests/test_seam_adapter.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict

────────────────────────────────────────────────────────────────────────────
Seam 1 — stress_flags → DRK scenario inputs
────────────────────────────────────────────────────────────────────────────
Given a list of stress_flags from C3 (ProfileAdaptationResult.stress_flags),
produce DRK scenario dicts that the stress harness can execute via
_run_drk_scenario().

Each output scenario is a dict with:
  {
    "id": str,                    # stable scenario id
    "module": "drk_pipeline",
    "description": str,
    "artifact": dict,              # DRK artifact under test
    "policy_context": dict | None,
    "require_policy_context": bool,
    "require_evidence_refs": bool,
    "skip_schema_check": bool,   # default True — artifact schema mismatch is a known gap
    "expected_failure_class": str | None,
    "_seam_source": { ... },       # provenance: original stress_flag fields
  }

────────────────────────────────────────────────────────────────────────────
Seam 2 — stress_flags → StateMachine scenario inputs
────────────────────────────────────────────────────────────────────────────
Given a list of stress_flags from C3, produce SM scenario dicts suitable
for _run_sm_scenario().

Each output scenario is a dict with:
  {
    "id": str,
    "module": "state_machine",
    "sm_config": dict,
    "sm_from": str,
    "sm_target": str | None,
    "sm_expected_terminal": bool,
    "_seam_source": { ... },
  }

────────────────────────────────────────────────────────────────────────────
Failure-class mapping (reason_code → FailureClass)
────────────────────────────────────────────────────────────────────────────
  POL001 / POL002 / POL003   → POLICY_REJECT
  GVN001 / GVN003            → FAILSAFE_REJECT
  QLT001 / QLT002            → QUALITY_FAIL
  SCH001                     → CONTRACT_FAIL
  _unknown_                  → PIPELINE_ERROR  (conservative; requires manual review)

"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

# ---------------------------------------------------------------------------
# Imports only — no internal module rewriting
# ---------------------------------------------------------------------------

# Import FailureClass from the stress harness so we produce comparable output.
# We import lazily to avoid hard coupling; if the harness module changes,
# this adapter will surface the import error rather than silently misbehave.
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO_ROOT / "src"))

from stress_harness import FailureClass

# ---------------------------------------------------------------------------
# Reason-code → FailureClass mapping
# ---------------------------------------------------------------------------

_REASON_CODE_TO_FAILURE_CLASS: dict[str, str] = {
    "POL001": FailureClass.POLICY_REJECT,
    "POL002": FailureClass.POLICY_REJECT,
    "POL003": FailureClass.POLICY_REJECT,
    "GVN001": FailureClass.FAILSAFE_REJECT,
    "GVN003": FailureClass.FAILSAFE_REJECT,
    "QLT001": FailureClass.QUALITY_FAIL,
    "QLT002": FailureClass.QUALITY_FAIL,
    "SCH001": FailureClass.CONTRACT_FAIL,
}


def _normalize_reason_code(reason_code: Any) -> str:
    """Normalize potentially noisy reason-code input into a stable lookup key."""
    if reason_code is None:
        return "_unknown_"
    return str(reason_code).strip().upper() or "_unknown_"


def _failure_class_for_reason_code(reason_code: str) -> str:
    """Map a C3 reason_code to a FailureClass string."""
    normalized = _normalize_reason_code(reason_code)
    return _REASON_CODE_TO_FAILURE_CLASS.get(normalized, FailureClass.PIPELINE_ERROR)


def _normalize_category_label(category: Any) -> str:
    """Normalize category labels for deterministic branching and bucketing."""
    if category is None:
        return "unknown"

    normalized = str(category).strip().lower()
    normalized = normalized.replace("-", "_").replace(" ", "_")
    while "__" in normalized:
        normalized = normalized.replace("__", "_")

    return normalized or "unknown"


def _has_category_label_hygiene_drift(category: Any) -> bool:
    """Return True when a raw category label is non-canonical or missing."""
    if category is None:
        return True

    raw = str(category)
    return raw != _normalize_category_label(raw)


def _stable_flag_sort_key(flag: dict[str, Any]) -> tuple[str, str, str, str]:
    """Stable, deterministic ordering for seam scenario stitching."""
    return (
        str(flag.get("profile_id", "")),
        str(flag.get("rule_id", "")),
        _normalize_reason_code(flag.get("reason_code")),
        str(flag.get("category", "")),
    )


# ---------------------------------------------------------------------------
# Seam 1: stress_flags → DRK scenarios
# ---------------------------------------------------------------------------

# Minimal artifact skeleton for DRK pipeline scenarios.
# The pipeline evaluates artifact.shape, title, body, and policy fields.
_DRK_ARTIFACT_BASE = {
    "schema_version": "1.0.0",
    "synthetic": True,
    "created_at": "2026-03-26T12:00:00Z",
    "emitted_at": "2026-03-26T12:00:00Z",
}


def stress_flags_to_drk_scenarios(
    stress_flags: list[dict[str, Any]],
    scenario_id_prefix: str = "SEAM-C3",
    default_policy_context: dict[str, Any] | None = None,
    skip_schema_check: bool = True,
) -> list[dict[str, Any]]:
    """
    Convert a list of C3 stress_flags into DRK pipeline scenario dicts.

    Parameters
    ----------
    stress_flags : list[dict]
        List of stress_flag dicts as emitted by C3
        (ProfileAdaptationResult.stress_flags).
    scenario_id_prefix : str
        Prefix for generated scenario IDs. Default "SEAM-C3".
    default_policy_context : dict, optional
        Policy context to use when the stress_flag does not specify one.
        If None, no policy_context is supplied (fail-safe may fire in DRK).
    skip_schema_check : bool, default True
        Pass through to DRK scenario. Set False only when using a
        dedicated stress artifact schema (future work — D2).

    Returns
    -------
    list[dict]
        List of scenario dicts compatible with _run_drk_scenario().

    Example
    -------
    >>> from c3_behavior_adapter import evaluate_profile, get_stress_flags
    >>> from seam_adapter import stress_flags_to_drk_scenarios
    >>> result = evaluate_profile(profile, rules)
    >>> scenarios = stress_flags_to_drk_scenarios(get_stress_flags(result))
    >>> # Scenarios can now be passed to _run_drk_scenario() or
    >>> # added to the stress harness scenario manifest.
    """
    scenarios = []

    for idx, flag in enumerate(sorted(stress_flags, key=_stable_flag_sort_key)):
        flag_reason_code = _normalize_reason_code(flag.get("reason_code"))
        failure_class = _failure_class_for_reason_code(flag_reason_code)
        profile_id = flag.get("profile_id", "unknown")
        rule_id = flag.get("rule_id", "unknown")
        reason = flag.get("reason", "")

        scenario_id = f"{scenario_id_prefix}-{idx + 1:03d}-{rule_id[:16]}"

        # Build a descriptive artifact that will trigger the same violation
        # in the DRK pipeline. The artifact is shaped to exercise the
        # DRK quality / policy / schema evaluation stages.
        artifact = _build_drk_artifact_for_flag(flag, scenario_id)

        # Determine require_policy_context: supply it if the failure_class
        # is POLICY_REJECT or FAILSAFE_REJECT, since those need a policy
        # context to reproduce correctly.
        require_policy_context = failure_class in (
            FailureClass.POLICY_REJECT,
            FailureClass.FAILSAFE_REJECT,
        )

        scenario = {
            "id": scenario_id,
            "module": "drk_pipeline",
            "description": (
                f"Seam C3→DRK: {flag.get('category', 'unknown')} "
                f"flag for profile {profile_id} rule {rule_id} "
                f"(reason_code={flag_reason_code}). "
                f"Original: {reason[:120]}"
            ),
            "artifact": artifact,
            "policy_context": default_policy_context,
            "require_policy_context": require_policy_context,
            "require_evidence_refs": False,
            "skip_schema_check": skip_schema_check,
            "expected_failure_class": failure_class,
            "_seam_source": {
                "profile_id": profile_id,
                "rule_id": rule_id,
                "reason_code": flag_reason_code,
                "category": flag.get("category", "unknown"),
                "effect": flag.get("effect", "unknown"),
                "reason": reason,
            },
        }
        scenarios.append(scenario)

    return scenarios


def _build_drk_artifact_for_flag(flag: dict[str, Any], scenario_id: str) -> dict[str, Any]:
    """Build a DRK artifact designed to reproduce the violation encoded in flag."""
    raw_category = flag.get("category", "unknown")
    category = _normalize_category_label(raw_category)
    reason_code = flag.get("reason_code", "")
    reason = flag.get("reason", "")
    checked_fields = flag.get("checked_fields", [])
    rule_type = flag.get("rule_type", "unknown")

    artifact = dict(_DRK_ARTIFACT_BASE)
    artifact["review_id"] = f"seam_{scenario_id}"

    # Category-specific artifact shaping
    if category == "policy_violation":
        # POL001/POL002/POL003: embed content that triggers policy evaluation
        # e.g., placeholder text, high-risk keywords, missing classification
        artifact["title"] = f"[SEAM TEST: {scenario_id}]"
        artifact["body"] = (
            f"Policy violation trigger: reason_code={reason_code} reason={reason[:200]}. "
            f"This artifact is generated by the C3→DRK seam adapter for adversarial testing."
        )
        artifact["policy_flags"] = {"seam_generated": True, "violation_category": category}

    elif category == "content_quality":
        # QLT001/QLT002: placeholder / low-quality text.
        # Intentionally uses a TODO sentinel so DRK quality rules reliably fire in seam tests.
        artifact["title"] = "[TODO: Fill in title]"
        artifact["body"] = "Lorem ipsum dolor sit amet, consectetur adipiscing elit."
        artifact["quality_notes"] = "Seam-generated placeholder content for quality gate test."

    elif category == "schema_violation":
        # SCH001: deliberately malformed to trigger schema contract failure
        artifact["title"] = f"SEAM SCH001 scenario {scenario_id}"
        artifact["_invalid_field_for_schema"] = True  # extra field not in schema
        # Remove a required field to increase chance of SCH001
        if "created_at" in artifact:
            del artifact["created_at"]

    elif category == "governance":
        # GVN001/GVN003: conflict or fail-safe trigger
        artifact["title"] = f"SEAM governance scenario {scenario_id}"
        artifact["body"] = (
            f"Governance flag: reason_code={reason_code} conflict or fail-safe. "
            f"Fields checked: {checked_fields}. Reason: {reason[:200]}"
        )
        artifact["governance_flags"] = {"seam_generated": True, "conflict": flag.get("conflict_detail")}

    else:
        # Fallback: generic adversarial artifact
        artifact["title"] = f"[SEAM TEST {scenario_id}]"
        artifact["body"] = f"Seam-generated test artifact for reason_code={reason_code}."

    return artifact


# ---------------------------------------------------------------------------
# Seam 2: stress_flags → SM scenarios (lightweight)
# ---------------------------------------------------------------------------

# Minimal SM config used when stress_flags indicate governance conflict
# that could affect state-transition guards.
_DEFAULT_SM_CONFIG = {
    "states": ["idle", "pending", "active", "blocked", "resolved"],
    "initial": "idle",
    "transitions": [
        {"event": "SUBMIT",      "from": "idle",    "to": "pending"},
        {"event": "APPROVE",     "from": "pending", "to": "active"},
        {"event": "REJECT",      "from": "pending", "to": "blocked"},
        {"event": "RESOLVE",     "from": "blocked", "to": "resolved"},
        {"event": "RESET",       "from": "resolved","to": "idle"},
        {"event": "ESCALATE",    "from": "active",  "to": "blocked"},
    ],
    "guards": {},
}


def stress_flags_to_sm_scenarios(
    stress_flags: list[dict[str, Any]],
    scenario_id_prefix: str = "SEAM-C3-SM",
    sm_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Convert C3 stress_flags to StateMachine scenario dicts.

    Only stress_flags with category=governance or reason_code=GVN001/GVN003
    produce SM scenarios, since those are the ones that might affect
    transition guard logic.

    Parameters
    ----------
    stress_flags : list[dict]
        List of stress_flag dicts from C3.
    scenario_id_prefix : str
        Prefix for generated scenario IDs.
    sm_config : dict, optional
        State machine configuration dict. If None, a minimal 5-state config
        is used that is sufficient for guard-coverage testing.

    Returns
    -------
    list[dict]
        List of scenario dicts compatible with _run_sm_scenario().

    Example
    -------
    >>> sm_scenarios = stress_flags_to_sm_scenarios(get_stress_flags(result))
    >>> for sc in sm_scenarios:
    ...     result = _run_sm_scenario(sc)
    ...     assert result["failure_class"] == "PASS"
    """
    scenarios = []

    governance_flags = [
        f for f in sorted(stress_flags, key=_stable_flag_sort_key)
        if _normalize_category_label(f.get("category")) == "governance"
        or _normalize_reason_code(f.get("reason_code")) in ("GVN001", "GVN003")
    ]

    if not governance_flags:
        return scenarios

    config = sm_config or _DEFAULT_SM_CONFIG

    for idx, flag in enumerate(governance_flags):
        profile_id = flag.get("profile_id", "unknown")
        reason_code = _normalize_reason_code(flag.get("reason_code"))
        failure_class = _failure_class_for_reason_code(reason_code)

        scenario_id = f"{scenario_id_prefix}-{idx + 1:03d}"

        # A governance flag with a conflict on a checked_field suggests
        # we should test that the SM guard handles the field transition correctly.
        checked_fields = flag.get("checked_fields", [])

        scenario = {
            "id": scenario_id,
            "module": "state_machine",
            "sm_config": config,
            "sm_from": "pending",
            "sm_target": "active",  # approve transition — guard should allow
            "sm_expected_terminal": False,  # active is not terminal
            "_seam_source": {
                "profile_id": profile_id,
                "reason_code": reason_code,
                "category": flag.get("category", "governance"),
                "checked_fields": checked_fields,
            },
        }
        scenarios.append(scenario)

    return scenarios


def stress_flags_to_harness_scenarios(
    stress_flags: list[dict[str, Any]],
    *,
    default_policy_context: dict[str, Any] | None = None,
    skip_schema_check: bool = True,
    sm_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return a combined lightweight D1/D2 harness scenario list."""
    drk_scenarios = stress_flags_to_drk_scenarios(
        stress_flags,
        default_policy_context=default_policy_context,
        skip_schema_check=skip_schema_check,
    )
    sm_scenarios = stress_flags_to_sm_scenarios(
        stress_flags,
        sm_config=sm_config,
    )
    return drk_scenarios + sm_scenarios


# ---------------------------------------------------------------------------
# Helpers — provenance metadata
# ---------------------------------------------------------------------------

def _canonical_sorted_unique_strings(values: list[Any]) -> list[str]:
    """Return stable, de-duplicated string values with deterministic ordering."""
    canonical = {str(v) for v in values}
    return sorted(canonical, key=lambda s: (s.casefold(), s))


def _raw_category_hygiene_label(value: Any) -> str:
    """Return stable diagnostic labels for raw category-hygiene drift classes."""
    if value is None:
        return "missing"
    return "non_canonical" if _has_category_label_hygiene_drift(value) else "canonical"


_SEAM_PROVENANCE_DIAGNOSTIC_DEFAULTS: dict[str, Any] = {
    "raw_category_label_hygiene_warnings": 0,
    "raw_category_label_hygiene_breakdown": {
        "canonical": 0,
        "non_canonical": 0,
        "missing": 0,
    },
    "raw_category_label_hygiene_warnings_by_category": {},
    "raw_category_label_hygiene_warnings_from_category_map": 0,
    "raw_category_label_hygiene_warning_count_delta": 0,
    "raw_category_label_hygiene_warning_count_consistent": True,
    "raw_category_label_hygiene_breakdown_total": 0,
    "raw_category_label_hygiene_breakdown_total_delta": 0,
    "raw_category_label_hygiene_breakdown_total_consistent": True,
}


def _normalize_seam_provenance_diagnostics(diagnostics: dict[str, Any]) -> dict[str, Any]:
    """Return a complete, schema-stable diagnostics namespace projection."""
    normalized = {key: diagnostics[key] for key in _SEAM_PROVENANCE_DIAGNOSTIC_DEFAULTS}

    breakdown_default = _SEAM_PROVENANCE_DIAGNOSTIC_DEFAULTS[
        "raw_category_label_hygiene_breakdown"
    ]
    breakdown = normalized.get("raw_category_label_hygiene_breakdown")
    if isinstance(breakdown, dict):
        normalized["raw_category_label_hygiene_breakdown"] = {
            key: breakdown.get(key, default)
            for key, default in breakdown_default.items()
        }
    else:
        normalized["raw_category_label_hygiene_breakdown"] = dict(breakdown_default)

    warnings_by_category = normalized.get("raw_category_label_hygiene_warnings_by_category")
    if isinstance(warnings_by_category, dict):
        normalized["raw_category_label_hygiene_warnings_by_category"] = {
            str(cat): count
            for cat, count in sorted(warnings_by_category.items(), key=lambda item: str(item[0]))
        }
    else:
        normalized["raw_category_label_hygiene_warnings_by_category"] = {}

    return normalized


def seam_provenance_diagnostics(summary: dict[str, Any]) -> dict[str, Any]:
    """
    Return seam provenance diagnostics in the forward-compatible namespace.

    This accessor is additive and non-breaking:
      - Prefers ``summary["diagnostics"]`` when present.
      - Falls back to legacy top-level mirror keys when diagnostics is absent.
      - Fills missing namespaced keys from legacy mirrors, if available.

    The returned key order is fixed for deterministic serialization.
    """
    diagnostics = summary.get("diagnostics")
    diagnostics_map = diagnostics if isinstance(diagnostics, dict) else {}

    # Deterministic merge policy for contract continuity:
    #   namespaced diagnostics > legacy mirrors > stable defaults.
    # This keeps tolerant consumers and legacy readers synchronized even when
    # partial summaries are provided by older callers.
    resolved: dict[str, Any] = {}
    for key, default in _SEAM_PROVENANCE_DIAGNOSTIC_DEFAULTS.items():
        resolved[key] = diagnostics_map.get(key, summary.get(key, default))

    return _normalize_seam_provenance_diagnostics(resolved)


def seam_provenance_diagnostics_mirror_consistency(summary: dict[str, Any]) -> dict[str, Any]:
    """
    Compare diagnostics namespace values against legacy top-level mirrors.

    This is diagnostic/tooling-side hardening only (non-breaking):
      - does not mutate ``summary``
      - only checks keys that are present in legacy top-level mirrors
      - emits deterministic, machine-friendly mismatch details

    Useful for catching post-construction drift when callers accidentally
    mutate either ``summary["diagnostics"]`` or mirrored top-level keys.
    """
    diagnostics = seam_provenance_diagnostics(summary)

    checked_keys: list[str] = []
    mismatched_keys: list[str] = []

    for key in _SEAM_PROVENANCE_DIAGNOSTIC_DEFAULTS:
        if key not in summary:
            continue

        checked_keys.append(key)
        if summary.get(key) != diagnostics.get(key):
            mismatched_keys.append(key)

    return {
        "checked_keys": checked_keys,
        "checked_count": len(checked_keys),
        "mismatched_keys": mismatched_keys,
        "mismatch_count": len(mismatched_keys),
        "is_consistent": len(mismatched_keys) == 0,
    }


def project_repaired_seam_provenance_diagnostics_mirrors(
    summary: dict[str, Any],
    *,
    in_place: bool = False,
) -> dict[str, Any]:
    """
    Return a summary projection with legacy diagnostics mirrors repaired.

    Non-breaking helper for callers that detect namespace/top-level drift and
    want a deterministic repair view without mutating by default.

    Parameters
    ----------
    summary : dict
        Seam provenance summary dict.
    in_place : bool, default False
        If True, mutate ``summary`` in place. If False, return a repaired copy.

    Returns
    -------
    dict
        Summary with ``diagnostics`` namespace and legacy top-level mirrors
        realigned from ``seam_provenance_diagnostics(summary)``.
    """
    repaired = summary if in_place else deepcopy(summary)

    diagnostics = seam_provenance_diagnostics(summary)
    repaired_diagnostics = {
        key: diagnostics[key]
        for key in _SEAM_PROVENANCE_DIAGNOSTIC_DEFAULTS
    }

    repaired["diagnostics"] = repaired_diagnostics
    for key, value in repaired_diagnostics.items():
        repaired[key] = value

    return repaired


def seam_provenance_summary(
    drk_scenarios: list[dict[str, Any]],
    sm_scenarios: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Return a summary of what this seam pack covers, for audit trail.

    Example
    -------
    >>> drk = stress_flags_to_drk_scenarios(flags)
    >>> sm  = stress_flags_to_sm_scenarios(flags)
    >>> print(seam_provenance_summary(drk, sm))
    """
    drk_by_category: dict[str, int] = {}
    for sc in drk_scenarios:
        cat = _normalize_category_label(sc["_seam_source"].get("category", "unknown"))
        drk_by_category[cat] = drk_by_category.get(cat, 0) + 1

    # Canonicalize summary ordering so serialized snapshots remain stable even
    # when callers pass pre-built scenario lists in different orders.
    ordered_drk_by_category = {
        cat: drk_by_category[cat]
        for cat in sorted(drk_by_category)
    }

    raw_hygiene_counts = {
        "canonical": 0,
        "non_canonical": 0,
        "missing": 0,
    }
    raw_hygiene_warnings_by_category: dict[str, int] = {}
    for sc in drk_scenarios:
        raw_category = sc["_seam_source"].get("category")
        label = _raw_category_hygiene_label(raw_category)
        raw_hygiene_counts[label] = raw_hygiene_counts.get(label, 0) + 1

        # Additive per-category warning signal: surfaces where upstream
        # category labels are drifting from canonical seam taxonomy.
        # Missing category is conservatively grouped under "unknown".
        if label != "canonical":
            normalized_category = _normalize_category_label(raw_category)
            raw_hygiene_warnings_by_category[normalized_category] = (
                raw_hygiene_warnings_by_category.get(normalized_category, 0) + 1
            )

    ordered_raw_hygiene_warnings_by_category = {
        cat: raw_hygiene_warnings_by_category[cat]
        for cat in sorted(raw_hygiene_warnings_by_category)
    }

    # Diagnostic-only consistency cross-check: aggregate warning count should
    # equal the sum of per-category warning counts.
    aggregate_raw_hygiene_warnings = (
        raw_hygiene_counts["non_canonical"] + raw_hygiene_counts["missing"]
    )
    raw_hygiene_warnings_from_category_map = sum(
        ordered_raw_hygiene_warnings_by_category.values()
    )
    raw_hygiene_warning_count_delta = (
        aggregate_raw_hygiene_warnings - raw_hygiene_warnings_from_category_map
    )

    # Diagnostic-only consistency cross-check: breakdown buckets should
    # account for every DRK scenario exactly once.
    raw_hygiene_breakdown_total = (
        raw_hygiene_counts["canonical"]
        + raw_hygiene_counts["non_canonical"]
        + raw_hygiene_counts["missing"]
    )
    raw_hygiene_breakdown_total_delta = raw_hygiene_breakdown_total - len(drk_scenarios)

    diagnostics = {
        # Diagnostic-only: visibility into upstream category-label hygiene drift
        # while preserving canonicalized category bucketing above.
        "raw_category_label_hygiene_warnings": aggregate_raw_hygiene_warnings,
        # Additive diagnostic granularity for operators debugging upstream
        # seam provenance hygiene regressions. Ordering is fixed for stable
        # serialization in snapshots/log contracts.
        "raw_category_label_hygiene_breakdown": {
            "canonical": raw_hygiene_counts["canonical"],
            "non_canonical": raw_hygiene_counts["non_canonical"],
            "missing": raw_hygiene_counts["missing"],
        },
        # Per-category warning signal for provenance hygiene drift, keyed by
        # canonicalized category label and deterministically ordered.
        "raw_category_label_hygiene_warnings_by_category": ordered_raw_hygiene_warnings_by_category,
        # Diagnostic cross-check fields for seam-health operators.
        "raw_category_label_hygiene_warnings_from_category_map": (
            raw_hygiene_warnings_from_category_map
        ),
        "raw_category_label_hygiene_warning_count_delta": raw_hygiene_warning_count_delta,
        "raw_category_label_hygiene_warning_count_consistent": (
            raw_hygiene_warning_count_delta == 0
        ),
        # Cross-check that canonical/non-canonical/missing buckets partition
        # the DRK seam scenarios without loss or duplication.
        "raw_category_label_hygiene_breakdown_total": raw_hygiene_breakdown_total,
        "raw_category_label_hygiene_breakdown_total_delta": raw_hygiene_breakdown_total_delta,
        "raw_category_label_hygiene_breakdown_total_consistent": (
            raw_hygiene_breakdown_total_delta == 0
        ),
    }

    # Keep legacy mirrors contract-locked to diagnostics namespace by deriving
    # both from the same deterministic key set.
    legacy_mirrors = {key: diagnostics[key] for key in _SEAM_PROVENANCE_DIAGNOSTIC_DEFAULTS}

    return {
        "total_drk_scenarios": len(drk_scenarios),
        "total_sm_scenarios": len(sm_scenarios),
        "drk_scenarios_by_category": ordered_drk_by_category,
        "scenario_ids": _canonical_sorted_unique_strings([sc.get("id", "") for sc in drk_scenarios]),
        # Deterministic ordering is required for stable seam artifacts and
        # cross-module contract checks (e.g., golden snapshots / regen scripts).
        "failure_classes_covered": _canonical_sorted_unique_strings([
            _failure_class_for_reason_code(sc["_seam_source"]["reason_code"])
            for sc in drk_scenarios
        ]),
        # Forward-compatible container for additive seam diagnostics.
        # Tolerant consumers can read only this namespace and ignore top-level
        # diagnostic keys as they evolve.
        "diagnostics": diagnostics,
        # Legacy top-level mirrors retained for non-breaking compatibility.
        **legacy_mirrors,
    }
