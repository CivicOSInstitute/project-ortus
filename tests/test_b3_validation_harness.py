"""
B3 — Compiler Validation Harness.

Validates that the B2 rule compiler (rule_compiler.py) produces correct,
deterministic, and schema-compliant outputs for known inputs.

Run:
  pytest tests/test_b3_validation_harness.py -v
  python3 automation/b3_validate.py

Golden-set structure:
  Each test case pairs a normalized source with expected rule assertions
  (rule_type, effect, conditions, citations, etc.). The harness verifies
  the compiler produces matching outputs.

Determinism tests:
  Repeated compiles of the same input must yield identical rule artifacts
  (excluding compilation_id and compiled_at timestamps).

Minimal test suite to validate B2 compiler correctness before pipeline use.
"""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "rule_artifact.schema.json"
sys.path.insert(0, str(REPO_ROOT / "src"))

from rule_compiler import compile_source

try:
    import jsonschema
except ImportError:  # pragma: no cover - handled by test assertions below
    jsonschema = None


# ---------------------------------------------------------------------------
# Golden-set test cases
# Each case: (description, normalized_source, expected_assertions)
# ---------------------------------------------------------------------------

GOLDEN_CASES = []


def _add_golden(desc, source, assertions):
    GOLDEN_CASES.append((desc, source, assertions))


def _compile(desc, source):
    result = compile_source(source)
    assert result["source_id"] == source["source_id"], f"[{desc}] source_id changed during compile"
    assert result["rule_count"] == len(result["rules"]), (
        f"[{desc}] rule_count={result['rule_count']} does not match rules={len(result['rules'])}"
    )
    return result


def _canonicalize_result(result):
    canonical = deepcopy(result)
    canonical["compilation_id"] = "<volatile>"
    canonical["compiled_at"] = "<volatile>"

    canonical_rules = []
    for rule in canonical["rules"]:
        normalized_rule = deepcopy(rule)
        normalized_rule["provenance"]["compiled_at"] = "<volatile>"
        canonical_rules.append(normalized_rule)

    canonical["rules"] = sorted(canonical_rules, key=lambda rule: rule["rule_id"])
    return canonical


def _assert_result_invariants(desc, source, result):
    assert result["compiled_at"], f"[{desc}] compilation timestamp missing"
    assert result["provenance"]["source_id"] == source["source_id"]
    assert result["provenance"]["raw_digest"] == source["raw_digest"]
    assert result["provenance"]["normalizer_version"] == source["normalizer_version"]
    assert result["provenance"]["rule_compiler_version"] == result["rule_compiler_version"]
    assert result["source_summary"]["section_count"] == len(source["sections"])
    assert result["source_summary"]["compiled_section_count"] <= len(source["sections"])

    for rule in result["rules"]:
        assert rule["provenance"]["compiled_at"] == result["compiled_at"], (
            f"[{desc}] rule {rule['rule_id']} provenance timestamp diverges from compilation timestamp"
        )


if jsonschema is not None:
    with SCHEMA_PATH.open() as f:
        RULE_SCHEMA = json.load(f)
    RULE_VALIDATOR = jsonschema.Draft202012Validator(RULE_SCHEMA)
else:  # pragma: no cover - only exercised in environments without jsonschema
    RULE_SCHEMA = None
    RULE_VALIDATOR = None


# ---- Case 1: Pure retention policy ----
_add_golden(
    "Retention policy: minimum and maximum days → mandatory retention_rule + disposal_rule",
    {
        "source_id": "pol_retention_001",
        "source_title": "Data Retention Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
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
        "raw_digest": "0" * 64,
    },
    [
        # s2: retention_rule
        {
            "section_id": "s2",
            "rule_type": "retention_rule",
            "effect": "mandatory",
            "has_conditions": True,
            "condition_field": "retention_days",
            "condition_operator": "gte",
            "condition_value": 180,
            "has_triggers": False,
            "min_citations": 0,
        },
        # s3: disposal_rule — "must be securely disposed of" → mandatory
        {
            "section_id": "s3",
            "rule_type": "disposal_rule",
            "effect": "mandatory",
            "has_conditions": False,
            "has_triggers": True,
            "trigger_text_contains": "expiration",
        },
    ],
)


