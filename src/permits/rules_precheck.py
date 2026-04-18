"""
Rules Pre-Check — IR Pipeline Integration for Permit Applications.

Takes a PermitApplication, converts it to facts, evaluates against
the IR-compiled rules for the relevant municipality and permit type,
and returns a structured pre-check result.

This is the bridge between the permit application layer and the
ORTUS governance engine (IR pipeline + DRK).

Does NOT auto-approve or auto-deny. The pre-check result is advisory —
staff always makes the final decision.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

from src.permits.fact_vocabulary import UNSET, VOCABULARY
from src.permits.models.permit import (
    PermitApplication, PermitDetails, PermitType,
)


# ---------------------------------------------------------------------------
# Fact extraction — permit details → DRK-compatible facts
# ---------------------------------------------------------------------------

def extract_facts(application: PermitApplication) -> dict:
    """Convert a PermitApplication into DRK-compatible fact dict.

    Built from :data:`src.permits.fact_vocabulary.VOCABULARY` so every emitted
    field name is a canonical member of the shared vocabulary. Each FactField's
    ``extractor`` returns :data:`UNSET` when the field is not applicable to
    the current permit type — those keys are omitted from the dict.
    """
    facts: dict[str, Any] = {}
    for name, ff in VOCABULARY.items():
        value = ff.extractor(application)
        if value is UNSET:
            continue
        facts[name] = value
    return facts


# ---------------------------------------------------------------------------
# Pre-check result
# ---------------------------------------------------------------------------

class PreCheckResult:
    """Advisory result from rules pre-check. Never auto-approves."""

    def __init__(
        self,
        permit_type: PermitType,
        municipality_id: str,
        verdict: str,  # "pass", "flag", "fail", "error"
        checks: list[dict],
        summary: str,
        facts_evaluated: dict,
        rule_ir_id: str = "",
        rule_ir_hash: str = "",
        legal_ir_hash: str = "",
        fallback: bool = False,
        rule_verdicts: Optional[list] = None,
    ):
        self.permit_type = permit_type
        self.municipality_id = municipality_id
        self.verdict = verdict
        self.checks = checks
        self.summary = summary
        self.facts_evaluated = facts_evaluated
        self.rule_ir_id = rule_ir_id
        self.rule_ir_hash = rule_ir_hash
        self.legal_ir_hash = legal_ir_hash
        self.fallback = fallback
        self.rule_verdicts = rule_verdicts if rule_verdicts is not None else []

    def to_dict(self) -> dict:
        return {
            "permit_type": self.permit_type.value,
            "municipality_id": self.municipality_id,
            "verdict": self.verdict,
            "checks": self.checks,
            "summary": self.summary,
            "facts_evaluated": self.facts_evaluated,
            "auto_decision": False,  # always false — human decides
            "rule_ir_id": self.rule_ir_id,
            "rule_ir_hash": self.rule_ir_hash,
            "legal_ir_hash": self.legal_ir_hash,
            "fallback": self.fallback,
            "rule_verdicts": self.rule_verdicts,
        }


# ---------------------------------------------------------------------------
# Built-in municipal rules (deterministic, no LLM)
# ---------------------------------------------------------------------------

# Default rules for pilot — real deployments load from IR-compiled rules
_DEFAULT_RULES = {
    PermitType.FENCE: [
        {
            "rule_id": "R:fence:height_limit",
            "description": "Fence height must not exceed 6 feet",
            "check": lambda f: (f.get("fence_height_ft") or 0) <= 6.0,
            "blocking": True,
        },
        {
            "rule_id": "R:fence:corner_lot_setback",
            "description": "Corner lot fences require 25ft setback from intersection",
            "check": lambda f: not f.get("is_corner_lot") or f.get("fence_location") != "front",
            "blocking": True,
        },
        {
            "rule_id": "R:fence:material_restriction",
            "description": "Barbed wire and electric fences not permitted in residential zones",
            "check": lambda f: f.get("fence_material", "") not in ("barbed_wire", "electric"),
            "blocking": True,
        },
        {
            "rule_id": "R:fence:historic_review",
            "description": "Fences in historic districts require design review",
            "check": lambda f: not f.get("is_historic_district"),
            "blocking": False,  # advisory flag, not a blocker
        },
    ],
    PermitType.SHED: [
        {
            "rule_id": "R:shed:size_limit",
            "description": "Shed must not exceed 200 sqft without additional permitting",
            "check": lambda f: (f.get("shed_size_sqft") or 0) <= 200.0,
            "blocking": True,
        },
        {
            "rule_id": "R:shed:setback",
            "description": "Shed must be at least 5ft from property line",
            "check": lambda f: (f.get("shed_distance_from_property_line_ft") or 0) >= 5.0,
            "blocking": True,
        },
        {
            "rule_id": "R:shed:historic_review",
            "description": "Sheds in historic districts require design review",
            "check": lambda f: not f.get("is_historic_district"),
            "blocking": False,
        },
    ],
    PermitType.WINDOW_REPLACEMENT: [
        {
            "rule_id": "R:window:historic_style",
            "description": "Windows in historic districts must match original style",
            "check": lambda f: not f.get("is_historic_district") or f.get("is_historic_window_style") is True,
            "blocking": True,
        },
        {
            "rule_id": "R:window:front_facade",
            "description": "Front facade windows may require design review",
            "check": lambda f: f.get("window_location") != "front_facade" or True,
            "blocking": False,  # advisory
        },
    ],
    PermitType.GARAGE_DOOR_REPLACEMENT: [
        {
            "rule_id": "R:garage:street_facing",
            "description": "Street-facing garage doors may require design review",
            "check": lambda f: not f.get("garage_door_facing_street") or True,
            "blocking": False,  # advisory
        },
        {
            "rule_id": "R:garage:historic_review",
            "description": "Garage doors in historic districts require design review",
            "check": lambda f: not f.get("is_historic_district"),
            "blocking": False,
        },
    ],
}


def _aggregate(checks: list[dict]) -> tuple[str, str]:
    """Aggregate per-rule checks into an overall verdict + summary."""
    has_blocking = any(not c["passed"] and c["blocking"] for c in checks)
    has_flag = any(not c["passed"] and not c["blocking"] for c in checks)
    has_needs_review = any(c.get("needs_review") for c in checks)

    if has_blocking:
        blocking = [c["rule_id"] for c in checks if not c["passed"] and c["blocking"]]
        return "fail", f"Blocked by {len(blocking)} rule(s): {', '.join(blocking)}"
    if has_flag or has_needs_review:
        flagged = [
            c["rule_id"]
            for c in checks
            if (not c["passed"] and not c["blocking"]) or c.get("needs_review")
        ]
        return "flag", f"Passed with {len(flagged)} advisory flag(s): {', '.join(flagged)}"
    return "pass", f"All {len(checks)} rules passed"


def _run_legacy_precheck(
    application: PermitApplication,
    rules: dict,
) -> PreCheckResult:
    """Legacy lambda-rule path. Retained for backward compatibility callers
    that pass a custom rules dict keyed by PermitType."""
    permit_type = application.details.permit_type
    facts = extract_facts(application)
    rule_set = rules.get(permit_type, [])

    checks: list[dict] = []
    for rule in rule_set:
        try:
            passed = rule["check"](facts)
        except Exception:
            passed = False
        checks.append({
            "rule_id": rule["rule_id"],
            "description": rule["description"],
            "passed": passed,
            "blocking": rule["blocking"],
        })

    verdict, summary = _aggregate(checks)
    return PreCheckResult(
        permit_type=permit_type,
        municipality_id=application.municipality_id,
        verdict=verdict,
        checks=checks,
        summary=summary,
        facts_evaluated=facts,
    )


def run_precheck(
    application: PermitApplication,
    rules: dict | None = None,
) -> PreCheckResult:
    """Run rules pre-check against a permit application.

    When ``rules`` is None (the default path), loads a compiled RuleIRDocument
    from :mod:`src.permits.rule_registry` and evaluates it via the IR engine.
    Unregistered (municipality, permit_type) pairs fall back to a built-in
    pilot pack marked via ``PreCheckResult.fallback``.

    When ``rules`` is explicitly passed, uses the legacy lambda-rule path —
    preserved so existing callers that injected custom rule dicts keep working.

    Returns an advisory PreCheckResult. Never auto-approves.
    """
    if rules is not None:
        return _run_legacy_precheck(application, rules)

    # Avoid an import cycle at module load — registry uses rule IR schema,
    # which is independent of this module, so a local import is safe.
    from src.permits.rule_registry import is_fallback, load, rule_is_blocking

    permit_type = application.details.permit_type
    facts = extract_facts(application)

    rule_ir = load(application.municipality_id, permit_type.value)
    rules_by_id = {r.rule_id: r for r in rule_ir.rules}
    verdicts = rule_ir.evaluate_all(facts)

    checks: list[dict] = []
    for verdict in verdicts:
        rule = rules_by_id.get(verdict.rule_id)
        blocking = rule_is_blocking(rule) if rule is not None else False
        checks.append({
            "rule_id": verdict.rule_id,
            "description": rule.description if rule is not None else "",
            "passed": verdict.verdict == "accept",
            "blocking": blocking,
            "verdict": verdict.verdict,
            "reason_code": verdict.reason_code,
            "needs_review": verdict.verdict == "needs_review",
        })

    overall_verdict, summary = _aggregate(checks)

    return PreCheckResult(
        permit_type=permit_type,
        municipality_id=application.municipality_id,
        verdict=overall_verdict,
        checks=checks,
        summary=summary,
        facts_evaluated=facts,
        rule_ir_id=rule_ir.document_id,
        rule_ir_hash=rule_ir.compute_hash(),
        legal_ir_hash=rule_ir.legal_ir_hash,
        fallback=is_fallback(rule_ir),
        rule_verdicts=[v.to_dict() for v in verdicts],
    )
