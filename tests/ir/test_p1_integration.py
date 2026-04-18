"""
P1 Integration Tests — compile_ir() + DRK bridge dual-input.

Covers:
  - compile_ir() output shape matches compile_source() output shape
  - Legacy callers get unchanged output (backward compat)
  - RuleIRDocument feeds through DRK bridge end-to-end
  - Determinism: same RuleIRDocument -> same compilation result
  - evaluate_rules_unified() works with both input types
"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from rule_compiler import compile_source, compile_ir, CompilationError
from compiler_to_drk_bridge import (
    evaluate_compiled_rules,
    evaluate_rules_unified,
    bridge_audit_summary,
)
from src.ir.schemas.legal_ir_schema import LegalIRDocument
from src.ir.schemas.rule_ir_schema import RuleIRDocument
from src.ir.passes.legal_to_rule import LegalToRuleTransform
from src.ir.passes.verification import VerificationEngine


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_legal_ir():
    """Legal IR document matching the actual schema used by existing fixtures."""
    return {
        "ir_type": "legal_ir",
        "ir_version": "1.0.0",
        "document_id": "test-doc-p1",
        "tenant_id": "test-municipality-p1",
        "source": {
            "source_type": "ordinance",
            "source_document_id": "ORD-P1-001",
            "source_title": "Commercial Permit Requirement",
            "source_jurisdiction": "Test City, CA",
            "effective_date": "2024-01-01",
            "source_hash": "abc123" + "0" * 58,
        },
        "provisions": [
            {
                "provision_id": "prov_1",
                "provision_type": "section",
                "provision_order": 0,
                "source_location": {
                    "section": "1.1",
                    "text_span_start": 0,
                    "text_span_end": 85,
                    "source_text": "Organizations with annual revenue exceeding 500000 must obtain a permit.",
                },
                "elements": [
                    {
                        "element_id": "elem_prov_1_0",
                        "element_type": "threshold",
                        "source_text": "annual revenue exceeding 500000",
                        "conditions": [
                            {
                                "condition_id": "cond_rev",
                                "condition_type": "boundary",
                                "expression": {
                                    "field": "annual_revenue",
                                    "operator": ">=",
                                    "value": 500000,
                                    "unit": "USD",
                                },
                            }
                        ],
                        "confidence": 0.95,
                    },
                    {
                        "element_id": "elem_prov_1_1",
                        "element_type": "obligation",
                        "source_text": "must obtain a permit",
                        "confidence": 0.99,
                    },
                ],
                "provenance": {
                    "source_document_id": "ORD-P1-001",
                    "source_hash": "abc123" + "0" * 58,
                    "extraction_method": "assisted_extraction",
                    "extracted_at": "2024-01-01T00:00:00.000000Z",
                },
            }
        ],
        "compilation_metadata": {
            "total_provisions": 1,
            "total_elements": 2,
            "ambiguity_count": 0,
        },
    }


@pytest.fixture
def sample_rule_ir(sample_legal_ir):
    """Compile sample Legal IR to Rule IR via the transform pipeline."""
    legal_ir = LegalIRDocument.from_dict(sample_legal_ir)
    transform = LegalToRuleTransform()
    result = transform.transform(legal_ir)
    return result.rule_ir


@pytest.fixture
def minimal_normalized_source():
    """Legacy normalized source for backward-compat checks."""
    return {
        "source_id": "pol_retention_001",
        "source_title": "Data Retention Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "Retainment Periods",
                "text": "Data shall be retained for a minimum of 180 days.",
                "tags": ["data_retention"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "a1b2c3d4e5f6" + "0" * 52,
    }


# ---------------------------------------------------------------------------
# 1. compile_ir() output shape
# ---------------------------------------------------------------------------

class TestCompileIRShape:
    """compile_ir() output must have same top-level keys as compile_source()."""

    LEGACY_KEYS = {
        "source_id", "source_title", "compilation_id", "compiled_at",
        "rule_compiler_version", "rules", "rule_count", "provenance",
        "source_summary",
    }

    def test_compile_ir_has_all_legacy_keys(self, sample_rule_ir):
        result = compile_ir(sample_rule_ir)
        for key in self.LEGACY_KEYS:
            assert key in result, f"Missing key: {key}"

    def test_compile_ir_has_ir_source_flag(self, sample_rule_ir):
        result = compile_ir(sample_rule_ir)
        assert result["ir_source"] == "rule_ir"

    def test_compile_ir_rules_are_dicts(self, sample_rule_ir):
        result = compile_ir(sample_rule_ir)
        assert isinstance(result["rules"], list)
        for rule in result["rules"]:
            assert isinstance(rule, dict)

    def test_compile_ir_rule_has_required_keys(self, sample_rule_ir):
        result = compile_ir(sample_rule_ir)
        required_rule_keys = {
            "rule_id", "rule_type", "effect", "source_section", "heading",
            "statement", "conditions", "triggers", "citations", "tags",
            "provenance", "version", "status",
        }
        for rule in result["rules"]:
            for key in required_rule_keys:
                assert key in rule, f"Rule missing key: {key}"

    def test_compile_ir_provenance_shape(self, sample_rule_ir):
        result = compile_ir(sample_rule_ir)
        for rule in result["rules"]:
            prov = rule["provenance"]
            assert "source_id" in prov
            assert "section_ids" in prov
            assert "raw_digest" in prov
            assert "section_fingerprint" in prov
            assert "compiled_at" in prov

    def test_compile_ir_rule_count_matches(self, sample_rule_ir):
        result = compile_ir(sample_rule_ir)
        assert result["rule_count"] == len(result["rules"])

    def test_compile_ir_rejects_non_rule_ir(self):
        with pytest.raises(CompilationError):
            compile_ir({"not": "a rule ir"})


# ---------------------------------------------------------------------------
# 2. Backward compatibility
# ---------------------------------------------------------------------------

class TestBackwardCompat:
    """Legacy compile_source() callers must see unchanged output."""

    def test_legacy_compile_source_shape_unchanged(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert "source_id" in result
        assert "rules" in result
        assert "rule_count" in result
        assert "provenance" in result
        assert "compilation_id" in result
        assert "compiled_at" in result
        assert "source_summary" in result

    def test_legacy_no_ir_source_flag(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert "ir_source" not in result

    def test_legacy_rules_have_standard_keys(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert len(result["rules"]) > 0
        rule = result["rules"][0]
        assert "rule_id" in rule
        assert "rule_type" in rule
        assert "effect" in rule
        assert "provenance" in rule

    def test_legacy_determinism_unchanged(self, minimal_normalized_source):
        r1 = compile_source(minimal_normalized_source)
        r2 = compile_source(minimal_normalized_source)
        assert r1["rule_count"] == r2["rule_count"]
        assert len(r1["rules"]) == len(r2["rules"])
        for a, b in zip(r1["rules"], r2["rules"]):
            assert a["rule_id"] == b["rule_id"]
            assert a["rule_type"] == b["rule_type"]
            assert a["effect"] == b["effect"]

    def test_legacy_bridge_still_works(self, minimal_normalized_source):
        compilation = compile_source(minimal_normalized_source)
        bridge_result = evaluate_compiled_rules(
            compilation,
            skip_ambiguity_checks=False,
        )
        assert "rule_verdicts" in bridge_result
        assert "summary" in bridge_result
        assert bridge_result["rule_count"] > 0


# ---------------------------------------------------------------------------
# 3. IR path end-to-end through DRK
# ---------------------------------------------------------------------------

class TestIRThroughDRK:
    """IR-compiled rules feed through DRK bridge to produce verdicts."""

    def test_ir_compile_then_bridge(self, sample_rule_ir):
        compilation = compile_ir(sample_rule_ir)
        bridge_result = evaluate_compiled_rules(
            compilation,
            skip_ambiguity_checks=True,
        )
        assert bridge_result["rule_count"] > 0
        assert len(bridge_result["rule_verdicts"]) == bridge_result["rule_count"]

    def test_ir_verdicts_have_status(self, sample_rule_ir):
        compilation = compile_ir(sample_rule_ir)
        bridge_result = evaluate_compiled_rules(
            compilation,
            skip_ambiguity_checks=True,
        )
        valid_statuses = {"accept", "reject", "needs_review"}
        for rv in bridge_result["rule_verdicts"]:
            assert rv["verdict"]["status"] in valid_statuses

    def test_ir_bridge_summary_counts(self, sample_rule_ir):
        compilation = compile_ir(sample_rule_ir)
        bridge_result = evaluate_compiled_rules(
            compilation,
            skip_ambiguity_checks=True,
        )
        s = bridge_result["summary"]
        total = s["accept_count"] + s["reject_count"] + s["needs_review_count"]
        assert total == bridge_result["rule_count"]

    def test_ir_bridge_has_compilation_id(self, sample_rule_ir):
        compilation = compile_ir(sample_rule_ir)
        bridge_result = evaluate_compiled_rules(
            compilation,
            skip_ambiguity_checks=True,
        )
        assert bridge_result["compilation_id"] == compilation["compilation_id"]


# ---------------------------------------------------------------------------
# 4. evaluate_rules_unified() dual-input
# ---------------------------------------------------------------------------

class TestUnifiedEvaluation:
    """evaluate_rules_unified() works with both legacy and IR inputs."""

    def test_unified_with_legacy_dict(self, minimal_normalized_source):
        compilation = compile_source(minimal_normalized_source)
        result = evaluate_rules_unified(
            compilation,
            skip_ambiguity_checks=False,
        )
        assert result["rule_count"] > 0
        assert "rule_verdicts" in result

    def test_unified_with_rule_ir(self, sample_rule_ir):
        result = evaluate_rules_unified(
            sample_rule_ir,
            skip_ambiguity_checks=True,
        )
        assert result["rule_count"] > 0
        assert "rule_verdicts" in result

    def test_unified_rejects_bad_input(self):
        with pytest.raises(TypeError):
            evaluate_rules_unified("not valid input")


# ---------------------------------------------------------------------------
# 5. compile_ir() determinism
# ---------------------------------------------------------------------------

class TestCompileIRDeterminism:
    """compile_ir() must be deterministic: same input -> identical output."""

    def test_deterministic_compilation_id(self, sample_rule_ir):
        results = [compile_ir(sample_rule_ir) for _ in range(5)]
        ids = [r["compilation_id"] for r in results]
        assert len(set(ids)) == 1

    def test_deterministic_rule_counts(self, sample_rule_ir):
        results = [compile_ir(sample_rule_ir) for _ in range(5)]
        counts = [r["rule_count"] for r in results]
        assert len(set(counts)) == 1

    def test_deterministic_rule_ids(self, sample_rule_ir):
        results = [compile_ir(sample_rule_ir) for _ in range(5)]
        for i in range(1, len(results)):
            r0_ids = [rule["rule_id"] for rule in results[0]["rules"]]
            ri_ids = [rule["rule_id"] for rule in results[i]["rules"]]
            assert r0_ids == ri_ids

    def test_deterministic_provenance(self, sample_rule_ir):
        results = [compile_ir(sample_rule_ir) for _ in range(3)]
        for i in range(1, len(results)):
            for r0, ri in zip(results[0]["rules"], results[i]["rules"]):
                assert r0["provenance"]["section_fingerprint"] == ri["provenance"]["section_fingerprint"]


# ---------------------------------------------------------------------------
# 6. IR path preserves element provenance
# ---------------------------------------------------------------------------

class TestIRProvenanceChain:
    """IR-compiled rules carry element provenance through to bridge output."""

    def test_rule_carries_source_element_ids(self, sample_rule_ir):
        compilation = compile_ir(sample_rule_ir)
        for rule in compilation["rules"]:
            assert "source_element_ids" in rule
            assert isinstance(rule["source_element_ids"], list)

    def test_rule_carries_verdict_logic(self, sample_rule_ir):
        compilation = compile_ir(sample_rule_ir)
        for rule in compilation["rules"]:
            assert "verdict_logic" in rule
            vl = rule["verdict_logic"]
            assert "on_all_met" in vl
            assert "on_any_failed" in vl
            assert "on_ambiguous" in vl

    def test_provenance_has_ir_trace(self, sample_rule_ir):
        compilation = compile_ir(sample_rule_ir)
        for rule in compilation["rules"]:
            prov = rule["provenance"]
            assert "ir_document_id" in prov
            assert "ir_trace_id" in prov
