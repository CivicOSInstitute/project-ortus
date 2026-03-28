"""
B4 — Compiler-to-DRK Bridge Integration Tests.

Run with:  pytest tests/test_b4_bridge.py -v

Covers:
  - Happy path: valid compiled rules pass through DRK with accept
  - Invalid compiler outputs (empty statement, missing provenance) → reject
  - Ambiguous compiler outputs (informational effect, no tags) → needs_review
  - Citation enforcement: rules with 0 citations flagged when enforce_citations=True
  - Bridge determinism: identical compilation → identical verdict counts and statuses
  - Ambiguity breakdown: per-code counts are correct
  - Per-rule audit traces are well-formed
  - filter_rules_by_verdict helper works correctly
  - bridge_audit_summary produces readable output
  - Multi-rule compilation: each rule gets its own verdict
  - Edge: empty compilation (0 rules) produces empty verdict list gracefully
"""

import pytest

import sys
from copy import deepcopy
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from rule_compiler import compile_source
from compiler_to_drk_bridge import (
    evaluate_compiled_rules,
    bridge_audit_summary,
    filter_rules_by_verdict,
    _classify_rule_ambiguity,
    _build_rule_artifact,
)


# ---------------------------------------------------------------------------
# Golden compilation fixtures
# ---------------------------------------------------------------------------

