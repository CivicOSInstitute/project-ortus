"""
C3 — Behavioral Rule Adapter.

Constrains synthetic citizen profiles (from C2) using rule artifacts produced
by the B2/B4 pipeline. Each profile is evaluated against active compiled rules;
violating profiles are flagged with structured reason codes for stress-lane
handoff.

Inputs:
  - Rule artifacts from B2/B4 (rule_artifact.schema.json)
  - Synthetic citizen profiles from C2 (citizen_profile.schema.json)

Outputs:
  - Per-profile adaptation verdicts: {rule_id, rule_type, effect, triggered,
    compliant, reason_code, reason}
  - Summary: compliant / violating count, reason-code breakdown

Design principles:
  - Deterministic: same (rules, profile) → same verdict
  - Zero side-effects: never mutates the input profile
  - Clear reason codes for all violations (from reason_code_taxonomy.json)
  - Extensible: new rule types and operators addable without touching core logic

Run tests:
  pytest tests/test_c3_behavior_adapter.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict

---------------------------------------------------------------------------
H21 — C3 Map Override Governance Guard (Stage 1 / MVP)
---------------------------------------------------------------------------
Runtime map overrides via ``C3_MAP_OVERRIDE_PATH`` are a trust-expanding
action: they change the rule-type → field relevance map that governs what
profiles the C3 adapter processes.  Without controls, a compromised or
accidentally malformed override artifact could silently broaden or narrow
the adapter's scope.

The governance guard adds optional, fail-safe integrity checks to map override
activation:

  1. ``checksum`` (str, optional) — SHA-256 hex digest of the override file.
     If present, the loaded file content is re-hashed and compared.  A mismatch
     causes silent fallback to the current (default or prior) map, preserving
     the last-known-good state.
  2. ``version`` (str, optional) — Semantic version of the override artifact.
     If present alongside ``C3_MAP_OVERRIDE_EXPECTED_VERSION``, the guard
     blocks activation when the versions do not match.  A mismatch causes
     silent fallback, preventing unexpected schema drift.

Both fields are optional.  When omitted, the override activates with the same
behaviour as before H21 (backward-compatible default).

Governance metadata is embedded in the JSON artifact itself::

    {
      "_ortus_governance": {
        "version": "1.0.0",
        "checksum": "sha256:<hex>"
      },
      "always_relevant": [...],
      "field_map": {...}
    }

The top-level keys ``_ortus_governance``, ``always_relevant``, and
``field_map`` are the only keys protected by these checks.
Unknown top-level keys are passed through unchanged (future-proofing).

If ``C3_MAP_OVERRIDE_PATH`` points to a missing or malformed file, the guard
falls back to the current map (defaults or prior override) — never leaves the
system with an empty or partial map.

C3_MAP_OVERRIDE_EXPECTED_VERSION — if set, required version for override activation.
C3_MAP_OVERRIDE_STRICT — if set to "1", checksum mismatch also emits a warning
  to stderr (useful in CI / preflight; does not block operation in prod).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class AdaptationError(ValueError):
    """Raised on internal adapter errors (malformed rule, bad profile, etc.)."""

    def __init__(self, msg: str, rule_id: str | None = None):
        self.rule_id = rule_id
        super().__init__(msg)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Effect(Enum):
    """Rule effect types from rule_artifact.schema.json."""
    MANDATORY = "mandatory"
    PROHIBITED = "prohibited"
    CONDITIONAL = "conditional"
    INFORMATIONAL = "informational"


class ComplianceStatus(Enum):
    """Per-rule compliance result."""
    COMPLIANT = "compliant"
    VIOLATING = "violating"
    NOT_APPLICABLE = "not_applicable"  # rule not relevant to this profile


class AdaptationMode(Enum):
    """Adapter operating mode."""
    #: Evaluate only; produce verdicts without modifying anything.
    ANALYZE = "analyze"
    #: Flag violations clearly; do not alter the profile.
    CONSTRAIN = "constrain"
    #: Auto-correct profiles to satisfy mandatory rules. (Deferred MVP.)
    ADAPT = "adapt"


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class RuleVerdict:
    """Verdict for a single rule evaluated against a single profile."""
    rule_id: str
    rule_type: str
    effect: str
    triggered: bool
    status: str          # ComplianceStatus value
    reason_code: str | None
    reason: str
    # Which profile fields were checked / violated
    checked_fields: list[str] = field(default_factory=list)
    condition_results: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ProfileAdaptationResult:
    """Full adaptation result for one profile."""
    profile_id: str
    mode: str
    overall_status: str  # "compliant" | "violating"
    rule_verdicts: list[RuleVerdict]
    violation_count: int = 0
    compliant_count: int = 0
    reason_codes: list[str] = field(default_factory=list)
    # For stress-lane handoff
    stress_flags: list[dict[str, Any]] = field(default_factory=list)
    adaptation_id: str = ""
    evaluated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "mode": self.mode,
            "overall_status": self.overall_status,
            "violation_count": self.violation_count,
            "compliant_count": self.compliant_count,
            "reason_codes": self.reason_codes,
            "stress_flags": self.stress_flags,
            "adaptation_id": self.adaptation_id,
            "evaluated_at": self.evaluated_at,
            "rule_verdicts": [
                {
                    "rule_id": v.rule_id,
                    "rule_type": v.rule_type,
                    "effect": v.effect,
                    "triggered": v.triggered,
                    "status": v.status,
                    "reason_code": v.reason_code,
                    "reason": v.reason,
                    "checked_fields": v.checked_fields,
                    "condition_results": v.condition_results,
                }
                for v in self.rule_verdicts
            ],
        }


@dataclass
class BatchAdaptationResult:
    """Adaptation results for a batch of profiles."""
    results: list[ProfileAdaptationResult]
    total_violations: int = 0
    total_compliant: int = 0
    reason_code_counts: dict[str, int] = field(default_factory=dict)
    stress_lane_count: int = 0
    total_profiles: int = 0
    mode: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_profiles": self.total_profiles,
            "total_violations": self.total_violations,
            "total_compliant": self.total_compliant,
            "reason_code_counts": self.reason_code_counts,
            "stress_lane_count": self.stress_lane_count,
            "mode": self.mode,
            "results": [r.to_dict() for r in self.results],
        }


# ---------------------------------------------------------------------------
# Condition operators
# ---------------------------------------------------------------------------


def _apply_operator(value: Any, operator: str, threshold: Any) -> bool:
    """Apply a comparison operator; return True if condition is satisfied.

    Edge-value contract:
      - None value → always False (field absent; cannot satisfy any condition)
        except ``exists: False`` where None is the expected absent state.
      - Unknown operator → always False
      - Non-numeric value with numeric operator → False (no silent coercion)
      - Invalid regex pattern → False (not a match)
      - Empty threshold list for ``in``/``not_in`` → ``in`` False, ``not_in`` True
    """
    try:
        if operator == "exists":
            # exists: True → field must be present (value not None)
            # exists: False → field must be absent (value is None)
            return (value is not None) == bool(threshold)
        if value is None:
            return False

        if operator == "eq":
            return value == threshold
        elif operator == "neq":
            return value != threshold
        elif operator == "exists":
            want_exists = bool(threshold)
            return want_exists if value is not None else not want_exists
        elif operator in ("gt", "gte", "lt", "lte"):
            fv, ft = float(value), float(threshold)
            if operator == "gt":
                return fv > ft
            elif operator == "gte":
                return fv >= ft
            elif operator == "lt":
                return fv < ft
            else:  # lte
                return fv <= ft
        elif operator == "in":
            items = threshold if isinstance(threshold, list) else [threshold]
            return value in items
        elif operator == "not_in":
            items = threshold if isinstance(threshold, list) else [threshold]
            return value not in items
        elif operator == "contains":
            if threshold is None:
                return False
            return str(threshold) in str(value)
        elif operator == "matches_regex":
            try:
                return bool(re.search(str(threshold), str(value)))
            except re.error:
                return False
        else:
            return False
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Field extractors
# ---------------------------------------------------------------------------


def _extract_field(profile: dict, field_path: str) -> Any:
    """Extract a dotted field path from a profile dict. Return None if absent."""
    parts = field_path.split(".")
    node = profile
    for part in parts:
        if isinstance(node, dict):
            node = node.get(part)
        else:
            return None
        if node is None:
            return None
    return node


# ---------------------------------------------------------------------------
# Rule relevance filter
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Rule-type map (externalizable)
# ---------------------------------------------------------------------------

# H11: Default inline maps.  These can be overridden at runtime by loading
# artifacts/c3_rule_type_map.json (or a custom path) via _load_rule_type_map().
# The override path is deterministic: when the file is absent or malformed the
# built-in defaults are used unchanged, preserving full backward-compatibility.

_DEFAULT_ALWAYS_RELEVANT_RULE_TYPES: frozenset[str] = frozenset({
    "general_compliance_rule",
    "definition_rule",
    "informational",
})

_DEFAULT_RULE_TYPE_FIELD_MAP: dict[str, list[str]] = {
    "retention_rule":        ["edge_attributes.retention_days", "status"],
    "disposal_rule":         ["edge_attributes.retention_days", "status"],
    "pii_handling_rule":     ["government_ids", "contact"],
    "consent_rule":          ["tags", "demographics", "edge_attributes.enrollment_ids"],
    "access_control_rule":  ["government_ids", "edge_attributes"],
    "encryption_rule":      ["contact", "government_ids"],
    "reporting_rule":       ["tags", "demographics", "edge_attributes"],
    "disclosure_rule":       ["tags", "contact"],
    "breach_response_rule": ["tags", "edge_attributes"],
    "incident_rule":        ["tags"],
    "jurisdiction_rule":    ["edge_attributes.jurisdiction_codes", "demographics.nationality"],
    "general_compliance_rule": ["tags", "demographics", "edge_attributes"],
    # H8: custom/variant rule_type values surfaced in seam work where effect values
    # (mandatory/prohibited/conditional) are also used as rule_type identifiers.
    "mandatory":             ["tags", "demographics", "edge_attributes", "government_ids", "contact"],
    "prohibited":            ["tags", "demographics", "edge_attributes", "government_ids", "contact"],
    "conditional":           ["tags", "demographics", "edge_attributes.enrollment_ids"],
    "schema":                ["tags", "demographics", "edge_attributes", "government_ids", "contact"],
}

# Live map used by _is_rule_relevant — initialized to defaults.
_rule_type_map: dict[str, list[str]] = dict(_DEFAULT_RULE_TYPE_FIELD_MAP)
_always_relevant_rule_types: frozenset[str] = _DEFAULT_ALWAYS_RELEVANT_RULE_TYPES
_active_override_meta: dict[str, Any] = {}


def _load_rule_type_map(map_path: str) -> dict[str, list[str]]:
    """
    Load a rule-type → field-map from a JSON file and install it as the live map.

    The file format is::
        {
            "_ortus_governance": {
                "version": "1.0.0",
                "checksum": "sha256:<hex>"
            },
            "always_relevant": ["general_compliance_rule", "definition_rule", "informational"],
            "field_map": {
                "retention_rule": ["edge_attributes.retention_days", "status"],
                ...
            }
        }

    Governance metadata (``_ortus_governance``) is optional.  When present:
      - ``checksum`` — if set, the file content is re-hashed with SHA-256 and
        compared. A mismatch causes a silent fallback to the current map,
        preserving the last-known-good state.  The string must start with
        ``sha256:``; only the hex portion after the prefix is compared.
      - ``version`` — if ``C3_MAP_OVERRIDE_EXPECTED_VERSION`` is set in the
        environment and the file's version does not match, the guard blocks
        activation and falls back to the current map.

    Unknown top-level keys in ``raw`` are ignored (future-proofing).

    Unknown keys in ``field_map`` are merged with the default map (defaults are
    NOT clobbered — custom entries take precedence for keys they override).
    Missing ``always_relevant`` or ``field_map`` keys use the built-in defaults.

    Returns the installed map dict on success.
    Raises ``FileNotFoundError`` if the file does not exist.
    Raises ``json.JSONDecodeError`` if the file is malformed.
    Raises ``TypeError`` if the loaded values have unexpected types.
    Raises ``ValueError`` if governance validation fails (version mismatch).

    Call ``reset_rule_type_map()`` to restore the built-in defaults at any time.
    """
    global _rule_type_map, _always_relevant_rule_types

    with open(map_path, "rb") as bh:
        file_bytes = bh.read()
    raw = json.loads(file_bytes.decode("utf-8"))

    # ── H21 Governance checks ────────────────────────────────────────────

    governance = raw.get("_ortus_governance", {})
    if isinstance(governance, dict):
        expected_version = os.environ.get("C3_MAP_OVERRIDE_EXPECTED_VERSION", "").strip()
        if expected_version:
            file_version = governance.get("version", "").strip()
            if file_version and file_version != expected_version:
                raise ValueError(
                    f"Map override version mismatch: file has '{file_version}', "
                    f"expected '{expected_version}'."
                )

        checksum_raw = governance.get("checksum", "").strip()
        if checksum_raw:
            # Hash the content WITHOUT _ortus_governance (the checksum covers
            # the payload, not itself).  Use canonical JSON serialisation so
            # the digest is stable regardless of whitespace or key order on disk.
            content_for_hash = {k: v for k, v in raw.items() if k != "_ortus_governance"}
            content_bytes = json.dumps(
                content_for_hash, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
            ).encode("utf-8")
            actual = "sha256:" + hashlib.sha256(content_bytes).hexdigest()
            if not _verify_checksum(actual, checksum_raw):
                strict = os.environ.get("C3_MAP_OVERRIDE_STRICT", "").strip()
                if strict == "1":
                    print(
                        f"[C3 governance] Checksum mismatch for '{map_path}': "
                        f"expected {checksum_raw}, got {actual}",
                        file=sys.stderr,
                    )
                raise ValueError(
                    f"Map override checksum mismatch: "
                    f"expected '{checksum_raw}', got '{actual}'."
                )

    # ── Apply the map ─────────────────────────────────────────────────────

    # Build always_relevant set
    ar_list = raw.get("always_relevant")
    if isinstance(ar_list, list):
        _always_relevant_rule_types = frozenset(ar_list)
    else:
        _always_relevant_rule_types = _DEFAULT_ALWAYS_RELEVANT_RULE_TYPES

    # Merge field_map: start from a copy of defaults, overlay loaded entries
    merged: dict[str, list[str]] = dict(_DEFAULT_RULE_TYPE_FIELD_MAP)
    fm = raw.get("field_map")
    if isinstance(fm, dict):
        for k, v in fm.items():
            if isinstance(v, list):
                merged[k] = v
    _rule_type_map = merged

    # Record override metadata for governance attestation.
    # Only fields that are actually present in the governance block are
    # recorded; absent fields are omitted (not set to None).  This keeps
    # the meta lean and makes it easy to detect which fields were provided.
    global _active_override_meta
    if isinstance(governance, dict) and (governance.get("version") or governance.get("checksum")):
        _active_override_meta = {"map_path": map_path}
        if governance.get("version"):
            _active_override_meta["version"] = governance["version"]
        if governance.get("checksum"):
            _active_override_meta["checksum"] = governance["checksum"]
    else:
        _active_override_meta = {}

    return _rule_type_map


def _verify_checksum(actual: str, expected: str) -> bool:
    """
    Compare two checksum strings.

    Both must start with ``sha256:`` prefix; comparison is case-insensitive
    on the hex portion.  Returns True if they match, False otherwise.
    """
    def _normalise(s: str) -> str:
        s = s.strip()
        prefix = "sha256:"
        if s.startswith(prefix):
            s = s[len(prefix):]
        return s.lower()

    return _normalise(actual) == _normalise(expected)


def reset_rule_type_map() -> None:
    """Restore the built-in rule-type map and always-relevant set.

    Also clears any recorded override metadata (version, checksum, path),
    so ``get_active_override_meta()`` returns an empty dict after reset.
    """
    global _rule_type_map, _always_relevant_rule_types, _active_override_meta
    _rule_type_map = dict(_DEFAULT_RULE_TYPE_FIELD_MAP)
    _always_relevant_rule_types = _DEFAULT_ALWAYS_RELEVANT_RULE_TYPES
    _active_override_meta = {}


def _init_rule_type_map_from_env() -> None:
    """
    Initialize (or leave) the rule-type map based on ``C3_MAP_OVERRIDE_PATH``.

    If the environment variable is set to a non-empty path:
      - Loads that file via ``_load_rule_type_map``.
      - Governance checks (checksum / version) are applied during load.
      - Silently falls back to defaults if the file is absent, malformed,
        or fails governance validation
        (``FileNotFoundError``, ``json.JSONDecodeError``, ``ValueError``,
        ``TypeError``).  The fallback preserves whatever map is currently
        active (built-in defaults or a prior override), so the system never
        ends up with an empty or partially-loaded map.
    If the variable is unset or empty, no action is taken — the built-in
    defaults remain active, preserving full backward compatibility.

    This function is called automatically at module import time.
    Call it explicitly (after ``reset_rule_type_map`` if needed) to re-apply
    the env-driven override.
    """
    map_path = os.environ.get("C3_MAP_OVERRIDE_PATH", "").strip()
    if not map_path:
        return
    try:
        _load_rule_type_map(map_path)
    except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError):
        # Fail-safe: keep whatever map is currently active (defaults or prior)
        pass


# Module-init: apply env override if C3_MAP_OVERRIDE_PATH is set.
_init_rule_type_map_from_env()


# ---------------------------------------------------------------------------
# Rule relevance filter
# ---------------------------------------------------------------------------


def _is_rule_relevant(rule: dict, profile: dict) -> bool:
    """
    Return True if the rule could plausibly apply to this profile.

    Uses rule_type and conditions to decide relevance without
    fully evaluating the rule.
    """
    rule_type = rule.get("rule_type", "")

    # Always-relevant types
    if rule_type in _always_relevant_rule_types:
        return True

    # Check if any mapped fields are present in the profile
    relevant_fields = _rule_type_map.get(rule_type, [])
    for fp in relevant_fields:
        if _extract_field(profile, fp) is not None:
            return True

    # Also check if the rule has no specific conditions (general compliance)
    conditions = rule.get("conditions", [])
    if not conditions:
        return True

    return False


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------


def _evaluate_conditions(
    profile: dict,
    conditions: list[dict[str, Any]],
) -> tuple[bool, list[str], list[dict[str, Any]]]:
    """
    Evaluate all conditions against a profile.

    Returns (all_met, checked_fields, condition_results).
    all_met is True only when every condition passes.
    """
    if not conditions:
        return True, [], []

    checked = []
    results = []
    all_met = True

    for cond in conditions:
        field_path = cond.get("field", "")
        operator = cond.get("operator", "eq")
        threshold = cond.get("value")
        raw_match = cond.get("raw_match", "")

        value = _extract_field(profile, field_path)
        checked.append(field_path)

        # Evaluate via operator helper for consistency.
        # Important edge case: exists=False must pass when the field is absent.
        satisfied = _apply_operator(value, operator, threshold)
        results.append({
            "field": field_path,
            "operator": operator,
            "expected": threshold,
            "actual": value,
            "satisfied": satisfied,
            "raw_match": raw_match,
        })
        if not satisfied:
            all_met = False

    return all_met, checked, results


def _evaluate_triggers(profile: dict, triggers: list[dict[str, Any]]) -> bool:
    """
    Evaluate trigger conditions.

    A rule is "triggered" if ANY trigger matches the profile.
    A trigger is a partial condition (type + trigger text); for citizen profiles
    we check if any profile keyword appears in the trigger text (forward match)
    AND if the trigger text appears in any profile field value (reverse match).
    """
    if not triggers:
        return True  # No triggers → rule always applies

    # Collect all searchable profile text
    tags = _extract_field(profile, "tags") or []
    if not isinstance(tags, list):
        tags = []
    profile_keywords: set[str] = set(t.lower() for t in tags if isinstance(t, str))

    demos = _extract_field(profile, "demographics") or {}
    if isinstance(demos, dict):
        for val in demos.values():
            if val and isinstance(val, str):
                profile_keywords.add(val.lower())
        occupation = demos.get("occupation")
        if occupation and isinstance(occupation, str):
            profile_keywords.add(occupation.lower())

    for trigger in triggers:
        trigger_text = trigger.get("trigger", "").lower()

        # Forward: profile keyword appears in trigger text
        # e.g., profile has tag "civic_participant" → trigger text "civic participant"
        for kw in profile_keywords:
            if kw in trigger_text or trigger_text in kw:
                return True

        # Reverse: trigger text appears in any profile keyword
        # e.g., trigger text "civic_participant" → profile tag "civic_participant"
        if any(trigger_text in kw for kw in profile_keywords):
            return True

    return False


def _make_stress_flag(
    verdict: RuleVerdict,
    profile_id: str,
    reason_code: str,
    reason: str,
) -> dict[str, Any]:
    """Build a stress-lane handoff flag dict."""
    taxonomy = {
        "POL001": "policy_violation",
        "POL003": "policy_violation",
        "POL002": "policy_violation",
        "QLT002": "content_quality",
        "SCH001": "schema_violation",
        "GVN001": "governance",
    }
    return {
        "profile_id": profile_id,
        "rule_id": verdict.rule_id,
        "rule_type": verdict.rule_type,
        "effect": verdict.effect,
        "reason_code": reason_code,
        "reason": reason,
        "category": taxonomy.get(reason_code, "unknown"),
        "checked_fields": verdict.checked_fields,
        "condition_results": verdict.condition_results,
        "requires_stress_lane": True,
    }


def _evaluate_single_rule(
    rule: dict,
    profile: dict,
    mode: AdaptationMode,
) -> RuleVerdict:
    """
    Evaluate one rule against one profile.

    Returns a RuleVerdict with the compliance result.
    """
    rule_id = rule.get("rule_id", "unknown")
    rule_type = rule.get("rule_type", "unknown")
    effect = rule.get("effect", "informational")

    try:
        effect_enum = Effect(effect)
    except ValueError:
        effect_enum = Effect.INFORMATIONAL

    conditions = rule.get("conditions", [])
    triggers = rule.get("triggers", [])

    # Check relevance first
    if not _is_rule_relevant(rule, profile):
        return RuleVerdict(
            rule_id=rule_id,
            rule_type=rule_type,
            effect=effect,
            triggered=False,
            status=ComplianceStatus.NOT_APPLICABLE.value,
            reason_code=None,
            reason=f"Rule {rule_id} ({rule_type}) not applicable to this profile.",
            checked_fields=[],
            condition_results=[],
        )

    # Evaluate triggers
    triggered = _evaluate_triggers(profile, triggers)

    # Evaluate conditions
    all_conditions_met, checked_fields, condition_results = _evaluate_conditions(
        profile, conditions
    )

    # Determine compliance
    if effect_enum == Effect.MANDATORY:
        if not all_conditions_met:
            status = ComplianceStatus.VIOLATING
            reason_code = "POL001"
            missing = [
                f"{c['field']} {c['operator']} {c['expected']}"
                for c in condition_results if not c["satisfied"]
            ]
            reason = (
                f"Mandatory rule {rule_id} violated: "
                + "; ".join(missing)
            )
        else:
            status = ComplianceStatus.COMPLIANT
            reason_code = None
            reason = f"Rule {rule_id} satisfied."

    elif effect_enum == Effect.PROHIBITED:
        # For a prohibited rule, a satisfied condition means the prohibited
        # behavior is occurring (e.g., retention_days < 180 means early disposal
        # IS happening → violation). An unsatisfied condition means the
        # prohibited behavior is not occurring (retention_days >= 180 → compliant).
        if triggered:
            if all_conditions_met:
                # Condition satisfied → prohibited behavior is happening
                status = ComplianceStatus.VIOLATING
                reason_code = "POL001"
                failing = [
                    f"{c['field']} {c['operator']} {c['expected']}"
                    for c in condition_results if c["satisfied"]
                ]
                reason = (
                    f"Prohibited behavior detected by rule {rule_id}: "
                    + ("; ".join(failing) if failing else "all conditions met")
                )
            else:
                # Triggered but condition not met → profile class matches but
                # the specific prohibited behavior is not confirmed
                status = ComplianceStatus.VIOLATING
                reason_code = "POL003"
                unmet = [
                    f"{c['field']} {c['operator']} {c['expected']}"
                    for c in condition_results if not c["satisfied"]
                ]
                reason = (
                    f"Prohibited rule {rule_id} triggered for profile class; "
                    f"unconfirmed conditions: {'; '.join(unmet)}"
                    if unmet
                    else f"Prohibited rule {rule_id} triggered for this profile class."
                )
        else:
            status = ComplianceStatus.COMPLIANT
            reason_code = None
            reason = f"Rule {rule_id} not triggered."

    elif effect_enum == Effect.CONDITIONAL:
        if triggered:
            if not all_conditions_met:
                status = ComplianceStatus.VIOLATING
                reason_code = "POL001"
                reason = f"Conditional rule {rule_id} triggered but conditions not met."
            else:
                status = ComplianceStatus.COMPLIANT
                reason_code = None
                reason = f"Conditional rule {rule_id} triggered and satisfied."
        else:
            status = ComplianceStatus.NOT_APPLICABLE
            reason_code = None
            reason = f"Conditional rule {rule_id} not triggered."

    else:  # INFORMATIONAL
        status = ComplianceStatus.NOT_APPLICABLE
        reason_code = None
        reason = f"Informational rule {rule_id} — no compliance obligation."

    return RuleVerdict(
        rule_id=rule_id,
        rule_type=rule_type,
        effect=effect,
        triggered=triggered,
        status=status.value,
        reason_code=reason_code,
        reason=reason,
        checked_fields=checked_fields,
        condition_results=condition_results,
    )


# ---------------------------------------------------------------------------
# Profile-level evaluation
# ---------------------------------------------------------------------------


def _detect_rule_conflicts(
    rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect competing mandatory/prohibited rules targeting the same field.

    Returns a list of conflict descriptors (may be empty).
    """
    field_effects: dict[str, list[dict[str, str]]] = {}
    for rule in rules:
        effect = rule.get("effect", "")
        if effect not in ("mandatory", "prohibited"):
            continue
        for cond in rule.get("conditions", []):
            fp = cond.get("field", "")
            if fp:
                field_effects.setdefault(fp, []).append({
                    "rule_id": rule.get("rule_id", "unknown"),
                    "effect": effect,
                })

    conflicts: list[dict[str, Any]] = []
    for fp, entries in field_effects.items():
        effects = {e["effect"] for e in entries}
        if "mandatory" in effects and "prohibited" in effects:
            conflicts.append({
                "field": fp,
                "rules": entries,
                "conflict_type": "mandatory_prohibited",
            })
    return conflicts


