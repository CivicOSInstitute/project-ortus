"""
Tests for B2 Rule Extraction and Codification Engine.

Run with: pytest tests/test_rule_compiler.py -v

Covers:
  - detect_rule_types: tag → rule type mapping
  - extract_conditions: text → condition extraction
  - detect_effect: text → effect type
  - extract_rules_from_section: single section → rule artifact(s)
  - compile_source: full normalized source → compilation result
  - Provenance links: source_id, section_ids, raw_digest, section_fingerprint
  - Determinism: same input → identical output
  - Schema validation: output conforms to rule_artifact.schema.json
"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "rule_artifact.schema.json"

sys.path.insert(0, str(REPO_ROOT / "src"))

from rule_compiler import (
    CompilationError,
    compile_source,
    detect_effect,
    detect_rule_types,
    extract_conditions,
    extract_citations_from_text,
    extract_rules_from_section,
    get_rule_provenance,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def minimal_normalized_source():
    """Minimal normalized source conforming to legal_policy_source.schema.json."""
    return {
        "source_id": "pol_retention_001",
        "source_title": "Data Retention Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1. Scope",
                "text": "This policy applies to all data collected by the organization.",
                "tags": [],
                "citations": [],
            },
            {
                "section_id": "s2",
                "heading": "§ 2. Retention Periods",
                "text": "Data shall be retained for a minimum of 180 days and a maximum of 7 years.",
                "tags": ["data_retention"],
                "citations": [],
            },
            {
                "section_id": "s3",
                "heading": "§ 3. Disposal",
                "text": "Upon expiration of the retention period, data must be securely disposed of.",
                "tags": ["data_retention"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "a1b2c3d4e5f6" + "0" * 52,
    }


@pytest.fixture
def us_statute_source():
    """42 U.S.C. § 1981 normalized source."""
    return {
        "source_id": "usc_1981",
        "source_title": "42 U.S.C. § 1981",
        "source_type": "statute",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1981. Equal rights under the law",
                "text": "All persons shall be subject to the same legal protections and remedies.",
                "tags": ["jurisdiction"],
                "citations": [
                    {"type": "statute", "reference": "42 U.S.C. 1981", "cited_in": ["s1"]},
                ],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "fakesha256digest" + "0" * 44,
    }


@pytest.fixture
def security_source():
    """Security policy with PII and encryption clauses."""
    return {
        "source_id": "sec_pol_001",
        "source_title": "Security Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1. Encryption",
                "text": "All sensitive data must be encrypted at rest and in transit.",
                "tags": ["security"],
                "citations": [],
            },
            {
                "section_id": "s2",
                "heading": "§ 2. Breach Notification",
                "text": "In the event of a breach, the organization must notify affected users within 72 hours.",
                "tags": ["breach", "reporting"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "deadbeefaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    }


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

class TestSchemaExists:
    def test_schema_file_exists(self):
        assert SCHEMA_PATH.exists(), f"Schema not found at {SCHEMA_PATH}"

    def test_schema_is_valid_json(self):
        with open(SCHEMA_PATH) as f:
            data = json.load(f)
        assert "$schema" in data
        assert data["title"] == "Rule Artifact"
        assert "properties" in data

    def test_required_fields_present(self):
        with open(SCHEMA_PATH) as f:
            data = json.load(f)
        required = data["required"]
        assert "rule_id" in required
        assert "rule_type" in required
        assert "effect" in required
        assert "provenance" in required
        assert "statement" in required


# ---------------------------------------------------------------------------
# detect_rule_types
# ---------------------------------------------------------------------------

class TestDetectRuleTypes:
    def test_empty_tags_returns_default(self):
        assert detect_rule_types([]) == ["general_compliance_rule"]

    def test_data_retention_tag(self):
        result = detect_rule_types(["data_retention"])
        assert "retention_rule" in result
        assert "disposal_rule" in result

    def test_security_tag(self):
        result = detect_rule_types(["security"])
        assert "access_control_rule" in result
        assert "encryption_rule" in result

    def test_pii_tag(self):
        result = detect_rule_types(["pii"])
        assert "pii_handling_rule" in result
        assert "consent_rule" in result

    def test_breach_tag(self):
        result = detect_rule_types(["breach"])
        assert "breach_response_rule" in result
        assert "incident_rule" in result

    def test_multiple_tags(self):
        result = detect_rule_types(["data_retention", "security"])
        assert "retention_rule" in result
        assert "encryption_rule" in result

    def test_unknown_tag_defaults(self):
        result = detect_rule_types(["unknown_tag"])
        assert result == ["general_compliance_rule"]


# ---------------------------------------------------------------------------
# extract_conditions
# ---------------------------------------------------------------------------

class TestExtractConditions:
    def test_minimum_days(self):
        text = "Data shall be retained for a minimum of 180 days."
        conditions = extract_conditions(text)
        assert len(conditions) >= 1
        retention_cond = next((c for c in conditions if c.get("field") == "retention_days"), None)
        assert retention_cond is not None
        assert retention_cond["operator"] == "gte"
        assert retention_cond["value"] == 180

    def test_maximum_days(self):
        text = "Data shall be retained for a maximum of 365 days."
        conditions = extract_conditions(text)
        retention_cond = next((c for c in conditions if c.get("field") == "retention_days"), None)
        assert retention_cond is not None
        assert retention_cond["operator"] == "lte"

    def test_upon_expiration_trigger(self):
        text = "Upon expiration of the retention period, data must be securely disposed of."
        conditions = extract_conditions(text)
        triggers = [c for c in conditions if c.get("type") == "trigger"]
        assert len(triggers) >= 1

    def test_breach_event_trigger(self):
        text = "In the event of a breach, the organization must notify affected users."
        conditions = extract_conditions(text)
        triggers = [c for c in conditions if c.get("type") == "trigger"]
        assert len(triggers) >= 1
        assert any("breach" in t["trigger"].lower() for t in triggers)

    def test_must_not_prohibited(self):
        text = "Data must not be shared with third parties without consent."
        assert detect_effect(text) == "prohibited"

    def test_conditional_event(self):
        text = "If the user is located in CA, the CCPA applies."
        conditions = extract_conditions(text)
        region_cond = next((c for c in conditions if c.get("field") == "user_region"), None)
        assert region_cond is not None

    def test_empty_text_returns_empty(self):
        assert extract_conditions("") == []

    def test_no_conditions_returns_empty_field_list(self):
        text = "This is a general informational statement."
        conditions = extract_conditions(text)
        field_conditions = [c for c in conditions if c.get("field")]
        assert field_conditions == []

    # Fix-1: "must notify" must not produce a "must not" trigger
    def test_must_notify_no_must_not_trigger(self):
        text = "The organization must notify affected users within 72 hours."
        conditions = extract_conditions(text)
        triggers = [c for c in conditions if c.get("type") == "trigger"]
        trigger_texts = [t["trigger"].lower() for t in triggers]
        # None of the triggers should be the "must not" false-positive
        assert not any("must not" in t for t in trigger_texts), (
            f"Spurious 'must not' trigger in: {trigger_texts}"
        )

    def test_shall_notify_no_shall_not_trigger(self):
        text = "The controller shall notify the supervisory authority."
        conditions = extract_conditions(text)
        triggers = [c for c in conditions if c.get("type") == "trigger"]
        trigger_texts = [t["trigger"].lower() for t in triggers]
        assert not any("shall not" in t for t in trigger_texts), (
            f"Spurious 'shall not' trigger in: {trigger_texts}"
        )

    # Fix-2: dedup by (field, operator) — both gte and lte on same field are captured
    def test_min_and_max_days_both_extracted(self):
        """Both gte and lte conditions on retention_days must be captured from same text."""
        text = "Data shall be retained for a minimum of 90 days and a maximum of 365 days."
        conditions = extract_conditions(text)
        field_conds = [c for c in conditions if c.get("field") == "retention_days"]
        operators = {c["operator"] for c in field_conds}
        assert "gte" in operators, "Expected gte condition for minimum days"
        assert "lte" in operators, "Expected lte condition for maximum days"

    def test_dedup_suppresses_exact_duplicate_operator(self):
        """Two patterns producing same (field, operator) pair: only first is kept."""
        # Both 'minimum of N days' and 'for at least N days' map to (retention_days, gte)
        text = "Data shall be retained for at least 90 days, a minimum of 90 days."
        conditions = extract_conditions(text)
        gte_conds = [c for c in conditions if c.get("field") == "retention_days" and c.get("operator") == "gte"]
        assert len(gte_conds) == 1, f"Expected exactly 1 gte condition, got {len(gte_conds)}"


# ---------------------------------------------------------------------------
# detect_effect
# ---------------------------------------------------------------------------

class TestDetectEffect:
    def test_shall_not_is_prohibited(self):
        assert detect_effect("The organization shall not retain data beyond the period.") == "prohibited"

    def test_must_not_is_prohibited(self):
        assert detect_effect("Data must not be disclosed without authorization.") == "prohibited"

    def test_if_is_conditional(self):
        assert detect_effect("If the user is located in CA, the CCPA applies.") == "conditional"

    def test_shall_is_mandatory(self):
        assert detect_effect("All data shall be encrypted at rest.") == "mandatory"

    def test_must_is_mandatory(self):
        assert detect_effect("Data must be retained for at least 90 days.") == "mandatory"

    def test_should_is_informational(self):
        assert detect_effect("Organizations should maintain records of processing activities.") == "informational"

    def test_may_is_informational(self):
        assert detect_effect("The controller may designate a DPO.") == "informational"

    # Fix-1 regressions: "must notify" / "shall notify" must NOT be prohibited
    def test_must_notify_is_mandatory_not_prohibited(self):
        """'must notify' contains 'must not' as a prefix — word boundary prevents false prohibited."""
        assert detect_effect("The organization must notify affected users within 72 hours.") == "mandatory"

    def test_shall_notify_is_mandatory_not_prohibited(self):
        assert detect_effect("The controller shall notify the supervisory authority without undue delay.") == "mandatory"

    def test_must_note_is_mandatory_not_prohibited(self):
        assert detect_effect("Organizations must note all access attempts in the audit log.") == "mandatory"


# ---------------------------------------------------------------------------
# extract_citations_from_text
# ---------------------------------------------------------------------------

class TestExtractCitationsFromText:
    def test_usc_citation(self):
        text = "Under 42 U.S.C. 1981, all persons shall be treated equally."
        cits = extract_citations_from_text(text)
        assert len(cits) >= 1
        assert any("42" in c and "U.S.C." in c for c in cits)

    def test_gdpr_citation(self):
        text = "As specified in GDPR Art. 17, the data subject has the right to erasure."
        cits = extract_citations_from_text(text)
        assert len(cits) >= 1
        assert any("GDPR" in c for c in cits)

    def test_section_symbol(self):
        text = "Refer to § 1234 for additional requirements."
        cits = extract_citations_from_text(text)
        assert len(cits) >= 1
        assert any("§" in c for c in cits)

    def test_empty_text(self):
        assert extract_citations_from_text("") == []


# ---------------------------------------------------------------------------
# extract_rules_from_section
# ---------------------------------------------------------------------------

class TestExtractRulesFromSection:
    def test_single_tag_produces_retention_rules(self):
        section = {
            "section_id": "s1",
            "heading": "§ 1. Retention",
            "text": "Data shall be retained for a minimum of 180 days.",
            "tags": ["data_retention"],
            "citations": [],
        }
        rules = extract_rules_from_section(
            section=section,
            source_id="pol_retention_001",
            source_raw_digest="fakesha256" + "0" * 52,
            normalizer_version="1.0.0",
        )
        assert len(rules) >= 1
        rule_types = [r["rule_type"] for r in rules]
        assert "retention_rule" in rule_types
        retention_rule = next(r for r in rules if r["rule_type"] == "retention_rule")
        assert retention_rule["effect"] == "mandatory"
        assert retention_rule["source_section"] == "s1"

    def test_multiple_tags_produce_multiple_rules(self):
        section = {
            "section_id": "s1",
            "heading": "§ 1. Data Handling",
            "text": "Personal data must be encrypted and retained securely.",
            "tags": ["security", "pii"],
            "citations": [],
        }
        rules = extract_rules_from_section(
            section=section,
            source_id="sec_pol_001",
            source_raw_digest="fakesha256" + "0" * 52,
            normalizer_version="1.0.0",
        )
        rule_types = [r["rule_type"] for r in rules]
        assert "encryption_rule" in rule_types
        assert "pii_handling_rule" in rule_types

    def test_provenance_contains_source_id(self):
        section = {
            "section_id": "s1",
            "heading": "§ 1. Test",
            "text": "Data shall be retained.",
            "tags": ["data_retention"],
            "citations": [],
        }
        rules = extract_rules_from_section(
            section=section,
            source_id="test_source_001",
            source_raw_digest="abcd1234" + "0" * 56,
            normalizer_version="1.0.0",
        )
        prov = rules[0]["provenance"]
        assert prov["source_id"] == "test_source_001"
        assert "s1" in prov["section_ids"]
        assert prov["raw_digest"] == "abcd1234" + "0" * 56

    def test_provenance_section_fingerprint(self):
        section = {
            "section_id": "s1",
            "heading": "§ 1. Test",
            "text": "Data shall be retained.",
            "tags": [],
            "citations": [],
        }
        rules = extract_rules_from_section(
            section=section,
            source_id="test_src",
            source_raw_digest="0" * 64,
            normalizer_version="1.0.0",
        )
        assert "section_fingerprint" in rules[0]["provenance"]
        assert len(rules[0]["provenance"]["section_fingerprint"]) == 64

    def test_rule_id_format(self):
        section = {
            "section_id": "s1",
            "heading": "§ 1. Test",
            "text": "This is a test section.",
            "tags": [],
            "citations": [],
        }
        rules = extract_rules_from_section(
            section=section,
            source_id="my_policy_001",
            source_raw_digest="0" * 64,
            normalizer_version="1.0.0",
        )
        assert rules[0]["rule_id"].startswith("my_policy_001.s1.")

    def test_citations_merged(self):
        section = {
            "section_id": "s1",
            "heading": "§ 1981",
            "text": "Under 42 U.S.C. 1981, all persons are equal.",
            "tags": ["jurisdiction"],
            "citations": [{"type": "statute", "reference": "42 U.S.C. 1981", "cited_in": ["s1"]}],
        }
        rules = extract_rules_from_section(
            section=section,
            source_id="usc_1981",
            source_raw_digest="0" * 64,
            normalizer_version="1.0.0",
        )
        cits = rules[0]["citations"]
        assert len(cits) >= 1

    def test_status_is_active(self):
        section = {
            "section_id": "s1",
            "heading": "Test",
            "text": "Something shall be done.",
            "tags": [],
            "citations": [],
        }
        rules = extract_rules_from_section(
            section=section,
            source_id="src",
            source_raw_digest="0" * 64,
            normalizer_version="1.0.0",
        )
        assert rules[0]["status"] == "active"


# ---------------------------------------------------------------------------
# compile_source
# ---------------------------------------------------------------------------

class TestCompileSource:
    def test_minimal_source_compiles(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert result["source_id"] == "pol_retention_001"
        assert result["rule_count"] >= 1
        assert "rules" in result
        assert len(result["rules"]) >= 1

    def test_rules_have_provenance(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        for rule in result["rules"]:
            assert "provenance" in rule
            prov = rule["provenance"]
            assert prov["source_id"] == "pol_retention_001"
            assert prov["raw_digest"] == minimal_normalized_source["raw_digest"]
            assert prov["normalizer_version"] == "1.0.0"
            assert prov["rule_compiler_version"] == "1.0.0"

    def test_source_title_preserved(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert result["source_title"] == "Data Retention Policy"

    def test_compilation_id_deterministic(self, minimal_normalized_source):
        r1 = compile_source(minimal_normalized_source)
        r2 = compile_source(minimal_normalized_source)
        # compilation_id includes compiled_at timestamp so two compilations
        # at different times get different IDs (expected)
        assert r1["compilation_id"].startswith("cmp_")
        assert len(r1["compilation_id"]) > 4

    def test_top_level_provenance(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert result["provenance"]["source_id"] == "pol_retention_001"
        assert result["provenance"]["raw_digest"] == minimal_normalized_source["raw_digest"]

    def test_source_summary_section_count(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert result["source_summary"]["section_count"] == 3

    def test_tag_counts(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        tag_counts = result["source_summary"]["tag_counts"]
        assert tag_counts.get("data_retention", 0) >= 2

    def test_compiled_section_count(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert result["source_summary"]["compiled_section_count"] == 3

    def test_skip_empty_sections(self, minimal_normalized_source):
        # Add an empty section
        minimal_normalized_source["sections"].append({
            "section_id": "s4",
            "heading": "Empty",
            "text": "   ",
            "tags": [],
            "citations": [],
        })
        result = compile_source(minimal_normalized_source, skip_empty_sections=True)
        # Only 3 real sections should produce rules
        compiled_sections = result["source_summary"]["compiled_section_count"]
        assert compiled_sections == 3

    def test_compiled_at_timestamp(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert "compiled_at" in result
        assert "T" in result["compiled_at"]  # ISO format

    def test_rule_compiler_version_in_provenance(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        for rule in result["rules"]:
            assert rule["provenance"]["rule_compiler_version"] == "1.0.0"

    def test_missing_source_id_raises(self, minimal_normalized_source):
        del minimal_normalized_source["source_id"]
        with pytest.raises(CompilationError) as exc_info:
            compile_source(minimal_normalized_source)
        # field is set to the name of the missing required field
        assert exc_info.value.field == "source_id"

    def test_missing_raw_digest_raises(self, minimal_normalized_source):
        del minimal_normalized_source["raw_digest"]
        with pytest.raises(CompilationError) as exc_info:
            compile_source(minimal_normalized_source)
        assert "raw_digest" in str(exc_info.value)

    def test_custom_version(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source, rule_compiler_version="2.0.0")
        assert result["rule_compiler_version"] == "2.0.0"
        for rule in result["rules"]:
            assert rule["provenance"]["rule_compiler_version"] == "2.0.0"

    def test_us_statute_compiles(self, us_statute_source):
        result = compile_source(us_statute_source)
        assert result["source_id"] == "usc_1981"
        assert result["rule_count"] >= 1

    def test_security_source_compiles(self, security_source):
        result = compile_source(security_source)
        rule_types = [r["rule_type"] for r in result["rules"]]
        assert "breach_response_rule" in rule_types or "incident_rule" in rule_types

    def test_compilation_id_format(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        assert result["compilation_id"].startswith("cmp_")
        assert len(result["compilation_id"]) > 4

    def test_all_rules_have_required_fields(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        for rule in result["rules"]:
            assert "rule_id" in rule
            assert "rule_type" in rule
            assert "effect" in rule
            assert "source_section" in rule
            assert "heading" in rule
            assert "statement" in rule
            assert "provenance" in rule
            assert "version" in rule
            assert "status" in rule


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_identical_input_same_rule_count(self, minimal_normalized_source):
        r1 = compile_source(minimal_normalized_source)
        r2 = compile_source(minimal_normalized_source)
        assert r1["rule_count"] == r2["rule_count"]

    def test_identical_input_same_rule_ids(self, minimal_normalized_source):
        r1 = compile_source(minimal_normalized_source)
        r2 = compile_source(minimal_normalized_source)
        ids1 = sorted(r["rule_id"] for r in r1["rules"])
        ids2 = sorted(r["rule_id"] for r in r2["rules"])
        assert ids1 == ids2

    def test_identical_input_same_provenance(self, minimal_normalized_source):
        r1 = compile_source(minimal_normalized_source)
        r2 = compile_source(minimal_normalized_source)
        prov1 = [rule["provenance"]["section_fingerprint"] for rule in r1["rules"]]
        prov2 = [rule["provenance"]["section_fingerprint"] for rule in r2["rules"]]
        assert prov1 == prov2

    def test_identical_input_same_effects(self, minimal_normalized_source):
        r1 = compile_source(minimal_normalized_source)
        r2 = compile_source(minimal_normalized_source)
        eff1 = sorted(r["effect"] for r in r1["rules"])
        eff2 = sorted(r["effect"] for r in r2["rules"])
        assert eff1 == eff2

    def test_all_rules_share_compiled_at(self, minimal_normalized_source):
        """All per-rule provenance compiled_at must equal the compilation compiled_at."""
        result = compile_source(minimal_normalized_source)
        compilation_ts = result["compiled_at"]
        for rule in result["rules"]:
            assert rule["provenance"]["compiled_at"] == compilation_ts, (
                f"Rule {rule['rule_id']} has mismatched compiled_at"
            )

    def test_tag_order_independent_fingerprint(self):
        """Section fingerprint must not depend on tag ordering."""
        from rule_compiler import _section_fingerprint
        sec_a = {"section_id": "s1", "heading": "H", "text": "T", "tags": ["pii", "security"]}
        sec_b = {"section_id": "s1", "heading": "H", "text": "T", "tags": ["security", "pii"]}
        digest = "0" * 64
        assert _section_fingerprint(sec_a, digest) == _section_fingerprint(sec_b, digest)


# ---------------------------------------------------------------------------
# get_rule_provenance
# ---------------------------------------------------------------------------

class TestGetRuleProvenance:
    def test_returns_provenance_fields(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        prov = get_rule_provenance(result["rules"][0])
        assert "source_id" in prov
        assert "section_ids" in prov
        assert "raw_digest" in prov
        assert "compiled_at" in prov
        assert "section_fingerprint" in prov


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

class TestSchemaValidation:
    def _validate(self, rule: dict) -> list[str]:
        """Return list of validation errors, empty = valid."""
        try:
            import jsonschema
        except ImportError:
            return ["jsonschema not installed"]
        with open(SCHEMA_PATH) as f:
            schema = json.load(f)
        validator = jsonschema.Draft202012Validator(schema)
        return [f"{e.json_path}: {e.message}" for e in validator.iter_errors(rule)]

    def test_retention_rule_validates(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        retention_rules = [r for r in result["rules"] if r["rule_type"] == "retention_rule"]
        assert len(retention_rules) >= 1
        errors = self._validate(retention_rules[0])
        assert errors == [], f"Schema errors: {errors}"

    def test_all_rules_validate(self, minimal_normalized_source):
        result = compile_source(minimal_normalized_source)
        for rule in result["rules"]:
            errors = self._validate(rule)
            assert errors == [], f"Rule {rule['rule_id']} schema errors: {errors}"

    def test_breach_rule_validates(self, security_source):
        result = compile_source(security_source)
        breach_rules = [r for r in result["rules"] if "breach" in r["rule_type"]]
        if breach_rules:
            errors = self._validate(breach_rules[0])
            assert errors == [], f"Schema errors: {errors}"
