"""
Tests for C1 — Synthetic citizen profile schema and validator.

Run with:  pytest tests/test_citizen_profile_validator.py -v
"""

import json
from pathlib import Path

import pytest

from citizen_profile_validator import (
    ProfileValidationError,
    SyntheticFlagError,
    is_synthetic,
    load_schema,
    validate_profile,
    validate_synthetic_strict,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "citizen_profile.schema.json"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def schema():
    return load_schema(SCHEMA_PATH)


@pytest.fixture
def minimal_profile():
    """Minimal valid profile with only required fields."""
    return {
        "profile_id": "550e8400-e29b-41d4-a716-446655440000",
        "schema_version": "1.0.0",
        "synthetic": True,
        "created_at": "2026-03-26T12:00:00Z",
    }


@pytest.fixture
def full_profile():
    """Profile with all major optional fields populated."""
    return {
        "profile_id": "550e8400-e29b-41d4-a716-446655440001",
        "schema_version": "1.0.0",
        "synthetic": True,
        "created_at": "2026-03-26T12:00:00Z",
        "updated_at": "2026-03-26T13:00:00Z",
        "profile_name": {
            "given": "Jane",
            "family": "Doe",
            "middle": ["Marie"],
            "suffix": "PhD",
        },
        "demographics": {
            "date_of_birth": "1990-05-15",
            "age_group": "25_34",
            "gender": "female",
            "nationality": "US",
            "preferred_language": "en-US",
            "occupation": "Software Engineer",
        },
        "contact": {
            "email": "jane.doe.synthetic@example.org",
            "phone": {
                "mobile": "+15551234567",
            },
            "address": {
                "street_line1": "123 Main St",
                "city": "Springfield",
                "state": "IL",
                "postal_code": "62701",
                "country": "US",
            },
        },
        "government_ids": {
            "national_id": {
                "id_type": "drivers_license",
                "value": "****-****-1234",
                "masked": True,
            }
        },
        "edge_attributes": {
            "household_id": "660e8400-e29b-41d4-a716-446655440099",
            "relationship_to_head": "spouse",
            "linked_profile_ids": [
                "770e8400-e29b-41d4-a716-446655440002",
            ],
            "enrollment_ids": ["prog-001", "prog-002"],
            "jurisdiction_codes": ["US-IL", "US-CA"],
        },
        "tags": ["civic_participant", "urban"],
        "status": "active",
    }


# ---------------------------------------------------------------------------
# Schema existence
# ---------------------------------------------------------------------------

class TestSchemaExists:
    def test_schema_file_exists(self):
        assert SCHEMA_PATH.exists(), f"Schema not found at {SCHEMA_PATH}"

    def test_schema_is_valid_json(self, schema):
        assert "$schema" in schema
        assert "title" in schema
        assert "properties" in schema
        assert "type" in schema

    def test_schema_version_is_semver(self, schema):
        import re
        assert re.match(r"^\d+\.\d+\.\d+$", schema["version"])

    def test_schema_uses_draft_2020(self, schema):
        assert "draft/2020-12" in schema["$schema"]


# ---------------------------------------------------------------------------
# Schema structure
# ---------------------------------------------------------------------------

class TestSchemaFields:
    def test_required_fields(self, schema):
        required = set(schema["required"])
        assert "profile_id" in required
        assert "schema_version" in required
        assert "synthetic" in required
        assert "created_at" in required

    def test_profile_id_pattern(self, schema):
        pat = schema["properties"]["profile_id"]["pattern"]
        import re
        assert re.match(pat, "550e8400-e29b-41d4-a716-446655440000")
        assert not re.match(pat, "not-a-uuid")

    def test_synthetic_const_true(self, schema):
        # synthetic must be const: true
        assert schema["properties"]["synthetic"]["const"] is True

    def test_edge_attributes_properties(self, schema):
        ea = schema["properties"]["edge_attributes"]["properties"]
        assert "household_id" in ea
        assert "relationship_to_head" in ea
        assert "linked_profile_ids" in ea
        assert "jurisdiction_codes" in ea

    def test_edge_attributes_jurisdiction_code_pattern(self, schema):
        import re
        pat = schema["properties"]["edge_attributes"]["properties"]["jurisdiction_codes"]["items"]["pattern"]
        assert re.match(pat, "US-CA")
        assert re.match(pat, "US")
        assert re.match(pat, "GB-ENG")
        assert not re.match(pat, "us-ca")       # must be uppercase
        assert not re.match(pat, "US--CA")       # no double dash

    def test_additional_properties_false(self, schema):
        assert schema.get("additionalProperties") is False


# ---------------------------------------------------------------------------
# is_synthetic / validate_synthetic_strict
# ---------------------------------------------------------------------------

class TestSyntheticFlag:
    def test_is_synthetic_true(self, minimal_profile):
        assert is_synthetic(minimal_profile) is True

    def test_is_synthetic_false_when_absent(self):
        assert is_synthetic({}) is False
        assert is_synthetic({"synthetic": False}) is False

    def test_validate_synthetic_strict_passes(self, minimal_profile):
        validate_synthetic_strict(minimal_profile)  # should not raise

    def test_validate_synthetic_strict_raises_on_false(self):
        profile = {"profile_id": "x", "synthetic": False}
        with pytest.raises(SyntheticFlagError) as exc_info:
            validate_synthetic_strict(profile)
        assert "synthetic=false" in str(exc_info.value)

    def test_validate_synthetic_strict_raises_on_absent(self):
        profile = {"profile_id": "x"}  # no synthetic field
        with pytest.raises(SyntheticFlagError) as exc_info:
            validate_synthetic_strict(profile)
        assert "synthetic" in str(exc_info.value)


# ---------------------------------------------------------------------------
# validate_profile — success paths
# ---------------------------------------------------------------------------

class TestValidateProfileSuccess:
    def test_minimal_valid_profile(self, minimal_profile):
        result = validate_profile(minimal_profile)
        assert result["valid"] is True
        assert result["profile"]["profile_id"] == minimal_profile["profile_id"]

    def test_full_profile_valid(self, full_profile):
        result = validate_profile(full_profile)
        assert result["valid"] is True

    def test_strict_synthetic_false_skips_flag_check(self, full_profile):
        # Set synthetic=false — schema's const:true is bypassed when strict_synthetic=False.
        # The schema's synthetic field requires true, so this would fail the schema
        # check. Instead verify that strict_synthetic=False does NOT raise SyntheticFlagError.
        full_profile["synthetic"] = False
        # With strict_synthetic=False we skip SyntheticFlagError but still hit schema error.
        # Verify it raises ProfileValidationError (schema failure), not SyntheticFlagError.
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(full_profile, strict_synthetic=False)
        assert "synthetic" in str(exc_info.value)

    def test_profile_name_middle_optional(self):
        profile = {
            "profile_id": "550e8400-e29b-41d4-a716-446655440000",
            "schema_version": "1.0.0",
            "synthetic": True,
            "created_at": "2026-03-26T12:00:00Z",
            "profile_name": {"given": "John", "family": "Doe"},
        }
        result = validate_profile(profile)
        assert result["valid"] is True

    def test_edge_attributes_optional(self, minimal_profile):
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_government_ids_optional(self, minimal_profile):
        result = validate_profile(minimal_profile)
        assert result["valid"] is True


# ---------------------------------------------------------------------------
# validate_profile — failure paths
# ---------------------------------------------------------------------------

class TestValidateProfileFailures:
    def test_missing_required_review_id(self, minimal_profile):
        del minimal_profile["profile_id"]
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("profile_id" in e for e in exc_info.value.errors)

    def test_missing_required_schema_version(self, minimal_profile):
        del minimal_profile["schema_version"]
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_missing_required_created_at(self, minimal_profile):
        del minimal_profile["created_at"]
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_synthetic_must_be_true(self, minimal_profile):
        minimal_profile["synthetic"] = False
        with pytest.raises(SyntheticFlagError):
            validate_profile(minimal_profile)

    def test_profile_id_bad_uuid(self, minimal_profile):
        minimal_profile["profile_id"] = "not-a-uuid"
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("profile_id" in e for e in exc_info.value.errors)

    def test_schema_version_not_semver(self, minimal_profile):
        minimal_profile["schema_version"] = "v1"
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("schema_version" in e for e in exc_info.value.errors)

    def test_created_at_not_datetime(self, minimal_profile):
        minimal_profile["created_at"] = "not-a-datetime"
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("created_at" in e or "date-time" in e for e in exc_info.value.errors)

    def test_gender_invalid_enum(self, full_profile):
        full_profile["demographics"]["gender"] = "unknown_gender"
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(full_profile)
        assert any("gender" in e for e in exc_info.value.errors)

    def test_age_group_invalid_enum(self, full_profile):
        full_profile["demographics"]["age_group"] = "100_plus"
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)

    def test_phone_not_e164(self, full_profile):
        full_profile["contact"]["phone"]["mobile"] = "12345"
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)

    def test_country_must_be_two_letters(self, full_profile):
        full_profile["contact"]["address"]["country"] = "USA"
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)

    def test_jurisdiction_code_lowercase_rejected(self, full_profile):
        full_profile["edge_attributes"]["jurisdiction_codes"] = ["us-ca"]
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)

    def test_relationship_to_head_invalid(self, full_profile):
        full_profile["edge_attributes"]["relationship_to_head"] = "stranger"
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)

    def test_national_id_missing_required(self, full_profile):
        full_profile["government_ids"]["national_id"] = {"value": "abc"}
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)

    def test_additional_properties_rejected(self, minimal_profile):
        minimal_profile["extra_field"] = "forbidden"
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("extra_field" in e for e in exc_info.value.errors)

    def test_profile_name_middle_must_be_array(self, full_profile):
        full_profile["profile_name"]["middle"] = "not an array"
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)

    def test_tags_must_be_array_of_strings(self, full_profile):
        full_profile["tags"] = [1, 2, 3]
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)


