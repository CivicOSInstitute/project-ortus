"""
Verification Engine for IR Transformation.

Seven verification checks:
1. element_coverage — every Legal IR element referenced by >=1 rule
2. provenance_chain_integrity — every rule condition's source_element valid
3. condition_completeness — every condition has required fields
4. verdict_logic_coverage — every rule has all 3 verdict paths
5. no_orphan_rules — every rule references >=1 provision
6. ambiguity_propagation — ambiguous elements have needs_review path
7. hash_chain_valid — rule_ir.legal_ir_hash matches legal_ir hash

Fatal checks (1=false = reject): 2, 3, 4, 5, 6, 7
Warning checks: 1
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.ir.schemas.legal_ir_schema import LegalIRDocument
from src.ir.schemas.rule_ir_schema import RuleIRDocument


@dataclass
class CheckDetail:
    """Result of a single verification check."""
    check_name: str
    passed: bool
    message: str
    affected_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "check_name": self.check_name,
            "passed": self.passed,
            "message": self.message,
            "affected_ids": self.affected_ids,
        }


class VerificationEngine:
    """Runs all verification checks on a transformation result."""

    def verify(self, legal_ir: LegalIRDocument, rule_ir: RuleIRDocument) -> dict:
        """Run all 7 verification checks. Returns summary dict."""
        details: list[CheckDetail] = []

        details.append(check_element_coverage(legal_ir, rule_ir))
        details.append(check_provenance_chain_integrity(legal_ir, rule_ir))
        details.append(check_condition_completeness(rule_ir))
        details.append(check_verdict_logic_coverage(rule_ir))
        details.append(check_no_orphan_rules(rule_ir))
        details.append(check_ambiguity_propagation(legal_ir, rule_ir))
        details.append(check_hash_chain_valid(legal_ir, rule_ir))

        checks_passed = sum(1 for d in details if d.passed)
        checks_failed = sum(1 for d in details if not d.passed)
        warnings = sum(1 for d in details if not d.passed and d.check_name == "element_coverage")

        return {
            "checks_run": len(details),
            "checks_passed": checks_passed,
            "checks_failed": checks_failed,
            "warnings": warnings,
            "details": details,
        }


def check_element_coverage(legal_ir: LegalIRDocument, rule_ir: RuleIRDocument) -> CheckDetail:
    """Check: every Legal IR element is referenced by >=1 rule condition.

    This is a WARNING check — uncovered elements are logged but don't block.
    Some elements (definitions, scope declarations) may not map to conditions.
    """
    all_element_ids = {
        e.element_id for p in legal_ir.provisions for e in p.elements
    }
    referenced_ids: set[str] = set()
    for rule in rule_ir.rules:
        for cond in rule.evaluation.conditions:
            referenced_ids.add(cond.source_element)
        for eid in rule.source_element_ids:
            referenced_ids.add(eid)

    unreferenced = all_element_ids - referenced_ids
    if not unreferenced:
        return CheckDetail(
            check_name="element_coverage",
            passed=True,
            message="All Legal IR elements are referenced by at least one rule",
        )
    return CheckDetail(
        check_name="element_coverage",
        passed=False,
        message=f"{len(unreferenced)} Legal IR element(s) not referenced by any rule",
        affected_ids=sorted(unreferenced),
    )


def check_provenance_chain_integrity(legal_ir: LegalIRDocument, rule_ir: RuleIRDocument) -> CheckDetail:
    """Check: every rule condition's source_element points to a valid Legal IR element.

    FATAL — broken provenance is not acceptable.
    """
    valid_element_ids = {
        e.element_id for p in legal_ir.provisions for e in p.elements
    }
    invalid_refs: list[str] = []
    for rule in rule_ir.rules:
        for cond in rule.evaluation.conditions:
            if cond.source_element not in valid_element_ids:
                invalid_refs.append(cond.source_element)

    if not invalid_refs:
        return CheckDetail(
            check_name="provenance_chain_integrity",
            passed=True,
            message="All rule conditions reference valid Legal IR elements",
        )
    return CheckDetail(
        check_name="provenance_chain_integrity",
        passed=False,
        message=f"{len(invalid_refs)} condition(s) reference invalid Legal IR elements",
        affected_ids=sorted(set(invalid_refs)),
    )


def check_condition_completeness(rule_ir: RuleIRDocument) -> CheckDetail:
    """Check: every condition has field, operator, value, source_element.

    FATAL — incomplete conditions cannot be evaluated.
    """
    incomplete: list[str] = []
    for rule in rule_ir.rules:
        for cond in rule.evaluation.conditions:
            if not cond.field:
                incomplete.append(f"{cond.condition_id}: missing field")
            if not cond.operator:
                incomplete.append(f"{cond.condition_id}: missing operator")
            if cond.value is None:
                incomplete.append(f"{cond.condition_id}: missing value")
            if not cond.source_element:
                incomplete.append(f"{cond.condition_id}: missing source_element")

    if not incomplete:
        return CheckDetail(
            check_name="condition_completeness",
            passed=True,
            message="All conditions have required fields",
        )
    return CheckDetail(
        check_name="condition_completeness",
        passed=False,
        message=f"{len(incomplete)} incomplete condition(s)",
        affected_ids=incomplete,
    )


def check_verdict_logic_coverage(rule_ir: RuleIRDocument) -> CheckDetail:
    """Check: every rule defines all 3 verdicts (accept, reject, needs_review).

    FATAL — missing verdict paths are not acceptable.
    """
    valid_verdicts = {"accept", "reject", "needs_review"}
    missing: list[str] = []
    for rule in rule_ir.rules:
        for path_name, outcome in [
            ("on_all_met", rule.verdict_logic.on_all_met),
            ("on_any_failed", rule.verdict_logic.on_any_failed),
            ("on_ambiguous", rule.verdict_logic.on_ambiguous),
        ]:
            if outcome.verdict not in valid_verdicts:
                missing.append(f"{rule.rule_id}.{path_name}: invalid verdict '{outcome.verdict}'")
            if not outcome.reason_code:
                missing.append(f"{rule.rule_id}.{path_name}: missing reason_code")

    if not missing:
        return CheckDetail(
            check_name="verdict_logic_coverage",
            passed=True,
            message="All rules have valid verdict logic with all 3 paths",
        )
    return CheckDetail(
        check_name="verdict_logic_coverage",
        passed=False,
        message=f"{len(missing)} verdict logic issue(s)",
        affected_ids=missing,
    )


def check_no_orphan_rules(rule_ir: RuleIRDocument) -> CheckDetail:
    """Check: every rule references >=1 provision ID.

    FATAL — orphan rules have no provenance.
    """
    orphans: list[str] = []
    for rule in rule_ir.rules:
        if not rule.source_provision_ids:
            orphans.append(rule.rule_id)

    if not orphans:
        return CheckDetail(
            check_name="no_orphan_rules",
            passed=True,
            message="All rules reference at least one source provision",
        )
    return CheckDetail(
        check_name="no_orphan_rules",
        passed=False,
        message=f"{len(orphans)} orphan rule(s) with no source provisions",
        affected_ids=orphans,
    )


def check_ambiguity_propagation(legal_ir: LegalIRDocument, rule_ir: RuleIRDocument) -> CheckDetail:
    """Check: every ambiguous Legal IR element has a corresponding needs_review path.

    FATAL — unhandled ambiguity is not acceptable.
    """
    ambiguous_element_ids = {
        e.element_id for p in legal_ir.provisions
        for e in p.elements if e.ambiguity is not None
    }

    if not ambiguous_element_ids:
        return CheckDetail(
            check_name="ambiguity_propagation",
            passed=True,
            message="No ambiguous elements in source — check passed trivially",
        )

    # Find rules that cover ambiguous elements and check their on_ambiguous path
    unhandled: list[str] = []
    for rule in rule_ir.rules:
        rule_covers_ambiguous = any(
            eid in ambiguous_element_ids for eid in rule.source_element_ids
        )
        if rule_covers_ambiguous:
            # Check if any condition references the ambiguous element
            for cond in rule.evaluation.conditions:
                if cond.source_element in ambiguous_element_ids:
                    # Check if the rule has a needs_review path
                    if rule.verdict_logic.on_ambiguous.verdict != "needs_review":
                        unhandled.append(
                            f"{rule.rule_id}: ambiguous element {cond.source_element} "
                            f"has on_ambiguous={rule.verdict_logic.on_ambiguous.verdict}, expected needs_review"
                        )

    if not unhandled:
        return CheckDetail(
            check_name="ambiguity_propagation",
            passed=True,
            message=f"All {len(ambiguous_element_ids)} ambiguous elements have needs_review paths",
        )
    return CheckDetail(
        check_name="ambiguity_propagation",
        passed=False,
        message=f"{len(unhandled)} unhandled ambiguous element(s)",
        affected_ids=unhandled,
    )


def check_hash_chain_valid(legal_ir: LegalIRDocument, rule_ir: RuleIRDocument) -> CheckDetail:
    """Check: Rule IR's legal_ir_hash matches Legal IR's compute_hash().

    FATAL — hash mismatch means the chain is broken.
    """
    expected_hash = legal_ir.compute_hash()
    actual_hash = rule_ir.legal_ir_hash

    if actual_hash == expected_hash:
        return CheckDetail(
            check_name="hash_chain_valid",
            passed=True,
            message="Rule IR legal_ir_hash matches Legal IR hash",
        )
    return CheckDetail(
        check_name="hash_chain_valid",
        passed=False,
        message=f"Hash mismatch: expected {expected_hash[:16]}..., got {actual_hash[:16]}...",
        affected_ids=[expected_hash, actual_hash],
    )
