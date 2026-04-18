"""
Legal IR Document Model (Dialect 1).

Normalized legal representation. Every provision from source legal text is
decomposed into typed elements with full provenance and cross-reference tracking.

Immutable after construction. Changes produce a new document.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

from src.ir.parser.canonical_json import compute_hash


class IRValidationError(Exception):
    """Raised when IR document validation fails."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__(f"IR validation failed with {len(errors)} error(s): {'; '.join(errors)}")


# --- Enumerated types ---

ELEMENT_TYPES = frozenset({
    "definition",
    "eligibility_condition",
    "threshold",
    "obligation",
    "prohibition",
    "entitlement",
    "exemption",
    "temporal_condition",
    "cross_reference",
    "scope_declaration",
})

CONDITION_TYPES = frozenset({
    "prerequisite",
    "qualifying",
    "disqualifying",
    "boundary",
    "temporal",
})

AMBIGUITY_TYPES = frozenset({
    "semantic_vagueness",
    "jurisdictional_conflict",
    "contradictory_provisions",
    "undefined_term",
    "ambiguous_scope",
    "missing_threshold",
})

PROVISION_TYPES = frozenset({
    "section",
    "subsection",
    "paragraph",
    "clause",
    "schedule",
})

SOURCE_TYPES = frozenset({
    "statute",
    "ordinance",
    "regulation",
    "policy",
    "contract",
})

RELATIONSHIP_TYPES = frozenset({
    "depends_on",
    "modifies",
    "supersedes",
    "exception_to",
    "clarifies",
})

EXTRACTION_METHODS = frozenset({
    "manual",
    "assisted_extraction",
    "automated_parsing",
})


# --- Data classes ---

@dataclass(frozen=True)
class SourceLocation:
    """Character-level provenance for a provision."""
    section: str
    text_span_start: int
    text_span_end: int
    source_text: str

    def to_dict(self) -> dict:
        return {
            "section": self.section,
            "text_span_start": self.text_span_start,
            "text_span_end": self.text_span_end,
            "source_text": self.source_text,
        }


@dataclass(frozen=True)
class Expression:
    """A condition expression: field, operator, value, optional unit."""
    field: str
    operator: str
    value: Any
    unit: Optional[str] = None

    def to_dict(self) -> dict:
        d = {
            "field": self.field,
            "operator": self.operator,
            "value": self.value,
        }
        if self.unit is not None:
            d["unit"] = self.unit
        return d


@dataclass(frozen=True)
class Condition:
    """A typed condition within an element."""
    condition_id: str
    condition_type: str
    expression: Expression

    def to_dict(self) -> dict:
        return {
            "condition_id": self.condition_id,
            "condition_type": self.condition_type,
            "expression": self.expression.to_dict(),
        }


@dataclass(frozen=True)
class Interpretation:
    """One possible reading of an ambiguous element."""
    interpretation_text: str
    source: str
    precedent: Optional[str] = None

    def to_dict(self) -> dict:
        d = {
            "interpretation_text": self.interpretation_text,
            "source": self.source,
        }
        if self.precedent is not None:
            d["precedent"] = self.precedent
        return d


@dataclass(frozen=True)
class Ambiguity:
    """Ambiguity annotation on an element. Never silently resolved."""
    type: str
    description: str
    potential_interpretations: list[Interpretation]
    requires_resolution: bool

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "description": self.description,
            "potential_interpretations": [i.to_dict() for i in self.potential_interpretations],
            "requires_resolution": self.requires_resolution,
        }


@dataclass(frozen=True)
class CrossReference:
    """Reference to another provision or document."""
    target_provision_id: str
    target_document_id: str
    relationship_type: str

    def to_dict(self) -> dict:
        return {
            "target_provision_id": self.target_provision_id,
            "target_document_id": self.target_document_id,
            "relationship_type": self.relationship_type,
        }


