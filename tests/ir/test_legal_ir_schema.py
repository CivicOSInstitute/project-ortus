"""Tests for Legal IR document model."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest
from src.ir.schemas.legal_ir_schema import (
    LegalIRDocument, Element, Provision, Source, SourceLocation,
    Condition, Expression, Ambiguity, Interpretation,
    CrossReference, ProvisionProvenance, CompilationMetadata,
    IRValidationError,
)


def _make_valid_legal_ir(**overrides) -> dict:
    """Factory for valid Legal IR dict."""
    doc = {
        "ir_type": "legal_ir",
        "ir_version": "1.0.0",
        "document_id": "doc-001",
        "tenant_id": "tenant-001",
        "source": {
            "source_type": "ordinance",
            "source_document_id": "ORD-001",
            "source_title": "Test Ordinance",
            "source_jurisdiction": "Test City",
            "effective_date": "2024-01-01",
            "source_hash": "a" + "b" * 63,
        },
        "provisions": [
            {
                "provision_id": "prov_1_0",
                "provision_type": "section",
                "provision_order": 0,
                "source_location": {
                    "section": "1",
                    "text_span_start": 0,
                    "text_span_end": 50,
                    "source_text": "Applicants must be 18 years or older.",
                },
                "elements": [
                    {
                        "element_id": "elem_prov_1_0_0",
                        "element_type": "eligibility_condition",
                        "source_text": "18 years or older",
                        "conditions": [
                            {
                                "condition_id": "cond_0",
                                "condition_type": "prerequisite",
                                "expression": {
                                    "field": "applicant_age",
                                    "operator": ">=",
                                    "value": 18,
                                },
                            }
                        ],
                        "confidence": 0.95,
                    }
                ],
                "provenance": {
                    "source_document_id": "ORD-001",
                    "source_hash": "a" + "b" * 63,
                    "extraction_method": "assisted_extraction",
                    "extracted_at": "2024-01-01T00:00:00.000000Z",
                },
            }
        ],
        "compilation_metadata": {
            "total_provisions": 1,
            "total_elements": 1,
            "ambiguity_count": 0,
        },
    }
    for key, value in overrides.items():
        doc[key] = value
    return doc


class TestLegalIRConstruction:

    def test_from_dict_valid(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        assert doc.ir_type == "legal_ir"
        assert doc.tenant_id == "tenant-001"
        assert len(doc.provisions) == 1

    def test_from_dict_invalid_raises(self):
        data = _make_valid_legal_ir()
        del data["document_id"]
        with pytest.raises(IRValidationError):
            LegalIRDocument.from_dict(data)

    def test_from_dict_invalid_element_type(self):
        data = _make_valid_legal_ir()
        data["provisions"][0]["elements"][0]["element_type"] = "invalid_type"
        with pytest.raises(IRValidationError):
            LegalIRDocument.from_dict(data)


class TestLegalIRRoundtrip:

    def test_to_dict_roundtrip(self):
        original = _make_valid_legal_ir()
        doc = LegalIRDocument.from_dict(original)
        roundtripped = doc.to_dict()
        doc2 = LegalIRDocument.from_dict(roundtripped)
        assert doc.document_id == doc2.document_id
        assert doc.compute_hash() == doc2.compute_hash()


class TestLegalIRHash:

    def test_compute_hash_deterministic(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        hashes = [doc.compute_hash() for _ in range(100)]
        assert len(set(hashes)) == 1

    def test_compute_hash_differs_on_change(self):
        doc1 = LegalIRDocument.from_dict(_make_valid_legal_ir())
        doc2 = LegalIRDocument.from_dict(_make_valid_legal_ir(document_id="doc-002"))
        assert doc1.compute_hash() != doc2.compute_hash()


class TestLegalIRAccessors:

    def test_get_provision(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        prov = doc.get_provision("prov_1_0")
        assert prov is not None
        assert prov.provision_id == "prov_1_0"

    def test_get_provision_not_found(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        assert doc.get_provision("nonexistent") is None

    def test_get_element(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        elem = doc.get_element("elem_prov_1_0_0")
        assert elem is not None
        assert elem.element_type == "eligibility_condition"

    def test_get_element_not_found(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        assert doc.get_element("nonexistent") is None

    def test_get_ambiguous_elements_empty(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        assert doc.get_ambiguous_elements() == []

    def test_get_ambiguous_elements_with_ambiguity(self):
        data = _make_valid_legal_ir()
        data["provisions"][0]["elements"][0]["ambiguity"] = {
            "type": "semantic_vagueness",
            "description": "Age threshold unclear",
            "potential_interpretations": [
                {"interpretation_text": "18 or older", "source": "common reading"}
            ],
            "requires_resolution": True,
        }
        data["compilation_metadata"]["ambiguity_count"] = 1
        doc = LegalIRDocument.from_dict(data)
        assert len(doc.get_ambiguous_elements()) == 1

    def test_get_elements_by_type(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        elems = doc.get_elements_by_type("eligibility_condition")
        assert len(elems) == 1
        assert elems[0].element_type == "eligibility_condition"

    def test_properties(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        assert doc.provision_count == 1
        assert doc.element_count == 1
        assert doc.ambiguity_count == 0


class TestLegalIRImmutability:

    def test_frozen_provision(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        with pytest.raises(AttributeError):
            doc.document_id = "changed"

    def test_frozen_element(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        elem = doc.get_element("elem_prov_1_0_0")
        with pytest.raises(AttributeError):
            elem.element_type = "changed"


class TestLegalIRValidation:

    def test_valid_document(self):
        doc = LegalIRDocument.from_dict(_make_valid_legal_ir())
        assert doc.validate() == []

    def test_wrong_ir_type(self):
        data = _make_valid_legal_ir(ir_type="wrong")
        with pytest.raises(IRValidationError) as exc_info:
            LegalIRDocument.from_dict(data)
        assert "ir_type" in str(exc_info.value)

    def test_confidence_out_of_range(self):
        data = _make_valid_legal_ir()
        data["provisions"][0]["elements"][0]["confidence"] = 1.5
        with pytest.raises(IRValidationError):
            LegalIRDocument.from_dict(data)

    def test_metadata_mismatch_provisions(self):
        data = _make_valid_legal_ir()
        data["compilation_metadata"]["total_provisions"] = 99
        with pytest.raises(IRValidationError):
            LegalIRDocument.from_dict(data)

    def test_metadata_mismatch_elements(self):
        data = _make_valid_legal_ir()
        data["compilation_metadata"]["total_elements"] = 99
        with pytest.raises(IRValidationError):
            LegalIRDocument.from_dict(data)