# ---------------------------------------------------------------------------
# Edge attributes — contract behavior
# ---------------------------------------------------------------------------

class TestEdgeAttributesContract:
    def test_household_id_valid_uuid(self, full_profile):
        result = validate_profile(full_profile)
        assert result["valid"] is True

    def test_household_id_bad_uuid(self, minimal_profile):
        minimal_profile["edge_attributes"] = {"household_id": "not-uuid"}
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_linked_profile_ids_must_be_uuids(self, minimal_profile):
        minimal_profile["edge_attributes"] = {
            "linked_profile_ids": ["not-a-uuid"]
        }
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_jurisdiction_code_with_subdivision(self, minimal_profile):
        minimal_profile["edge_attributes"] = {"jurisdiction_codes": ["GB-ENG", "US-CA"]}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_status_enum(self, full_profile):
        for status in ["active", "inactive", "archived", "redacted"]:
            full_profile["status"] = status
            result = validate_profile(full_profile)
            assert result["valid"] is True

    def test_status_invalid(self, full_profile):
        full_profile["status"] = "pending"
        with pytest.raises(ProfileValidationError):
            validate_profile(full_profile)


# ---------------------------------------------------------------------------
# Integration: round-trip schema load
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_schema_load_from_default_path(self):
        schema = load_schema()
        assert schema["title"] == "Synthetic Citizen Profile"

    def test_full_profile_passes_all_gates(self, full_profile):
        result = validate_profile(full_profile)
        assert result["valid"] is True

    def test_strict_synthetic_blocks_production_markers(self, full_profile):
        full_profile["synthetic"] = False
        with pytest.raises(SyntheticFlagError):
            validate_profile(full_profile)

    def test_created_at_and_updated_at_both_datetime(self, full_profile):
        full_profile["updated_at"] = "not-a-datetime"
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(full_profile)
        assert any("updated_at" in e for e in exc_info.value.errors)


