"""
Rule IR Document Model (Dialect 2).

Compiled evaluable rules produced by the Legal IR -> Rule IR transformation.
Deterministic, self-contained, directly consumable by the DRK pipeline.

Immutable after construction. Changes produce a new document.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Optional
import datetime

from src.ir.parser.canonical_json import compute_hash
from src.ir.schemas.legal_ir_schema import IRValidationError


# Deterministic clock used for verdict timestamps so evaluate_all() produces
# reproducible output (important for hashing trace bundles). Tests may override
# via :func:`set_eval_clock`. The default returns a fixed ISO-8601 epoch.
_DETERMINISTIC_EVAL_EPOCH = "2024-01-01T00:00:00.000000+00:00"


def _default_eval_clock() -> str:
    return _DETERMINISTIC_EVAL_EPOCH


_eval_clock: Callable[[], str] = _default_eval_clock


def set_eval_clock(clock: Optional[Callable[[], str]]) -> None:
    """Override the verdict-timestamp clock. Pass None to restore the default."""
    global _eval_clock
    _eval_clock = clock if clock is not None else _default_eval_clock


# --- Enumerated types ---

OPERATORS = frozenset({
    "equals", "not_equals",
    "greater_than", "less_than",
    "greater_than_or_equal", "less_than_or_equal",
    "in", "not_in",
    "contains", "not_contains",
    "between",
    "exists", "not_exists",
})

LOGIC_TYPES = frozenset({
    "all_conditions_met",
    "any_condition_met",
    "majority_conditions_met",
    "weighted_threshold",
    "cascade",
})

RULE_TYPES = frozenset({
    "exemption_evaluation",
    "eligibility_determination",
    "compliance_check",
    "threshold_evaluation",
    "temporal_validation",
    "conflict_resolution",
    "scope_determination",
})

VERDICT_VALUES = frozenset({"accept", "reject", "needs_review"})


# --- Data classes ---

@dataclass(frozen=True)
class VerdictOutcome:
    """One possible verdict result."""
    verdict: str
    reason_code: str

    def to_dict(self) -> dict:
        return {"verdict": self.verdict, "reason_code": self.reason_code}


@dataclass(frozen=True)
class VerdictLogic:
    """Three-path verdict: accept, reject, needs_review."""
    on_all_met: VerdictOutcome
    on_any_failed: VerdictOutcome
    on_ambiguous: VerdictOutcome

    def to_dict(self) -> dict:
        return {
            "on_all_met": self.on_all_met.to_dict(),
            "on_any_failed": self.on_any_failed.to_dict(),
            "on_ambiguous": self.on_ambiguous.to_dict(),
        }


@dataclass(frozen=True)
class RuleCondition:
    """A single condition within a rule evaluation."""
    condition_id: str
    field: str
    operator: str
    value: Any
    source_element: str  # Legal IR element_id — provenance link
    confidence: float
    weight: Optional[float] = None  # Required when logic = "weighted_threshold"

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "condition_id": self.condition_id,
            "field": self.field,
            "operator": self.operator,
            "value": self.value,
            "source_element": self.source_element,
            "confidence": self.confidence,
        }
        if self.weight is not None:
            d["weight"] = self.weight
        return d


@dataclass(frozen=True)
class RuleEvaluation:
    """Evaluation logic and conditions for a rule."""
    logic: str
    conditions: list[RuleCondition]

    def to_dict(self) -> dict:
        return {
            "logic": self.logic,
            "conditions": [c.to_dict() for c in self.conditions],
        }


@dataclass(frozen=True)
class RuleScope:
    """Scope constraints for a rule."""
    municipality: str
    jurisdiction: str
    effective_date: str
    expiry_date: Optional[str] = None

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "municipality": self.municipality,
            "jurisdiction": self.jurisdiction,
            "effective_date": self.effective_date,
        }
        if self.expiry_date is not None:
            d["expiry_date"] = self.expiry_date
        return d


@dataclass(frozen=True)
class RuleProvenance:
    """Provenance linking back to source Legal IR."""
    source_legal_ir_id: str
    source_legal_ir_hash: str
    transformation_pass: str
    pass_version: str

    def to_dict(self) -> dict:
        return {
            "source_legal_ir_id": self.source_legal_ir_id,
            "source_legal_ir_hash": self.source_legal_ir_hash,
            "transformation_pass": self.transformation_pass,
            "pass_version": self.pass_version,
        }


@dataclass(frozen=True)
class Rule:
    """A compiled evaluable rule."""
    rule_id: str
    rule_type: str
    description: str
    source_provision_ids: list[str]
    source_element_ids: list[str]
    evaluation: RuleEvaluation
    verdict_logic: VerdictLogic
    priority: int
    scope: RuleScope
    provenance: RuleProvenance
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {
            "rule_id": self.rule_id,
            "rule_type": self.rule_type,
            "description": self.description,
            "source_provision_ids": self.source_provision_ids,
            "source_element_ids": self.source_element_ids,
            "evaluation": self.evaluation.to_dict(),
            "verdict_logic": self.verdict_logic.to_dict(),
            "priority": self.priority,
            "scope": self.scope.to_dict(),
            "provenance": self.provenance.to_dict(),
        }
        if self.metadata:
            d["metadata"] = self.metadata
        return d


@dataclass(frozen=True)
class ConditionResult:
    """Result of evaluating a single condition against facts."""
    condition_id: str
    passed: bool
    actual_value: Any
    expected_value: Any
    operator: str

    def to_dict(self) -> dict:
        return {
            "condition_id": self.condition_id,
            "passed": self.passed,
            "actual_value": self.actual_value,
            "expected_value": self.expected_value,
            "operator": self.operator,
        }


@dataclass(frozen=True)
class RuleVerdict:
    """Verdict from evaluating a rule against facts."""
    rule_id: str
    verdict: str
    reason_code: str
    condition_results: list[ConditionResult]
    evaluation_timestamp: str

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "verdict": self.verdict,
            "reason_code": self.reason_code,
            "condition_results": [cr.to_dict() for cr in self.condition_results],
            "evaluation_timestamp": self.evaluation_timestamp,
        }


@dataclass(frozen=True)
class CompilationSource:
    """Source info for the Rule IR compilation."""
    source_legal_ir_id: str
    transformation_pass: str
    pass_version: str
    compiled_at: str

    def to_dict(self) -> dict:
        return {
            "source_legal_ir_id": self.source_legal_ir_id,
            "transformation_pass": self.transformation_pass,
            "pass_version": self.pass_version,
            "compiled_at": self.compiled_at,
        }


@dataclass(frozen=True)
class RuleCompilationMetadata:
    """Metadata about the Rule IR compilation."""
    total_rules: int
    total_conditions: int
    ambiguity_propagated_count: int
    element_coverage: float
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "total_rules": self.total_rules,
            "total_conditions": self.total_conditions,
            "ambiguity_propagated_count": self.ambiguity_propagated_count,
            "element_coverage": self.element_coverage,
        }
        if self.warnings:
            d["warnings"] = self.warnings
        return d


@dataclass(frozen=True)
class RuleIRDocument:
    """Dialect 2: Compiled evaluable rules.

    Immutable after construction. Use from_dict() to construct.
    evaluate_rule() and evaluate_all() provide deterministic evaluation.
    """
    ir_type: str
    ir_version: str
    document_id: str
    tenant_id: str
    compilation_source: CompilationSource
    legal_ir_hash: str
    rules: list[Rule]
    compilation_metadata: RuleCompilationMetadata

    def to_dict(self) -> dict:
        return {
            "ir_type": self.ir_type,
            "ir_version": self.ir_version,
            "document_id": self.document_id,
            "tenant_id": self.tenant_id,
            "compilation_source": self.compilation_source.to_dict(),
            "legal_ir_hash": self.legal_ir_hash,
            "rules": [r.to_dict() for r in self.rules],
            "compilation_metadata": self.compilation_metadata.to_dict(),
        }

    def validate(self) -> list[str]:
        """Validate document structure. Returns list of errors (empty = valid)."""
        errors: list[str] = []

        if self.ir_type != "rule_ir":
            errors.append(f"ir_type must be 'rule_ir', got '{self.ir_type}'")
        if not self.document_id:
            errors.append("document_id is required")
        if not self.tenant_id:
            errors.append("tenant_id is required")
        if not self.legal_ir_hash:
            errors.append("legal_ir_hash is required")

        rule_ids: set[str] = set()
        for rule in self.rules:
            if not rule.rule_id:
                errors.append("rule.rule_id is required")
            if rule.rule_id in rule_ids:
                errors.append(f"duplicate rule_id: {rule.rule_id}")
            rule_ids.add(rule.rule_id)

            if rule.rule_type not in RULE_TYPES:
                errors.append(f"rule.rule_type '{rule.rule_type}' not in {sorted(RULE_TYPES)}")
            if not rule.source_provision_ids:
                errors.append(f"rule {rule.rule_id} must have at least one source_provision_id")

            # Verdict logic must have all three paths
            for path_name, outcome in [
                ("on_all_met", rule.verdict_logic.on_all_met),
                ("on_any_failed", rule.verdict_logic.on_any_failed),
                ("on_ambiguous", rule.verdict_logic.on_ambiguous),
            ]:
                if outcome.verdict not in VERDICT_VALUES:
                    errors.append(f"rule {rule.rule_id} verdict_logic.{path_name}.verdict '{outcome.verdict}' not in {sorted(VERDICT_VALUES)}")

            # Evaluation logic validation
            if rule.evaluation.logic not in LOGIC_TYPES:
                errors.append(f"rule {rule.rule_id} evaluation.logic '{rule.evaluation.logic}' not in {sorted(LOGIC_TYPES)}")

            # Weighted threshold requires weights
            if rule.evaluation.logic == "weighted_threshold":
                for cond in rule.evaluation.conditions:
                    if cond.weight is None:
                        errors.append(f"rule {rule.rule_id} condition {cond.condition_id} must have weight for weighted_threshold logic")

            for cond in rule.evaluation.conditions:
                if cond.operator not in OPERATORS:
                    errors.append(f"condition operator '{cond.operator}' not in {sorted(OPERATORS)}")
                if not (0.0 <= cond.confidence <= 1.0):
                    errors.append(f"condition confidence {cond.confidence} out of range [0.0, 1.0] for {cond.condition_id}")

        return errors

    def compute_hash(self) -> str:
        return compute_hash(self.to_dict())

    def get_rule(self, rule_id: str) -> Optional[Rule]:
        for r in self.rules:
            if r.rule_id == rule_id:
                return r
        return None

    def get_rules_by_type(self, rule_type: str) -> list[Rule]:
        return [r for r in self.rules if r.rule_type == rule_type]

    def get_ambiguous_rules(self) -> list[Rule]:
        """Rules where the on_ambiguous path would be triggered."""
        return [r for r in self.rules if r.verdict_logic.on_ambiguous.verdict == "needs_review"]

    def evaluate_rule(self, rule_id: str, facts: dict) -> Optional[RuleVerdict]:
        """Evaluate a single rule against facts. Deterministic."""
        rule = self.get_rule(rule_id)
        if rule is None:
            return None
        return _evaluate_single_rule(rule, facts)

    def evaluate_all(self, facts: dict) -> list[RuleVerdict]:
        """Evaluate all rules against facts. Returns sorted by priority (desc)."""
        sorted_rules = sorted(self.rules, key=lambda r: r.priority, reverse=True)
        return [_evaluate_single_rule(r, facts) for r in sorted_rules]

    @property
    def rule_count(self) -> int:
        return len(self.rules)

    @property
    def source_legal_ir_id(self) -> str:
        return self.compilation_source.source_legal_ir_id

    @classmethod
    def from_dict(cls, data: dict) -> RuleIRDocument:
        """Construct from a dict. Validates and raises IRValidationError on failure."""
        try:
            doc = _build_rule_ir(data)
        except KeyError as e:
            raise IRValidationError([f"missing required field: {e}"]) from e
        errors = doc.validate()
        if errors:
            raise IRValidationError(errors)
        return doc


# --- Evaluation engine ---

def _evaluate_condition(condition: RuleCondition, facts: dict) -> ConditionResult:
    """Evaluate a single condition against facts. Deterministic and fail-safe."""
    op = condition.operator
    field = condition.field
    value = condition.value

    # exists/not_exists don't need the field value
    if op == "exists":
        passed = field in facts
        return ConditionResult(
            condition_id=condition.condition_id,
            passed=passed,
            actual_value=facts.get(field),
            expected_value=value,
            operator=op,
        )
    if op == "not_exists":
        passed = field not in facts
        return ConditionResult(
            condition_id=condition.condition_id,
            passed=passed,
            actual_value=None,
            expected_value=value,
            operator=op,
        )

    # All other operators: missing field -> fail (fail-safe default)
    if field not in facts:
        return ConditionResult(
            condition_id=condition.condition_id,
            passed=False,
            actual_value=None,
            expected_value=value,
            operator=op,
        )

    actual = facts[field]
    passed = False

    if op == "equals":
        passed = actual == value
    elif op == "not_equals":
        passed = actual != value
    elif op == "greater_than":
        passed = actual > value
    elif op == "less_than":
        passed = actual < value
    elif op == "greater_than_or_equal":
        passed = actual >= value
    elif op == "less_than_or_equal":
        passed = actual <= value
    elif op == "in":
        passed = actual in value
    elif op == "not_in":
        passed = actual not in value
    elif op == "contains":
        passed = value in actual
    elif op == "not_contains":
        passed = value not in actual
    elif op == "between":
        passed = value[0] <= actual <= value[1]

    return ConditionResult(
        condition_id=condition.condition_id,
        passed=passed,
        actual_value=actual,
        expected_value=value,
        operator=op,
    )


def _evaluate_single_rule(rule: Rule, facts: dict) -> RuleVerdict:
    """Evaluate a single rule against facts. Deterministic."""
    condition_results = [_evaluate_condition(c, facts) for c in rule.evaluation.conditions]
    all_passed = all(cr.passed for cr in condition_results)
    any_failed = any(not cr.passed for cr in condition_results)
    has_ambiguous = any(
        e.ambiguity is not None
        for e in _get_source_elements(rule)
    ) if hasattr(rule, '_source_elements') else False

    # Determine which verdict path to take
    logic = rule.evaluation.logic

    if logic == "all_conditions_met":
        if all_passed:
            outcome = rule.verdict_logic.on_all_met
        elif any_failed:
            outcome = rule.verdict_logic.on_any_failed
        else:
            outcome = rule.verdict_logic.on_ambiguous
    elif logic == "any_condition_met":
        any_passed = any(cr.passed for cr in condition_results)
        if any_passed:
            outcome = rule.verdict_logic.on_all_met
        elif all(not cr.passed for cr in condition_results) and len(condition_results) > 0:
            outcome = rule.verdict_logic.on_any_failed
        else:
            outcome = rule.verdict_logic.on_ambiguous
    elif logic == "majority_conditions_met":
        passed_count = sum(1 for cr in condition_results if cr.passed)
        if passed_count > len(condition_results) / 2:
            outcome = rule.verdict_logic.on_all_met
        else:
            outcome = rule.verdict_logic.on_any_failed
    elif logic == "weighted_threshold":
        total_weight = sum(c.weight or 0 for c in rule.evaluation.conditions)
        passed_weight = sum(
            c.weight or 0 for c, cr in zip(rule.evaluation.conditions, condition_results) if cr.passed
        )
        if total_weight > 0 and passed_weight / total_weight > 0.5:
            outcome = rule.verdict_logic.on_all_met
        else:
            outcome = rule.verdict_logic.on_any_failed
    elif logic == "cascade":
        # Evaluate in order, stop at first failure
        outcome = rule.verdict_logic.on_all_met
        for cr in condition_results:
            if not cr.passed:
                outcome = rule.verdict_logic.on_any_failed
                break
    else:
        outcome = rule.verdict_logic.on_ambiguous

    return RuleVerdict(
        rule_id=rule.rule_id,
        verdict=outcome.verdict,
        reason_code=outcome.reason_code,
        condition_results=condition_results,
        evaluation_timestamp=_eval_clock(),
    )


def _get_source_elements(rule: Rule) -> list:
    """Placeholder — in full integration, this would resolve source elements."""
    return []


# --- Builder ---

def _build_rule_ir(data: dict) -> RuleIRDocument:
    """Internal builder — no validation, just construction."""
    csrc = data.get("compilation_source", {})
    compilation_source = CompilationSource(
        source_legal_ir_id=csrc.get("source_legal_ir_id", ""),
        transformation_pass=csrc.get("transformation_pass", ""),
        pass_version=csrc.get("pass_version", ""),
        compiled_at=csrc.get("compiled_at", ""),
    )

    rules = []
    for rdata in data.get("rules", []):
        conditions = []
        for cdata in rdata.get("evaluation", {}).get("conditions", []):
            conditions.append(RuleCondition(
                condition_id=cdata["condition_id"],
                field=cdata["field"],
                operator=cdata["operator"],
                value=cdata["value"],
                source_element=cdata["source_element"],
                confidence=cdata["confidence"],
                weight=cdata.get("weight"),
            ))

        evaluation = RuleEvaluation(
            logic=rdata["evaluation"]["logic"],
            conditions=conditions,
        )

        vldata = rdata["verdict_logic"]
        verdict_logic = VerdictLogic(
            on_all_met=VerdictOutcome(**vldata["on_all_met"]),
            on_any_failed=VerdictOutcome(**vldata["on_any_failed"]),
            on_ambiguous=VerdictOutcome(**vldata["on_ambiguous"]),
        )

        sdata = rdata.get("scope", {})
        scope = RuleScope(
            municipality=sdata.get("municipality", ""),
            jurisdiction=sdata.get("jurisdiction", ""),
            effective_date=sdata.get("effective_date", ""),
            expiry_date=sdata.get("expiry_date"),
        )

        pdata = rdata.get("provenance", {})
        provenance = RuleProvenance(
            source_legal_ir_id=pdata.get("source_legal_ir_id", ""),
            source_legal_ir_hash=pdata.get("source_legal_ir_hash", ""),
            transformation_pass=pdata.get("transformation_pass", ""),
            pass_version=pdata.get("pass_version", ""),
        )

        rules.append(Rule(
            rule_id=rdata["rule_id"],
            rule_type=rdata["rule_type"],
            description=rdata.get("description", ""),
            source_provision_ids=rdata.get("source_provision_ids", []),
            source_element_ids=rdata.get("source_element_ids", []),
            evaluation=evaluation,
            verdict_logic=verdict_logic,
            priority=rdata.get("priority", 0),
            scope=scope,
            provenance=provenance,
        ))

    cmeta = data.get("compilation_metadata", {})
    total_conditions = sum(len(r.evaluation.conditions) for r in rules)
    compilation_metadata = RuleCompilationMetadata(
        total_rules=cmeta.get("total_rules", len(rules)),
        total_conditions=cmeta.get("total_conditions", total_conditions),
        ambiguity_propagated_count=cmeta.get("ambiguity_propagated_count", 0),
        element_coverage=cmeta.get("element_coverage", 1.0),
        warnings=cmeta.get("warnings", []),
    )

    return RuleIRDocument(
        ir_type=data.get("ir_type", "rule_ir"),
        ir_version=data.get("ir_version", "1.0.0"),
        document_id=data["document_id"],
        tenant_id=data["tenant_id"],
        compilation_source=compilation_source,
        legal_ir_hash=data.get("legal_ir_hash", ""),
        rules=rules,
        compilation_metadata=compilation_metadata,
    )
