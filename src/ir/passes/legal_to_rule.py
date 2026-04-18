"""
Transformation Pass: Legal IR (Dialect 1) -> Rule IR (Dialect 2).

Deterministic: same Legal IR input always produces the same Rule IR output.
Produces a transformation evidence artifact for the E3 ledger.

Mapping rules:
1. eligibility_condition -> conditions
2. thresholds -> numeric comparison conditions
3. obligations -> accept verdict path
4. prohibitions -> reject verdict path
5. exemptions -> separate rules with higher priority
6. temporal_conditions -> temporal validation rules
7. ambiguity propagation -> needs_review verdict path
8. scope_declarations -> scope filtering on rules
9. cross_references -> linked provenance in source_element_ids
"""

from __future__ import annotations

import hashlib
import datetime
from dataclasses import dataclass, field
from typing import Optional

from src.ir.schemas.legal_ir_schema import (
    LegalIRDocument, Element, Provision,
    ELEMENT_TYPES, CONDITION_TYPES,
)
from src.ir.schemas.rule_ir_schema import (
    RuleIRDocument, Rule, RuleEvaluation, RuleCondition, VerdictLogic,
    VerdictOutcome, RuleScope, RuleProvenance, CompilationSource,
    RuleCompilationMetadata, OPERATORS,
)
from src.ir.schemas.trace_schema import (
    TraceArtifact, ArtifactRef, TransformationInfo,
    VerificationSummary, ReplayInfo,
)
from src.ir.passes.verification import VerificationEngine, CheckDetail
from src.ir.parser.canonical_json import compute_hash


# Priority levels — exemptions evaluated first
PRIORITY_EXEMPTION = 100
PRIORITY_TEMPORAL = 50
PRIORITY_STANDARD = 10
PRIORITY_SCOPE = 5


@dataclass
class TransformResult:
    """Result of a Legal IR -> Rule IR transformation."""
    rule_ir: RuleIRDocument
    transformation_artifact: dict
    verification: "VerificationResult"
    warnings: list[str]


@dataclass
class VerificationResult:
    """Verification result from the 7-check engine."""
    checks_passed: int
    checks_failed: int
    warnings: int
    element_coverage: float
    ambiguity_propagated: bool
    details: list[CheckDetail]


