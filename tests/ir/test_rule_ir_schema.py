"""Tests for Rule IR document model and evaluation engine."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest
from src.ir.schemas.rule_ir_schema import (
    RuleIRDocument, Rule, RuleEvaluation, RuleCondition, VerdictLogic,
    VerdictOutcome, RuleScope, RuleProvenance, CompilationSource,
    RuleCompilationMetadata, OPERATORS, LOGIC_TYPES, RULE_TYPES,
)
from src.ir.schemas.legal_ir_schema import IRValidationError


def _make_valid_rule_ir(**overrides) -> dict:
    """Factory for valid Rule IR dict. Uses canonical operator names."""
    doc = {
        "ir_type": "rule_ir",
        "ir_version": "1.0.0",
        "document_id": "rule-doc-001",
        "tenant_id": "tenant-001",
        "compilation_source": {
            "source_legal_ir_id": "legal-ir-001",
            "transformation_pass": "legal_to_rule_v1",
            "pass_version": "1.0.0",
            "compiled_at": "2024-01-01T00:00:00.000000Z",
        },
        "legal_ir_hash": "a" + "b" * 63,
        "rules": [
            {
                "rule_id": "rule_prov_1_main",
                "rule_type": "eligibility_determination",
                "description": "Test eligibility rule",
                "source_provision_ids": ["prov_1"],
                "source_element_ids": ["elem_1", "elem_2"],
                "evaluation": {
                    "logic": "all_conditions_met",
                    "conditions": [
                        {
                            "condition_id": "cond_1",
                            "field": "applicant_age",
                            "operator": "greater_than_or_equal",
                            "value": 18,
                            "source_element": "elem_1",
                            "confidence": 0.95,
                        },
                        {
                            "condition_id": "cond_2",
                            "field": "annual_income",
                            "operator": "less_than",
                            "value": 50000,
                            "source_element": "elem_2",
                            "confidence": 0.90,
                        },
                    ],
                },
                "verdict_logic": {
                    "on_all_met": {"verdict": "accept", "reason_code": "eligible"},
                    "on_any_failed": {"verdict": "reject", "reason_code": "not_eligible"},
                    "on_ambiguous": {"verdict": "needs_review", "reason_code": "ambiguous"},
                },
                "priority": 10,
                "scope": {
                    "municipality": "test-city",
                    "jurisdiction": "Test County",
                    "effective_date": "2024-01-01",
                },
                "provenance": {
                    "source_legal_ir_id": "legal-ir-001",
                    "source_legal_ir_hash": "a" + "b" * 63,
                    "transformation_pass": "legal_to_rule_v1",
                    "pass_version": "1.0.0",
                },
            }
        ],
        "compilation_metadata": {
            "total_rules": 1,
            "total_conditions": 2,
            "ambiguity_propagated_count": 0,
            "element_coverage": 1.0,
        },
    }
    for key, value in overrides.items():
        doc[key] = value
    return doc


class TestRuleIRConstruction:

    def test_from_dict_valid(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        assert doc.ir_type == "rule_ir"
        assert len(doc.rules) == 1

    def test_from_dict_invalid_raises(self):
        data = _make_valid_rule_ir()
        del data["document_id"]
        with pytest.raises(IRValidationError):
            RuleIRDocument.from_dict(data)

    def test_from_dict_invalid_operator(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"][0]["operator"] = "invalid_op"
        with pytest.raises(IRValidationError):
            RuleIRDocument.from_dict(data)


class TestRuleIRRoundtrip:

    def test_to_dict_roundtrip(self):
        original = _make_valid_rule_ir()
        doc = RuleIRDocument.from_dict(original)
        roundtripped = doc.to_dict()
        doc2 = RuleIRDocument.from_dict(roundtripped)
        assert doc.compute_hash() == doc2.compute_hash()


class TestRuleIRHash:

    def test_compute_hash_deterministic(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        hashes = [doc.compute_hash() for _ in range(100)]
        assert len(set(hashes)) == 1

    def test_compute_hash_differs_on_change(self):
        doc1 = RuleIRDocument.from_dict(_make_valid_rule_ir())
        doc2 = RuleIRDocument.from_dict(_make_valid_rule_ir(document_id="different"))
        assert doc1.compute_hash() != doc2.compute_hash()


class TestRuleIRAccessors:

    def test_get_rule(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        rule = doc.get_rule("rule_prov_1_main")
        assert rule is not None
        assert rule.rule_type == "eligibility_determination"

    def test_get_rule_not_found(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        assert doc.get_rule("nonexistent") is None

    def test_get_rules_by_type(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        rules = doc.get_rules_by_type("eligibility_determination")
        assert len(rules) == 1

    def test_source_legal_ir_id(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        assert doc.source_legal_ir_id == "legal-ir-001"


class TestRuleEvaluation:

    def test_evaluate_rule_all_met(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        facts = {"applicant_age": 25, "annual_income": 30000}
        verdict = doc.evaluate_rule("rule_prov_1_main", facts)
        assert verdict is not None
        assert verdict.verdict == "accept"
        assert all(cr.passed for cr in verdict.condition_results)

    def test_evaluate_rule_any_failed(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        facts = {"applicant_age": 16, "annual_income": 30000}
        verdict = doc.evaluate_rule("rule_prov_1_main", facts)
        assert verdict is not None
        assert verdict.verdict == "reject"

    def test_evaluate_rule_missing_field(self):
        """Missing field -> condition fails (fail-safe)."""
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        facts = {"applicant_age": 25}  # missing annual_income
        verdict = doc.evaluate_rule("rule_prov_1_main", facts)
        assert verdict is not None
        assert verdict.verdict == "reject"

    def test_evaluate_rule_not_found(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        assert doc.evaluate_rule("nonexistent", {}) is None

    def test_evaluate_all_priority_order(self):
        data = _make_valid_rule_ir()
        # Add a second rule with higher priority
        high_priority_rule = dict(data["rules"][0])
        high_priority_rule["rule_id"] = "rule_high_priority"
        high_priority_rule["priority"] = 100
        high_priority_rule["rule_type"] = "exemption_evaluation"
        data["rules"].append(high_priority_rule)
        data["compilation_metadata"]["total_rules"] = 2
        doc = RuleIRDocument.from_dict(data)
        verdicts = doc.evaluate_all({"applicant_age": 25, "annual_income": 30000})
        assert len(verdicts) == 2
        assert verdicts[0].rule_id == "rule_high_priority"  # priority 100 first
        assert verdicts[1].rule_id == "rule_prov_1_main"  # priority 10 second


class TestConditionOperators:

    def test_operator_equals(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"] = [
            {"condition_id": "c1", "field": "status", "operator": "equals",
             "value": "active", "source_element": "e1", "confidence": 1.0}
        ]
        doc = RuleIRDocument.from_dict(data)
        v = doc.evaluate_rule("rule_prov_1_main", {"status": "active"})
        assert v.verdict == "accept"

    def test_operator_not_equals(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"] = [
            {"condition_id": "c1", "field": "status", "operator": "not_equals",
             "value": "banned", "source_element": "e1", "confidence": 1.0}
        ]
        doc = RuleIRDocument.from_dict(data)
        v = doc.evaluate_rule("rule_prov_1_main", {"status": "active"})
        assert v.verdict == "accept"

    def test_operator_in(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"] = [
            {"condition_id": "c1", "field": "state", "operator": "in",
             "value": ["CA", "NY", "IL"], "source_element": "e1", "confidence": 1.0}
        ]
        doc = RuleIRDocument.from_dict(data)
        v = doc.evaluate_rule("rule_prov_1_main", {"state": "IL"})
        assert v.verdict == "accept"

    def test_operator_between(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"] = [
            {"condition_id": "c1", "field": "score", "operator": "between",
             "value": [50, 100], "source_element": "e1", "confidence": 1.0}
        ]
        doc = RuleIRDocument.from_dict(data)
        v = doc.evaluate_rule("rule_prov_1_main", {"score": 75})
        assert v.verdict == "accept"

    def test_operator_exists(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"] = [
            {"condition_id": "c1", "field": "certificate", "operator": "exists",
             "value": True, "source_element": "e1", "confidence": 1.0}
        ]
        doc = RuleIRDocument.from_dict(data)
        v = doc.evaluate_rule("rule_prov_1_main", {"certificate": "yes"})
        assert v.verdict == "accept"

    def test_operator_not_exists(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"] = [
            {"condition_id": "c1", "field": "bankruptcy", "operator": "not_exists",
             "value": True, "source_element": "e1", "confidence": 1.0}
        ]
        doc = RuleIRDocument.from_dict(data)
        v = doc.evaluate_rule("rule_prov_1_main", {})
        assert v.verdict == "accept"

    def test_operator_contains(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["conditions"] = [
            {"condition_id": "c1", "field": "tags", "operator": "contains",
             "value": "urgent", "source_element": "e1", "confidence": 1.0}
        ]
        doc = RuleIRDocument.from_dict(data)
        v = doc.evaluate_rule("rule_prov_1_main", {"tags": ["urgent", "review"]})
        assert v.verdict == "accept"


class TestRuleIRValidation:

    def test_valid_document(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        assert doc.validate() == []

    def test_wrong_ir_type(self):
        data = _make_valid_rule_ir(ir_type="wrong")
        with pytest.raises(IRValidationError):
            RuleIRDocument.from_dict(data)

    def test_missing_verdict_path(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["verdict_logic"]["on_ambiguous"]["verdict"] = "invalid"
        with pytest.raises(IRValidationError):
            RuleIRDocument.from_dict(data)

    def test_weighted_threshold_without_weights(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["evaluation"]["logic"] = "weighted_threshold"
        with pytest.raises(IRValidationError):
            RuleIRDocument.from_dict(data)

    def test_orphan_rule(self):
        data = _make_valid_rule_ir()
        data["rules"][0]["source_provision_ids"] = []
        with pytest.raises(IRValidationError):
            RuleIRDocument.from_dict(data)

    def test_immutability(self):
        doc = RuleIRDocument.from_dict(_make_valid_rule_ir())
        with pytest.raises(AttributeError):
            doc.document_id = "changed"