@dataclass(frozen=True)
class Element:
    """A typed element within a provision."""
    element_id: str
    element_type: str
    source_text: str
    conditions: list[Condition]
    confidence: float
    cross_references: list[CrossReference] = field(default_factory=list)
    ambiguity: Optional[Ambiguity] = None

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "element_id": self.element_id,
            "element_type": self.element_type,
            "source_text": self.source_text,
            "confidence": self.confidence,
        }
        if self.conditions:
            d["conditions"] = [c.to_dict() for c in self.conditions]
        if self.cross_references:
            d["cross_references"] = [cr.to_dict() for cr in self.cross_references]
        if self.ambiguity is not None:
            d["ambiguity"] = self.ambiguity.to_dict()
        return d


@dataclass(frozen=True)
class ProvisionProvenance:
    """Provenance metadata for a provision."""
    source_document_id: str
    source_hash: str
    extraction_method: str
    extracted_at: str
    extractor_version: Optional[str] = None

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "source_document_id": self.source_document_id,
            "source_hash": self.source_hash,
            "extraction_method": self.extraction_method,
            "extracted_at": self.extracted_at,
        }
        if self.extractor_version is not None:
            d["extractor_version"] = self.extractor_version
        return d


@dataclass(frozen=True)
class Provision:
    """A provision from source legal text, decomposed into elements."""
    provision_id: str
    provision_type: str
    provision_order: int
    source_location: SourceLocation
    elements: list[Element]
    provenance: ProvisionProvenance
    cross_references: list[CrossReference] = field(default_factory=list)

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "provision_id": self.provision_id,
            "provision_type": self.provision_type,
            "provision_order": self.provision_order,
            "source_location": self.source_location.to_dict(),
            "elements": [e.to_dict() for e in self.elements],
            "provenance": self.provenance.to_dict(),
        }
        if self.cross_references:
            d["cross_references"] = [cr.to_dict() for cr in self.cross_references]
        return d


@dataclass(frozen=True)
class Source:
    """Source document metadata."""
    source_type: str
    source_document_id: str
    source_title: str
    source_jurisdiction: str
    effective_date: str
    source_hash: str
    expiry_date: Optional[str] = None

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "source_type": self.source_type,
            "source_document_id": self.source_document_id,
            "source_title": self.source_title,
            "source_jurisdiction": self.source_jurisdiction,
            "effective_date": self.effective_date,
            "source_hash": self.source_hash,
        }
        if self.expiry_date is not None:
            d["expiry_date"] = self.expiry_date
        return d


@dataclass(frozen=True)
class CompilationMetadata:
    """Metadata about the compilation process."""
    total_provisions: int
    total_elements: int
    ambiguity_count: int
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "total_provisions": self.total_provisions,
            "total_elements": self.total_elements,
            "ambiguity_count": self.ambiguity_count,
        }
        if self.warnings:
            d["warnings"] = self.warnings
        return d


