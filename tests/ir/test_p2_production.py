"""
P2 Production Hardening Tests.

Covers:
  1. E3 Evidence Chain — full pipeline chain integrity
  2. Multi-tenant isolation — hard fail on cross-tenant references
  3. Performance benchmarks — targets met
  4. Input limits, timeout guards, structured error codes
"""

import json
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.ir.schemas.legal_ir_schema import LegalIRDocument
from src.ir.passes.legal_to_rule import LegalToRuleTransform
from src.ir.passes.evidence_chain import (
    EvidenceBundle, EvidenceLink, build_full_chain, tenant_hash,
)
from src.ir.passes.tenant_isolation import (
    check_tenant_isolation, verify_tenant_hash_isolation, IsolationViolation,
)
from src.ir.passes.errors import (
    validate_input_limits, TimeoutGuard,
    MAX_PROVISIONS, MAX_ELEMENTS_PER_PROVISION, MAX_CONDITIONS_PER_ELEMENT,
    MAX_TOTAL_CONDITIONS, MAX_DOCUMENT_SIZE_BYTES, PIPELINE_TIMEOUT_MS,
    ERR_INPUT_TOO_LARGE, ERR_TOO_MANY_PROVISIONS, ERR_CROSS_TENANT_REF,
    IRError,
)
from rule_compiler import compile_ir
from compiler_to_drk_bridge import evaluate_rules_unified


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def legal_ir_dict():
    """Legal IR dict matching the actual schema."""
    return {
        "ir_type": "legal_ir",
        "ir_version": "1.0.0",
        "document_id": "test-doc-p2",
        "tenant_id": "municipality-of-springfield",
        "source": {
            "source_type": "ordinance",
            "source_document_id": "ORD-P2-001",
            "source_title": "P2 Test Ordinance",
            "source_jurisdiction": "Springfield, IL",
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
                    "source_text": "Residents aged 65 or older with income below 40000 are exempt from fees.",
                },
                "elements": [
                    {
                        "element_id": "elem_1_0",
                        "element_type": "eligibility_condition",
                        "source_text": "aged 65 or older",
                        "conditions": [
                            {
                                "condition_id": "cond_age",
                                "condition_type": "prerequisite",
                                "expression": {
                                    "field": "applicant_age",
                                    "operator": ">=",
                                    "value": 65,
                                    "unit": "years",
                                },
                            }
                        ],
                        "confidence": 0.98,
                    },
                    {
                        "element_id": "elem_1_1",
                        "element_type": "threshold",
                        "source_text": "income below 40000",
                        "conditions": [
                            {
                                "condition_id": "cond_income",
                                "condition_type": "boundary",
                                "expression": {
                                    "field": "annual_income",
                                    "operator": "<",
                                    "value": 40000,
                                    "unit": "USD",
                                },
                            }
                        ],
                        "confidence": 0.95,
                    },
                ],
                "provenance": {
                    "source_document_id": "ORD-P2-001",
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
def compiled_pipeline(legal_ir_dict):
    """Run the full pipeline and return all intermediate artifacts."""
    legal_ir = LegalIRDocument.from_dict(legal_ir_dict)
    transform = LegalToRuleTransform()
    result = transform.transform(legal_ir)
    compilation = compile_ir(result.rule_ir)
    drk_result = evaluate_rules_unified(result.rule_ir, skip_ambiguity_checks=True)
    return {
        "legal_ir_dict": legal_ir_dict,
        "legal_ir": legal_ir,
        "rule_ir": result.rule_ir,
        "rule_ir_dict": result.rule_ir.to_dict(),
        "transformation_artifact": result.transformation_artifact,
        "compilation": compilation,
        "drk_result": drk_result,
    }


# ===========================================================================
# 1. E3 Evidence Chain
# ===========================================================================

class TestEvidenceChain:
    """Full pipeline evidence chain integrity."""

    def test_build_full_chain(self, compiled_pipeline):
        bundle = build_full_chain(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=compiled_pipeline["drk_result"],
            tenant_id="municipality-of-springfield",
        )
        assert len(bundle.links) == 5
        stages = [l.stage for l in bundle.links]
        assert stages == ["interpretation", "legal_ir", "transformation", "rule_ir", "drk_result"]

    def test_chain_integrity(self, compiled_pipeline):
        bundle = build_full_chain(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=compiled_pipeline["drk_result"],
            tenant_id="municipality-of-springfield",
        )
        assert bundle.verify_integrity() is True

    def test_chain_parent_linking(self, compiled_pipeline):
        bundle = build_full_chain(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=compiled_pipeline["drk_result"],
            tenant_id="municipality-of-springfield",
        )
        # First link has no parent
        assert bundle.links[0].parent_hash is None
        # Every subsequent link's parent matches previous link_hash
        for i in range(1, len(bundle.links)):
            assert bundle.links[i].parent_hash == bundle.links[i - 1].link_hash

    def test_tamper_detection(self, compiled_pipeline):
        bundle = build_full_chain(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=compiled_pipeline["drk_result"],
            tenant_id="municipality-of-springfield",
        )
        # Tamper: change an artifact hash in a link
        tampered_links = list(bundle.links)
        tampered_links[2] = EvidenceLink(
            stage="transformation",
            artifact_hash="tampered_hash",
            parent_hash=tampered_links[1].link_hash,
        )
        bundle.links = tampered_links
        assert bundle.verify_integrity() is False

    def test_chain_determinism(self, compiled_pipeline):
        """Same inputs produce same chain_id and chain_hash."""
        kwargs = dict(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=compiled_pipeline["drk_result"],
            tenant_id="municipality-of-springfield",
        )
        b1 = build_full_chain(**kwargs)
        b2 = build_full_chain(**kwargs)
        assert b1.chain_id == b2.chain_id
        assert b1.chain_hash == b2.chain_hash

    def test_chain_hash_changes_on_input_change(self, compiled_pipeline):
        """Different inputs produce different chain_hash."""
        b1 = build_full_chain(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=compiled_pipeline["drk_result"],
            tenant_id="municipality-of-springfield",
        )
        # Modify the drk_result
        modified_drk = dict(compiled_pipeline["drk_result"])
        modified_drk["rule_count"] = 9999
        b2 = build_full_chain(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=modified_drk,
            tenant_id="municipality-of-springfield",
        )
        assert b1.chain_hash != b2.chain_hash

    def test_bundle_serialization(self, compiled_pipeline):
        """EvidenceBundle serializes cleanly to dict."""
        bundle = build_full_chain(
            legal_ir_dict=compiled_pipeline["legal_ir_dict"],
            rule_ir_dict=compiled_pipeline["rule_ir_dict"],
            transformation_artifact=compiled_pipeline["transformation_artifact"],
            drk_result_dict=compiled_pipeline["drk_result"],
            tenant_id="municipality-of-springfield",
        )
        d = bundle.to_dict()
        assert "chain_id" in d
        assert "chain_hash" in d
        assert "links" in d
        assert d["link_count"] == 5
        for link_dict in d["links"]:
            assert "stage" in link_dict
            assert "artifact_hash" in link_dict
            assert "link_hash" in link_dict


# ===========================================================================
# 2. Multi-Tenant Isolation
# ===========================================================================

class TestTenantIsolation:
    """Hard fail on cross-tenant references."""

    def test_same_tenant_no_violations(self, compiled_pipeline):
        violations = check_tenant_isolation(
            compiled_pipeline["rule_ir_dict"],
            "municipality-of-springfield",
        )
        assert len(violations) == 0

    def test_wrong_tenant_detected(self, compiled_pipeline):
        violations = check_tenant_isolation(
            compiled_pipeline["rule_ir_dict"],
            "municipality-of-riverdale",
        )
        assert len(violations) > 0
        assert any(v.violation_type == "tenant_mismatch" for v in violations)

    def test_hash_isolation_between_tenants(self, legal_ir_dict):
        result = verify_tenant_hash_isolation(
            legal_ir_dict,
            "tenant-alpha",
            "tenant-beta",
        )
        assert result["isolated"] is True
        assert result["tenant_a_hash"] != result["tenant_b_hash"]

    def test_isolation_violation_serialization(self):
        v = IsolationViolation(
            rule_id="R:prov_1:main",
            expected_tenant="alpha",
            actual_tenant="beta",
            violation_type="cross_tenant_ref",
        )
        d = v.to_dict()
        assert d["violation_type"] == "cross_tenant_ref"
        assert d["rule_id"] == "R:prov_1:main"

    def test_different_tenants_produce_different_rule_ir(self, legal_ir_dict):
        """Same legal text compiled for two tenants produces different document IDs."""
        dict_a = dict(legal_ir_dict, tenant_id="tenant-a")
        dict_b = dict(legal_ir_dict, tenant_id="tenant-b")

        ir_a = LegalIRDocument.from_dict(dict_a)
        ir_b = LegalIRDocument.from_dict(dict_b)

        transform = LegalToRuleTransform()
        result_a = transform.transform(ir_a)
        result_b = transform.transform(ir_b)

        # Document IDs must differ
        assert result_a.rule_ir.document_id != result_b.rule_ir.document_id
        # But rule structure should be the same
        assert result_a.rule_ir.rule_count == result_b.rule_ir.rule_count


# ===========================================================================
# 3. Performance Benchmarks
# ===========================================================================

class TestPerformance:
    """Pipeline meets performance targets."""

    def test_single_provision_under_10ms(self, legal_ir_dict):
        """Single provision transform completes in < 10ms."""
        legal_ir = LegalIRDocument.from_dict(legal_ir_dict)
        transform = LegalToRuleTransform()

        samples = []
        for _ in range(20):
            start = time.monotonic()
            transform.transform(legal_ir)
            elapsed_ms = (time.monotonic() - start) * 1000
            samples.append(elapsed_ms)

        mean_ms = sum(samples) / len(samples)
        assert mean_ms < 10.0, f"Mean {mean_ms:.2f}ms exceeds 10ms target"

    def test_full_pipeline_under_500ms(self, legal_ir_dict):
        """Full pipeline (parse + transform + verify + compile + bridge) < 500ms."""
        samples = []
        for _ in range(20):
            start = time.monotonic()
            legal_ir = LegalIRDocument.from_dict(legal_ir_dict)
            transform = LegalToRuleTransform()
            result = transform.transform(legal_ir)
            compilation = compile_ir(result.rule_ir)
            drk_result = evaluate_rules_unified(result.rule_ir, skip_ambiguity_checks=True)
            elapsed_ms = (time.monotonic() - start) * 1000
            samples.append(elapsed_ms)

        mean_ms = sum(samples) / len(samples)
        assert mean_ms < 500.0, f"Mean {mean_ms:.2f}ms exceeds 500ms target"

    def test_throughput_exceeds_100_provisions_per_sec(self, legal_ir_dict):
        """Pipeline throughput >= 100 provisions/sec."""
        provision_count = len(legal_ir_dict.get("provisions", []))
        if provision_count == 0:
            pytest.skip("No provisions in fixture")

        samples = []
        for _ in range(20):
            start = time.monotonic()
            legal_ir = LegalIRDocument.from_dict(legal_ir_dict)
            transform = LegalToRuleTransform()
            transform.transform(legal_ir)
            elapsed_sec = time.monotonic() - start
            prov_per_sec = provision_count / elapsed_sec if elapsed_sec > 0 else float("inf")
            samples.append(prov_per_sec)

        median = sorted(samples)[len(samples) // 2]
        # Scale: if we have 1 provision, extrapolate
        assert median >= 100.0, f"Median throughput {median:.1f} prov/s below 100 target"


# ===========================================================================
# 4. Input Limits & Timeout Guards
# ===========================================================================

class TestInputLimits:
    """Input validation enforces limits."""

    def test_valid_input_passes(self, legal_ir_dict):
        errors = validate_input_limits(legal_ir_dict)
        assert len(errors) == 0

    def test_too_many_provisions_detected(self, legal_ir_dict):
        fat = dict(legal_ir_dict)
        fat["provisions"] = [{"provision_id": f"p{i}", "elements": []} for i in range(MAX_PROVISIONS + 1)]
        errors = validate_input_limits(fat)
        assert any(e.code == "EIS002" for e in errors)

    def test_too_many_elements_detected(self, legal_ir_dict):
        fat = dict(legal_ir_dict)
        fat["provisions"] = [{
            "provision_id": "p1",
            "elements": [{"element_id": f"e{i}", "conditions": []} for i in range(MAX_ELEMENTS_PER_PROVISION + 1)],
        }]
        errors = validate_input_limits(fat)
        assert any(e.code == "EIS003" for e in errors)

    def test_too_many_conditions_per_element(self, legal_ir_dict):
        fat = dict(legal_ir_dict)
        fat["provisions"] = [{
            "provision_id": "p1",
            "elements": [{
                "element_id": "e1",
                "conditions": [{"condition_id": f"c{i}"} for i in range(MAX_CONDITIONS_PER_ELEMENT + 1)],
            }],
        }]
        errors = validate_input_limits(fat)
        assert any(e.code == "EIS004" for e in errors)

    def test_oversized_document_detected(self):
        fat = {"provisions": [], "extra": "x" * (MAX_DOCUMENT_SIZE_BYTES + 1)}
        errors = validate_input_limits(fat)
        assert any(e.code == "EIS001" for e in errors)

    def test_error_codes_are_structured(self):
        assert ERR_INPUT_TOO_LARGE.code == "EIS001"
        assert ERR_TOO_MANY_PROVISIONS.code == "EIS002"
        assert ERR_CROSS_TENANT_REF.code == "ETI001"

    def test_error_serialization(self):
        d = ERR_INPUT_TOO_LARGE.to_dict()
        assert "code" in d
        assert "message" in d
        assert "stage" in d
        assert "severity" in d


class TestTimeoutGuard:
    """Timeout guard works correctly."""

    def test_guard_allows_fast_operations(self):
        with TimeoutGuard(timeout_ms=5000) as guard:
            total = sum(range(1000))
        assert guard.elapsed_ms < 5000

    def test_guard_measures_time(self):
        with TimeoutGuard(timeout_ms=5000) as guard:
            time.sleep(0.01)
        assert guard.elapsed_ms >= 8  # at least ~10ms

    def test_guard_check_raises_on_timeout(self):
        guard = TimeoutGuard(timeout_ms=1)
        with guard:
            time.sleep(0.01)
            with pytest.raises(TimeoutError):
                guard.check()

    def test_guard_remaining_ms(self):
        with TimeoutGuard(timeout_ms=100) as guard:
            remaining = guard.remaining_ms
            assert 0 <= remaining <= 100

    def test_guard_no_raise_within_limit(self):
        with TimeoutGuard(timeout_ms=5000) as guard:
            total = sum(range(100))
        assert guard.elapsed_ms < 5000
