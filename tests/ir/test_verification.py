"""Tests for the verification engine."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest
from src.ir.schemas.legal_ir_schema import (
    LegalIRDocument, Source, Provision, Element, SourceLocation,
    Condition, Expression, ProvisionProvenance, CompilationMetadata,
)
from src.ir.schemas.rule_ir_schema import (
    RuleIRDocument, Rule, RuleEvaluation, RuleCondition, VerdictLogic,
    VerdictOutcome, RuleScope, RuleProvenance, CompilationSource,
    RuleCompilationMetadata,
)
from src.ir.passes.verification import (
    VerificationEngine,
    check_element_coverage,
    check_provenance_chain_integrity,
    check_condition_completeness,
    check_verdict_logic_coverage,
    check_no_orphan_rules,
    check_ambiguity_propagation,
    check_hash_chain_valid,
)


def _make_simple_legal_ir():
    """Build a minimal valid Legal IR document."""
    return LegalIRDocument(
        ir_type="legal_ir",
        ir_version="1.0.0",
        document_id="legal-001",
        tenant_id="tenant-001",
        source=Source(
            source_type="ordinance",
            source_document_id="ORD-001",
            source_title="Test",
            source_jurisdiction="Test City",
            effective_date="2024-01-01",
            source_hash="a" + "b" * 63,
        ),
        provisions=[
            Provision(
                provision_id="prov_1",
                provision_type="section",
                provision_order=0,
                source_location=SourceLocation(
                    section="1", text_span_start=0, text_span_end=50,
                    source_text="Must be 18 or older."
                ),
                elements=[
                    Element(
                        element_id="elem_1",
                        element_type="eligibility_condition",
                        source_text="18 or older",
                        conditions=[
                            Condition(
                                condition_id="cond_1",
                                condition_type="prerequisite",
                                expression=Expression(
                                    field="age", operator=">=", value=18,
                                ),
                            )
                        ],
                        confidence=0.95,
                    )
                ],
                provenance=ProvisionProvenance(
                    source_document_id="ORD-001",
                    source_hash="a" + "b" * 63,
                    extraction_method="manual",
                    extracted_at="2024-01-01T00:00:00Z",
                ),
            )
        ],
        compilation_metadata=CompilationMetadata(
            total_provisions=1,
            total_elements=1,
            ambiguity_count=0,
        ),
    )


def _make_simple_rule_ir(legal_ir, **rule_overrides):
    """Build a minimal valid Rule IR document matching the legal IR above."""
    rule_dict = {
        "rule_id": "rule_1",
        "rule_type": "eligibility_determination",
        "description": "Test",
        "source_provision_ids": ["prov_1"],
        "source_element_ids": ["elem_1"],
        "evaluation": RuleEvaluation(
            logic="all_conditions_met",
            conditions=[
                RuleCondition(
                    condition_id="cond_r1",
                    field="age",
                    operator="greater_than_or_equal",
                    value=18,
                    source_element="elem_1",
                    confidence=0.95,
                )
            ],
        ),
        "verdict_logic": VerdictLogic(
            on_all_met=VerdictOutcome(verdict="accept", reason_code="eligible"),
            on_any_failed=VerdictOutcome(verdict="reject", reason_code="not_eligible"),
            on_ambiguous=VerdictOutcome(verdict="needs_review", reason_code="ambiguous"),
        ),
        "priority": 10,
        "scope": RuleScope(
            municipality="tenant-001",
            jurisdiction="Test City",
            effective_date="2024-01-01",
        ),
        "provenance": RuleProvenance(
            source_legal_ir_id="legal-001",
            source_legal_ir_hash=legal_ir.compute_hash(),
            transformation_pass="legal_to_rule_v1",
            pass_version="1.0.0",
        ),
    }
    rule_dict.update(rule_overrides)
    rule = Rule(**rule_dict)

    return RuleIRDocument(
        ir_type="rule_ir",
        ir_version="1.0.0",
        document_id="rule-001",
        tenant_id="tenant-001",
        compilation_source=CompilationSource(
            source_legal_ir_id="legal-001",
            transformation_pass="legal_to_rule_v1",
            pass_version="1.0.0",
            compiled_at="2024-01-01T00:00:00Z",
        ),
        legal_ir_hash=legal_ir.compute_hash(),
        rules=[rule],
        compilation_metadata=RuleCompilationMetadata(
            total_rules=1,
            total_conditions=1,
            ambiguity_propagated_count=0,
            element_coverage=1.0,
        ),
    )


class TestAllChecksPass:

    def test_clean_transformation(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        engine = VerificationEngine()
        result = engine.verify(legal_ir, rule_ir)
        assert result["checks_passed"] == 7
        assert result["checks_failed"] == 0


class TestElementCoverage:

    def test_coverage_pass(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        result = check_element_coverage(legal_ir, rule_ir)
        assert result.passed

    def test_coverage_warning(self):
        """Unreferenced elements produce a warning, not a fatal."""
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        # Modify rule to not reference elem_1 in conditions
        new_conditions = []
        rule_ir = RuleIRDocument(
            ir_type="rule_ir",
            ir_version="1.0.0",
            document_id="rule-002",
            tenant_id="tenant-001",
            compilation_source=rule_ir.compilation_source,
            legal_ir_hash=rule_ir.legal_ir_hash,
            rules=[
                Rule(
                    rule_id="rule_2",
                    rule_type="eligibility_determination",
                    description="No conditions",
                    source_provision_ids=["prov_1"],
                    source_element_ids=[],  # no element refs
                    evaluation=RuleEvaluation(logic="all_conditions_met", conditions=[]),
                    verdict_logic=rule_ir.rules[0].verdict_logic,
                    priority=10,
                    scope=rule_ir.rules[0].scope,
                    provenance=rule_ir.rules[0].provenance,
                )
            ],
            compilation_metadata=rule_ir.compilation_metadata,
        )
        result = check_element_coverage(legal_ir, rule_ir)
        assert not result.passed
        assert "elem_1" in result.affected_ids


class TestProvenanceChainIntegrity:

    def test_valid_chain(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        result = check_provenance_chain_integrity(legal_ir, rule_ir)
        assert result.passed

    def test_broken_chain(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        # Tamper with source_element to point to nonexistent element
        bad_cond = RuleCondition(
            condition_id="cond_bad",
            field="age",
            operator="greater_than_or_equal",
            value=18,
            source_element="nonexistent_element",
            confidence=0.95,
        )
        bad_rule = Rule(
            rule_id="rule_bad",
            rule_type="eligibility_determination",
            description="Bad provenance",
            source_provision_ids=["prov_1"],
            source_element_ids=["nonexistent_element"],
            evaluation=RuleEvaluation(logic="all_conditions_met", conditions=[bad_cond]),
            verdict_logic=rule_ir.rules[0].verdict_logic,
            priority=10,
            scope=rule_ir.rules[0].scope,
            provenance=rule_ir.rules[0].provenance,
        )
        bad_rule_ir = RuleIRDocument(
            ir_type="rule_ir",
            ir_version="1.0.0",
            document_id="rule-bad",
            tenant_id="tenant-001",
            compilation_source=rule_ir.compilation_source,
            legal_ir_hash=rule_ir.legal_ir_hash,
            rules=[bad_rule],
            compilation_metadata=rule_ir.compilation_metadata,
        )
        result = check_provenance_chain_integrity(legal_ir, bad_rule_ir)
        assert not result.passed
        assert "nonexistent_element" in result.affected_ids


class TestHashChainValid:

    def test_valid_hash(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        result = check_hash_chain_valid(legal_ir, rule_ir)
        assert result.passed

    def test_hash_mismatch(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        # Tamper with hash
        bad_ir = RuleIRDocument(
            ir_type="rule_ir",
            ir_version="1.0.0",
            document_id="rule-bad-hash",
            tenant_id="tenant-001",
            compilation_source=rule_ir.compilation_source,
            legal_ir_hash="0" * 64,  # wrong hash
            rules=rule_ir.rules,
            compilation_metadata=rule_ir.compilation_metadata,
        )
        result = check_hash_chain_valid(legal_ir, bad_ir)
        assert not result.passed


class TestVerdictLogicCoverage:

    def test_valid_verdicts(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        result = check_verdict_logic_coverage(rule_ir)
        assert result.passed


class TestNoOrphanRules:

    def test_no_orphans(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        result = check_no_orphan_rules(rule_ir)
        assert result.passed


class TestAmbiguityPropagation:

    def test_no_ambiguity(self):
        legal_ir = _make_simple_legal_ir()
        rule_ir = _make_simple_rule_ir(legal_ir)
        result = check_ambiguity_propagation(legal_ir, rule_ir)
        assert result.passed