def _stable_adaptation_id(profile_id: str, rule_ids: list[str]) -> str:
    digest = hashlib.sha256(
        f"{profile_id}:{','.join(sorted(rule_ids))}".encode("utf-8")
    ).hexdigest()[:12]
    return f"adapt_{digest}"


def evaluate_profile(
    profile: dict[str, Any],
    rules: list[dict[str, Any]],
    mode: AdaptationMode = AdaptationMode.CONSTRAIN,
) -> ProfileAdaptationResult:
    """
    Evaluate a single citizen profile against a set of rule artifacts.

    Parameters
    ----------
    profile : dict
        Synthetic citizen profile conforming to citizen_profile.schema.json.
    rules : list[dict]
        Rule artifacts from B2/B4 (rule_artifact.schema.json).
    mode : AdaptationMode, default CONSTRAIN
        Operating mode (ANALYZE or CONSTRAIN; ADAPT is deferred).

    Returns
    -------
    ProfileAdaptationResult
        Per-rule verdicts + overall status + stress-lane flags.
    """
    profile_id = profile.get("profile_id", "unknown")
    rule_ids = [r.get("rule_id", "") for r in rules]
    adaptation_id = _stable_adaptation_id(profile_id, rule_ids)
    evaluated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    verdicts: list[RuleVerdict] = []
    reason_codes: list[str] = []
    stress_flags: list[dict[str, Any]] = []
    violation_count = 0
    compliant_count = 0

    for rule in rules:
        verdict = _evaluate_single_rule(rule, profile, mode)
        verdicts.append(verdict)

        if verdict.status == ComplianceStatus.VIOLATING.value:
            violation_count += 1
            if verdict.reason_code:
                reason_codes.append(verdict.reason_code)
            if verdict.reason_code:
                stress_flags.append(
                    _make_stress_flag(
                        verdict,
                        profile_id,
                        verdict.reason_code,
                        verdict.reason,
                    )
                )
        elif verdict.status == ComplianceStatus.COMPLIANT.value:
            compliant_count += 1

    # Detect rule conflicts (mandatory vs prohibited on same field)
    conflicts = _detect_rule_conflicts(rules)
    for conflict in conflicts:
        reason_code = "GVN001"
        reason = (
            f"Rule conflict on field '{conflict['field']}': "
            + ", ".join(
                f"{e['rule_id']}({e['effect']})" for e in conflict["rules"]
            )
        )
        if reason_code not in reason_codes:
            reason_codes.append(reason_code)
        stress_flags.append({
            "profile_id": profile_id,
            "rule_id": "__conflict__",
            "rule_type": "conflict_detection",
            "effect": "conflict",
            "reason_code": reason_code,
            "reason": reason,
            "category": "governance",
            "checked_fields": [conflict["field"]],
            "condition_results": [],
            "requires_stress_lane": True,
            "conflict_detail": conflict,
        })

    overall_status = "violating" if violation_count > 0 else "compliant"

    result = ProfileAdaptationResult(
        profile_id=profile_id,
        mode=mode.value,
        overall_status=overall_status,
        rule_verdicts=verdicts,
        violation_count=violation_count,
        compliant_count=compliant_count,
        reason_codes=reason_codes,
        stress_flags=stress_flags,
        adaptation_id=adaptation_id,
        evaluated_at=evaluated_at,
    )
    return result