# ---------------------------------------------------------------------------
# Stage 3 — Outlier demographics and tail cases
# ---------------------------------------------------------------------------

class TestOutlierDemographics:
    """Cover tail-case demographic values."""

    def test_age_group_75_plus(self, minimal_profile):
        minimal_profile["demographics"] = {
            "date_of_birth": "1940-01-01",
            "age_group": "75_plus",
        }
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_age_group_under_18(self, minimal_profile):
        minimal_profile["demographics"] = {
            "date_of_birth": "2015-06-15",
            "age_group": "under_18",
        }
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_gender_non_binary(self, minimal_profile):
        minimal_profile["demographics"] = {"gender": "non-binary"}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_gender_prefer_not_to_say(self, minimal_profile):
        minimal_profile["demographics"] = {"gender": "prefer_not_to_say"}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_gender_other(self, minimal_profile):
        minimal_profile["demographics"] = {"gender": "other"}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_language_three_letter(self, minimal_profile):
        """BCP-47 three-letter language codes (e.g. yue for Cantonese)."""
        minimal_profile["demographics"] = {"preferred_language": "yue"}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_language_with_region(self, minimal_profile):
        minimal_profile["demographics"] = {"preferred_language": "pt-BR"}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True


# ---------------------------------------------------------------------------
# Stage 3 — Cross-field governance checks
# ---------------------------------------------------------------------------