# ---- Case 2: Security + breach notification ----
# NOTE: The phrase "must notify" contains "must not" as a substring match in the
# prohibited pattern — this is a known limitation of the MVP pattern matching.
# Expected compiler effect is "prohibited" (false positive from pattern overlap).
_add_golden(
    "Security policy: breach notification within 72h → breach_response_rule",
    {
        "source_id": "sec_pol_001",
        "source_title": "Security Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s2",
                "heading": "§ 2. Breach Notification",
                "text": "In the event of a breach, the organization shall notify affected users within 72 hours.",
                "tags": ["breach", "reporting"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "0" * 64,
    },
    [
        {
            "section_id": "s2",
            "rule_type": "breach_response_rule",
            "effect": "mandatory",
            "has_triggers": True,
            "trigger_text_contains": "breach",
        },
    ],
)


# ---- Case 3: PII consent rule ----
# "shall not...without consent" → prohibited effect; triggers captured as text.
# Note: the consent_required condition is extracted but suppressed by field-dedup
# within the same section (seen_fields set); this is a known B2 limitation.
_add_golden(
    "PII consent: shall not process without consent → prohibited effect",
    {
        "source_id": "pii_pol_001",
        "source_title": "PII Handling Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1. Consent",
                "text": "Personal data shall not be processed without prior explicit consent from the data subject.",
                "tags": ["pii"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "0" * 64,
    },
    [
        {
            "section_id": "s1",
            "rule_type": "pii_handling_rule",
            "effect": "prohibited",
        },
    ],
)


# ---- Case 4: Encryption mandate ----
_add_golden(
    "Security policy: encryption mandate → encryption_rule",
    {
        "source_id": "sec_pol_002",
        "source_title": "Encryption Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1. Encryption at Rest",
                "text": "All sensitive data must be encrypted at rest using AES-256 or equivalent.",
                "tags": ["security"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "0" * 64,
    },
    [
        {
            "section_id": "s1",
            "rule_type": "encryption_rule",
            "effect": "mandatory",
        },
    ],
)


# ---- Case 5: Jurisdiction conditional rule ----
_add_golden(
    "Jurisdiction policy: region conditional → jurisdiction_rule + conditional effect",
    {
        "source_id": "jur_pol_001",
        "source_title": "Jurisdiction Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1. CCPA Applicability",
                "text": "If the user is located in CA, the CCPA applies to all data processing activities.",
                "tags": ["jurisdiction"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "0" * 64,
    },
    [
        {
            "section_id": "s1",
            "rule_type": "jurisdiction_rule",
            "effect": "conditional",
            "has_conditions": True,
            "condition_field": "user_region",
            "condition_operator": "eq",
            "condition_value": "CA",
        },
    ],
)


# ---- Case 6: Statute with citation ----
_add_golden(
    "42 U.S.C. § 1981: statute compiles to jurisdiction_rule with citation",
    {
        "source_id": "usc_1981",
        "source_title": "42 U.S.C. § 1981",
        "source_type": "statute",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1981. Equal rights under the law",
                "text": "All persons shall be subject to the same legal protections and remedies under 42 U.S.C. 1981.",
                "tags": ["jurisdiction"],
                "citations": [
                    {"type": "statute", "reference": "42 U.S.C. 1981", "cited_in": ["s1"]},
                ],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "0" * 64,
    },
    [
        {
            "section_id": "s1",
            "rule_type": "jurisdiction_rule",
            "effect": "mandatory",
            "min_citations": 1,
            "citation_contains": "1981",
        },
    ],
)


# ---- Case 7: Must not — prohibited effect ----
_add_golden(
    "Prohibited rule: must not disclose → prohibited effect",
    {
        "source_id": "conf_pol_001",
        "source_title": "Confidentiality Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1. Non-Disclosure",
                "text": "Data must not be disclosed to unauthorized third parties under any circumstances.",
                "tags": ["security"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "ab" * 32,
    },
    [
        {
            "section_id": "s1",
            "rule_type": "access_control_rule",
            "effect": "prohibited",
        },
    ],
)


# ---- Case 8: Older-than disposal threshold ----
_add_golden(
    "Retention: older than N days → gt condition on artifact_age_days",
    {
        "source_id": "ret_pol_002",
        "source_title": "Log Retention Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "§ 1. Log Retention",
                "text": "System logs older than 90 days shall be automatically purged from storage.",
                "tags": ["data_retention"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "0" * 64,
    },
    [
        {
            "section_id": "s1",
            "rule_type": "disposal_rule",
            "effect": "mandatory",
            "has_conditions": True,
            "condition_field": "artifact_age_days",
            "condition_operator": "gt",
            "condition_value": 90,
        },
    ],
)


# ---------------------------------------------------------------------------
# Golden-set runner
# ---------------------------------------------------------------------------

class TestB3GoldenSet:
    """Golden-set tests: known inputs → expected rule outputs."""

    @pytest.mark.parametrize("desc,source,assertions", GOLDEN_CASES, ids=[c[0] for c in GOLDEN_CASES])
    def test_golden_case(self, desc, source, assertions):
        result = _compile(desc, source)
        _assert_result_invariants(desc, source, result)
        rules_by_section = {}
        for rule in result["rules"]:
            sid = rule["source_section"]
            rules_by_section.setdefault(sid, []).append(rule)

        for expected in assertions:
            sid = expected["section_id"]
            assert sid in rules_by_section, f"[{desc}] section {sid} not in compiled rules"

            matching = [
                r for r in rules_by_section[sid]
                if r["rule_type"] == expected["rule_type"]
            ]
            assert matching, (
                f"[{desc}] no rule of type {expected['rule_type']} "
                f"found for section {sid}; got {[r['rule_type'] for r in rules_by_section[sid]]}"
            )
            rule = matching[0]

            # Effect
            assert rule["effect"] == expected["effect"], (
                f"[{desc}] rule {rule['rule_id']}: expected effect={expected['effect']}, "
                f"got {rule['effect']}"
            )

            # Condition field/operator/value
            if expected.get("has_conditions"):
                conds = rule.get("conditions", [])
                field_match = next(
                    (c for c in conds if c.get("field") == expected.get("condition_field")),
                    None,
                )
                assert field_match is not None, (
                    f"[{desc}] rule {rule['rule_id']}: expected condition field "
                    f"{expected.get('condition_field')}, got {[c.get('field') for c in conds]}"
                )
                assert field_match["operator"] == expected.get("condition_operator"), (
                    f"[{desc}] rule {rule['rule_id']}: expected operator "
                    f"{expected.get('condition_operator')}, got {field_match['operator']}"
                )
                assert field_match["value"] == expected.get("condition_value"), (
                    f"[{desc}] rule {rule['rule_id']}: expected value "
                    f"{expected.get('condition_value')}, got {field_match['value']}"
                )
            elif expected.get("has_conditions") is False:
                field_conds = [c for c in rule.get("conditions", []) if c.get("field")]
                assert field_conds == [], (
                    f"[{desc}] rule {rule['rule_id']}: expected no field conditions, "
                    f"got {[c.get('field') for c in field_conds]}"
                )

            # Trigger
            if expected.get("has_triggers"):
                triggers = rule.get("triggers", [])
                assert len(triggers) >= 1, (
                    f"[{desc}] rule {rule['rule_id']}: expected triggers, got none"
                )
                if "trigger_text_contains" in expected:
                    trigger_texts = " ".join(t.get("trigger", "") for t in triggers)
                    assert expected["trigger_text_contains"].lower() in trigger_texts.lower(), (
                        f"[{desc}] rule {rule['rule_id']}: triggers {trigger_texts!r} "
                        f"does not contain {expected['trigger_text_contains']!r}"
                    )

            # Citations
            min_cit = expected.get("min_citations", 0)
            assert len(rule.get("citations", [])) >= min_cit, (
                f"[{desc}] rule {rule['rule_id']}: expected >= {min_cit} citations, "
                f"got {len(rule.get('citations', []))}"
            )
            if "citation_contains" in expected:
                cits = rule.get("citations", [])
                assert any(
                    expected["citation_contains"] in c for c in cits
                ), (
                    f"[{desc}] rule {rule['rule_id']}: expected citation containing "
                    f"{expected['citation_contains']!r}, got {cits}"
                )


# ---------------------------------------------------------------------------
# Schema compliance for all golden outputs
# ---------------------------------------------------------------------------

class TestB3SchemaCompliance:
    """All golden outputs must validate against rule_artifact.schema.json."""

    def _validate(self, rule: dict) -> list[str]:
        if RULE_VALIDATOR is None:
            return ["jsonschema not installed"]
        return [
            f"{error.json_path}: {error.message}"
            for error in RULE_VALIDATOR.iter_errors(rule)
        ]

    @pytest.mark.parametrize("desc,source,assertions", GOLDEN_CASES, ids=[c[0] for c in GOLDEN_CASES])
    def test_all_golden_rules_schema_valid(self, desc, source, assertions):
        result = _compile(desc, source)
        for rule in result["rules"]:
            errors = self._validate(rule)
            assert errors == [], f"[{desc}] Rule {rule['rule_id']} schema errors: {errors}"


# ---------------------------------------------------------------------------
# Provenance completeness
# ---------------------------------------------------------------------------

class TestB3Provenance:
    """Every compiled rule must carry complete provenance."""

    @pytest.mark.parametrize("desc,source,assertions", GOLDEN_CASES, ids=[c[0] for c in GOLDEN_CASES])
    def test_provenance_complete(self, desc, source, assertions):
        result = _compile(desc, source)
        for rule in result["rules"]:
            prov = rule.get("provenance", {})
            assert prov.get("source_id") == source["source_id"]
            assert prov.get("raw_digest") == source["raw_digest"]
            assert prov.get("normalizer_version") == source["normalizer_version"]
            assert prov.get("rule_compiler_version") == "1.0.0"
            assert prov.get("compiled_at") == result["compiled_at"]
            assert prov.get("section_fingerprint")
            assert len(prov["section_fingerprint"]) == 64  # SHA-256 hex


# ---------------------------------------------------------------------------
# Determinism tests
# ---------------------------------------------------------------------------

class TestB3Determinism:
    """Repeated compiles of the same input must yield identical outputs (timestamps excluded)."""

    DETERMINISM_CASES = [c for c in GOLDEN_CASES]  # reuse all golden cases

    @pytest.mark.parametrize("desc,source,assertions", DETERMINISM_CASES, ids=[c[0] for c in DETERMINISM_CASES])
    def test_deterministic_full_result_excluding_volatile_fields(self, desc, source, assertions):
        r1 = _compile(desc, source)
        r2 = _compile(desc, source)
        assert _canonicalize_result(r1) == _canonicalize_result(r2), (
            f"[{desc}] canonical compilation output differs between runs"
        )

    def test_determinism_across_10_runs(self):
        """Stress test: 10 consecutive compiles must be identical (timestamps excluded)."""
        desc, source, _ = GOLDEN_CASES[0]
        runs = [_canonicalize_result(_compile(desc, source)) for _ in range(10)]
        assert all(run == runs[0] for run in runs[1:]), "canonical results vary across runs"


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestB3EdgeCases:
    """Compiler must handle malformed/edge inputs gracefully."""

    def test_empty_sections_list(self):
        source = {
            "source_id": "empty_001",
            "source_title": "Empty Doc",
            "source_type": "policy",
            "jurisdiction": {"country": "US"},
            "sections": [],
            "ingested_at": "2026-03-26T12:00:00Z",
            "normalizer_version": "1.0.0",
            "raw_digest": "0" * 64,
        }
        result = _compile("empty sections list", source)
        assert result["rule_count"] == 0
        assert result["rules"] == []
        _assert_result_invariants("empty sections list", source, result)

    def test_whitespace_only_section_skipped(self):
        source = {
            "source_id": "ws_001",
            "source_title": "Whitespace Test",
            "source_type": "policy",
            "jurisdiction": {"country": "US"},
            "sections": [
                {"section_id": "s1", "heading": "Real", "text": "Real content.", "tags": [], "citations": []},
                {"section_id": "s2", "heading": "Empty", "text": "   ", "tags": [], "citations": []},
            ],
            "ingested_at": "2026-03-26T12:00:00Z",
            "normalizer_version": "1.0.0",
            "raw_digest": "1" * 64,
        }
        result = _compile("whitespace-only section skipped", source)
        assert result["source_summary"]["compiled_section_count"] == 1
        assert all(r["source_section"] == "s1" for r in result["rules"])
        _assert_result_invariants("whitespace-only section skipped", source, result)

    def test_unknown_tag_defaults_to_general(self):
        source = {
            "source_id": "unknown_tag_001",
            "source_title": "Unknown Tag Test",
            "source_type": "policy",
            "jurisdiction": {"country": "US"},
            "sections": [
                {
                    "section_id": "s1",
                    "heading": "Test",
                    "text": "Something shall be done.",
                    "tags": ["completely_unknown_tag"],
                    "citations": [],
                },
            ],
            "ingested_at": "2026-03-26T12:00:00Z",
            "normalizer_version": "1.0.0",
            "raw_digest": "2" * 64,
        }
        result = _compile("unknown tag defaults to general", source)
        assert result["rule_count"] == 1
        assert result["rules"][0]["rule_type"] == "general_compliance_rule"
        _assert_result_invariants("unknown tag defaults to general", source, result)