@dataclass(frozen=True)
class LegalIRDocument:
    """Dialect 1: Normalized legal representation.

    Immutable after construction. Use from_dict() to construct.
    Use to_dict() to serialize. Use validate() to check structural integrity.
    """
    ir_type: str
    ir_version: str
    document_id: str
    tenant_id: str
    source: Source
    provisions: list[Provision]
    compilation_metadata: CompilationMetadata

    def to_dict(self) -> dict:
        return {
            "ir_type": self.ir_type,
            "ir_version": self.ir_version,
            "document_id": self.document_id,
            "tenant_id": self.tenant_id,
            "source": self.source.to_dict(),
            "provisions": [p.to_dict() for p in self.provisions],
            "compilation_metadata": self.compilation_metadata.to_dict(),
        }

    def validate(self) -> list[str]:
        """Validate document structure. Returns list of errors (empty = valid)."""
        errors: list[str] = []

        if self.ir_type != "legal_ir":
            errors.append(f"ir_type must be 'legal_ir', got '{self.ir_type}'")
        if not self.document_id:
            errors.append("document_id is required")
        if not self.tenant_id:
            errors.append("tenant_id is required")
        if self.source.source_type not in SOURCE_TYPES:
            errors.append(f"source.source_type '{self.source.source_type}' not in {sorted(SOURCE_TYPES)}")

        element_ids: set[str] = set()
        provision_ids: set[str] = set()

        for prov in self.provisions:
            if not prov.provision_id:
                errors.append("provision.provision_id is required")
            if prov.provision_id in provision_ids:
                errors.append(f"duplicate provision_id: {prov.provision_id}")
            provision_ids.add(prov.provision_id)

            if prov.provision_type not in PROVISION_TYPES:
                errors.append(f"provision.provision_type '{prov.provision_type}' not in {sorted(PROVISION_TYPES)}")

            for elem in prov.elements:
                if not elem.element_id:
                    errors.append(f"element_id is required in provision {prov.provision_id}")
                if elem.element_id in element_ids:
                    errors.append(f"duplicate element_id: {elem.element_id}")
                element_ids.add(elem.element_id)

                if elem.element_type not in ELEMENT_TYPES:
                    errors.append(f"element_type '{elem.element_type}' not in {sorted(ELEMENT_TYPES)}")
                if not (0.0 <= elem.confidence <= 1.0):
                    errors.append(f"confidence {elem.confidence} out of range [0.0, 1.0] for {elem.element_id}")

                if elem.ambiguity is not None:
                    if elem.ambiguity.type not in AMBIGUITY_TYPES:
                        errors.append(f"ambiguity.type '{elem.ambiguity.type}' not in {sorted(AMBIGUITY_TYPES)}")

                for cond in elem.conditions:
                    if cond.condition_type not in CONDITION_TYPES:
                        errors.append(f"condition_type '{cond.condition_type}' not in {sorted(CONDITION_TYPES)}")

                for cr in elem.cross_references:
                    if cr.relationship_type not in RELATIONSHIP_TYPES:
                        errors.append(f"relationship_type '{cr.relationship_type}' not in {sorted(RELATIONSHIP_TYPES)}")

        # Metadata consistency
        if self.compilation_metadata.total_provisions != len(self.provisions):
            errors.append(
                f"compilation_metadata.total_provisions ({self.compilation_metadata.total_provisions}) "
                f"!= actual provision count ({len(self.provisions)})"
            )
        actual_elements = sum(len(p.elements) for p in self.provisions)
        if self.compilation_metadata.total_elements != actual_elements:
            errors.append(
                f"compilation_metadata.total_elements ({self.compilation_metadata.total_elements}) "
                f"!= actual element count ({actual_elements})"
            )
        actual_ambiguities = sum(
            1 for p in self.provisions for e in p.elements if e.ambiguity is not None
        )
        if self.compilation_metadata.ambiguity_count != actual_ambiguities:
            errors.append(
                f"compilation_metadata.ambiguity_count ({self.compilation_metadata.ambiguity_count}) "
                f"!= actual ambiguity count ({actual_ambiguities})"
            )

        return errors

    def compute_hash(self) -> str:
        return compute_hash(self.to_dict())

    def get_provision(self, provision_id: str) -> Optional[Provision]:
        for p in self.provisions:
            if p.provision_id == provision_id:
                return p
        return None

    def get_element(self, element_id: str) -> Optional[Element]:
        for p in self.provisions:
            for e in p.elements:
                if e.element_id == element_id:
                    return e
        return None

    def get_ambiguous_elements(self) -> list[Element]:
        return [
            e for p in self.provisions for e in p.elements if e.ambiguity is not None
        ]

    def get_elements_by_type(self, element_type: str) -> list[Element]:
        return [
            e for p in self.provisions for e in p.elements if e.element_type == element_type
        ]

    @property
    def provision_count(self) -> int:
        return len(self.provisions)

    @property
    def element_count(self) -> int:
        return sum(len(p.elements) for p in self.provisions)

    @property
    def ambiguity_count(self) -> int:
        return len(self.get_ambiguous_elements())

    @classmethod
    def from_dict(cls, data: dict) -> LegalIRDocument:
        """Construct from a dict. Validates structure and raises IRValidationError on failure."""
        try:
            doc = _build_legal_ir(data)
        except KeyError as e:
            raise IRValidationError([f"missing required field: {e}"]) from e
        errors = doc.validate()
        if errors:
            raise IRValidationError(errors)
        return doc


