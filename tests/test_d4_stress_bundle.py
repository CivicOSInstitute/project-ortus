"""
Tests for D4 — Stress Evidence Bundle Emitter.

Run with:  PYTHONPATH=src pytest tests/test_d4_stress_bundle.py -v

D4 scope (Stage 1 MVP):
  1) Bundle completeness: all required schema fields are present
  2) Schema validation: bundle validates against d4_stress_bundle.schema.json
  3) Determinism integrity: same seed + config => identical SHA-256 signature
  4) Bundle I/O: write_bundle / read_bundle round-trip
  5) Integrity verification: verify_bundle_integrity catches tampering
  6) CLI: --validate-only mode
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

from d4_stress_bundle_emitter import (
    SCHEMA_VERSION,
    STAGE,
    build_bundle,
    read_bundle,
    validate_bundle,
    verify_bundle_integrity,
    write_bundle,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "d4_stress_bundle.schema.json"


# ---------------------------------------------------------------------------
# Minimal run_summary factory for testing without full harness
# ---------------------------------------------------------------------------

def _make_run_summary(
    seed: int = 42,
    run_id: str = "abcd1234abcd",
    scenario_count: int = 3,
    unexpected_count: int = 0,
    duration_seconds: float = 1.234,
    module_filter: str | None = None,
    scenario_filter: str | None = None,
) -> dict:
    """Produce a minimal run_summary dict matching stress_harness.run_stress_harness output."""
    results = []
    failure_summary = {}
    unexpected_scenarios = []

    scenarios = [
        {
            "id": "DRK-001",
            "module": "drk_pipeline",
            "description": "Clean artifact",
            "expected_failure_class": None,
            "policy_context": {"required_classification": "internal"},
            "artifact": {
                "review_id": "stress_clean_001",
                "day": 1,
                "name": "stress-clean",
                "phase": "implementation",
                "owner": "ortus-stress",
                "created_at": "2026-03-26T12:00:00Z",
                "status": "accept",
                "reason_codes": ["UNK001"],
                "emitted_at": "2026-03-26T12:00:00Z",
            },
        },
        {
            "id": "DRK-002",
            "module": "drk_pipeline",
            "description": "Contract fail artifact",
            "expected_failure_class": "CONTRACT_FAIL",
            "policy_context": {"required_classification": "public"},
            "artifact": {
                "review_id": "stress_contract_002",
                "day": 1,
                "name": "stress-contract",
                "phase": "implementation",
                "owner": "ortus-stress",
                "created_at": "2026-03-26T12:00:00Z",
                "status": "accept",
                "reason_codes": ["UNK001"],
                "emitted_at": "2026-03-26T12:00:00Z",
                "skip_schema_check": True,
            },
        },
        {
            "id": "SM-001",
            "module": "state_machine",
            "description": "State machine clean",
            "expected_failure_class": None,
            "policy_context": {},
            "artifact": {},
        },
    ]

    for i in range(min(scenario_count, len(scenarios))):
        sc = scenarios[i % len(scenarios)]
        expected = sc["expected_failure_class"]
        actual = expected if expected else None
        verdict = "reject" if actual else "accept"

        fc = actual
        if fc:
            failure_summary[fc] = failure_summary.get(fc, 0) + 1

        results.append({
            "scenario_id": sc["id"],
            "module": sc["module"],
            "verdict": verdict,
            "failure_class": fc,
            "duration_ms": 100.0,
            "_unexpected_failure": False,
            "_scenario_def": sc,
        })

    # Pad with extra results if scenario_count > 3
    for i in range(len(scenarios), scenario_count):
        results.append({
            "scenario_id": f"PAD-{i}",
            "module": "drk_pipeline",
            "verdict": "accept",
            "failure_class": None,
            "duration_ms": 50.0,
            "_unexpected_failure": False,
        })

    return {
        "run_id": run_id,
        "seed": seed,
        "scenario_count": scenario_count,
        "module_filter": module_filter,
        "scenario_filter": scenario_filter,
        "failure_summary": failure_summary,
        "unexpected_count": unexpected_count,
        "unexpected_scenarios": unexpected_scenarios,
        "duration_seconds": duration_seconds,
        "results": results,
        "_artifact_path": f"tmp/stress_run_{seed}",
    }


# ---------------------------------------------------------------------------
# test_bundle_completeness
# ---------------------------------------------------------------------------

class TestBundleCompleteness:
    """Bundle contains all required schema fields."""

    def test_required_top_level_fields_present(self, tmp_path):
        run_summary = _make_run_summary(seed=99)
        bundle = build_bundle(run_summary, harness_version="1.0.0", output_dir=str(tmp_path))

        required = [
            "bundle_id", "schema_version", "stage", "created_at",
            "seed", "config_snapshot", "scenario_definitions",
            "scenario_results", "failures", "bundle_signature",
            "replay_reference", "run_summary",
        ]
        for field in required:
            assert field in bundle, f"Missing required field: {field}"

    def test_bundle_id_format(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        assert len(bundle["bundle_id"]) == 12
        assert all(c in "0123456789abcdef" for c in bundle["bundle_id"])

    def test_schema_version_matches(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        assert bundle["schema_version"] == SCHEMA_VERSION

    def test_stage_is_d4(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        assert bundle["stage"] == STAGE

    def test_config_snapshot_has_required_fields(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.2.0")
        cs = bundle["config_snapshot"]
        required = ["harness_version", "modules_under_test", "scenario_count", "output_dir"]
        for field in required:
            assert field in cs, f"config_snapshot missing: {field}"
        assert cs["harness_version"] == "1.2.0"
        assert isinstance(cs["modules_under_test"], list)
        assert cs["scenario_count"] == 3

    def test_scenario_definitions_not_empty(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        assert len(bundle["scenario_definitions"]) > 0

    def test_scenario_results_count_matches(self, tmp_path):
        run_summary = _make_run_summary(seed=42, scenario_count=7)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        assert len(bundle["scenario_results"]) == 7

    def test_failures_object_has_required_fields(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        f = bundle["failures"]
        assert "by_class" in f
        assert "unexpected" in f
        assert "total" in f
        assert "unexpected_count" in f

    def test_bundle_signature_has_required_fields(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        sig = bundle["bundle_signature"]
        assert "sha256" in sig
        assert len(sig["sha256"]) == 64
        assert sig["method"] == "SHA-256"
        assert "signed_at" in sig

    def test_replay_reference_has_required_fields(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        rr = bundle["replay_reference"]
        required = ["seed", "config_snapshot_hash", "harness_version", "scenario_definition_hash"]
        for field in required:
            assert field in rr, f"replay_reference missing: {field}"
        assert all(len(rr[f]) == 64 for f in ["config_snapshot_hash", "scenario_definition_hash"])

    def test_run_summary_fields(self, tmp_path):
        # _make_run_summary(seed=42) produces:
        #   DRK-001: no failure_class  (passed)
        #   DRK-002: failure_class=CONTRACT_FAIL  (failed)
        #   SM-001:  no failure_class  (passed)
        #   PAD-3, PAD-4: no failure_class (passed)
        # => 4 passed, 1 failed
        run_summary = _make_run_summary(seed=42, scenario_count=5, unexpected_count=0, duration_seconds=2.5)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        rs = bundle["run_summary"]
        assert rs["total_scenarios"] == 5
        assert rs["passed"] == 4
        assert rs["failed"] == 1
        assert rs["unexpected_failures"] == 0
        assert rs["duration_seconds"] == 2.5
        assert rs["run_id"] == "abcd1234abcd"

    def test_seed_preserved(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=777), harness_version="1.0.0")
        assert bundle["seed"] == 777

    def test_seed_null_when_no_seed(self, tmp_path):
        run_summary = _make_run_summary(seed=None)  # type: ignore
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        assert bundle["seed"] is None


# ---------------------------------------------------------------------------
# test_schema_validation
# ---------------------------------------------------------------------------

class TestSchemaValidation:
    """Bundle validates against d4_stress_bundle.schema.json."""

    def test_valid_bundle_passes(self, tmp_path):
        run_summary = _make_run_summary(seed=42, scenario_count=5)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert ok, f"Valid bundle failed validation: {errors}"

    def test_invalid_bundle_fails(self, tmp_path):
        # Bundle missing required field
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        del bundle["bundle_id"]
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert not ok
        assert len(errors) > 0

    def test_missing_run_summary_fails(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        del bundle["run_summary"]
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert not ok
        assert len(errors) > 0

    def test_unknown_additional_property_fails(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        bundle["unknown_field"] = "should not be here"
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert not ok

    def test_bundle_id_wrong_length_fails(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        bundle["bundle_id"] = "toolong"
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert not ok

    def test_sha256_invalid_hex_fails(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        bundle["bundle_signature"]["sha256"] = "not_a_valid_sha256_hex"
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert not ok

    def test_stage_not_d4_fails(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        bundle["stage"] = "D3"
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert not ok

    def test_schema_version_not_semver_fails(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        bundle["schema_version"] = "invalid"
        ok, errors = validate_bundle(bundle, schema_path=SCHEMA_PATH)
        assert not ok


# ---------------------------------------------------------------------------
# test_determinism_integrity
# ---------------------------------------------------------------------------

class TestDeterminismIntegrity:
    """Bundle signature is deterministic and verifiable."""

    def test_same_seed_produces_same_bundle_id(self, tmp_path):
        run_summary1 = _make_run_summary(seed=42)
        run_summary2 = _make_run_summary(seed=42)
        b1 = build_bundle(run_summary1, harness_version="1.0.0")
        b2 = build_bundle(run_summary2, harness_version="1.0.0")
        assert b1["bundle_id"] == b2["bundle_id"]
        assert b1["bundle_signature"]["sha256"] == b2["bundle_signature"]["sha256"]

    def test_different_seed_produces_different_bundle(self, tmp_path):
        b1 = build_bundle(_make_run_summary(seed=1), harness_version="1.0.0")
        b2 = build_bundle(_make_run_summary(seed=2), harness_version="1.0.0")
        assert b1["bundle_signature"]["sha256"] != b2["bundle_signature"]["sha256"]
        assert b1["bundle_id"] != b2["bundle_id"]

    def test_different_harness_version_produces_different_bundle(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        b1 = build_bundle(run_summary, harness_version="1.0.0")
        b2 = build_bundle(run_summary, harness_version="2.0.0")
        assert b1["bundle_signature"]["sha256"] != b2["bundle_signature"]["sha256"]

    def test_verify_bundle_integrity_passes_for_valid_bundle(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        ok, msg = verify_bundle_integrity(bundle)
        assert ok, msg

    def test_verify_bundle_integrity_catches_tampering(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        bundle["scenario_results"][0]["failure_class"] = "TAMPERED"
        ok, msg = verify_bundle_integrity(bundle)
        assert not ok
        assert "MISMATCH" in msg

    def test_verify_bundle_integrity_catches_bundle_id_tampering(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        bundle["bundle_id"] = "0" * 12
        ok, msg = verify_bundle_integrity(bundle)
        assert not ok
        assert "bundle_id" in msg

    def test_verify_bundle_integrity_rejects_non_sha256_method(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=42), harness_version="1.0.0")
        bundle["bundle_signature"]["method"] = "MD5"
        ok, msg = verify_bundle_integrity(bundle)
        assert not ok
        assert "unsupported signature method" in msg

    def test_replay_reference_seed_matches_bundle_seed(self, tmp_path):
        bundle = build_bundle(_make_run_summary(seed=123), harness_version="1.0.0")
        assert bundle["replay_reference"]["seed"] == 123
        assert bundle["replay_reference"]["seed"] == bundle["seed"]

    def test_replay_reference_config_hash_deterministic(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        b1 = build_bundle(run_summary, harness_version="1.0.0")
        b2 = build_bundle(run_summary, harness_version="1.0.0")
        assert b1["replay_reference"]["config_snapshot_hash"] == b2["replay_reference"]["config_snapshot_hash"]
        assert b1["replay_reference"]["scenario_definition_hash"] == b2["replay_reference"]["scenario_definition_hash"]


# ---------------------------------------------------------------------------
# test_bundle_io
# ---------------------------------------------------------------------------

class TestBundleIO:
    """Bundle write / read round-trip preserves content."""

    def test_write_then_read_preserves_bundle_id(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        path = write_bundle(bundle, tmp_path)
        loaded = read_bundle(path)
        assert loaded["bundle_id"] == bundle["bundle_id"]
        assert loaded["bundle_signature"]["sha256"] == bundle["bundle_signature"]["sha256"]

    def test_write_read_roundtrip_all_fields(self, tmp_path):
        run_summary = _make_run_summary(seed=99, scenario_count=7)
        bundle = build_bundle(run_summary, harness_version="2.1.0")
        path = write_bundle(bundle, tmp_path)
        loaded = read_bundle(path)
        assert loaded["schema_version"] == bundle["schema_version"]
        assert loaded["stage"] == bundle["stage"]
        assert loaded["seed"] == bundle["seed"]
        assert loaded["bundle_signature"]["sha256"] == bundle["bundle_signature"]["sha256"]
        assert loaded["run_summary"]["total_scenarios"] == 7
        assert len(loaded["scenario_results"]) == 7
        # Verify integrity on loaded bundle
        ok, msg = verify_bundle_integrity(loaded)
        assert ok, msg

    def test_write_bundle_creates_correct_filename(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        path = write_bundle(bundle, tmp_path)
        assert path.name == f"d4_bundle_{bundle['bundle_id']}.json"
        assert path.parent == tmp_path

    def test_write_bundle_creates_parent_dirs(self, tmp_path):
        run_summary = _make_run_summary(seed=42)
        bundle = build_bundle(run_summary, harness_version="1.0.0")
        deep = tmp_path / "deep" / "nested" / "path"
        path = write_bundle(bundle, deep)
        assert path.exists()