class TestCrossFieldGovernance:
    """Validator cross-field checks beyond JSON Schema."""

    def test_dob_future_rejected(self, minimal_profile):
        minimal_profile["demographics"] = {"date_of_birth": "2099-01-01"}
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("future" in e for e in exc_info.value.errors)

    def test_dob_after_created_at_rejected_deterministically(self, minimal_profile):
        """Future DOB is evaluated against created_at (deterministic), not runtime date."""
        minimal_profile["created_at"] = "2020-01-01T00:00:00Z"
        minimal_profile["demographics"] = {"date_of_birth": "2021-01-01"}
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("future" in e for e in exc_info.value.errors)

    def test_dob_before_created_at_accepted_even_if_after_runtime_today(self, minimal_profile):
        """Validation should not drift with wall-clock date when created_at is in the future."""
        minimal_profile["created_at"] = "2100-01-01T00:00:00Z"
        minimal_profile["demographics"] = {"date_of_birth": "2099-01-01"}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_dob_before_1900_rejected(self, minimal_profile):
        minimal_profile["demographics"] = {"date_of_birth": "1850-01-01"}
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("1900" in e for e in exc_info.value.errors)

    def test_dob_exactly_1900_accepted(self, minimal_profile):
        minimal_profile["demographics"] = {"date_of_birth": "1900-01-01"}
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_household_id_without_relationship_rejected(self, minimal_profile):
        minimal_profile["edge_attributes"] = {
            "household_id": "660e8400-e29b-41d4-a716-446655440099",
        }
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("relationship_to_head" in e for e in exc_info.value.errors)

    def test_household_id_with_relationship_accepted(self, minimal_profile):
        minimal_profile["edge_attributes"] = {
            "household_id": "660e8400-e29b-41d4-a716-446655440099",
            "relationship_to_head": "head",
        }
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_masked_id_without_mask_chars_rejected(self, minimal_profile):
        minimal_profile["government_ids"] = {
            "national_id": {
                "id_type": "ssn",
                "value": "123456789",
                "masked": True,
            }
        }
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("mask" in e.lower() for e in exc_info.value.errors)

    def test_masked_id_with_asterisks_accepted(self, minimal_profile):
        minimal_profile["government_ids"] = {
            "national_id": {
                "id_type": "ssn",
                "value": "***-**-6789",
                "masked": True,
            }
        }
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_unmasked_id_no_mask_chars_accepted(self, minimal_profile):
        """masked=false does not require mask characters."""
        minimal_profile["government_ids"] = {
            "national_id": {
                "id_type": "ssn",
                "value": "123456789",
                "masked": False,
            }
        }
        result = validate_profile(minimal_profile)
        assert result["valid"] is True

    def test_whitespace_given_name_rejected(self, minimal_profile):
        minimal_profile["profile_name"] = {"given": "   ", "family": "Doe"}
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("whitespace" in e for e in exc_info.value.errors)

    def test_whitespace_family_name_rejected(self, minimal_profile):
        minimal_profile["profile_name"] = {"given": "Jane", "family": "  "}
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("whitespace" in e for e in exc_info.value.errors)

    def test_updated_at_before_created_at_rejected(self, minimal_profile):
        minimal_profile["created_at"] = "2026-03-26T12:00:00Z"
        minimal_profile["updated_at"] = "2026-03-26T11:59:59Z"
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("updated_at" in e and "created_at" in e for e in exc_info.value.errors)

    def test_updated_at_equal_created_at_accepted(self, minimal_profile):
        minimal_profile["created_at"] = "2026-03-26T12:00:00Z"
        minimal_profile["updated_at"] = "2026-03-26T12:00:00Z"
        result = validate_profile(minimal_profile)
        assert result["valid"] is True


# ---------------------------------------------------------------------------
# Stage 3 — Contract abuse / boundary tests
# ---------------------------------------------------------------------------