def _golden_retention_compilation():
    """Retention policy compilation (valid: mandatory effect, complete provenance)."""
    source = {
        "source_id": "pol_retention_001",
        "source_title": "Data Retention Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US", "region": "federal"},
        "sections": [
            {
                "section_id": "s2",
                "heading": "§ 2. Retention Periods",
                "text": "Data shall be retained for a minimum of 180 days.",
                "tags": ["data_retention"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "a" * 64,
    }
    return compile_source(source)


def _minimal_valid_source():
    return {
        "source_id": "test_src_001",
        "source_title": "Test Policy",
        "source_type": "policy",
        "jurisdiction": {"country": "US"},
        "sections": [
            {
                "section_id": "s1",
                "heading": "Test",
                "text": "Data must be encrypted at rest using AES-256.",
                "tags": ["security"],
                "citations": [],
            },
        ],
        "ingested_at": "2026-03-26T12:00:00Z",
        "normalizer_version": "1.0.0",
        "raw_digest": "b" * 64,
    }


def _canonicalize_bridge_result(result: dict) -> dict:
    canonical = deepcopy(result)
    canonical["evaluated_at"] = "<volatile>"
    canonical["rule_verdicts"] = sorted(canonical["rule_verdicts"], key=lambda item: item["rule_id"])
    for item in canonical["rule_verdicts"]:
        item["verdict"]["emitted_at"] = "<volatile>"
        trace = item.get("audit_trace")
        if trace:
            trace["emitted_at"] = "<volatile>"
            trace["verdict"]["emitted_at"] = "<volatile>"
    return canonical


# ---------------------------------------------------------------------------
# Test: _build_rule_artifact
# ---------------------------------------------------------------------------

class TestBuildRuleArtifact:
    def test_contains_required_drk_fields(self):
        compilation = _golden_retention_compilation()
        rule = compilation["rules"][0]
        art = _build_rule_artifact(rule)
        # Artifact conforms to drk_verdict.schema.json (additionalProperties: false)
        # so only schema-permitted fields are present.
        assert "review_id" in art
        assert "status" in art
        assert "reason_codes" in art
        assert "drk_version" in art
        # reviewed_artifact_ref is present when source_id is available
        assert "reviewed_artifact_ref" in art
        # rule_id is NOT a drk_verdict field — it's the review_id
        assert art["review_id"] == rule["rule_id"]
        assert art["reviewed_artifact_ref"].endswith(f"/rule:{rule['rule_id']}")

    def test_citation_count_derived_from_rule(self):
        # citation_count is derived from the rule, not stored in the artifact
        # (artifact only has drk_verdict schema fields)
        compilation = _golden_retention_compilation()
        rule = compilation["rules"][0]
        assert len(rule.get("citations", [])) == 0  # 0 citations in this rule


# ---------------------------------------------------------------------------
# Test: _classify_rule_ambiguity
# ---------------------------------------------------------------------------

class TestClassifyAmbiguity:
    def test_valid_rule_no_codes(self):
        compilation = _golden_retention_compilation()
        codes = _classify_rule_ambiguity(compilation["rules"][0])
        assert codes == []

    def test_informational_effect_amb001(self):
        rule = {
            "rule_id": "test_001",
            "rule_type": "general_compliance_rule",
            "effect": "informational",
            "statement": "Organizations should consider encryption.",
            "provenance": {
                "source_id": "src1",
                "section_ids": ["s1"],
                "raw_digest": "c" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "d" * 64,
            },
            "tags": ["security"],
        }
        codes = _classify_rule_ambiguity(rule)
        assert "AMB001" in codes

    def test_empty_statement_inv001(self):
        rule = {
            "rule_id": "test_002",
            "effect": "mandatory",
            "statement": "",
            "provenance": {
                "source_id": "src1",
                "section_ids": ["s1"],
                "raw_digest": "e" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "f" * 64,
            },
            "tags": [],
        }
        codes = _classify_rule_ambiguity(rule)
        assert "INV001" in codes

    def test_placeholder_statement_inv002(self):
        rule = {
            "rule_id": "test_003",
            "effect": "mandatory",
            "statement": "[TODO: fill in]",
            "provenance": {
                "source_id": "src1",
                "section_ids": ["s1"],
                "raw_digest": "e" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "f" * 64,
            },
            "tags": ["security"],
        }
        codes = _classify_rule_ambiguity(rule)
        assert "INV002" in codes

    def test_missing_source_id_inv003(self):
        rule = {
            "rule_id": "test_004",
            "effect": "mandatory",
            "statement": "Something shall be done.",
            "provenance": {
                "source_id": "",
                "section_ids": ["s1"],
                "raw_digest": "g" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "h" * 64,
            },
            "tags": ["security"],
        }
        codes = _classify_rule_ambiguity(rule)
        assert "INV003" in codes

    def test_missing_fingerprint_inv005(self):
        rule = {
            "rule_id": "test_005",
            "effect": "mandatory",
            "statement": "Something shall be done.",
            "provenance": {
                "source_id": "src1",
                "section_ids": ["s1"],
                "raw_digest": "g" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "",
            },
            "tags": ["security"],
        }
        codes = _classify_rule_ambiguity(rule)
        assert "INV005" in codes

    def test_zero_digest_inv004(self):
        rule = {
            "rule_id": "test_005b",
            "effect": "mandatory",
            "statement": "Something shall be done.",
            "provenance": {
                "source_id": "src1",
                "section_ids": ["s1"],
                "raw_digest": "0" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "h" * 64,
            },
            "tags": ["security"],
        }
        codes = _classify_rule_ambiguity(rule)
        assert "INV004" in codes

    def test_no_tags_amb002(self):
        rule = {
            "rule_id": "test_006",
            "effect": "mandatory",
            "statement": "Something shall be done.",
            "provenance": {
                "source_id": "src1",
                "section_ids": ["s1"],
                "raw_digest": "g" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
                "compiled_at": "2026-03-26T12:00:00Z",
                "section_fingerprint": "h" * 64,
            },
            "tags": [],
        }
        codes = _classify_rule_ambiguity(rule)
        assert "AMB002" in codes


# ---------------------------------------------------------------------------
# Test: evaluate_compiled_rules — happy path
# ---------------------------------------------------------------------------

class TestBridgeHappyPath:
    def test_valid_rule_accept(self):
        compilation = _golden_retention_compilation()
        # data_retention tag produces 2 rule types (retention_rule + disposal_rule)
        assert compilation["rule_count"] == 2
        result = evaluate_compiled_rules(
            compilation,
            policy_context={"required_classification": "internal"},
            require_policy_context=False,
            require_evidence_refs=False,
        )
        assert result["rule_count"] == 2
        # All rules valid → all accept (schema-compliant, no ambiguity codes)
        statuses = [item["verdict"]["status"] for item in result["rule_verdicts"]]
        assert all(s == "accept" for s in statuses)
        assert result["summary"]["accept_count"] == 2
        assert result["summary"]["reject_count"] == 0

    def test_valid_rule_has_audit_trace(self):
        compilation = _golden_retention_compilation()
        result = evaluate_compiled_rules(
            compilation,
            require_evidence_refs=False,
        )
        item = result["rule_verdicts"][0]
        assert "audit_trace" in item
        trace = item["audit_trace"]
        assert "verdict" in trace
        assert "trace_entries" in trace
        assert trace["verdict"]["review_id"] == item["rule_id"]

    def test_multiple_rules_all_evaluated(self):
        source = {
            "source_id": "multi_001",
            "source_title": "Multi Rule Policy",
            "source_type": "policy",
            "jurisdiction": {"country": "US"},
            "sections": [
                {
                    "section_id": "s1",
                    "heading": "Retention",
                    "text": "Data shall be retained for a minimum of 180 days.",
                    "tags": ["data_retention"],
                    "citations": [],
                },
                {
                    "section_id": "s2",
                    "heading": "Encryption",
                    "text": "All data must be encrypted at rest using AES-256.",
                    "tags": ["security"],
                    "citations": [],
                },
            ],
            "ingested_at": "2026-03-26T12:00:00Z",
            "normalizer_version": "1.0.0",
            "raw_digest": "c" * 64,
        }
        compilation = compile_source(source)
        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        # data_retention → 2 rules (retention_rule, disposal_rule)
        # security → 2 rules (access_control_rule, encryption_rule)
        assert result["rule_count"] == 4
        statuses = [item["verdict"]["status"] for item in result["rule_verdicts"]]
        assert all(s == "accept" for s in statuses)


# ---------------------------------------------------------------------------
# Test: invalid compiler outputs → reject
# ---------------------------------------------------------------------------

class TestBridgeInvalidOutputs:
    def _make_compilation_with_bad_rule(self, rule_patch: dict) -> dict:
        """Build a minimal compilation and patch the first rule with rule_patch."""
        compilation = _golden_retention_compilation()
        assert compilation["rules"]
        # Overwrite the first rule entirely
        base_rule = compilation["rules"][0]
        base_rule.update(rule_patch)
        # Patch provenance too
        base_rule["provenance"].update({
            "source_id": "test_src",
            "raw_digest": "d" * 64,
            "section_fingerprint": "e" * 64,
            "normalizer_version": "1.0.0",
            "rule_compiler_version": "1.0.0",
            "compiled_at": "2026-03-26T12:00:00Z",
        })
        return compilation

    def test_empty_statement_rejected(self):
        comp = self._make_compilation_with_bad_rule({
            "rule_id": "bad_rule_001",
            "statement": "",
        })
        result = evaluate_compiled_rules(comp, require_evidence_refs=False)
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "reject"
        assert "INV001" in verdict["reason_codes"]

    def test_placeholder_statement_rejected(self):
        comp = self._make_compilation_with_bad_rule({
            "rule_id": "bad_rule_002",
            "statement": "[TODO: fill in this clause]",
        })
        result = evaluate_compiled_rules(comp, require_evidence_refs=False)
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "reject"
        assert "INV002" in verdict["reason_codes"]

    def test_missing_source_id_rejected(self):
        comp = self._make_compilation_with_bad_rule({
            "rule_id": "bad_rule_003",
            "statement": "Something shall be done.",
        })
        comp["rules"][0]["provenance"]["source_id"] = ""
        result = evaluate_compiled_rules(comp, require_evidence_refs=False)
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "reject"
        assert "INV003" in verdict["reason_codes"]

    def test_missing_section_fingerprint_rejected(self):
        comp = self._make_compilation_with_bad_rule({
            "rule_id": "bad_rule_004",
            "statement": "Something shall be done.",
        })
        comp["rules"][0]["provenance"]["section_fingerprint"] = ""
        result = evaluate_compiled_rules(comp, require_evidence_refs=False)
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "reject"
        assert "INV005" in verdict["reason_codes"]

    def test_zero_digest_rejected_with_trace(self):
        comp = self._make_compilation_with_bad_rule({
            "rule_id": "bad_rule_005",
            "statement": "Something shall be done.",
        })
        comp["rules"][0]["provenance"]["raw_digest"] = "0" * 64
        result = evaluate_compiled_rules(comp, require_evidence_refs=False)
        item = result["rule_verdicts"][0]
        assert item["verdict"]["status"] == "reject"
        assert "INV004" in item["verdict"]["reason_codes"]
        assert item["audit_trace"] is not None
        assert item["audit_trace"]["verdict"]["status"] == "reject"


# ---------------------------------------------------------------------------
# Test: ambiguous compiler outputs → needs_review
# ---------------------------------------------------------------------------

class TestBridgeAmbiguousOutputs:
    def _make_compilation_with_bad_rule(self, rule_patch: dict) -> dict:
        compilation = _golden_retention_compilation()
        base_rule = compilation["rules"][0]
        base_rule.update(rule_patch)
        base_rule["provenance"].update({
            "source_id": "test_src",
            "raw_digest": "f" * 64,
            "section_fingerprint": "g" * 64,
            "normalizer_version": "1.0.0",
            "rule_compiler_version": "1.0.0",
            "compiled_at": "2026-03-26T12:00:00Z",
        })
        return compilation

    def test_informational_effect_needs_review(self):
        comp = self._make_compilation_with_bad_rule({
            "rule_id": "amb_rule_001",
            "effect": "informational",
            "statement": "Organizations should consider encryption.",
            "tags": ["security"],
        })
        result = evaluate_compiled_rules(comp, require_evidence_refs=False)
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "needs_review"
        assert "AMB001" in verdict["reason_codes"]

    def test_no_tags_amb002_needs_review(self):
        comp = self._make_compilation_with_bad_rule({
            "rule_id": "amb_rule_002",
            "effect": "mandatory",
            "statement": "Something shall be done.",
            "tags": [],
        })
        result = evaluate_compiled_rules(comp, require_evidence_refs=False)
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "needs_review"
        assert "AMB002" in verdict["reason_codes"]


# ---------------------------------------------------------------------------
# Test: citation enforcement
# ---------------------------------------------------------------------------

class TestCitationEnforcement:
    def test_zero_citations_no_enforcement_passes(self):
        compilation = _golden_retention_compilation()
        result = evaluate_compiled_rules(
            compilation,
            enforce_citations=False,
            require_evidence_refs=False,
        )
        assert result["rule_verdicts"][0]["verdict"]["status"] == "accept"

    def test_zero_citations_enforcement_downgrades(self):
        compilation = _golden_retention_compilation()
        result = evaluate_compiled_rules(
            compilation,
            enforce_citations=True,
            require_evidence_refs=False,
        )
        # Without citations and enforcement on, should be needs_review
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "needs_review"
        assert "AMB003" in verdict["reason_codes"]

    def test_with_citations_enforcement_passes(self):
        source = {
            "source_id": "cited_001",
            "source_title": "Cited Policy",
            "source_type": "policy",
            "jurisdiction": {"country": "US"},
            "sections": [
                {
                    "section_id": "s1",
                    "heading": "Statute",
                    "text": "All persons shall be subject to the same legal protections under 42 U.S.C. 1981.",
                    "tags": ["jurisdiction"],
                    "citations": [{"type": "statute", "reference": "42 U.S.C. 1981", "cited_in": ["s1"]}],
                },
            ],
            "ingested_at": "2026-03-26T12:00:00Z",
            "normalizer_version": "1.0.0",
            "raw_digest": "h" * 64,
        }
        compilation = compile_source(source)
        result = evaluate_compiled_rules(
            compilation,
            enforce_citations=True,
            require_evidence_refs=False,
        )
        verdict = result["rule_verdicts"][0]["verdict"]
        assert verdict["status"] == "accept"


# ---------------------------------------------------------------------------
# Test: determinism
# ---------------------------------------------------------------------------

class TestBridgeDeterminism:
    def test_identical_compilation_identical_canonical_result(self):
        compilation = _golden_retention_compilation()
        r1 = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        r2 = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        assert _canonicalize_bridge_result(r1) == _canonicalize_bridge_result(r2)

    def test_missing_ids_get_stable_fallbacks(self):
        compilation = _golden_retention_compilation()
        compilation.pop("compilation_id", None)
        compilation["rules"][0].pop("rule_id", None)
        r1 = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        r2 = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        assert r1["compilation_id"] == r2["compilation_id"]
        assert r1["rule_verdicts"][0]["rule_id"] == r2["rule_verdicts"][0]["rule_id"]

    def test_10_runs_same_summary(self):
        compilation = _golden_retention_compilation()
        summaries = []
        for _ in range(10):
            result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
            summaries.append(_canonicalize_bridge_result(result))
        first = summaries[0]
        assert all(s == first for s in summaries)


# ---------------------------------------------------------------------------
# Test: filter_rules_by_verdict helper
# ---------------------------------------------------------------------------

class TestFilterRulesByVerdict:
    def test_filter_accept(self):
        compilation = _golden_retention_compilation()
        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        accepted = filter_rules_by_verdict(result, "accept")
        assert all(item["verdict"]["status"] == "accept" for item in accepted)

    def test_filter_reject_empty_on_valid(self):
        compilation = _golden_retention_compilation()
        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        rejected = filter_rules_by_verdict(result, "reject")
        assert rejected == []


# ---------------------------------------------------------------------------
# Test: bridge_audit_summary helper
# ---------------------------------------------------------------------------

class TestBridgeAuditSummary:
    def test_summary_contains_counts(self):
        compilation = _golden_retention_compilation()
        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        summary = bridge_audit_summary(result)
        assert "accept" in summary
        assert "reject" in summary
        assert "needs_review" in summary


# ---------------------------------------------------------------------------
# Test: empty compilation (0 rules)
# ---------------------------------------------------------------------------

class TestEmptyCompilation:
    def test_empty_compilation_zero_rules(self):
        empty_comp = {
            "source_id": "empty_src",
            "compilation_id": "cmp_empty",
            "compiled_at": "2026-03-26T12:00:00Z",
            "rule_compiler_version": "1.0.0",
            "rules": [],
            "rule_count": 0,
            "provenance": {
                "source_id": "empty_src",
                "raw_digest": "i" * 64,
                "normalizer_version": "1.0.0",
                "rule_compiler_version": "1.0.0",
            },
            "source_summary": {"section_count": 0, "tag_counts": {}, "compiled_section_count": 0},
        }
        result = evaluate_compiled_rules(empty_comp, require_evidence_refs=False)
        assert result["rule_count"] == 0
        assert result["rule_verdicts"] == []
        assert result["summary"]["accept_count"] == 0
        assert result["summary"]["reject_count"] == 0

    def test_non_list_rules_degrades_gracefully(self):
        bad_comp = {
            "source_id": "empty_src",
            "compilation_id": "cmp_bad_rules",
            "rules": {"not": "a list"},
        }
        result = evaluate_compiled_rules(bad_comp, require_evidence_refs=False)
        assert result["rule_count"] == 0
        assert result["rule_verdicts"] == []


# ---------------------------------------------------------------------------
# Test: multiple invalid rules in one compilation
# ---------------------------------------------------------------------------

class TestMultipleInvalidRules:
    def test_invalid_and_valid_mixed(self):
        compilation = _golden_retention_compilation()
        # data_retention → 2 rules (retention_rule + disposal_rule)
        # Add a third invalid rule
        base = compilation["rules"][0]
        invalid_rule = dict(base)
        invalid_rule["rule_id"] = "invalid_second"
        invalid_rule["statement"] = ""
        invalid_rule["provenance"] = dict(base["provenance"])
        compilation["rules"].append(invalid_rule)
        compilation["rule_count"] = len(compilation["rules"])

        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        # 2 original rules + 1 invalid = 3
        assert result["rule_count"] == 3
        statuses = [item["verdict"]["status"] for item in result["rule_verdicts"]]
        assert "reject" in statuses
        assert "accept" in statuses
        assert result["summary"]["reject_count"] == 1
        assert result["summary"]["accept_count"] == 2


# ---------------------------------------------------------------------------
# Fix-3: verdict count consistency
# ---------------------------------------------------------------------------

class TestVerdictCountConsistency:
    def _total_from_summary(self, result: dict) -> int:
        s = result["summary"]
        return s["accept_count"] + s["reject_count"] + s["needs_review_count"]

    def test_summary_counts_equal_rule_count_all_valid(self):
        """accept + reject + needs_review == rule_count for all-valid compilation."""
        compilation = _golden_retention_compilation()
        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        assert self._total_from_summary(result) == result["rule_count"]

    def test_summary_counts_equal_rule_count_mixed(self):
        """Count invariant holds with a mix of valid and invalid rules."""
        compilation = _golden_retention_compilation()
        base = compilation["rules"][0]
        # Add an invalid rule (empty statement → reject)
        invalid = dict(base)
        invalid["rule_id"] = "cnt_invalid_001"
        invalid["statement"] = ""
        invalid["provenance"] = dict(base["provenance"])
        # Add an ambiguous rule (no tags → needs_review)
        ambiguous = dict(base)
        ambiguous["rule_id"] = "cnt_amb_001"
        ambiguous["tags"] = []
        ambiguous["provenance"] = dict(base["provenance"])
        compilation["rules"].extend([invalid, ambiguous])
        compilation["rule_count"] = len(compilation["rules"])

        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        total = self._total_from_summary(result)
        assert total == result["rule_count"], (
            f"Summary counts {total} != rule_count {result['rule_count']}: {result['summary']}"
        )

    def test_verdict_statuses_match_summary_counts(self):
        """Per-rule verdict statuses must match summary accept/reject/needs_review counts."""
        compilation = _golden_retention_compilation()
        # Add one ambiguous rule
        base = compilation["rules"][0]
        ambiguous = dict(base)
        ambiguous["rule_id"] = "cnt_amb_002"
        ambiguous["effect"] = "informational"
        ambiguous["statement"] = "Organizations should consider encryption."
        ambiguous["tags"] = ["security"]
        ambiguous["provenance"] = dict(base["provenance"])
        compilation["rules"].append(ambiguous)
        compilation["rule_count"] = len(compilation["rules"])

        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        verdicts = [item["verdict"]["status"] for item in result["rule_verdicts"]]
        s = result["summary"]
        assert verdicts.count("accept") == s["accept_count"]
        assert verdicts.count("reject") == s["reject_count"]
        assert verdicts.count("needs_review") == s["needs_review_count"]

    def test_must_notify_compiles_as_mandatory_effect(self):
        """'must notify' in section text must not produce prohibited effect (Fix-1 end-to-end)."""
        source = {
            "source_id": "breach_notify_001",
            "source_title": "Breach Notification Policy",
            "source_type": "policy",
            "jurisdiction": {"country": "US"},
            "sections": [
                {
                    "section_id": "s1",
                    "heading": "§ 1. Notification",
                    "text": "In the event of a breach, the organization must notify affected users within 72 hours.",
                    "tags": ["breach", "reporting"],
                    "citations": [],
                }
            ],
            "ingested_at": "2026-03-26T12:00:00Z",
            "normalizer_version": "1.0.0",
            "raw_digest": "n" * 64,
        }
        from rule_compiler import compile_source
        compilation = compile_source(source)
        # Effect must be mandatory, not prohibited
        for rule in compilation["rules"]:
            assert rule["effect"] == "mandatory", (
                f"Rule {rule['rule_id']} has effect={rule['effect']!r}; expected mandatory"
            )
        # Bridge: all rules must be accepts (no AMB/INV codes)
        result = evaluate_compiled_rules(compilation, require_evidence_refs=False)
        statuses = [item["verdict"]["status"] for item in result["rule_verdicts"]]
        assert all(s == "accept" for s in statuses), f"Unexpected verdicts: {statuses}"
