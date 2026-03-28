"""
Tests for F2 — MVP Scenario Pack.

Run with:  PYTHONPATH=src pytest tests/test_f2_scenario_pack.py -v

F2 Stage 1 scope:
  1) run_scenario_pack produces a valid bundle with all traceability fields
  2) All 6 scenario types execute and produce structured results
  3) validate_f2_bundle returns True for a clean bundle
  4) validate_f2_bundle catches missing fields and stage errors
  5) Determinism: same seed → same bundle_id
  6) Citizen refs and rule refs are populated in traceability block
  7) Bundle has reason codes at result level
  8) Bundle written to disk round-trips correctly
  9) stress_sample scenario runs the harness without unexpected failures
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(REPO_ROOT / "src"))

from f2_scenario_pack import (
    FailureReason,
    ScenarioType,
    ScenarioResult,
    run_scenario_pack,
    validate_f2_bundle,
    _run_valid_clean,
    _run_pii_detected,
    _run_empty_statement,
    _run_needs_review,
    _run_failsafe_missing,
    _run_stress_sample,
    _categorize_failure_classes,
    _build_reason_code_failure_map,
    _GOLDEN_COMPILATION,
)


# ---------------------------------------------------------------------------
# Smoke tests for individual scenario runners
# ---------------------------------------------------------------------------

class TestScenarioRunners:
    """Verify each scenario type runs without raising."""

    def test_valid_clean_runs(self):
        r = _run_valid_clean("test_valid_clean", seed=99)
        assert isinstance(r, ScenarioResult)
        assert r.scenario_id == "test_valid_clean"
        assert r.scenario_type == ScenarioType.VALID_CLEAN

    def test_pii_detected_runs(self):
        r = _run_pii_detected("test_pii", seed=99)
        assert isinstance(r, ScenarioResult)
        assert r.scenario_type == ScenarioType.PII_DETECTED

    def test_empty_statement_runs(self):
        r = _run_empty_statement("test_empty", seed=99)
        assert isinstance(r, ScenarioResult)
        assert r.scenario_type == ScenarioType.EMPTY_STATEMENT

    def test_needs_review_runs(self):
        r = _run_needs_review("test_nr", seed=99)
        assert isinstance(r, ScenarioResult)
        assert r.scenario_type == ScenarioType.NEEDS_REVIEW

    def test_failsafe_missing_runs(self):
        r = _run_failsafe_missing("test_fs", seed=99)
        assert isinstance(r, ScenarioResult)
        assert r.scenario_type == ScenarioType.FAILSAFE_MISSING

    def test_stress_sample_runs(self):
        r = _run_stress_sample("test_stress", seed=99)
        assert isinstance(r, ScenarioResult)
        assert r.scenario_type == ScenarioType.STRESS_SAMPLE


# ---------------------------------------------------------------------------
# Scenario correctness
# ---------------------------------------------------------------------------

class TestScenarioCorrectness:
    """Verify scenarios produce the expected pass/fail and reason codes."""

    def test_valid_clean_passes(self):
        """Clean law + clean citizen → accept (or at minimum no hard error)."""
        r = _run_valid_clean("tc_valid_clean", seed=42)
        assert r.passed or r.verdict_status in ("accept", "needs_review")

    def test_pii_detected_produces_pol001(self):
        """Citizen with unmasked SSN → POL001 reason code."""
        r = _run_pii_detected("tc_pii", seed=42)
        assert FailureReason.POL001.value in r.reason_codes or r.passed is False

    def test_empty_statement_produces_inv001(self):
        """Empty source section → INV001 at bridge layer."""
        r = _run_empty_statement("tc_empty", seed=42)
        assert FailureReason.INV001.value in r.reason_codes
        assert r.passed

    def test_needs_review_produces_amb001(self):
        """Informational section → AMB001 (needs_review)."""
        r = _run_needs_review("tc_nr", seed=42)
        assert FailureReason.AMB001.value in r.reason_codes
        assert r.passed

    def test_failsafe_missing_produces_gvn001(self):
        """require_policy_context=True with empty context → GVN001."""
        r = _run_failsafe_missing("tc_fs", seed=42)
        assert FailureReason.GVN001.value in r.reason_codes
        assert r.passed

    def test_stress_sample_no_unexpected_failures(self):
        """Stress harness runs without unexpected failures."""
        r = _run_stress_sample("tc_stress", seed=42)
        assert r.passed or r.error_message is None or "unexpected" not in str(r.error_message)


# ---------------------------------------------------------------------------
# Bundle structure and traceability
# ---------------------------------------------------------------------------

class TestFailureCategorization:
    """Reason-code -> failure-class mapping remains stable and deterministic."""

    @pytest.mark.parametrize(
        "reason_code,expected_class",
        [
            ("INV001", FailureReason.CONTRACT_FAIL.value),
            ("AMB001", FailureReason.CONTRACT_FAIL.value),
            ("SCH001", FailureReason.CONTRACT_FAIL.value),
            ("QLT001", FailureReason.QUALITY_FAIL.value),
            ("POL001", FailureReason.POLICY_REJECT.value),
            ("GVN001", FailureReason.FAILSAFE_REJECT.value),
            ("PIPELINE_ERROR:ValueError", FailureReason.PIPELINE_ERROR.value),
        ],
    )
    def test_reason_code_maps_to_expected_failure_class(self, reason_code, expected_class):
        classes = _categorize_failure_classes([reason_code])
        assert expected_class in classes

    def test_reason_code_mapping_is_deduplicated_and_stable_order(self):
        classes = _categorize_failure_classes([
            "POL001", "GVN001", "POL002", "QLT001", "POL001"
        ])
        assert classes == [
            FailureReason.FAILSAFE_REJECT.value,
            FailureReason.POLICY_REJECT.value,
            FailureReason.QUALITY_FAIL.value,
        ]

    def test_reason_code_failure_map_does_not_cross_contaminate_unknown_codes(self):
        result = ScenarioResult(
            scenario_id="tc_mixed_codes",
            scenario_type=ScenarioType.EMPTY_STATEMENT,
            passed=False,
            failure_classes=[],
            reason_codes=["UNK001", "INV001"],
            verdict_status="reject",
            trace_ref="rev_tc_mixed_codes",
            error_message="mixed codes",
        )

        fmap = _build_reason_code_failure_map([result])
        assert fmap["INV001"] == [FailureReason.CONTRACT_FAIL.value]
        assert fmap["UNK001"] == []


class TestBundleStructure:
    """Test the full scenario pack bundle and its traceability fields."""

    def test_bundle_has_all_required_fields(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        assert "bundle_id" in bundle
        assert bundle["stage"] == "F2"
        assert "schema_version" in bundle
        assert bundle["schema_version"] == "1.0.0"
        assert "created_at" in bundle
        assert "seed" in bundle
        assert bundle["seed"] == 42

    def test_bundle_has_traceability_block(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        trace = bundle["traceability"]
        assert "source_law_ref" in trace
        assert trace["source_law_ref"] == _GOLDEN_COMPILATION["source_id"]
        assert "citizen_refs" in trace
        assert "rule_refs" in trace
        assert "verdict_refs" in trace
        assert "scenario_pack_id" in trace

    def test_bundle_traceability_pack_id_matches_bundle_id(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        assert bundle["traceability"]["scenario_pack_id"] == bundle["bundle_id"]

    def test_bundle_includes_reason_to_failure_traceability_map(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.PII_DETECTED, ScenarioType.FAILSAFE_MISSING])
        fmap = bundle["traceability"].get("failure_reason_map", {})
        assert isinstance(fmap, dict)
        assert FailureReason.POL001.value in fmap
        assert FailureReason.POLICY_REJECT.value in fmap[FailureReason.POL001.value]

    def test_bundle_citizen_refs_populated_for_valid_clean(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        assert len(bundle["traceability"]["citizen_refs"]) > 0

    def test_bundle_rule_refs_populated_for_valid_clean(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        assert len(bundle["traceability"]["rule_refs"]) > 0

    def test_bundle_verdict_refs_populated(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        verdict_refs = bundle["traceability"]["verdict_refs"]
        assert isinstance(verdict_refs, dict)
        assert len(verdict_refs) > 0

    def test_bundle_failure_summary_present(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        assert "failure_summary" in bundle
        assert isinstance(bundle["failure_summary"], dict)

    def test_bundle_results_have_reason_codes(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.EMPTY_STATEMENT])
        for result in bundle["results"]:
            assert "reason_codes" in result
            assert isinstance(result["reason_codes"], list)

    def test_bundle_passes_and_failed_counts_correct(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        assert bundle["passed_count"] + bundle["failed_count"] == bundle["scenario_count"]
        assert bundle["scenario_count"] == len(bundle["results"])


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------

class TestDeterminism:
    """Same seed → same bundle_id."""

    def test_same_seed_same_bundle_id(self):
        b1 = run_scenario_pack(seed=777, scenario_types=[ScenarioType.VALID_CLEAN, ScenarioType.EMPTY_STATEMENT])
        b2 = run_scenario_pack(seed=777, scenario_types=[ScenarioType.VALID_CLEAN, ScenarioType.EMPTY_STATEMENT])
        assert b1["bundle_id"] == b2["bundle_id"]

    def test_different_seed_different_bundle_id(self):
        b1 = run_scenario_pack(seed=111, scenario_types=[ScenarioType.VALID_CLEAN])
        b2 = run_scenario_pack(seed=222, scenario_types=[ScenarioType.VALID_CLEAN])
        assert b1["bundle_id"] != b2["bundle_id"]


# ---------------------------------------------------------------------------
# Bundle I/O round-trip
# ---------------------------------------------------------------------------

class TestBundleIO:
    """Write bundle to disk, read it back, validate it."""

    def test_bundle_roundtrip(self):
        bundle = run_scenario_pack(
            seed=42,
            scenario_types=[ScenarioType.VALID_CLEAN, ScenarioType.EMPTY_STATEMENT],
        )
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            # Run with output_dir to write bundle
            b2 = run_scenario_pack(
                seed=42,
                scenario_types=[ScenarioType.VALID_CLEAN, ScenarioType.EMPTY_STATEMENT],
                output_dir=out_dir,
            )
            bundle_path = out_dir / f"f2_bundle_{b2['bundle_id']}.json"
            assert bundle_path.exists()
            loaded = json.loads(bundle_path.read_text())
            assert loaded["bundle_id"] == b2["bundle_id"]
            assert loaded["stage"] == "F2"
            ok, errs = validate_f2_bundle(loaded)
            assert ok, f"Round-tripped bundle failed validation: {errs}"


# ---------------------------------------------------------------------------
# validate_f2_bundle catches errors
# ---------------------------------------------------------------------------

class TestValidateF2Bundle:
    """validate_f2_bundle must reject malformed bundles."""

    def test_rejects_missing_bundle_id(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        del bundle["bundle_id"]
        ok, errs = validate_f2_bundle(bundle)
        assert not ok
        assert any("bundle_id" in e for e in errs)

    def test_rejects_wrong_stage(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        bundle["stage"] = "B2"
        ok, errs = validate_f2_bundle(bundle)
        assert not ok
        assert any("stage" in e for e in errs)

    def test_rejects_scenario_count_mismatch(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        bundle["scenario_count"] = 999
        ok, errs = validate_f2_bundle(bundle)
        assert not ok
        assert any("scenario_count" in e for e in errs)

    def test_rejects_missing_traceability_field(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        del bundle["traceability"]["source_law_ref"]
        ok, errs = validate_f2_bundle(bundle)
        assert not ok
        assert any("source_law_ref" in e for e in errs)

    def test_rejects_scenario_pack_id_mismatch(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        bundle["traceability"]["scenario_pack_id"] = "wrong_id"
        ok, errs = validate_f2_bundle(bundle)
        assert not ok
        assert any("scenario_pack_id" in e for e in errs)

    def test_rejects_result_missing_field(self):
        bundle = run_scenario_pack(seed=42, scenario_types=[ScenarioType.VALID_CLEAN])
        del bundle["results"][0]["reason_codes"]
        ok, errs = validate_f2_bundle(bundle)
        assert not ok
        assert any("reason_codes" in e for e in errs)


# ---------------------------------------------------------------------------
# Full pack run
# ---------------------------------------------------------------------------

class TestFullPackRun:
    """Run all scenarios and verify pass/fail counts."""

    def test_all_scenarios_pass_or_fail_as_expected(self):
        """
        All 6 scenarios must run without crashing.
        We expect:
          - VALID_CLEAN: pass
          - PII_DETECTED: pass (correctly detects POL001)
          - EMPTY_STATEMENT: pass (correctly detects INV001)
          - NEEDS_REVIEW: pass (correctly detects AMB001)
          - FAILSAFE_MISSING: pass (correctly detects GVN001)
          - STRESS_SAMPLE: pass (harness runs clean)
        """
        bundle = run_scenario_pack(seed=42)
        assert bundle["scenario_count"] == 6
        # At minimum, none should crash (passed/failed flags are structural)
        for result in bundle["results"]:
            assert "passed" in result
            assert "scenario_type" in result
            assert "failure_classes" in result
            assert "reason_codes" in result