def evaluate_batch(
    profiles: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    mode: AdaptationMode = AdaptationMode.CONSTRAIN,
) -> BatchAdaptationResult:
    """
    Evaluate a batch of profiles against a rule set.

    Parameters
    ----------
    profiles : list[dict]
        List of synthetic citizen profiles.
    rules : list[dict]
        List of rule artifacts.
    mode : AdaptationMode, default CONSTRAIN

    Returns
    -------
    BatchAdaptationResult
        Aggregated results across all profiles.
    """
    results = [evaluate_profile(p, rules, mode) for p in profiles]

    total_violations = sum(1 for r in results if r.overall_status == "violating")
    total_compliant = sum(1 for r in results if r.overall_status == "compliant")
    stress_lane_count = sum(len(r.stress_flags) for r in results)

    reason_code_counts: dict[str, int] = {}
    for result in results:
        for rc in result.reason_codes:
            reason_code_counts[rc] = reason_code_counts.get(rc, 0) + 1

    return BatchAdaptationResult(
        results=results,
        total_violations=total_violations,
        total_compliant=total_compliant,
        reason_code_counts=reason_code_counts,
        stress_lane_count=stress_lane_count,
        total_profiles=len(profiles),
        mode=mode.value,
    )


# ---------------------------------------------------------------------------
# Convenience API
# ---------------------------------------------------------------------------


