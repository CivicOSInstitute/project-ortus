"""
Tests for C4 — Synthetic citizen evidence artifact emitter.

Run with:  pytest tests/test_c4_evidence_emitter.py -v

C4 scope (Stage 1 MVP):
  1) Manifest emit with reproducibility proof fields
  2) SHA-256 hash computation and storage
  3) Schema validation for both manifest and NDJSON profiles
  4) Run summary generation
  5) CLI dry-run and emit workflows
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

from c4_evidence_emitter import (
    RunResult,
    ValidationResult,
    emit_run_manifest,
    emit_run_summary,
    run_and_emit,
    validate_ndjson,
    write_ndjson,
)
from c2_scenario_generator import Cohort, generate_batch, generate_profile

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "c4_run_manifest.schema.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_minimal_ndjson(tmp_path: Path) -> Path:
    """Write a small valid NDJSON file for manifest tests."""
    profiles = [
        generate_profile(seed=1, pass_index=0, cohort=Cohort.COMMON, index=i)
        for i in range(5)
    ]
    path = tmp_path / "test.ndjson"
    write_ndjson(profiles, path)
    return path


# ---------------------------------------------------------------------------
# write_ndjson
# ---------------------------------------------------------------------------

class TestWriteNdjson:
    def test_write_ndjson_produces_valid_file(self, tmp_path):
        profiles = [generate_profile(seed=1, pass_index=0, cohort=Cohort.COMMON, index=i) for i in range(3)]
        path = tmp_path / "out.ndjson"
        sha = write_ndjson(profiles, path)
        assert path.exists()
        assert len(sha) == 64  # SHA-256 hex
        assert sha.isalnum() and all(c in "0123456789abcdef" for c in sha)

    def test_write_ndjson_record_count(self, tmp_path):
        profiles = [generate_profile(seed=1, pass_index=0, cohort=Cohort.COMMON, index=i) for i in range(7)]
        path = tmp_path / "out.ndjson"
        write_ndjson(profiles, path)
        lines = path.read_text().splitlines()
        assert len(lines) == 7
        for line in lines:
            json.loads(line)  # each line must be valid JSON

    def test_write_ndjson_deterministic(self, tmp_path):
        profiles = [generate_profile(seed=1, pass_index=0, cohort=Cohort.COMMON, index=i) for i in range(3)]
        sha1 = write_ndjson(profiles, tmp_path / "a.ndjson")
        sha2 = write_ndjson(profiles, tmp_path / "b.ndjson")
        assert sha1 == sha2  # same content → same hash


# ---------------------------------------------------------------------------
# emit_run_manifest
# ---------------------------------------------------------------------------

class TestEmitRunManifest:
    def test_manifest_schema_fields_present(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        manifest = emit_run_manifest(
            run_id="a1b2c3d4",
            label="test-run",
            seed=42,
            pass_index=3,
            n_common=3,
            n_tail=2,
            ndjson_path=ndjson_path,
        )
        assert "run_id" in manifest
        assert "run_label" in manifest
        assert "schema_version" in manifest
        assert manifest["stage"] == "C4"
        assert "created_at" in manifest

    def test_manifest_reproducibility_fields(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        manifest = emit_run_manifest(
            run_id="b2c3d4e5",
            label="repro-test",
            seed=99,
            pass_index=5,
            n_common=4,
            n_tail=1,
            ndjson_path=ndjson_path,
        )
        repro = manifest["reproducibility"]
        assert repro["seed"] == 99
        assert repro["pass_index"] == 5
        assert "cohort_weights" in repro
        assert "config_snapshot" in repro
        assert "input_hash" in repro
        assert len(repro["input_hash"]) == 64

    def test_manifest_config_snapshot(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        manifest = emit_run_manifest(
            run_id="c3d4e5f6",
            label="config-test",
            seed=1,
            pass_index=0,
            n_common=7,
            n_tail=3,
            ndjson_path=ndjson_path,
        )
        snap = manifest["reproducibility"]["config_snapshot"]
        assert snap["n_common"] == 7
        assert snap["n_tail"] == 3
        assert snap["total"] == 10

    def test_manifest_input_hash_matches_sha256(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        import hashlib
        expected = hashlib.sha256(ndjson_path.read_bytes()).hexdigest()
        manifest = emit_run_manifest(
            run_id="d4e5f6a1",
            label="hash-test",
            seed=1,
            pass_index=0,
            n_common=3,
            n_tail=2,
            ndjson_path=ndjson_path,
        )
        assert manifest["reproducibility"]["input_hash"] == expected
        assert manifest["outputs"]["ndjson"]["sha256"] == expected

    def test_manifest_requires_existing_ndjson(self):
        with tempfile.TemporaryDirectory() as td:
            with pytest.raises(FileNotFoundError):
                emit_run_manifest(
                    run_id="00000000",
                    label="missing",
                    seed=1,
                    pass_index=0,
                    n_common=0,
                    n_tail=0,
                    ndjson_path=Path(td) / "nonexistent.ndjson",
                )

    def test_manifest_run_id_format(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        # Must be 8-char hex
        manifest = emit_run_manifest(
            run_id="deadbeef",
            label="format-test",
            seed=1,
            pass_index=0,
            n_common=3,
            n_tail=2,
            ndjson_path=ndjson_path,
        )
        assert len(manifest["run_id"]) == 8
        assert all(c in "0123456789abcdef" for c in manifest["run_id"])

    def test_manifest_schema_validation(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        manifest = emit_run_manifest(
            run_id="e5f6a1b2",
            label="schema-test",
            seed=1,
            pass_index=0,
            n_common=3,
            n_tail=2,
            ndjson_path=ndjson_path,
        )
        # Should not raise — schema is validated inside emit_run_manifest
        assert manifest["schema_version"] == "1.0.0"
        assert manifest["run_label"] == "schema-test"

    def test_manifest_rejects_inconsistent_config_snapshot_total(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        with pytest.raises(ValueError, match=r"config_snapshot.n_common \+ n_tail"):
            emit_run_manifest(
                run_id="f6a1b2c3",
                label="bad-config-total",
                seed=1,
                pass_index=0,
                n_common=3,
                n_tail=2,
                ndjson_path=ndjson_path,
                config_snapshot={
                    "schema_version": "1.1.0",
                    "n_common": 3,
                    "n_tail": 2,
                    "total": 999,
                },
            )

    def test_manifest_accepts_consistent_custom_config_snapshot(self, tmp_path):
        ndjson_path = _make_minimal_ndjson(tmp_path)
        manifest = emit_run_manifest(
            run_id="a1f2b3c4",
            label="good-config-total",
            seed=1,
            pass_index=0,
            n_common=3,
            n_tail=2,
            ndjson_path=ndjson_path,
            config_snapshot={
                "schema_version": "1.1.0",
                "n_common": 3,
                "n_tail": 2,
                "total": 5,
            },
        )
        assert manifest["reproducibility"]["config_snapshot"]["total"] == 5
        assert manifest["outputs"]["ndjson"]["record_count"] == 5


# ---------------------------------------------------------------------------
# validate_ndjson
# ---------------------------------------------------------------------------

class TestValidateNdjson:
    def test_validate_ndjson_all_valid(self, tmp_path):
        profiles = [
            generate_profile(seed=1, pass_index=0, cohort=Cohort.COMMON, index=i)
            for i in range(10)
        ]
        path = tmp_path / "valid.ndjson"
        write_ndjson(profiles, path)
        result = validate_ndjson(path)
        assert result.total == 10
        assert result.valid == 10
        assert result.failed == 0
        assert result.all_valid is True

    def test_validate_ndjson_one_invalid_record(self, tmp_path):
        profiles = [
            generate_profile(seed=1, pass_index=0, cohort=Cohort.COMMON, index=i)
            for i in range(5)
        ]
        # Corrupt one line
        bad_profile = {"profile_id": "not-a-uuid", "schema_version": "1.0.0", "synthetic": True}
        profiles[2] = bad_profile
        path = tmp_path / "mixed.ndjson"
        write_ndjson(profiles, path)
        result = validate_ndjson(path)
        assert result.total == 5
        assert result.valid == 4
        assert result.failed == 1
        assert result.all_valid is False
        assert len(result.errors) == 1
        assert "line 3" in result.errors[0]

    def test_validate_ndjson_missing_file(self):
        with pytest.raises(FileNotFoundError):
            validate_ndjson("/nonexistent/path/file.ndjson")

    def test_validate_ndjson_returns_errors(self, tmp_path):
        bad_profile = {"profile_id": "not-valid"}
        path = tmp_path / "invalid.ndjson"
        write_ndjson([bad_profile], path)
        result = validate_ndjson(path)
        assert result.failed == 1
        assert len(result.errors) == 1

    def test_validation_result_dataclass_fields(self, tmp_path):
        profiles = [generate_profile(seed=1, pass_index=0, cohort=Cohort.COMMON, index=i) for i in range(3)]
        path = tmp_path / "res.ndjson"
        write_ndjson(profiles, path)
        result = validate_ndjson(path)
        assert hasattr(result, "total")
        assert hasattr(result, "valid")
        assert hasattr(result, "failed")
        assert hasattr(result, "errors")
        assert hasattr(result, "all_valid")


# ---------------------------------------------------------------------------
# run_and_emit
# ---------------------------------------------------------------------------

class TestRunAndEmit:
    def test_run_and_emit_returns_all_fields(self, tmp_path):
        result = run_and_emit(
            seed=12345,
            pass_index=2,
            n=20,
            output_dir=tmp_path,
            label="integration-test",
        )
        assert isinstance(result, RunResult)
        assert result.run_id is not None
        assert len(result.run_id) == 8
        assert result.ndjson_path.exists()
        assert result.manifest_path.exists()
        assert result.validation is not None
        assert isinstance(result.all_passed, bool)

    def test_run_and_emit_profile_counts(self, tmp_path):
        result = run_and_emit(
            seed=1,
            pass_index=0,
            n=100,
            output_dir=tmp_path,
        )
        summary = result.manifest["run_summary"]
        assert summary["total_profiles"] == 100
        assert summary["common_count"] == 70
        assert summary["tail_count"] == 30

    def test_run_and_emit_validates_all_profiles(self, tmp_path):
        result = run_and_emit(
            seed=42,
            pass_index=3,
            n=50,
            output_dir=tmp_path,
        )
        assert result.validation.total == 50
        assert result.validation.failed == 0
        assert result.all_passed is True

    def test_run_and_emit_manifest_has_correct_seed(self, tmp_path):
        result = run_and_emit(
            seed=99999,
            pass_index=7,
            n=30,
            output_dir=tmp_path,
        )
        repro = result.manifest["reproducibility"]
        assert repro["seed"] == 99999
        assert repro["pass_index"] == 7

    def test_run_and_emit_sha256_reproducibility_proof(self, tmp_path):
        result = run_and_emit(
            seed=7,
            pass_index=1,
            n=15,
            output_dir=tmp_path,
        )
        import hashlib
        actual_sha = hashlib.sha256(result.ndjson_path.read_bytes()).hexdigest()
        assert result.manifest["reproducibility"]["input_hash"] == actual_sha

    def test_run_and_emit_idempotent_same_seed_same_output(self, tmp_path):
        result1 = run_and_emit(seed=777, pass_index=1, n=10, output_dir=tmp_path)
        result2 = run_and_emit(seed=777, pass_index=1, n=10, output_dir=tmp_path)
        # Same seed → same SHA-256
        assert result1.manifest["reproducibility"]["input_hash"] == result2.manifest["reproducibility"]["input_hash"]

    def test_run_and_emit_different_seed_different_hash(self, tmp_path):
        r1 = run_and_emit(seed=1, pass_index=1, n=10, output_dir=tmp_path)
        r2 = run_and_emit(seed=2, pass_index=1, n=10, output_dir=tmp_path)
        assert r1.manifest["reproducibility"]["input_hash"] != r2.manifest["reproducibility"]["input_hash"]

    def test_run_and_emit_ndjson_line_count(self, tmp_path):
        result = run_and_emit(seed=1, pass_index=0, n=25, output_dir=tmp_path)
        lines = result.ndjson_path.read_text().splitlines()
        assert len(lines) == 25

    def test_run_and_emit_validation_in_manifest(self, tmp_path):
        result = run_and_emit(seed=1, pass_index=0, n=10, output_dir=tmp_path)
        val = result.manifest.get("validation", {})
        assert val.get("profiles_validated") == 10
        assert val.get("profiles_failed") == 0
        assert val.get("all_valid") is True


# ---------------------------------------------------------------------------
# emit_run_summary
# ---------------------------------------------------------------------------

class TestEmitRunSummary:
    def test_summary_contains_reproducibility(self, tmp_path):
        result = run_and_emit(seed=1, pass_index=0, n=10, output_dir=tmp_path)
        summary = emit_run_summary(result.manifest)
        assert "Reproducibility Proof" in summary
        assert f"**Seed**: `{1}`" in summary
        assert f"**Pass index**: `{0}`" in summary

    def test_summary_contains_output_info(self, tmp_path):
        result = run_and_emit(seed=1, pass_index=0, n=10, output_dir=tmp_path)
        summary = emit_run_summary(result.manifest)
        assert "Output" in summary
        assert "SHA-256" in summary
        assert len(result.manifest["reproducibility"]["input_hash"]) == 64

    def test_summary_contains_validation(self, tmp_path):
        result = run_and_emit(seed=1, pass_index=0, n=10, output_dir=tmp_path)
        summary = emit_run_summary(result.manifest)
        assert "Validation" in summary
        assert "All valid" in summary

    def test_summary_shows_errors_when_present(self, tmp_path):
        result = run_and_emit(seed=1, pass_index=0, n=10, output_dir=tmp_path)
        # Corrupt the manifest to add errors
        result.manifest["validation"] = {
            "profiles_validated": 9,
            "profiles_failed": 1,
            "all_valid": False,
            "errors": ["line 5: synthetic must be true"],
        }
        summary = emit_run_summary(result.manifest)
        assert "Validation Errors" in summary
        assert "line 5" in summary

    def test_summary_run_label(self, tmp_path):
        result = run_and_emit(seed=1, pass_index=0, n=5, output_dir=tmp_path, label="my-custom-run")
        summary = emit_run_summary(result.manifest)
        assert "my-custom-run" in summary


# ---------------------------------------------------------------------------
# Determinism — reproducibility proof holds across restarts
# ---------------------------------------------------------------------------

class TestReproducibilityDeterminism:
    """Manifest and NDJSON are reproducible given same seed/pass_index/count."""

    def test_same_seed_same_sha256(self, tmp_path):
        kwargs = dict(seed=42, pass_index=3, n=20, output_dir=tmp_path)
        r1 = run_and_emit(**kwargs)
        r2 = run_and_emit(**kwargs)
        assert r1.manifest["reproducibility"]["input_hash"] == r2.manifest["reproducibility"]["input_hash"]

    def test_manifest_fields_stable_across_runs(self, tmp_path):
        kwargs = dict(seed=99, pass_index=1, n=15, output_dir=tmp_path)
        r1 = run_and_emit(**kwargs)
        r2 = run_and_emit(**kwargs)
        # Config snapshot should be identical
        assert r1.manifest["reproducibility"]["config_snapshot"] == r2.manifest["reproducibility"]["config_snapshot"]

    def test_run_id_differs_across_runs(self, tmp_path):
        r1 = run_and_emit(seed=1, pass_index=1, n=5, output_dir=tmp_path)
        r2 = run_and_emit(seed=1, pass_index=1, n=5, output_dir=tmp_path)
        # run_id is random — should differ
        assert r1.run_id != r2.run_id


# ---------------------------------------------------------------------------
# Schema existence
# ---------------------------------------------------------------------------

class TestSchemaExists:
    def test_c4_manifest_schema_exists(self):
        assert SCHEMA_PATH.exists(), f"Schema not found at {SCHEMA_PATH}"

    def test_c4_manifest_schema_is_valid_json(self):
        import jsonschema
        with open(SCHEMA_PATH) as f:
            schema = json.load(f)
        assert "$schema" in schema
        assert "title" in schema
        assert schema["title"] == "C4 Synthetic Citizen Generation Run Manifest"

    def test_manifest_schema_has_required_fields(self):
        with open(SCHEMA_PATH) as f:
            schema = json.load(f)
        required = schema["required"]
        assert "run_id" in required
        assert "reproducibility" in required
        assert "outputs" in required
        assert "created_at" in required

    def test_reproducibility_subfields(self):
        with open(SCHEMA_PATH) as f:
            schema = json.load(f)
        repro_props = schema["properties"]["reproducibility"]["properties"]
        assert "seed" in repro_props
        assert "pass_index" in repro_props
        assert "cohort_weights" in repro_props
        assert "config_snapshot" in repro_props
        assert "input_hash" in repro_props
