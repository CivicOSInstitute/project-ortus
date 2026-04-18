"""
Rule registry — maps (municipality_id, permit_type) → RuleIRDocument.

Unregistered (municipality, permit_type) pairs fall back to a built-in
"pilot pack" that encodes the same thresholds as the legacy _DEFAULT_RULES
in rules_precheck, but expressed as proper Rule IR with RuleCondition
objects so they flow through the standard evaluation engine.

Pilot packs are marked as fallbacks via their document_id prefix and a
"fallback_pilot_pack" warning in compilation_metadata.
"""

from __future__ import annotations

from typing import Optional

from src.ir.schemas.rule_ir_schema import (
    CompilationSource,
    Rule,
    RuleCompilationMetadata,
    RuleCondition,
    RuleEvaluation,
    RuleIRDocument,
    RuleProvenance,
    RuleScope,
    VerdictLogic,
    VerdictOutcome,
)


# Priority tiers used by run_precheck to distinguish blocking (>=10) from
# advisory (<10) rules — a hard-fail escalates the verdict to "fail", while
# advisory failures downgrade to "flag".
PRIORITY_BLOCKING = 10
PRIORITY_ADVISORY = 5

_PILOT_PACK_DOC_PREFIX = "pilot_pack_"
_FALLBACK_WARNING = "fallback_pilot_pack"

_DETERMINISTIC_COMPILED_AT = "2024-01-01T00:00:00.000000+00:00"
_PILOT_PACK_VERSION = "0.1.0"


# --- Registry -----------------------------------------------------------------

_REGISTRY: dict[tuple[str, str], RuleIRDocument] = {}


def register(municipality_id: str, permit_type: str, rule_ir: RuleIRDocument) -> None:
    """Register a RuleIRDocument for a (municipality, permit_type) pair."""
    _REGISTRY[(municipality_id, permit_type)] = rule_ir


def clear() -> None:
    """Clear all registered rule documents (for test isolation)."""
    _REGISTRY.clear()


def load(municipality_id: str, permit_type: str) -> RuleIRDocument:
    """Return the RuleIRDocument for the given pair, or a pilot-pack fallback."""
    rule_ir = _REGISTRY.get((municipality_id, permit_type))
    if rule_ir is not None:
        return rule_ir
    return _build_pilot_pack(permit_type)


def is_fallback(rule_ir: RuleIRDocument) -> bool:
    """True when rule_ir was produced by the built-in pilot pack builder."""
    return rule_ir.document_id.startswith(_PILOT_PACK_DOC_PREFIX) or (
        _FALLBACK_WARNING in rule_ir.compilation_metadata.warnings
    )


# --- Pilot pack construction --------------------------------------------------

def _scope() -> RuleScope:
    return RuleScope(
        municipality="__pilot__",
        jurisdiction="__pilot__",
        effective_date="2024-01-01",
    )


def _prov(rule_id: str) -> RuleProvenance:
    return RuleProvenance(
        source_legal_ir_id=f"pilot_pack::{rule_id}",
        source_legal_ir_hash="",
        transformation_pass="pilot_pack_builder",
        pass_version=_PILOT_PACK_VERSION,
    )


def _blocking_verdict(rule_id: str) -> VerdictLogic:
    return VerdictLogic(
        on_all_met=VerdictOutcome(verdict="accept", reason_code=f"{rule_id}:met"),
        on_any_failed=VerdictOutcome(verdict="reject", reason_code=f"{rule_id}:violated"),
        on_ambiguous=VerdictOutcome(verdict="needs_review", reason_code=f"{rule_id}:ambiguous"),
    )


def _advisory_verdict(rule_id: str) -> VerdictLogic:
    # Advisory rules report reject on failure too — the aggregator distinguishes
    # blocking vs advisory by rule priority, not by the verdict token itself.
    return VerdictLogic(
        on_all_met=VerdictOutcome(verdict="accept", reason_code=f"{rule_id}:met"),
        on_any_failed=VerdictOutcome(verdict="reject", reason_code=f"{rule_id}:advisory"),
        on_ambiguous=VerdictOutcome(verdict="needs_review", reason_code=f"{rule_id}:ambiguous"),
    )


def _cond(rule_id: str, idx: int, field_name: str, operator: str, value) -> RuleCondition:
    return RuleCondition(
        condition_id=f"{rule_id}#c{idx}",
        field=field_name,
        operator=operator,
        value=value,
        source_element=f"pilot_pack::{rule_id}#e{idx}",
        confidence=1.0,
    )


def _rule(
    rule_id: str,
    description: str,
    logic: str,
    conditions: list[RuleCondition],
    priority: int,
    blocking: bool,
) -> Rule:
    return Rule(
        rule_id=rule_id,
        rule_type="compliance_check",
        description=description,
        source_provision_ids=[f"pilot_pack::{rule_id}"],
        source_element_ids=[c.source_element for c in conditions],
        evaluation=RuleEvaluation(logic=logic, conditions=conditions),
        verdict_logic=_blocking_verdict(rule_id) if blocking else _advisory_verdict(rule_id),
        priority=priority,
        scope=_scope(),
        provenance=_prov(rule_id),
        metadata={"blocking": blocking},
    )