def constrain_profile(
    profile: dict[str, Any],
    rules: list[dict[str, Any]],
) -> ProfileAdaptationResult:
    """Shortcut: evaluate a single profile in CONSTRAIN mode."""
    return evaluate_profile(profile, rules, mode=AdaptationMode.CONSTRAIN)


def constrain_batch(
    profiles: list[dict[str, Any]],
    rules: list[dict[str, Any]],
) -> BatchAdaptationResult:
    """Shortcut: evaluate a batch in CONSTRAIN mode."""
    return evaluate_batch(profiles, rules, mode=AdaptationMode.CONSTRAIN)


def is_compliant(result: ProfileAdaptationResult) -> bool:
    """Return True if the profile has no violations."""
    return result.overall_status == "compliant"


def get_violations(result: ProfileAdaptationResult) -> list[RuleVerdict]:
    """Return the violating rule verdicts from an adaptation result."""
    return [v for v in result.rule_verdicts if v.status == ComplianceStatus.VIOLATING.value]


def get_stress_flags(result: ProfileAdaptationResult) -> list[dict[str, Any]]:
    """Return stress-lane handoff flags for a violating profile."""
    return result.stress_flags


# ---------------------------------------------------------------------------
# H21 — Map override governance helpers
# ---------------------------------------------------------------------------


def get_active_override_meta() -> dict[str, Any]:
    """
    Return metadata about the currently active map override.

    Returns an empty dict when no override is active (defaults are in use).
    When an override is active and the artifact carries ``_ortus_governance``,
    the returned dict contains at least ``version`` and ``checksum`` if present.

    This is a read-only snapshot; it does not reflect governance state for
    map artifacts loaded outside the override path.
    """
    return dict(_active_override_meta)


def get_rule_type_map() -> dict[str, list[str]]:
    """
    Return the currently installed rule-type → field-map.

    Useful for callers that need to inspect the active map (e.g., for
    debugging, logging, or governance attestation) without touching
    internal state.
    """
    return dict(_rule_type_map)


def get_always_relevant_rule_types() -> frozenset[str]:
    """Return the currently active always-relevant rule-type set."""
    return _always_relevant_rule_types