def _build_legal_ir(data: dict) -> LegalIRDocument:
    """Internal builder — no validation, just construction."""
    source = Source(
        source_type=data["source"]["source_type"],
        source_document_id=data["source"]["source_document_id"],
        source_title=data["source"]["source_title"],
        source_jurisdiction=data["source"]["source_jurisdiction"],
        effective_date=data["source"]["effective_date"],
        source_hash=data["source"]["source_hash"],
        expiry_date=data["source"].get("expiry_date"),
    )

    provisions = []
    for pdata in data.get("provisions", []):
        elements = []
        for edata in pdata.get("elements", []):
            conditions = []
            for cdata in edata.get("conditions", []):
                expr_data = cdata["expression"]
                conditions.append(Condition(
                    condition_id=cdata["condition_id"],
                    condition_type=cdata["condition_type"],
                    expression=Expression(
                        field=expr_data["field"],
                        operator=expr_data["operator"],
                        value=expr_data["value"],
                        unit=expr_data.get("unit"),
                    ),
                ))

            cross_refs = []
            for crdata in edata.get("cross_references", []):
                cross_refs.append(CrossReference(
                    target_provision_id=crdata["target_provision_id"],
                    target_document_id=crdata["target_document_id"],
                    relationship_type=crdata["relationship_type"],
                ))

            ambiguity = None
            if "ambiguity" in edata and edata["ambiguity"] is not None:
                adata = edata["ambiguity"]
                interpretations = [
                    Interpretation(
                        interpretation_text=idata["interpretation_text"],
                        source=idata["source"],
                        precedent=idata.get("precedent"),
                    )
                    for idata in adata.get("potential_interpretations", [])
                ]
                ambiguity = Ambiguity(
                    type=adata["type"],
                    description=adata["description"],
                    potential_interpretations=interpretations,
                    requires_resolution=adata["requires_resolution"],
                )

            elements.append(Element(
                element_id=edata["element_id"],
                element_type=edata["element_type"],
                source_text=edata["source_text"],
                conditions=conditions,
                cross_references=cross_refs,
                ambiguity=ambiguity,
                confidence=edata["confidence"],
            ))

        prov_cross_refs = []
        for crdata in pdata.get("cross_references", []):
            prov_cross_refs.append(CrossReference(
                target_provision_id=crdata["target_provision_id"],
                target_document_id=crdata["target_document_id"],
                relationship_type=crdata["relationship_type"],
            ))

        prov_source = pdata["source_location"]
        provisions.append(Provision(
            provision_id=pdata["provision_id"],
            provision_type=pdata["provision_type"],
            provision_order=pdata["provision_order"],
            source_location=SourceLocation(
                section=prov_source["section"],
                text_span_start=prov_source["text_span_start"],
                text_span_end=prov_source["text_span_end"],
                source_text=prov_source["source_text"],
            ),
            elements=elements,
            provenance=ProvisionProvenance(
                source_document_id=pdata["provenance"]["source_document_id"],
                source_hash=pdata["provenance"]["source_hash"],
                extraction_method=pdata["provenance"]["extraction_method"],
                extracted_at=pdata["provenance"]["extracted_at"],
                extractor_version=pdata["provenance"].get("extractor_version"),
            ),
            cross_references=prov_cross_refs,
        ))

    cmeta = data.get("compilation_metadata", {})
    compilation_metadata = CompilationMetadata(
        total_provisions=cmeta.get("total_provisions", len(provisions)),
        total_elements=cmeta.get("total_elements", sum(len(p.elements) for p in provisions)),
        ambiguity_count=cmeta.get("ambiguity_count", 0),
        warnings=cmeta.get("warnings", []),
    )

    return LegalIRDocument(
        ir_type=data.get("ir_type", "legal_ir"),
        ir_version=data.get("ir_version", "1.0.0"),
        document_id=data["document_id"],
        tenant_id=data["tenant_id"],
        source=source,
        provisions=provisions,
        compilation_metadata=compilation_metadata,
    )
