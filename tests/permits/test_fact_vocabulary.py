"""
Tests for the shared fact vocabulary.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.fact_vocabulary import (
    GENERIC_FIELDS,
    UNSET,
    VOCABULARY,
    FactField,
    infer_field,
)


# Fields the permit pipeline must know about. If a rule or extractor adds a
# new name, it must be registered in VOCABULARY — this test enforces that.
_EXPECTED_FIELDS = {
    # Universal facts
    "applicant_id", "municipality_id", "permit_type", "parcel_id",
    "zoning_district", "is_corner_lot", "is_historic_district", "estimated_cost",
    "is_within_jurisdiction_boundary",
    # Fence
    "fence_height_ft", "fence_material", "fence_location",
    # Shed
    "shed_size_sqft", "shed_distance_from_property_line_ft",
    # Window
    "window_count", "window_location", "is_historic_window_style",
    # Garage door
    "garage_door_facing_street", "garage_door_material",
    # Converter generics
    "setback_ft", "height_ft", "distance_ft", "dimension_ft", "area_sqft", "value",
}


class TestVocabularyStructure:
    def test_vocabulary_fields_exist(self):
        missing = _EXPECTED_FIELDS - VOCABULARY.keys()
        assert not missing, f"VOCABULARY missing required fields: {sorted(missing)}"

    def test_vocabulary_entries_are_factfields(self):
        for name, ff in VOCABULARY.items():
            assert isinstance(ff, FactField)
            assert ff.name == name
            assert callable(ff.extractor)

    def test_generic_fields_subset_of_vocabulary(self):
        assert GENERIC_FIELDS <= VOCABULARY.keys()


class TestInferFieldKnownPatterns:
    def test_fence_height_alias(self):
        name, conf = infer_field("No fence shall exceed six (6) feet in height.", "feet")
        assert name == "fence_height_ft"
        assert conf == 1.0

    def test_shed_size_alias(self):
        name, conf = infer_field(
            "Sheds shall not exceed two hundred (200) square feet in area.",
            "sq ft",
        )
        assert name == "shed_size_sqft"
        assert conf == 1.0

    def test_shed_setback_alias(self):
        name, conf = infer_field(
            "Sheds must be at least 5 feet from property lines per setback rules.",
            "feet",
        )
        assert name == "shed_distance_from_property_line_ft"
        assert conf == 1.0

    def test_generic_height_when_no_domain_keyword(self):
        name, conf = infer_field("Structures must not exceed 35 feet in height.", "feet")
        assert name == "height_ft"
        assert conf == 0.7  # single-word alias match


class TestInferFieldUnknownReturnsGeneric:
    def test_unknown_line_returns_value_with_low_confidence(self):
        name, conf = infer_field("An indeterminate statement.", None)
        assert name == "value"
        assert name in GENERIC_FIELDS
        assert conf < 0.5

    def test_unknown_feet_unit_returns_dimension(self):
        name, conf = infer_field("Limit is 10 feet.", "feet")
        assert name == "dimension_ft"
        assert name in GENERIC_FIELDS
        assert conf < 0.7

    def test_unknown_sqft_unit_returns_area(self):
        name, conf = infer_field("Limit is 300 square feet.", "sq ft")
        assert name == "area_sqft"
        assert name in GENERIC_FIELDS
        assert conf < 0.7


class TestExtractorSemantics:
    """Extractors should return UNSET when a field doesn't apply to a permit."""

    def _app(self, permit_type, **details_kwargs):
        from src.permits.models.permit import (
            ApplicantInfo, PermitApplication, PermitDetails, PermitType, PropertyInfo,
        )
        applicant = ApplicantInfo(applicant_id="a1", full_name="x", address="y")
        prop = PropertyInfo(parcel_id="p1", address="y")
        base = {"permit_type": permit_type, "description": "d"}
        base.update(details_kwargs)
        details = PermitDetails(**base)
        return PermitApplication.create_new(permit_type, applicant, prop, details, "m1")

    def test_fence_field_unset_for_shed_permit(self):
        from src.permits.models.permit import PermitType
        app = self._app(PermitType.SHED, shed_size_sqft=100.0)
        assert VOCABULARY["fence_height_ft"].extractor(app) is UNSET

    def test_shed_field_set_for_shed_permit(self):
        from src.permits.models.permit import PermitType
        app = self._app(PermitType.SHED, shed_size_sqft=100.0)
        assert VOCABULARY["shed_size_sqft"].extractor(app) == 100.0

    def test_universal_field_always_set(self):
        from src.permits.models.permit import PermitType
        app = self._app(PermitType.SHED)
        assert VOCABULARY["municipality_id"].extractor(app) == "m1"