class TestContractAbuse:
    """Attempts to break the contract via type coercion, overflow, duplicates."""

    def test_synthetic_string_true_rejected(self, minimal_profile):
        """synthetic must be boolean true, not string 'true'."""
        minimal_profile["synthetic"] = "true"
        with pytest.raises(SyntheticFlagError):
            validate_profile(minimal_profile)

    def test_synthetic_1_rejected(self, minimal_profile):
        """synthetic must be boolean true, not integer 1."""
        minimal_profile["synthetic"] = 1
        with pytest.raises(SyntheticFlagError):
            validate_profile(minimal_profile)

    def test_duplicate_linked_profile_ids_rejected(self, minimal_profile):
        uid = "770e8400-e29b-41d4-a716-446655440002"
        minimal_profile["edge_attributes"] = {
            "linked_profile_ids": [uid, uid],
        }
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("unique" in e.lower() for e in exc_info.value.errors)

    def test_duplicate_jurisdiction_codes_rejected(self, minimal_profile):
        minimal_profile["edge_attributes"] = {
            "jurisdiction_codes": ["US-CA", "US-CA"],
        }
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("unique" in e.lower() for e in exc_info.value.errors)

    def test_duplicate_tags_rejected(self, minimal_profile):
        minimal_profile["tags"] = ["civic", "civic"]
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("unique" in e.lower() for e in exc_info.value.errors)

    def test_empty_enrollment_id_rejected(self, minimal_profile):
        minimal_profile["edge_attributes"] = {
            "enrollment_ids": [""],
        }
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_empty_tag_rejected(self, minimal_profile):
        minimal_profile["tags"] = [""]
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_empty_nationality_rejected(self, minimal_profile):
        minimal_profile["demographics"] = {"nationality": ""}
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_empty_occupation_rejected(self, minimal_profile):
        minimal_profile["demographics"] = {"occupation": ""}
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_empty_national_id_value_rejected(self, minimal_profile):
        minimal_profile["government_ids"] = {
            "national_id": {
                "id_type": "ssn",
                "value": "",
                "masked": False,
            }
        }
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_middle_names_over_limit_rejected(self, minimal_profile):
        """Schema caps middle names at 5."""
        minimal_profile["profile_name"] = {
            "given": "A",
            "family": "B",
            "middle": ["M1", "M2", "M3", "M4", "M5", "M6"],
        }
        with pytest.raises(ProfileValidationError):
            validate_profile(minimal_profile)

    def test_additional_properties_in_demographics(self, minimal_profile):
        minimal_profile["demographics"] = {"blood_type": "O+"}
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("blood_type" in e for e in exc_info.value.errors)

    def test_additional_properties_in_edge_attributes(self, minimal_profile):
        minimal_profile["edge_attributes"] = {"secret_link": "abc"}
        with pytest.raises(ProfileValidationError) as exc_info:
            validate_profile(minimal_profile)
        assert any("secret_link" in e for e in exc_info.value.errors)


# ---------------------------------------------------------------------------
# Stage 3 — Edge attribute relationship enum coverage
# ---------------------------------------------------------------------------

class TestRelationshipEnumCoverage:
    """All relationship_to_head enum values accepted."""

    @pytest.mark.parametrize("rel", [
        "head", "spouse", "child", "parent", "sibling",
        "other_dependent", "non_related",
    ])
    def test_all_relationship_values_valid(self, minimal_profile, rel):
        minimal_profile["edge_attributes"] = {
            "household_id": "660e8400-e29b-41d4-a716-446655440099",
            "relationship_to_head": rel,
        }
        result = validate_profile(minimal_profile)
        assert result["valid"] is True


# ---------------------------------------------------------------------------
# Stage 3 — Government ID type enum coverage
# ---------------------------------------------------------------------------

class TestGovIdTypeCoverage:
    """All id_type enum values accepted."""

    @pytest.mark.parametrize("id_type", [
        "ssn", "nin", "drivers_license", "passport", "voter_id", "other",
    ])
    def test_all_id_types_valid(self, minimal_profile, id_type):
        minimal_profile["government_ids"] = {
            "national_id": {
                "id_type": id_type,
                "value": "***1234",
                "masked": True,
            }
        }
        result = validate_profile(minimal_profile)
        assert result["valid"] is True
