"""
Shared fact vocabulary for the ORTUS permit pipeline.

Canonical field definitions consumed by:
  - rules_precheck.extract_facts: builds fact dicts from PermitApplications.
  - document_converter._infer_field: maps ordinance text to canonical fields.
  - rule_registry: Rule IR conditions reference these field names.

Every field name produced anywhere in the pipeline must exist in VOCABULARY,
giving downstream consumers a single registry of known facts.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any, Callable, Optional


# Sentinel returned by extractors to signal a field does not apply to the
# current PermitApplication (e.g. fence_height_ft on a shed permit). The
# caller omits the key rather than writing None.
UNSET: Any = object()


@dataclass(frozen=True)
class FactField:
    """Canonical definition of a fact consumed by permit pipeline rules."""
    name: str
    py_type: type
    unit: Optional[str]
    extractor: Callable[[Any], Any]
    aliases: frozenset[str] = dc_field(default_factory=frozenset)


# --- Extractors ---------------------------------------------------------------

def _applicant_id(app: Any) -> Any:
    return app.applicant.applicant_id


def _municipality_id(app: Any) -> Any:
    return app.municipality_id


def _permit_type(app: Any) -> Any:
    return app.details.permit_type.value


def _parcel_id(app: Any) -> Any:
    return app.property.parcel_id


def _zoning_district(app: Any) -> Any:
    return app.property.zoning_district


def _is_corner_lot(app: Any) -> Any:
    return app.property.is_corner_lot


def _is_historic_district(app: Any) -> Any:
    return app.property.is_historic_district


def _estimated_cost(app: Any) -> Any:
    return app.details.estimated_cost


def _is_within_jurisdiction_boundary(app: Any) -> Any:
    """Delegate to the registered boundary resolver.

    Returns UNSET if the application has no coordinates. The resolver is
    imported lazily to avoid a circular import at module load time.
    """
    latitude = getattr(app.property, "latitude", None)
    longitude = getattr(app.property, "longitude", None)
    if latitude is None or longitude is None:
        return UNSET
    from src.permits.boundary.resolver import get_boundary_resolver

    return get_boundary_resolver().is_within_boundary(
        app.municipality_id, float(latitude), float(longitude),
    )


def _only_if(permit_type_value: str, attr: str) -> Callable[[Any], Any]:
    """Extractor factory: returns the details attr only when permit_type matches."""
    def _extract(app: Any) -> Any:
        if app.details.permit_type.value != permit_type_value:
            return UNSET
        return getattr(app.details, attr)
    return _extract


def _never(app: Any) -> Any:
    """Extractor for vocabulary entries that are output-only (converter fallbacks)."""
    return UNSET


# --- Vocabulary ---------------------------------------------------------------

VOCABULARY: dict[str, FactField] = {
    # Universal fields (all permits)
    "applicant_id": FactField("applicant_id", str, None, _applicant_id),
    "municipality_id": FactField("municipality_id", str, None, _municipality_id),
    "permit_type": FactField("permit_type", str, None, _permit_type),
    "parcel_id": FactField("parcel_id", str, None, _parcel_id),
    "zoning_district": FactField("zoning_district", str, None, _zoning_district),
    "is_corner_lot": FactField("is_corner_lot", bool, None, _is_corner_lot),
    "is_historic_district": FactField("is_historic_district", bool, None, _is_historic_district),
    "estimated_cost": FactField("estimated_cost", float, "usd", _estimated_cost),
    "is_within_jurisdiction_boundary": FactField(
        "is_within_jurisdiction_boundary", bool, None,
        _is_within_jurisdiction_boundary,
    ),

    # Fence
    "fence_height_ft": FactField(
        "fence_height_ft", float, "feet",
        _only_if("fence", "fence_height_ft"),
        aliases=frozenset({"fence height", "fence tall", "height of fence"}),
    ),
    "fence_material": FactField(
        "fence_material", str, None,
        _only_if("fence", "fence_material"),
    ),
    "fence_location": FactField(
        "fence_location", str, None,
        _only_if("fence", "fence_location"),
    ),

    # Shed
    "shed_size_sqft": FactField(
        "shed_size_sqft", float, "sqft",
        _only_if("shed", "shed_size_sqft"),
        aliases=frozenset({"shed size", "shed area", "shed square"}),
    ),
    "shed_distance_from_property_line_ft": FactField(
        "shed_distance_from_property_line_ft", float, "feet",
        _only_if("shed", "shed_distance_from_property_line_ft"),
        aliases=frozenset({"shed setback", "shed distance"}),
    ),

    # Window
    "window_count": FactField(
        "window_count", int, None,
        _only_if("window_replacement", "window_count"),
    ),
    "window_location": FactField(
        "window_location", str, None,
        _only_if("window_replacement", "window_location"),
    ),
    "is_historic_window_style": FactField(
        "is_historic_window_style", bool, None,
        _only_if("window_replacement", "is_historic_window_style"),
    ),

    # Garage door
    "garage_door_facing_street": FactField(
        "garage_door_facing_street", bool, None,
        _only_if("garage_door_replacement", "garage_door_facing_street"),
    ),
    "garage_door_material": FactField(
        "garage_door_material", str, None,
        _only_if("garage_door_replacement", "garage_door_material"),
    ),

    # Generic converter fallbacks — not emitted by extract_facts, but
    # document_converter._infer_field can resolve to these when no domain
    # match is available. Kept in VOCABULARY so every inferred field is known.
    "setback_ft": FactField(
        "setback_ft", float, "feet", _never,
        aliases=frozenset({"setback"}),
    ),
    "height_ft": FactField(
        "height_ft", float, "feet", _never,
        aliases=frozenset({"height", "tall"}),
    ),
    "distance_ft": FactField(
        "distance_ft", float, "feet", _never,
        aliases=frozenset({"distance"}),
    ),
    "dimension_ft": FactField("dimension_ft", float, "feet", _never),
    "area_sqft": FactField("area_sqft", float, "sqft", _never),
    "value": FactField("value", float, None, _never),
}


# Fallback fields used by converter when no domain-specific match is found.
GENERIC_FIELDS: frozenset[str] = frozenset({"value", "dimension_ft", "distance_ft", "area_sqft"})


def infer_field(line: str, unit: Optional[str] = None) -> tuple[str, float]:
    """Infer the canonical field name from an ordinance line and its unit.

    Matching strategy:
      1. Walk VOCABULARY aliases. A multi-word alias matches when every word
         appears in the line (case-insensitive). The most specific alias
         (greatest word count) wins; ties broken alphabetically for determinism.
      2. Fall back to unit-based generic fields (height_ft, distance_ft, etc.).
      3. Final fallback: "value".

    Returns:
        (field_name, confidence) where confidence is in [0.0, 1.0]. A specific
        domain match returns 1.0; generic fallbacks return lower values.
    """
    line_lower = line.lower()

    candidates: list[tuple[int, str]] = []
    for name, ff in VOCABULARY.items():
        if name in GENERIC_FIELDS:
            continue
        for alias in ff.aliases:
            words = alias.split()
            if not words:
                continue
            if all(w in line_lower for w in words):
                candidates.append((len(words), name))

    if candidates:
        candidates.sort(key=lambda c: (-c[0], c[1]))
        top_specificity = candidates[0][0]
        # Confidence scales with alias specificity; multi-word aliases are
        # treated as strong matches (1.0), single-word aliases as moderate (0.7).
        confidence = 1.0 if top_specificity >= 2 else 0.7
        return (candidates[0][1], confidence)

    # Check area units before length units: "sq ft" contains "ft" as a substring,
    # so the linear-foot branch would otherwise swallow square-footage units.
    if unit and ("sq" in unit or "square" in unit):
        return ("area_sqft", 0.4)
    if unit and ("feet" in unit or "ft" in unit):
        if "height" in line_lower or "tall" in line_lower:
            return ("height_ft", 0.5)
        if "setback" in line_lower or "distance" in line_lower:
            return ("distance_ft", 0.5)
        return ("dimension_ft", 0.4)

    return ("value", 0.3)
