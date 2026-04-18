"""Tests for the Legal IR -> Rule IR transformation pass."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import json
import pytest
from src.ir.schemas.legal_ir_schema import LegalIRDocument
from src.ir.schemas.rule_ir_schema import RuleIRDocument
from src.ir.passes.legal_to_rule import LegalToRuleTransform
from src.ir.passes.verification import VerificationEngine
from src.ir.parser.canonical_json import compute_hash


# --- Fixture loaders ---

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "corpus")


def _load_fixture(name: str) -> dict:
    path = os.path.join(FIXTURES_DIR, name, "input.json")
    with open(path) as f:
        return json.load(f)


# --- Fixture 001: Simple Eligibility ---

class TestFixture001SimpleEligibility:

    @pytest.fixture(autouse=True)
    def setup(self):
        self.legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        self.transform = LegalToRuleTransform()
        self.result = self.transform.transform(self.legal_ir)
        self.rule_ir = self.result.rule_ir

    def test_produces_rule_ir(self):
        assert isinstance(self.rule_ir, RuleIRDocument)
        assert self.rule_ir.ir_type == "rule_ir"

    def test_rule_count(self):
        assert self.rule_ir.rule_count >= 1

    def test_rule_type_eligibility(self):
        main_rules = [r for r in self.rule_ir.rules if ":main" in r.rule_id]
        assert len(main_rules) >= 1
        assert main_rules[0].rule_type == "eligibility_determination"

    def test_conditions_from_eligibility_elements(self):
        main_rule = [r for r in self.rule_ir.rules if ":main" in r.rule_id][0]
        condition_fields = {c.field for c in main_rule.evaluation.conditions}
        assert "applicant_age" in condition_fields
        assert "annual_income" in condition_fields

    def test_verdict_logic_accept(self):
        main_rule = [r for r in self.rule_ir.rules if ":main" in r.rule_id][0]
        assert main_rule.verdict_logic.on_all_met.verdict == "accept"

    def test_verdict_logic_reject(self):
        main_rule = [r for r in self.rule_ir.rules if ":main" in r.rule_id][0]
        assert main_rule.verdict_logic.on_any_failed.verdict == "reject"

    def test_verdict_logic_needs_review(self):
        main_rule = [r for r in self.rule_ir.rules if ":main" in r.rule_id][0]
        assert main_rule.verdict_logic.on_ambiguous.verdict == "needs_review"

    def test_hash_chain_valid(self):
        assert self.rule_ir.legal_ir_hash == self.legal_ir.compute_hash()

    def test_tenant_id_preserved(self):
        assert self.rule_ir.tenant_id == self.legal_ir.tenant_id

    def test_verification_all_pass(self):
        assert self.result.verification.checks_failed == 0

    def test_determinism(self):
        result2 = self.transform.transform(self.legal_ir)
        assert self.rule_ir.compute_hash() == result2.rule_ir.compute_hash()

    def test_document_id_format(self):
        assert self.rule_ir.document_id.startswith("rule_ir:")

    def test_rule_id_format(self):
        for rule in self.rule_ir.rules:
            if ":main" in rule.rule_id:
                assert rule.rule_id.startswith("R:")


# --- Fixture 002: Threshold Rule ---

class TestFixture002ThresholdRule:

    @pytest.fixture(autouse=True)
    def setup(self):
        self.legal_ir = LegalIRDocument.from_dict(_load_fixture("002-threshold-rule"))
        self.transform = LegalToRuleTransform()
        self.result = self.transform.transform(self.legal_ir)
        self.rule_ir = self.result.rule_ir

    def test_produces_rule_ir(self):
        assert isinstance(self.rule_ir, RuleIRDocument)

    def test_has_conditions(self):
        main_rules = [r for r in self.rule_ir.rules if ":main" in r.rule_id]
        assert len(main_rules) >= 1
        assert len(main_rules[0].evaluation.conditions) >= 1

    def test_threshold_conditions_mapped(self):
        all_fields = set()
        for rule in self.rule_ir.rules:
            for cond in rule.evaluation.conditions:
                all_fields.add(cond.field)
        assert "annual_gross_revenue" in all_fields

    def test_hash_chain_valid(self):
        assert self.rule_ir.legal_ir_hash == self.legal_ir.compute_hash()

    def test_verification_passes(self):
        assert self.result.verification.checks_failed == 0


# --- Fixture 003: Obligation + Prohibition ---

class TestFixture003ObligationProhibition:

    @pytest.fixture(autouse=True)
    def setup(self):
        self.legal_ir = LegalIRDocument.from_dict(_load_fixture("003-obligation-prohibition"))
        self.transform = LegalToRuleTransform()
        self.result = self.transform.transform(self.legal_ir)
        self.rule_ir = self.result.rule_ir

    def test_produces_rule_ir(self):
        assert isinstance(self.rule_ir, RuleIRDocument)

    def test_prohibition_inverts_verdict(self):
        main_rule = [r for r in self.rule_ir.rules if ":main" in r.rule_id][0]
        assert main_rule.verdict_logic.on_all_met.verdict == "reject"

    def test_rule_type_compliance_check(self):
        main_rule = [r for r in self.rule_ir.rules if ":main" in r.rule_id][0]
        assert main_rule.rule_type == "compliance_check"

    def test_conditions_include_distance(self):
        all_fields = set()
        for rule in self.rule_ir.rules:
            for cond in rule.evaluation.conditions:
                all_fields.add(cond.field)
        assert "distance_to_wetland_feet" in all_fields

    def test_hash_chain_valid(self):
        assert self.rule_ir.legal_ir_hash == self.legal_ir.compute_hash()

    def test_verification_passes(self):
        assert self.result.verification.checks_failed == 0


# --- Determinism Tests ---

class TestTransformDeterminism:

    def test_same_input_same_hash_100_runs(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        transform = LegalToRuleTransform()
        hashes = [transform.transform(legal_ir).rule_ir.compute_hash() for _ in range(100)]
        assert len(set(hashes)) == 1

    def test_different_inputs_different_hashes(self):
        ir1 = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        ir2 = LegalIRDocument.from_dict(_load_fixture("002-threshold-rule"))
        transform = LegalToRuleTransform()
        h1 = transform.transform(ir1).rule_ir.compute_hash()
        h2 = transform.transform(ir2).rule_ir.compute_hash()
        assert h1 != h2


# --- Transformation Artifact Tests ---

class TestTransformationArtifact:

    @pytest.fixture(autouse=True)
    def setup(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        self.transform = LegalToRuleTransform()
        self.result = self.transform.transform(legal_ir)
        self.artifact = self.result.transformation_artifact

    def test_artifact_type(self):
        assert self.artifact["artifact_type"] == "compilation_transformation"

    def test_artifact_has_trace_id(self):
        assert self.artifact["trace_id"].startswith("trace:")
        assert len(self.artifact["trace_id"]) > 6

    def test_artifact_has_source_id(self):
        assert self.artifact["source_artifact_id"] is not None

    def test_artifact_has_target_id(self):
        assert self.artifact["target_artifact_id"] is not None
        assert self.artifact["target_artifact_id"].startswith("rule_ir:")

    def test_artifact_has_pass_info(self):
        assert self.artifact["transformation_pass"] == "legal_to_rule_v1"
        assert self.artifact["pass_version"] == "1.0.0"

    def test_artifact_has_verification(self):
        assert self.artifact["verification_result"]["checks_failed"] == 0

    def test_artifact_has_hash(self):
        assert len(self.artifact["transformation_hash"]) == 64


# --- Burt Acceptance Tests ---

class TestAcceptanceDeterminism:
    """Same legal input, 100 runs, identical document_id, rule IDs, trace hashes."""

    def test_document_id_stable_100_runs(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        transform = LegalToRuleTransform()
        doc_ids = set()
        for _ in range(100):
            result = transform.transform(legal_ir)
            doc_ids.add(result.rule_ir.document_id)
        assert len(doc_ids) == 1
        did = doc_ids.pop()
        assert did.startswith("rule_ir:")

    def test_rule_ids_stable_100_runs(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        transform = LegalToRuleTransform()
        rule_id_sets = set()
        for _ in range(100):
            result = transform.transform(legal_ir)
            ids = tuple(sorted(r.rule_id for r in result.rule_ir.rules))
            rule_id_sets.add(ids)
        assert len(rule_id_sets) == 1
        for rid in list(rule_id_sets)[0]:
            assert rid.startswith("R:"), f"Rule ID {rid} missing R: prefix"

    def test_trace_id_stable_100_runs(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        transform = LegalToRuleTransform()
        trace_ids = set()
        for _ in range(100):
            result = transform.transform(legal_ir)
            trace_ids.add(result.transformation_artifact["trace_id"])
        assert len(trace_ids) == 1
        assert list(trace_ids)[0].startswith("trace:")


class TestAcceptanceCoverage:
    """Fixture with obligation/entitlement-only elements must report element_coverage == 1.0."""

    def test_fixture_001_full_coverage(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        transform = LegalToRuleTransform()
        result = transform.transform(legal_ir)
        assert result.verification.element_coverage == 1.0

    def test_fixture_002_full_coverage(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("002-threshold-rule"))
        transform = LegalToRuleTransform()
        result = transform.transform(legal_ir)
        assert result.verification.element_coverage == 1.0

    def test_fixture_003_full_coverage(self):
        legal_ir = LegalIRDocument.from_dict(_load_fixture("003-obligation-prohibition"))
        transform = LegalToRuleTransform()
        result = transform.transform(legal_ir)
        assert result.verification.element_coverage == 1.0

    def test_non_conditional_elements_in_source_ids(self):
        """Non-conditional elements must appear in source_element_ids."""
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        transform = LegalToRuleTransform()
        result = transform.transform(legal_ir)
        main_rule = [r for r in result.rule_ir.rules if ":main" in r.rule_id][0]
        # entitlement element has no conditions but must be in source_element_ids
        assert "elem_prov_3_1_0_2" in main_rule.source_element_ids

    def test_non_conditional_elements_have_mapping_metadata(self):
        """Non-conditional elements should have element_mappings in metadata."""
        legal_ir = LegalIRDocument.from_dict(_load_fixture("001-simple-eligibility"))
        transform = LegalToRuleTransform()
        result = transform.transform(legal_ir)
        main_rule = [r for r in result.rule_ir.rules if ":main" in r.rule_id][0]
        # entitlement is non-conditional, should be mapped
        assert main_rule.metadata is not None
        if "element_mappings" in main_rule.metadata:
            # Check that entitlement element has a mapping
            mappings = main_rule.metadata["element_mappings"]
            # elem_prov_3_1_0_2 is entitlement with no conditions
            if "elem_prov_3_1_0_2" in mappings:
                assert mappings["elem_prov_3_1_0_2"]["mapped_as"] in ("entitlement", "obligation", "prohibition")
                assert mappings["elem_prov_3_1_0_2"]["gating"] is False