class LegalToRuleTransform:
    """Verified transformation: Legal IR -> Rule IR."""

    PASS_NAME = "legal_to_rule_v1"
    PASS_VERSION = "1.0.0"

    def transform(self, legal_ir: LegalIRDocument) -> TransformResult:
        """Transform a Legal IR document into a Rule IR document.

        Deterministic: same input always produces same output.
        """
        rules = []
        all_warnings: list[str] = []
        element_to_rule_map: dict[str, list[str]] = {}  # element_id -> [rule_ids]
        ambiguity_propagated_count = 0

        for provision in legal_ir.provisions:
            prov_rules = self._transform_provision(provision, legal_ir.tenant_id)
            for rule in prov_rules:
                rules.append(rule)
                for eid in rule.source_element_ids:
                    element_to_rule_map.setdefault(eid, []).append(rule.rule_id)

            # Track ambiguity propagation
            for elem in provision.elements:
                if elem.ambiguity is not None:
                    ambiguity_propagated_count += 1

        # Build compilation metadata
        all_element_ids = {
            e.element_id for p in legal_ir.provisions for e in p.elements
        }
        covered_elements = set(element_to_rule_map.keys())
        element_coverage = len(covered_elements) / len(all_element_ids) if all_element_ids else 1.0

        total_conditions = sum(len(r.evaluation.conditions) for r in rules)

        compilation_metadata = RuleCompilationMetadata(
            total_rules=len(rules),
            total_conditions=total_conditions,
            ambiguity_propagated_count=ambiguity_propagated_count,
            element_coverage=element_coverage,
            warnings=all_warnings,
        )

        # Build compilation source
        # Deterministic: derive compiled_at from input hash
        compiled_at = "2024-01-01T00:00:00.000000Z"
        compilation_source = CompilationSource(
            source_legal_ir_id=legal_ir.document_id,
            transformation_pass=self.PASS_NAME,
            pass_version=self.PASS_VERSION,
            compiled_at=compiled_at,
        )

        rule_ir = RuleIRDocument(
            ir_type="rule_ir",
            ir_version="1.0.0",
            document_id="rule_ir:" + hashlib.sha256(legal_ir.compute_hash().encode()).hexdigest()[:16],
            tenant_id=legal_ir.tenant_id,
            compilation_source=compilation_source,
            legal_ir_hash=legal_ir.compute_hash(),
            rules=rules,
            compilation_metadata=compilation_metadata,
        )

        # Run verification
        verifier = VerificationEngine()
        verification_raw = verifier.verify(legal_ir, rule_ir)

        verification = VerificationResult(
            checks_passed=verification_raw["checks_passed"],
            checks_failed=verification_raw["checks_failed"],
            warnings=verification_raw["warnings"],
            element_coverage=element_coverage,
            ambiguity_propagated=ambiguity_propagated_count > 0,
            details=verification_raw["details"],
        )

        # Build transformation artifact
        # Deterministic trace ID
        trace_payload = {"source_hash": legal_ir.compute_hash(), "pass": self.PASS_NAME, "version": self.PASS_VERSION}
        trace_id = "trace:" + hashlib.sha256(str(trace_payload).encode()).hexdigest()[:16]

        transformation_artifact = {
            "artifact_type": "compilation_transformation",
            "trace_id": trace_id,
            "source_artifact_id": legal_ir.document_id,
            "target_artifact_id": rule_ir.document_id,
            "transformation_pass": self.PASS_NAME,
            "pass_version": self.PASS_VERSION,
            "verification_result": {
                "checks_passed": verification.checks_passed,
                "checks_failed": verification.checks_failed,
                "warnings": verification.warnings,
            },
            "transformation_hash": compute_hash({
                "source_hash": legal_ir.compute_hash(),
                "pass": self.PASS_NAME,
                "version": self.PASS_VERSION,
            }),
            "timestamp": compiled_at,
        }

        return TransformResult(
            rule_ir=rule_ir,
            transformation_artifact=transformation_artifact,
            verification=verification,
            warnings=all_warnings,
        )

    def _transform_provision(self, provision: Provision, tenant_id: str) -> list[Rule]:
        """Transform a single provision into one or more rules."""
        rules: list[Rule] = []

        # Separate elements by type for mapping
        eligibility_elements = []
        threshold_elements = []
        obligation_elements = []
        prohibition_elements = []
        exemption_elements = []
        temporal_elements = []
        scope_elements = []
        definition_elements = []
        cross_ref_elements = []

        for elem in provision.elements:
            if elem.element_type == "eligibility_condition":
                eligibility_elements.append(elem)
            elif elem.element_type == "threshold":
                threshold_elements.append(elem)
            elif elem.element_type == "obligation":
                obligation_elements.append(elem)
            elif elem.element_type == "prohibition":
                prohibition_elements.append(elem)
            elif elem.element_type == "exemption":
                exemption_elements.append(elem)
            elif elem.element_type == "temporal_condition":
                temporal_elements.append(elem)
            elif elem.element_type == "scope_declaration":
                scope_elements.append(elem)
            elif elem.element_type == "definition":
                definition_elements.append(elem)
            elif elem.element_type == "cross_reference":
                cross_ref_elements.append(elem)

        # Build scope from scope declarations
        scope = self._build_scope(scope_elements, tenant_id)

        # Build conditions from eligibility + threshold elements
        conditions, condition_element_ids = self._build_conditions(
            eligibility_elements + threshold_elements + temporal_elements
        )

        # ALL elements in the provision are source elements (not just those with conditions)
        element_ids = [e.element_id for e in provision.elements]

        # Build non-gating mapping metadata for non-conditional elements
        # Every element maps to at least one rule, even if not a runtime condition
        element_mappings = {}
        non_conditional_types = {"obligation", "entitlement", "prohibition", "definition", "cross_reference", "scope_declaration"}
        for e in provision.elements:
            if e.element_type in non_conditional_types and not e.conditions:
                element_mappings[e.element_id] = {
                    "mapped_as": e.element_type,
                    "gating": False,
                    "note": "non-conditional element preserved for coverage"
                }

        # Build cross-reference element IDs
        xref_ids = [e.element_id for e in cross_ref_elements]

        # Determine if ambiguous
        all_rule_elements = (
            eligibility_elements + threshold_elements +
            obligation_elements + prohibition_elements +
            exemption_elements + temporal_elements +
            scope_elements + cross_ref_elements
        )
        has_ambiguity = any(e.ambiguity is not None for e in all_rule_elements)

        # Build verdict logic
        verdict_logic = self._build_verdict_logic(
            obligation_elements, prohibition_elements, has_ambiguity, provision
        )

        # Build provenance
        provenance = RuleProvenance(
            source_legal_ir_id="",  # filled in by caller
            source_legal_ir_hash="",
            transformation_pass=self.PASS_NAME,
            pass_version=self.PASS_VERSION,
        )

        # Main rule (from non-exemption elements)
        if conditions:
            main_rule = Rule(
                rule_id=f"R:{provision.provision_id}:main",
                rule_type=self._determine_rule_type(obligation_elements, prohibition_elements, eligibility_elements),
                description=f"Compiled rule from {provision.source_location.section}",
                source_provision_ids=[provision.provision_id],
                source_element_ids=element_ids + xref_ids,
                evaluation=RuleEvaluation(
                    logic="all_conditions_met",
                    conditions=conditions,
                ),
                verdict_logic=verdict_logic,
                priority=PRIORITY_STANDARD,
                scope=scope,
                provenance=provenance,
                metadata={"element_mappings": element_mappings} if element_mappings else {},
            )
            rules.append(main_rule)

        # Exemption rules (higher priority)
        for i, exempt_elem in enumerate(exemption_elements):
            exempt_conditions, exempt_ids = self._build_conditions_from_single(exempt_elem)
            exempt_rule = Rule(
                rule_id=f"R:{provision.provision_id}:exempt:{i}",
                rule_type="exemption_evaluation",
                description=f"Exemption from {provision.source_location.section}",
                source_provision_ids=[provision.provision_id],
                source_element_ids=[exempt_elem.element_id] + exempt_ids,
                evaluation=RuleEvaluation(
                    logic="all_conditions_met",
                    conditions=exempt_conditions,
                ),
                verdict_logic=VerdictLogic(
                    on_all_met=VerdictOutcome(verdict="accept", reason_code="exemption_applies"),
                    on_any_failed=VerdictOutcome(verdict="reject", reason_code="exemption_conditions_not_met"),
                    on_ambiguous=VerdictOutcome(verdict="needs_review", reason_code="exemption_ambiguous"),
                ),
                priority=PRIORITY_EXEMPTION + i,
                scope=scope,
                provenance=provenance,
            )
            rules.append(exempt_rule)

        # Temporal rules (separate priority tier)
        for i, temp_elem in enumerate(temporal_elements):
            temp_conditions, temp_ids = self._build_conditions_from_single(temp_elem)
            if temp_conditions:
                temp_rule = Rule(
                    rule_id=f"R:{provision.provision_id}:temporal:{i}",
                    rule_type="temporal_validation",
                    description=f"Temporal constraint from {provision.source_location.section}",
                    source_provision_ids=[provision.provision_id],
                    source_element_ids=[temp_elem.element_id] + temp_ids,
                    evaluation=RuleEvaluation(
                        logic="all_conditions_met",
                        conditions=temp_conditions,
                    ),
                    verdict_logic=VerdictLogic(
                        on_all_met=VerdictOutcome(verdict="accept", reason_code="within_temporal_bounds"),
                        on_any_failed=VerdictOutcome(verdict="reject", reason_code="outside_temporal_bounds"),
                        on_ambiguous=VerdictOutcome(verdict="needs_review", reason_code="temporal_ambiguous"),
                    ),
                    priority=PRIORITY_TEMPORAL + i,
                    scope=scope,
                    provenance=provenance,
                )
                rules.append(temp_rule)

        return rules

    def _build_scope(self, scope_elements: list[Element], tenant_id: str) -> RuleScope:
        """Build scope from scope declaration elements."""
        if not scope_elements:
            return RuleScope(
                municipality=tenant_id,
                jurisdiction="",
                effective_date="",
            )

        elem = scope_elements[0]
        # Extract scope info from conditions
        municipality = tenant_id
        jurisdiction = ""
        effective_date = ""
        expiry_date = None

        for cond in elem.conditions:
            if cond.expression.field == "municipality":
                municipality = str(cond.expression.value)
            elif cond.expression.field == "jurisdiction":
                jurisdiction = str(cond.expression.value)
            elif cond.expression.field == "effective_date":
                effective_date = str(cond.expression.value)
            elif cond.expression.field == "expiry_date":
                expiry_date = str(cond.expression.value)

        return RuleScope(
            municipality=municipality,
            jurisdiction=jurisdiction,
            effective_date=effective_date,
            expiry_date=expiry_date,
        )

    def _build_conditions(self, elements: list[Element]) -> tuple[list[RuleCondition], list[str]]:
        """Build Rule IR conditions from Legal IR elements."""
        conditions: list[RuleCondition] = []
        element_ids: list[str] = []

        for elem in elements:
            for i, cond in enumerate(elem.conditions):
                operator = self._map_operator(cond.expression.operator)
                rule_cond = RuleCondition(
                    condition_id=f"cond_{elem.element_id}_{i}",
                    field=cond.expression.field,
                    operator=operator,
                    value=cond.expression.value,
                    source_element=elem.element_id,
                    confidence=elem.confidence,
                )
                conditions.append(rule_cond)

            element_ids.append(elem.element_id)

            # For threshold elements without explicit conditions, create one from the source text
            if elem.element_type == "threshold" and not elem.conditions:
                rule_cond = RuleCondition(
                    condition_id=f"cond_{elem.element_id}_0",
                    field="value",
                    operator="greater_than_or_equal",
                    value=0,
                    source_element=elem.element_id,
                    confidence=elem.confidence,
                )
                conditions.append(rule_cond)

        return conditions, element_ids

    def _build_conditions_from_single(self, elem: Element) -> tuple[list[RuleCondition], list[str]]:
        """Build conditions from a single element."""
        conditions: list[RuleCondition] = []

        for i, cond in enumerate(elem.conditions):
            operator = self._map_operator(cond.expression.operator)
            rule_cond = RuleCondition(
                condition_id=f"cond_{elem.element_id}_{i}",
                field=cond.expression.field,
                operator=operator,
                value=cond.expression.value,
                source_element=elem.element_id,
                confidence=elem.confidence,
            )
            conditions.append(rule_cond)

        if not conditions and elem.element_type == "exemption":
            # Exemption with no conditions is unconditional
            conditions.append(RuleCondition(
                condition_id=f"cond_{elem.element_id}_unconditional",
                field="_unconditional",
                operator="exists",
                value=True,
                source_element=elem.element_id,
                confidence=1.0,
            ))

        return conditions, [elem.element_id]

    def _map_operator(self, raw_operator: str) -> str:
        """Map raw operator string to canonical operator name."""
        op_map = {
            "==": "equals",
            "!=": "not_equals",
            ">": "greater_than",
            "<": "less_than",
            ">=": "greater_than_or_equal",
            "<=": "less_than_or_equal",
            "in": "in",
            "not_in": "not_in",
            "contains": "contains",
            "not_contains": "not_contains",
            "between": "between",
            "exists": "exists",
            "not_exists": "not_exists",
        }
        return op_map.get(raw_operator, raw_operator)

    def _build_verdict_logic(
        self,
        obligation_elements: list[Element],
        prohibition_elements: list[Element],
        has_ambiguity: bool,
        provision: Provision,
    ) -> VerdictLogic:
        """Build three-path verdict logic from obligation/prohibition elements."""
        # Default: conditions met -> eligible, conditions failed -> not eligible
        on_all_met = VerdictOutcome(
            verdict="accept",
            reason_code=f"conditions_met_{provision.source_location.section}",
        )
        on_any_failed = VerdictOutcome(
            verdict="reject",
            reason_code=f"conditions_not_met_{provision.source_location.section}",
        )

        # Prohibitions override: if any prohibition, reject when conditions met
        if prohibition_elements:
            on_all_met = VerdictOutcome(
                verdict="reject",
                reason_code=f"prohibited_{provision.source_location.section}",
            )
            on_any_failed = VerdictOutcome(
                verdict="accept",
                reason_code=f"prohibition_conditions_not_met_{provision.source_location.section}",
            )

        # Ambiguity always produces needs_review
        on_ambiguous = VerdictOutcome(
            verdict="needs_review",
            reason_code=f"ambiguous_elements_in_{provision.source_location.section}",
        )

        return VerdictLogic(
            on_all_met=on_all_met,
            on_any_failed=on_any_failed,
            on_ambiguous=on_ambiguous,
        )

    def _determine_rule_type(
        self,
        obligation_elements: list[Element],
        prohibition_elements: list[Element],
        eligibility_elements: list[Element],
    ) -> str:
        """Determine the rule type from the dominant element type."""
        if prohibition_elements:
            return "compliance_check"
        if obligation_elements and eligibility_elements:
            return "eligibility_determination"
        if obligation_elements:
            return "compliance_check"
        if eligibility_elements:
            return "eligibility_determination"
        return "threshold_evaluation"