def _fence_rules() -> list[Rule]:
    rules = []

    rid = "R:fence:height_limit"
    rules.append(_rule(
        rid,
        "Fence height must not exceed 6 feet",
        logic="all_conditions_met",
        conditions=[_cond(rid, 0, "fence_height_ft", "less_than_or_equal", 6.0)],
        priority=PRIORITY_BLOCKING,
        blocking=True,
    ))

    rid = "R:fence:corner_lot_setback"
    rules.append(_rule(
        rid,
        "Corner lot fences require 25ft setback from intersection",
        # Legacy: passes when NOT corner lot OR fence not in front.
        # Any-of satisfies either escape clause.
        logic="any_condition_met",
        conditions=[
            _cond(rid, 0, "is_corner_lot", "equals", False),
            _cond(rid, 1, "fence_location", "not_equals", "front"),
        ],
        priority=PRIORITY_BLOCKING,
        blocking=True,
    ))

    rid = "R:fence:material_restriction"
    rules.append(_rule(
        rid,
        "Barbed wire and electric fences not permitted in residential zones",
        logic="all_conditions_met",
        conditions=[_cond(rid, 0, "fence_material", "not_in", ["barbed_wire", "electric"])],
        priority=PRIORITY_BLOCKING,
        blocking=True,
    ))

    rid = "R:fence:historic_review"
    rules.append(_rule(
        rid,
        "Fences in historic districts require design review",
        logic="all_conditions_met",
        conditions=[_cond(rid, 0, "is_historic_district", "equals", False)],
        priority=PRIORITY_ADVISORY,
        blocking=False,
    ))

    return rules


def _shed_rules() -> list[Rule]:
    rules = []

    rid = "R:shed:size_limit"
    rules.append(_rule(
        rid,
        "Shed must not exceed 200 sqft without additional permitting",
        logic="all_conditions_met",
        conditions=[_cond(rid, 0, "shed_size_sqft", "less_than_or_equal", 200.0)],
        priority=PRIORITY_BLOCKING,
        blocking=True,
    ))

    rid = "R:shed:setback"
    rules.append(_rule(
        rid,
        "Shed must be at least 5ft from property line",
        logic="all_conditions_met",
        conditions=[_cond(rid, 0, "shed_distance_from_property_line_ft", "greater_than_or_equal", 5.0)],
        priority=PRIORITY_BLOCKING,
        blocking=True,
    ))

    rid = "R:shed:historic_review"
    rules.append(_rule(
        rid,
        "Sheds in historic districts require design review",
        logic="all_conditions_met",
        conditions=[_cond(rid, 0, "is_historic_district", "equals", False)],
        priority=PRIORITY_ADVISORY,
        blocking=False,
    ))

    return rules


def _window_rules() -> list[Rule]:
    rules = []

    rid = "R:window:historic_style"
    rules.append(_rule(
        rid,
        "Windows in historic districts must match original style",
        # Legacy: passes when NOT historic OR window style is historic-matching.
        logic="any_condition_met",
        conditions=[
            _cond(rid, 0, "is_historic_district", "equals", False),
            _cond(rid, 1, "is_historic_window_style", "equals", True),
        ],
        priority=PRIORITY_BLOCKING,
        blocking=True,
    ))

    rid = "R:window:front_facade"
    # Legacy check always returns True (`... or True`) — advisory rule with no
    # enforceable condition. Empty conditions + all_conditions_met evaluates
    # to all_passed=True, mirroring the legacy always-accept semantics.
    rules.append(_rule(
        rid,
        "Front facade windows may require design review",
        logic="all_conditions_met",
        conditions=[],
        priority=PRIORITY_ADVISORY,
        blocking=False,
    ))

    return rules


def _garage_rules() -> list[Rule]:
    rules = []

    rid = "R:garage:street_facing"
    # Legacy check always returns True — advisory with no enforceable condition.
    rules.append(_rule(
        rid,
        "Street-facing garage doors may require design review",
        logic="all_conditions_met",
        conditions=[],
        priority=PRIORITY_ADVISORY,
        blocking=False,
    ))

    rid = "R:garage:historic_review"
    rules.append(_rule(
        rid,
        "Garage doors in historic districts require design review",
        logic="all_conditions_met",
        conditions=[_cond(rid, 0, "is_historic_district", "equals", False)],
        priority=PRIORITY_ADVISORY,
        blocking=False,
    ))

    return rules


_PILOT_PACKS = {
    "fence": _fence_rules,
    "shed": _shed_rules,
    "window_replacement": _window_rules,
    "garage_door_replacement": _garage_rules,
}


def _build_pilot_pack(permit_type: str) -> RuleIRDocument:
    """Build a RuleIRDocument fallback equivalent to legacy _DEFAULT_RULES."""
    builder = _PILOT_PACKS.get(permit_type)
    rules = builder() if builder else []

    total_conditions = sum(len(r.evaluation.conditions) for r in rules)

    return RuleIRDocument(
        ir_type="rule_ir",
        ir_version="1.0.0",
        document_id=f"{_PILOT_PACK_DOC_PREFIX}{permit_type}",
        tenant_id="__pilot__",
        compilation_source=CompilationSource(
            source_legal_ir_id=f"pilot_pack::{permit_type}",
            transformation_pass="pilot_pack_builder",
            pass_version=_PILOT_PACK_VERSION,
            compiled_at=_DETERMINISTIC_COMPILED_AT,
        ),
        # Non-empty placeholder so validate() passes; pilot packs have no
        # source Legal IR to hash against.
        legal_ir_hash="pilot_pack:no_legal_ir",
        rules=rules,
        compilation_metadata=RuleCompilationMetadata(
            total_rules=len(rules),
            total_conditions=total_conditions,
            ambiguity_propagated_count=0,
            element_coverage=1.0,
            warnings=[_FALLBACK_WARNING],
        ),
    )


def rule_is_blocking(rule: Rule) -> bool:
    """True when a rule is a blocking (hard-fail) rule, not advisory."""
    if rule.priority >= PRIORITY_BLOCKING:
        return True
    if rule.metadata.get("blocking") is True:
        return True
    return False
