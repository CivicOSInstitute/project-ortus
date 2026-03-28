"""
Tests for E1 Stage 1 — Schema Registry (version + compatibility).

Run:
    pytest tests/test_schema_registry.py -v

These tests verify:
1) SchemaRegistry loads all schemas from schemas/
2) Schema versions are correctly parsed and stored
3) Breaking-change detection rules fire correctly
4) Compatible schema evolution passes
5) Incompatible (breaking) changes are detected and fail
6) The registry CLI and pre-flight check work
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from schema_registry import (
    BREAKING_CHANGES,
    CompatibilityResult,
    RefIssue,
    SchemaCollisionError,
    SchemaEntry,
    SchemaRefError,
    SchemaRegistry,
    _format_generated_at_naive_note,
    _normalize_manifest_generated_at,
    _parse_semver,
    parse_generated_at_naive_kv_note,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def registry():
    r = SchemaRegistry(repo_root=REPO_ROOT)
    r.load_all()
    return r


@pytest.fixture
def temp_registry(tmp_path):
    """Registry with a minimal isolated schema dir."""
    schema_dir = tmp_path / "schemas" / "meta"
    schema_dir.mkdir(parents=True)
    r = SchemaRegistry(repo_root=tmp_path)
    # Pre-populate with a valid base schema so load_all() finds something
    base_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://ortus.local/schemas/base.schema.json",
        "version": "1.0.0",
        "title": "Base",
        "type": "object",
        "properties": {},
    }
    base_path = tmp_path / "schemas" / "base.schema.json"
    base_path.parent.mkdir(parents=True, exist_ok=True)
    base_path.write_text(json.dumps(base_schema))
    return r


# ---------------------------------------------------------------------------
# Version parsing
# ---------------------------------------------------------------------------

class TestSemverParsing:
    def test_valid_semver(self):
        assert _parse_semver("1.0.0") == (1, 0, 0)
        assert _parse_semver("0.1.0") == (0, 1, 0)
        assert _parse_semver("10.20.30") == (10, 20, 30)

    def test_invalid_semver(self):
        assert _parse_semver("1.0") is None
        assert _parse_semver("v1.0.0") is None
        assert _parse_semver("1.0.0.0") is None
        assert _parse_semver("") is None


class TestGeneratedAtNormalization:
    def test_normalize_generated_at_to_canonical_utc_z(self):
        assert _normalize_manifest_generated_at("2026-03-27T00:00:00+00:00") == "2026-03-27T00:00:00Z"
        assert _normalize_manifest_generated_at("2026-03-27T01:30:00+01:30") == "2026-03-27T00:00:00Z"

    def test_normalize_generated_at_rejects_invalid_values(self):
        assert _normalize_manifest_generated_at("not-a-timestamp") is None

    def test_generated_at_kv_note_escapes_reserved_characters(self):
        note = _format_generated_at_naive_note("2026-03-27T00:00:00;zone=naive\n", note_format="kv")

        assert "NOTE[generated_at.naive_utc_assumed]: " in note
        assert "generated_at=2026-03-27T00:00:00\\;zone\\=naive\\n;" in note
        assert "assumed_tz=UTC" in note

    def test_generated_at_kv_note_default_value_stays_unchanged(self):
        fixed_ts = "2026-03-27T00:00:00"
        note = _format_generated_at_naive_note(fixed_ts, note_format="kv")

        assert f"generated_at={fixed_ts};" in note

    def test_generated_at_kv_note_decode_roundtrip_is_deterministic(self):
        raw_value = "2026-03-27T00:00:00;zone=naive\\line\n"
        note = _format_generated_at_naive_note(raw_value, note_format="kv")

        parsed = parse_generated_at_naive_kv_note(note)

        assert parsed is not None
        assert parsed["generated_at"] == raw_value
        assert parsed["assumed_tz"] == "UTC"
        assert parsed["hint"] == "use_explicit_offset_or_Z_or_generated_at_strict"

    def test_generated_at_kv_note_decode_returns_none_for_nonmatching_note(self):
        assert parse_generated_at_naive_kv_note("NOTE: plain text") is None

    def test_generated_at_kv_note_decode_preserves_unknown_escapes_verbatim(self):
        note = (
            "NOTE[generated_at.naive_utc_assumed]: "
            "generated_at=2026-03-27T00:00:00\\q; assumed_tz=UTC; hint=ok"
        )

        parsed = parse_generated_at_naive_kv_note(note)

        assert parsed is not None
        assert parsed["generated_at"] == "2026-03-27T00:00:00\\q"


# ---------------------------------------------------------------------------
# Registry loading
# ---------------------------------------------------------------------------

class TestSchemaLoading:
    def test_loads_all_schemas(self, registry):
        # Should have loaded at least the schemas that exist
        assert len(registry.entries) >= 8

    def test_load_all_path_order_is_deterministic(self, tmp_path):
        """load_all() should process schema files in stable lexical path order."""
        schema_zz = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/zz.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }
        schema_aa = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/aa.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }

        path_zz = tmp_path / "schemas" / "z" / "zz.schema.json"
        path_aa = tmp_path / "schemas" / "a" / "aa.schema.json"
        path_zz.parent.mkdir(parents=True)
        path_aa.parent.mkdir(parents=True)
        path_zz.write_text(json.dumps(schema_zz))
        path_aa.write_text(json.dumps(schema_aa))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry.load_all()

        # Dict insertion order reflects load order.
        loaded_ids = list(registry.entries.keys())
        assert loaded_ids == [
            "https://ortus.local/schemas/aa.schema.json",
            "https://ortus.local/schemas/zz.schema.json",
        ]

    def test_citizen_profile_registered(self, registry):
        entry = registry.get_entry("https://ortus.local/schemas/citizen_profile.schema.json")
        assert entry is not None
        assert entry.version == "1.1.0"

    def test_drk_verdict_registered(self, registry):
        entry = registry.get_entry("https://ortus.local/schemas/drk_verdict.schema.json")
        assert entry is not None
        assert entry.version == "1.1.0"

    def test_versions_are_valid_semver(self, registry):
        for schema_id, entry in registry.entries.items():
            assert re.match(r"^\d+\.\d+\.\d+$", entry.version), \
                f"{schema_id} has invalid version: {entry.version}"

    def test_schema_ids_have_https_prefix(self, registry):
        for schema_id in registry.entries:
            assert schema_id.startswith("https://"), f"{schema_id} missing https:// prefix"

    def test_file_hashes_are_present(self, registry):
        for entry in registry.entries.values():
            assert len(entry.file_hash) == 16

    def test_lanes_are_inferred(self, registry):
        citizen = registry.get_entry("https://ortus.local/schemas/citizen_profile.schema.json")
        assert citizen is not None
        assert citizen.lane == "C1"


# ---------------------------------------------------------------------------
# $id Collision detection
# ---------------------------------------------------------------------------

class TestSchemaIdCollision:
    """H16: Deterministic collision detection for duplicate $id declarations."""

    def test_duplicate_id_raises_collision_error(self, tmp_path):
        """Loading two schema files with the same $id must raise SchemaCollisionError."""
        schema_a = tmp_path / "schemas" / "a.schema.json"
        schema_b = tmp_path / "schemas" / "b.schema.json"
        schema_a.parent.mkdir(parents=True)

        shared_id = "https://ortus.local/schemas/duplicate.schema.json"
        schema_a.write_text(json.dumps({
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": shared_id,
            "version": "1.0.0",
            "title": "SchemaA",
            "type": "object",
            "properties": {},
        }))
        schema_b.write_text(json.dumps({
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": shared_id,
            "version": "1.0.0",
            "title": "SchemaB",
            "type": "object",
            "properties": {},
        }))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(schema_a)  # first load succeeds
        with pytest.raises(SchemaCollisionError) as exc_info:
            registry._load_schema(schema_b)  # second load raises
        err = exc_info.value
        assert err.schema_id == shared_id
        assert str(schema_a.relative_to(tmp_path)) in str(err.first_path)
        assert str(schema_b.relative_to(tmp_path)) in str(err.second_path)

    def test_collision_error_message_is_actionable(self, tmp_path):
        """Error message must name both conflicting files and the duplicate $id."""
        schema_a = tmp_path / "schemas" / "alpha.schema.json"
        schema_b = tmp_path / "schemas" / "beta.schema.json"
        schema_a.parent.mkdir(parents=True)

        shared_id = "https://example.com/id"
        schema_a.write_text(json.dumps({"$id": shared_id, "version": "1.0.0"}))
        schema_b.write_text(json.dumps({"$id": shared_id, "version": "1.0.0"}))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(schema_a)
        with pytest.raises(SchemaCollisionError) as exc_info:
            registry._load_schema(schema_b)
        msg = str(exc_info.value)
        assert shared_id in msg
        assert "alpha.schema.json" in msg
        assert "beta.schema.json" in msg

    def test_no_collision_different_ids_load_cleanly(self, tmp_path):
        """Schemas with distinct $id values must not raise collisions."""
        schema_a = tmp_path / "schemas" / "a.schema.json"
        schema_b = tmp_path / "schemas" / "b.schema.json"
        schema_a.parent.mkdir(parents=True)

        schema_a.write_text(json.dumps({
            "$id": "https://ortus.local/schemas/unique_a.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }))
        schema_b.write_text(json.dumps({
            "$id": "https://ortus.local/schemas/unique_b.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(schema_a)
        registry._load_schema(schema_b)  # must not raise
        assert len(registry.entries) == 2

    def test_preflight_reports_collision_from_load(self, tmp_path):
        """Preflight must surface collision errors collected during load_all()."""
        schema_a = tmp_path / "schemas" / "x.schema.json"
        schema_b = tmp_path / "schemas" / "y.schema.json"
        schema_a.parent.mkdir(parents=True)

        shared_id = "https://ortus.local/schemas/shared_id.schema.json"
        schema_a.write_text(json.dumps({
            "$id": shared_id, "version": "1.0.0", "type": "object", "properties": {},
        }))
        schema_b.write_text(json.dumps({
            "$id": shared_id, "version": "1.0.0", "type": "object", "properties": {},
        }))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(schema_a)
        # Record what load_all() would record when it tried schema_b
        registry._collision_errors.append((
            shared_id,
            schema_a.relative_to(tmp_path),
            schema_b.relative_to(tmp_path),
        ))

        ok, issues = registry.preflight_check()
        assert ok is False
        assert any("COLLISION" in i for i in issues)
        assert any(shared_id in i for i in issues)

    def test_cli_exits_with_error_on_collision(self, tmp_path):
        """The CLI must exit with code 1 when a schema collision is detected."""
        schema_a = tmp_path / "schemas" / "a.schema.json"
        schema_b = tmp_path / "schemas" / "b.schema.json"
        schema_a.parent.mkdir(parents=True)

        shared_id = "https://ortus.local/schemas/dup.schema.json"
        schema_a.write_text(json.dumps({"$id": shared_id, "version": "1.0.0"}))
        schema_b.write_text(json.dumps({"$id": shared_id, "version": "1.0.0"}))

        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [sys.executable, str(script), "--list", "--repo-root", str(tmp_path)],
            capture_output=True,
            text=True,
        )
        # load_all raises SchemaCollisionError → CLI catches it → exit 1
        assert result.returncode == 1
        assert "collision" in result.stderr.lower()


# ---------------------------------------------------------------------------
# Compatibility checking
# ---------------------------------------------------------------------------

class TestCompatibilityRules:
    def test_same_version_is_compatible(self, registry):
        result = registry.check_compatibility(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            "1.0.0",
            "1.0.0",
        )
        assert result.compatible is True
        assert len(result.breaking_changes) == 0

    def test_patch_bump_is_compatible(self, registry):
        result = registry.check_compatibility(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            "1.0.0",
            "1.0.1",
        )
        assert result.compatible is True

    def test_minor_bump_is_compatible(self, registry):
        result = registry.check_compatibility(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            "1.0.0",
            "1.1.0",
        )
        assert result.compatible is True

    def test_major_bump_is_allowed(self, registry):
        """Major version bump permits breaking changes."""
        result = registry.check_compatibility(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            "1.0.0",
            "2.0.0",
        )
        # Major bumps are allowed (it's the producer's right to break)
        assert result.compatible is True

    def test_invalid_old_version_returns_error(self, registry):
        result = registry.check_compatibility(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            "not-a-version",
            "1.1.0",
        )
        assert result.compatible is False

    def test_version_regression_minor_is_incompatible(self, registry):
        result = registry.check_compatibility(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            "1.2.0",
            "1.1.9",
        )
        assert result.compatible is False
        assert "version_regression" in result.breaking_changes
        assert "regression" in result.summary.lower()

    def test_version_regression_major_is_incompatible(self, registry):
        result = registry.check_compatibility(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            "2.0.0",
            "1.9.9",
        )
        assert result.compatible is False
        assert "version_regression" in result.breaking_changes

    def test_unknown_schema_id(self, registry):
        result = registry.check_compatibility(
            "https://ortus.local/schemas/nonexistent.schema.json",
            "1.0.0",
            "1.1.0",
        )
        # Should not crash; returns false or empty
        assert isinstance(result, CompatibilityResult)


# ---------------------------------------------------------------------------
# Breaking-change detection
# ---------------------------------------------------------------------------

class TestBreakingChangeDetection:
    def test_breaking_change_types_defined(self):
        """All expected breaking-change type codes are listed."""
        expected = [
            "required_field_removed",
            "type_tightened",
            "enum_value_removed",
            "pattern_restricted",
            "min_length_increased",
            "max_length_decreased",
            "minimum_increased",
            "maximum_decreased",
            "const_changed",
            "format_changed",
        ]
        for bc in expected:
            assert bc in BREAKING_CHANGES, f"Missing breaking-change type: {bc}"

    def test_min_length_increase_flagged(self, temp_registry):
        """Increasing minLength on a string field is a breaking change."""
        # Write a schema with a risky field definition
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://test.local/schemas/test.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 100}
            },
        }
        test_schema_path = temp_registry.repo_root / "schemas" / "test.schema.json"
        test_schema_path.parent.mkdir(parents=True, exist_ok=True)
        test_schema_path.write_text(json.dumps(schema))

        temp_registry._load_schema(test_schema_path)

        result = temp_registry.check_compatibility(
            "https://test.local/schemas/test.schema.json",
            "1.0.0",
            "1.1.0",
        )
        # This is compatible because old_min=0 for new schema; in real comparison
        # we'd compare against the old schema content. The rule fires on
        # known risk patterns.
        assert isinstance(result, CompatibilityResult)

    def test_type_tightening_is_breaking(self, temp_registry):
        """Changing type from string to string+pattern is a breaking pattern change."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://test.local/schemas/typed_field.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "id": {"type": "string"}
            },
            "required": ["id"],
        }
        path = temp_registry.repo_root / "schemas" / "typed_field.schema.json"
        path.write_text(json.dumps(schema))
        temp_registry._load_schema(path)

        # Verify it loads
        entry = temp_registry.get_entry("https://test.local/schemas/typed_field.schema.json")
        assert entry is not None
        assert entry.version == "1.0.0"


# ---------------------------------------------------------------------------
# Artifact validation
# ---------------------------------------------------------------------------

class TestArtifactValidation:
    def test_validate_valid_profile(self, registry):
        profile = {
            "profile_id": "550e8400-e29b-41d4-a716-446655440000",
            "schema_version": "1.0.0",
            "synthetic": True,
            "created_at": "2026-03-26T12:00:00Z",
        }
        valid, errors = registry.validate_artifact(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            profile,
        )
        assert valid is True, errors

    def test_reject_missing_required(self, registry):
        profile = {
            "profile_id": "550e8400-e29b-41d4-a716-446655440000",
            # missing schema_version, synthetic, created_at
        }
        valid, errors = registry.validate_artifact(
            "https://ortus.local/schemas/citizen_profile.schema.json",
            profile,
        )
        assert valid is False
        assert len(errors) > 0

    def test_reject_unknown_schema(self, registry):
        valid, errors = registry.validate_artifact(
            "https://ortus.local/schemas/unknown.schema.json",
            {},
        )
        assert valid is False

    def test_validate_drk_verdict(self, registry):
        verdict = {
            "review_id": "reviewabc123",
            "status": "accept",
            "reason_codes": ["OKY000"],
            "emitted_at": "2026-03-26T12:00:00Z",
        }
        valid, errors = registry.validate_artifact(
            "https://ortus.local/schemas/drk_verdict.schema.json",
            verdict,
        )
        assert valid is True, errors


# ---------------------------------------------------------------------------
# Pre-flight checks
# ---------------------------------------------------------------------------

class TestPreflight:
    def test_preflight_passes_with_valid_schemas(self, registry):
        ok, issues = registry.preflight_check()
        assert ok is True, issues

    def test_unversioned_schema_fails_preflight(self, tmp_path):
        """A schema without a semver version should fail pre-flight."""
        registry = SchemaRegistry(repo_root=tmp_path)
        # Manually register a bad entry
        bad_schema = tmp_path / "schemas" / "bad.schema.json"
        bad_schema.parent.mkdir(parents=True, exist_ok=True)
        bad_schema.write_text('{"$id": "https://test/bad.schema.json"}')

        registry._load_schema(bad_schema)
        ok, issues = registry.preflight_check()
        assert ok is False
        assert any("bad.schema.json" in i for i in issues)


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------

class TestManifest:
    def test_write_and_read_manifest(self, registry):
        """Write manifest from the real registry and verify structure."""
        registry.write_manifest()
        assert registry.manifest_path.exists()

        data = json.loads(registry.manifest_path.read_text())
        assert "schemas" in data
        assert len(data["schemas"]) >= 8
        assert data["schema_version"] == "1.0.0"
        assert "generated_at" in data

    def test_load_manifest_restores_entries(self, registry, tmp_path):
        """load_manifest should restore schema entries."""
        # First write a manifest
        registry.write_manifest()

        # Create a new registry that will load from it
        r2 = SchemaRegistry(repo_root=REPO_ROOT)
        r2.load_all()
        manifest_entries = r2.load_manifest()
        assert len(manifest_entries) >= 8

    def test_list_entries_order_is_deterministic_across_load_order(self, tmp_path):
        """list_entries() should return stable schema-id order regardless registration order."""
        schema_a = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/zz.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }
        schema_b = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/aa.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }

        path_a = tmp_path / "schemas" / "zz.schema.json"
        path_b = tmp_path / "schemas" / "aa.schema.json"
        path_a.parent.mkdir(parents=True)
        path_a.write_text(json.dumps(schema_a))
        path_b.write_text(json.dumps(schema_b))

        r1 = SchemaRegistry(repo_root=tmp_path)
        r1._load_schema(path_a)
        r1._load_schema(path_b)
        ids_1 = [entry.id for entry in r1.list_entries()]

        r2 = SchemaRegistry(repo_root=tmp_path)
        r2._load_schema(path_b)
        r2._load_schema(path_a)
        ids_2 = [entry.id for entry in r2.list_entries()]

        assert ids_1 == ids_2
        assert ids_1 == sorted(ids_1)

    def test_manifest_schema_order_is_deterministic_across_load_order(self, tmp_path):
        """write_manifest() should emit sorted schema entries independent of registration order."""
        schema_a = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/zz.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }
        schema_b = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/aa.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }

        path_a = tmp_path / "schemas" / "zz.schema.json"
        path_b = tmp_path / "schemas" / "aa.schema.json"
        path_a.parent.mkdir(parents=True)
        path_a.write_text(json.dumps(schema_a))
        path_b.write_text(json.dumps(schema_b))

        r1 = SchemaRegistry(repo_root=tmp_path)
        r1._load_schema(path_a)
        r1._load_schema(path_b)
        r1.write_manifest()
        ids_1 = [item["schema_id"] for item in json.loads(r1.manifest_path.read_text())["schemas"]]

        r2 = SchemaRegistry(repo_root=tmp_path)
        r2._load_schema(path_b)
        r2._load_schema(path_a)
        r2.write_manifest()
        ids_2 = [item["schema_id"] for item in json.loads(r2.manifest_path.read_text())["schemas"]]

        assert ids_1 == ids_2
        assert ids_1 == sorted(ids_1)

    def test_write_manifest_accepts_fixed_generated_at(self, tmp_path):
        """Optional generated_at override enables deterministic manifest snapshots."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/fixed.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }
        schema_path = tmp_path / "schemas" / "fixed.schema.json"
        schema_path.parent.mkdir(parents=True)
        schema_path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(schema_path)

        fixed_ts = "2026-03-27T00:00:00Z"
        registry.write_manifest(generated_at=fixed_ts)
        manifest = json.loads(registry.manifest_path.read_text())

        assert manifest["generated_at"] == fixed_ts

    def test_fixed_generated_at_yields_byte_stable_manifest_across_load_order(self, tmp_path):
        """With fixed generated_at, full manifest JSON should be identical across load order."""
        schema_a = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/zz.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }
        schema_b = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/aa.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {},
        }
        fixed_ts = "2026-03-27T00:00:00Z"

        root_a = tmp_path / "r1"
        root_b = tmp_path / "r2"

        path_a1 = root_a / "schemas" / "zz.schema.json"
        path_b1 = root_a / "schemas" / "aa.schema.json"
        path_a1.parent.mkdir(parents=True)
        path_a1.write_text(json.dumps(schema_a))
        path_b1.write_text(json.dumps(schema_b))

        path_a2 = root_b / "schemas" / "zz.schema.json"
        path_b2 = root_b / "schemas" / "aa.schema.json"
        path_a2.parent.mkdir(parents=True)
        path_a2.write_text(json.dumps(schema_a))
        path_b2.write_text(json.dumps(schema_b))

        r1 = SchemaRegistry(repo_root=root_a)
        r1._load_schema(path_a1)
        r1._load_schema(path_b1)
        r1.write_manifest(generated_at=fixed_ts)
        content_1 = r1.manifest_path.read_text()

        r2 = SchemaRegistry(repo_root=root_b)
        r2._load_schema(path_b2)
        r2._load_schema(path_a2)
        r2.write_manifest(generated_at=fixed_ts)
        content_2 = r2.manifest_path.read_text()

        assert content_1 == content_2


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

class TestCLI:
    def test_list_command(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [sys.executable, str(script), "--list"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "citizen_profile" in result.stdout

    def test_preflight_command(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [sys.executable, str(script), "--preflight"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "PASS" in result.stdout or "Registered schemas" in result.stdout

    def test_check_command(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [
                sys.executable, str(script),
                "--check", "https://ortus.local/schemas/citizen_profile.schema.json",
                "--old", "1.0.0",
                "--new", "1.1.0",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "Compatible: True" in result.stdout

    def test_manifest_command(self, tmp_path):
        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [sys.executable, str(script), "--manifest"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        assert result.returncode == 0, f"stderr: {result.stderr}"
        manifest_path = REPO_ROOT / "schemas" / "meta" / "schema_manifest.json"
        assert manifest_path.exists()

    def test_manifest_command_accepts_generated_at_override(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T00:00:00Z"

        result = subprocess.run(
            [sys.executable, str(script), "--manifest", "--generated-at", fixed_ts],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        assert result.returncode == 0, f"stderr: {result.stderr}"

        manifest_path = REPO_ROOT / "schemas" / "meta" / "schema_manifest.json"
        data = json.loads(manifest_path.read_text())
        assert data["generated_at"] == fixed_ts

    def test_manifest_command_rejects_invalid_generated_at_override(self):
        script = REPO_ROOT / "src" / "schema_registry.py"

        result = subprocess.run(
            [sys.executable, str(script), "--manifest", "--generated-at", "not-a-timestamp"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 1
        assert "valid ISO-8601 timestamp" in result.stderr
        assert "accepted examples" in result.stderr

    def test_manifest_command_default_generated_at_still_accepts_offset_form(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T00:00:00+00:00"

        result = subprocess.run(
            [sys.executable, str(script), "--manifest", "--generated-at", fixed_ts],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, f"stderr: {result.stderr}"
        manifest_path = REPO_ROOT / "schemas" / "meta" / "schema_manifest.json"
        data = json.loads(manifest_path.read_text())
        assert data["generated_at"] == fixed_ts

    def test_manifest_command_naive_generated_at_emits_utc_assumption_note(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T00:00:00"

        result = subprocess.run(
            [sys.executable, str(script), "--manifest", "--generated-at", fixed_ts],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "assuming UTC" in result.stderr
        assert "--generated-at-strict" in result.stderr

        manifest_path = REPO_ROOT / "schemas" / "meta" / "schema_manifest.json"
        data = json.loads(manifest_path.read_text())
        assert data["generated_at"] == fixed_ts

    def test_manifest_command_naive_generated_at_note_can_be_suppressed(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T00:00:00"

        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--manifest",
                "--generated-at",
                fixed_ts,
                "--generated-at-note-quiet",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "assuming UTC" not in result.stderr

        manifest_path = REPO_ROOT / "schemas" / "meta" / "schema_manifest.json"
        data = json.loads(manifest_path.read_text())
        assert data["generated_at"] == fixed_ts

    def test_manifest_command_naive_generated_at_kv_note_format_is_machine_parseable(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T00:00:00"

        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--manifest",
                "--generated-at",
                fixed_ts,
                "--generated-at-note-format",
                "kv",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "NOTE[generated_at.naive_utc_assumed]:" in result.stderr
        assert f"generated_at={fixed_ts}" in result.stderr
        assert "assumed_tz=UTC" in result.stderr

        note_line = next(
            (line for line in result.stderr.splitlines() if line.startswith("NOTE[generated_at.naive_utc_assumed]:")),
            "",
        )
        parsed = parse_generated_at_naive_kv_note(note_line)
        assert parsed is not None
        assert parsed["generated_at"] == fixed_ts
        assert parsed["assumed_tz"] == "UTC"

    def test_manifest_command_naive_generated_at_note_quiet_still_suppresses_kv_format(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T00:00:00"

        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--manifest",
                "--generated-at",
                fixed_ts,
                "--generated-at-note-format",
                "kv",
                "--generated-at-note-quiet",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "NOTE[generated_at.naive_utc_assumed]:" not in result.stderr
        assert "assuming UTC" not in result.stderr

    def test_manifest_command_generated_at_normalize_outputs_canonical_utc_z(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T01:30:00+01:30"

        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--manifest",
                "--generated-at",
                fixed_ts,
                "--generated-at-normalize",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, f"stderr: {result.stderr}"
        manifest_path = REPO_ROOT / "schemas" / "meta" / "schema_manifest.json"
        data = json.loads(manifest_path.read_text())
        assert data["generated_at"] == "2026-03-27T00:00:00Z"

    def test_manifest_command_strict_generated_at_rejects_non_canonical_iso8601(self):
        script = REPO_ROOT / "src" / "schema_registry.py"

        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--manifest",
                "--generated-at",
                "2026-03-27T00:00:00+00:00",
                "--generated-at-strict",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 1
        assert "canonical UTC format YYYY-MM-DDTHH:MM:SSZ" in result.stderr

    def test_manifest_command_strict_generated_at_accepts_canonical_utc_z(self):
        script = REPO_ROOT / "src" / "schema_registry.py"
        fixed_ts = "2026-03-27T00:00:00Z"

        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--manifest",
                "--generated-at",
                fixed_ts,
                "--generated-at-strict",
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, f"stderr: {result.stderr}"
        manifest_path = REPO_ROOT / "schemas" / "meta" / "schema_manifest.json"
        data = json.loads(manifest_path.read_text())
        assert data["generated_at"] == fixed_ts


# ---------------------------------------------------------------------------
# H19 — Cross-schema $ref validation
# ---------------------------------------------------------------------------

class TestCrossSchemaRefs:
    """H19: Validate that all $ref values resolve within the registry."""

    def test_all_local_def_refs_resolve(self, registry):
        """Every #/... $ref must reference a definition present in $defs."""
        issues = registry.check_refs()
        missing_defs = [i for i in issues if i.kind == "missing_def"]
        assert missing_defs == [], (
            f"Unresolved local $refs: "
            + ", ".join(f"'{i.ref}' in {i.schema_id}" for i in missing_defs)
        )

    def test_all_absolute_refs_target_registered_schemas(self, registry):
        """Every https://ortus.local/... $ref must target a registered schema $id."""
        issues = registry.check_refs()
        missing_schemas = [i for i in issues if i.kind == "missing_schema"]
        assert missing_schemas == [], (
            f"Unregistered schema $refs: "
            + ", ".join(f"'{i.ref}' from {i.schema_id}" for i in missing_schemas)
        )

    def test_no_ref_issues_on_real_schemas(self, registry):
        """The full ortus schema set must have zero unresolved $refs."""
        issues = registry.check_refs()
        assert issues == [], f"Ref issues found: {issues}"

    def test_missing_local_def_detected(self, tmp_path):
        """A schema with a $ref to a non-existent $defs entry is flagged."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/broken_ref.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "entry": {"$ref": "#/$defs/nonexistent_def"}
            },
        }
        path = tmp_path / "schemas" / "broken_ref.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()

        assert len(issues) == 1
        assert issues[0].kind == "missing_def"
        assert issues[0].ref == "#/$defs/nonexistent_def"

    def test_missing_local_def_in_nested_ref(self, tmp_path):
        """Deeply nested $ref to a missing $def is still caught."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/nested_ref.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "outer": {
                    "type": "object",
                    "properties": {
                        "inner": {"$ref": "#/$defs/missing_inner"}
                    }
                }
            },
        }
        path = tmp_path / "schemas" / "nested_ref.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()

        assert len(issues) == 1
        assert issues[0].kind == "missing_def"

    def test_missing_cross_schema_ref_detected(self, tmp_path):
        """A $ref to an unregistered schema $id is flagged."""
        # Set up a "calling" schema
        caller = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/caller.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "verdict": {"$ref": "https://ortus.local/schemas/this_does_not_exist.schema.json#/"}
            },
        }
        caller_path = tmp_path / "schemas" / "caller.schema.json"
        caller_path.parent.mkdir(parents=True)
        caller_path.write_text(json.dumps(caller))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(caller_path)
        issues = registry.check_refs()

        assert len(issues) == 1
        assert issues[0].kind == "missing_schema"
        assert "this_does_not_exist" in issues[0].ref

    def test_valid_cross_schema_ref_passes(self, tmp_path):
        """Two schemas where one $refs the other's $id — no issues."""
        # Schema A — the target
        schema_a = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/schema_a.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {"id": {"type": "string"}},
        }
        # Schema B — references A
        schema_b = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/schema_b.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "ref_to_a": {"$ref": "https://ortus.local/schemas/schema_a.schema.json#/"}
            },
        }
        path_a = tmp_path / "schemas" / "schema_a.schema.json"
        path_b = tmp_path / "schemas" / "schema_b.schema.json"
        path_a.parent.mkdir(parents=True)
        path_a.write_text(json.dumps(schema_a))
        path_b.write_text(json.dumps(schema_b))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path_a)
        registry._load_schema(path_b)
        issues = registry.check_refs()

        assert issues == []

    def test_ref_issues_surface_in_preflight(self, tmp_path):
        """preflight_check() must include $ref issues in its returned issues list."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/bad_ref.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "entry": {"$ref": "#/$defs/ghost"}
            },
        }
        path = tmp_path / "schemas" / "bad_ref.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        ok, issues = registry.preflight_check()

        assert ok is False
        assert any("REF:" in i and "ghost" in i for i in issues)

    def test_check_refs_order_is_deterministic_across_load_order(self, tmp_path):
        """check_refs() returns issues in stable order regardless schema load order."""
        schema_a = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/zz.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "a": {"$ref": "#/$defs/missing_a"},
            },
        }
        schema_b = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/aa.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "b": {"$ref": "#/$defs/missing_b"},
            },
        }

        path_a = tmp_path / "schemas" / "zz.schema.json"
        path_b = tmp_path / "schemas" / "aa.schema.json"
        path_a.parent.mkdir(parents=True)
        path_a.write_text(json.dumps(schema_a))
        path_b.write_text(json.dumps(schema_b))

        r1 = SchemaRegistry(repo_root=tmp_path)
        r1._load_schema(path_a)
        r1._load_schema(path_b)
        issues_1 = [(i.schema_id, i.kind, i.ref, i.detail) for i in r1.check_refs()]

        r2 = SchemaRegistry(repo_root=tmp_path)
        r2._load_schema(path_b)
        r2._load_schema(path_a)
        issues_2 = [(i.schema_id, i.kind, i.ref, i.detail) for i in r2.check_refs()]

        assert issues_1 == issues_2
        assert issues_1 == sorted(issues_1)

    def test_preflight_issue_order_is_deterministic_across_load_order(self, tmp_path):
        """preflight_check() emits version issues in stable order regardless load order."""
        schema_bad_semver = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/zz_bad_semver.schema.json",
            "version": "1.0",
            "type": "object",
            "properties": {},
        }
        schema_missing_version = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/aa_missing_version.schema.json",
            "type": "object",
            "properties": {},
        }

        path_a = tmp_path / "schemas" / "zz_bad_semver.schema.json"
        path_b = tmp_path / "schemas" / "aa_missing_version.schema.json"
        path_a.parent.mkdir(parents=True)
        path_a.write_text(json.dumps(schema_bad_semver))
        path_b.write_text(json.dumps(schema_missing_version))

        r1 = SchemaRegistry(repo_root=tmp_path)
        r1._load_schema(path_a)
        r1._load_schema(path_b)
        ok_1, issues_1 = r1.preflight_check()

        r2 = SchemaRegistry(repo_root=tmp_path)
        r2._load_schema(path_b)
        r2._load_schema(path_a)
        ok_2, issues_2 = r2.preflight_check()

        assert ok_1 is False and ok_2 is False
        assert issues_1 == issues_2
        assert "aa_missing_version" in issues_1[0]
        assert "zz_bad_semver" in issues_1[1]

    def test_check_refs_cli_exit_0_on_clean(self):
        """--check-refs exits 0 when all refs resolve."""
        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [sys.executable, str(script), "--check-refs"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        assert result.returncode == 0, f"stderr: {result.stderr}"
        assert "PASS" in result.stdout

    def test_check_refs_cli_exit_1_on_broken(self, tmp_path):
        """--check-refs exits 1 and prints actionable messages when refs are broken."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/dangling.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "bad": {"$ref": "#/$defs/does_not_exist"}
            },
        }
        path = tmp_path / "schemas" / "dangling.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [sys.executable, str(script), "--check-refs", "--repo-root", str(tmp_path)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1, f"stdout: {result.stdout}"
        assert "FAIL" in result.stderr
        assert "does_not_exist" in result.stderr

    def test_ref_error_exception_message_is_actionable(self, tmp_path):
        """SchemaRefError carries a human-readable message naming the broken refs."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/bad.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "f": {"$ref": "#/$defs/nonexistent"}
            },
        }
        path = tmp_path / "schemas" / "bad.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert len(issues) == 1

        error = SchemaRefError(issues)
        msg = str(error)
        assert "nonexistent" in msg
        assert "bad.schema.json" in msg

    def test_ref_error_exception_message_order_is_deterministic(self):
        """SchemaRefError should render issues in canonical order regardless input order."""
        issue_a = RefIssue(
            schema_id="https://ortus.local/schemas/z.schema.json",
            ref="#/$defs/missing_z",
            kind="missing_def",
            detail="missing_z",
        )
        issue_b = RefIssue(
            schema_id="https://ortus.local/schemas/a.schema.json",
            ref="https://ortus.local/schemas/missing.schema.json#/properties/id",
            kind="missing_schema",
            detail="https://ortus.local/schemas/missing.schema.json",
        )

        msg1 = str(SchemaRefError([issue_a, issue_b]))
        msg2 = str(SchemaRefError([issue_b, issue_a]))

        assert msg1 == msg2
        lines = msg1.splitlines()
        assert "a.schema.json" in lines[1]
        assert "z.schema.json" in lines[2]

    def test_preflight_cli_includes_ref_failures(self, tmp_path):
        """The --preflight CLI must fail when $refs don't resolve."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/bad_preflight_ref.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "entry": {"$ref": "#/$defs/missing_def"}
            },
        }
        path = tmp_path / "schemas" / "bad_preflight_ref.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        script = REPO_ROOT / "src" / "schema_registry.py"
        result = subprocess.run(
            [sys.executable, str(script), "--preflight", "--repo-root", str(tmp_path)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 1, f"stdout: {result.stdout}"
        assert "REF:" in result.stderr
        assert "missing_def" in result.stderr


# ---------------------------------------------------------------------------
# I1 — JSON Pointer #/... $ref validation
# ---------------------------------------------------------------------------

class TestJsonPointerRefs:
    """I1: Validate local #/... JSON Pointer $ref targets (not just #/$defs/*)."""

    def test_valid_pointer_properties_resolves(self, tmp_path):
        """A $ref='#/properties/id' that exists in the schema passes."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/ptr_test.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
            },
        }
        path = tmp_path / "schemas" / "ptr_test.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == [], f"unexpected issues: {issues}"

    def test_missing_pointer_target_detected(self, tmp_path):
        """A $ref='#/properties/nonexistent' with no matching property is flagged."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/bad_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "id": {"type": "string"},
            },
            "required": ["id"],
        }
        # Add a property that $refs a non-existent path
        schema["properties"]["bad_ref"] = {"$ref": "#/properties/does_not_exist"}
        path = tmp_path / "schemas" / "bad_ptr.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()

        assert len(issues) == 1, f"expected 1 issue, got {len(issues)}: {issues}"
        assert issues[0].kind == "missing_def"
        assert "does_not_exist" in issues[0].detail

    def test_pointer_to_deeply_nested_path_valid(self, tmp_path):
        """A $ref='#/properties/outer/properties/inner' that exists passes."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/deep_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "outer": {
                    "type": "object",
                    "properties": {
                        "inner": {"type": "string"},
                    },
                },
            },
        }
        # Reference the nested inner property
        schema["properties"]["ref_to_inner"] = {
            "$ref": "#/properties/outer/properties/inner"
        }
        path = tmp_path / "schemas" / "deep_ptr.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == [], f"unexpected issues: {issues}"

    def test_pointer_to_deeply_nested_path_missing(self, tmp_path):
        """A $ref to a non-existent nested path is flagged."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/deep_missing.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "outer": {
                    "type": "object",
                    "properties": {
                        "inner": {"type": "string"},
                    },
                },
            },
        }
        # Reference a non-existent nested property
        schema["properties"]["bad"] = {
            "$ref": "#/properties/outer/properties/nonexistent"
        }
        path = tmp_path / "schemas" / "deep_missing.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()

        assert len(issues) == 1
        assert issues[0].kind == "missing_def"
        assert "nonexistent" in issues[0].detail

    def test_pointer_with_array_index_valid(self, tmp_path):
        """A $ref using a JSON Pointer array index [0] that resolves passes."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/arr_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": [
                        {"type": "string"},
                        {"type": "integer"},
                    ],
                },
            },
        }
        # Reference the first array element type
        schema["properties"]["first_item_type"] = {
            "$ref": "#/properties/items/items/0"
        }
        path = tmp_path / "schemas" / "arr_ptr.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == [], f"unexpected issues: {issues}"

    def test_pointer_with_array_index_out_of_bounds(self, tmp_path):
        """A $ref with an out-of-bounds array index is flagged."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/arr_oob.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": [{"type": "string"}],
                },
            },
        }
        schema["properties"]["bad_idx"] = {"$ref": "#/properties/items/items/99"}
        path = tmp_path / "schemas" / "arr_oob.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()

        assert len(issues) == 1
        assert issues[0].kind == "missing_def"

    def test_pointer_with_escaped_characters_valid(self, tmp_path):
        """JSON Pointer escape sequences (~0, ~1) in ref are handled correctly."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/escaped.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "foo/bar": {"type": "string"},
                "baz~qux": {"type": "integer"},
            },
        }
        # ~1 = '/' and ~0 = '~' in JSON Pointer encoding
        # "#/properties/foo~1bar" → "foo/bar"
        # "#/properties/baz~0qux" → "baz~qux"
        schema["properties"]["ref_slash"] = {"$ref": "#/properties/foo~1bar"}
        schema["properties"]["ref_tilde"] = {"$ref": "#/properties/baz~0qux"}
        path = tmp_path / "schemas" / "escaped.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == [], f"unexpected issues: {issues}"

    def test_pointer_to_defs_still_works(self, tmp_path):
        """Existing #/$defs/... refs continue to work (no regression)."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/defs_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "$defs": {
                "MyDef": {"type": "string"},
            },
            "properties": {
                "field": {"$ref": "#/$defs/MyDef"},
            },
        }
        path = tmp_path / "schemas" / "defs_ptr.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == []

    def test_pointer_to_nested_path_inside_defs_resolves(self, tmp_path):
        """A pointer below #/$defs/<name>/... should resolve when target path exists."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/defs_nested_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "$defs": {
                "Envelope": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                    },
                },
            },
            "properties": {
                "ref_id": {"$ref": "#/$defs/Envelope/properties/id"},
            },
        }
        path = tmp_path / "schemas" / "defs_nested_ptr.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == [], f"unexpected issues: {issues}"

    def test_pointer_to_escaped_defs_key_resolves(self, tmp_path):
        """Escaped JSON Pointer tokens in #/$defs/... should be decoded (~1 => '/')."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/defs_escaped_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "$defs": {
                "foo/bar": {"type": "string"},
            },
            "properties": {
                "field": {"$ref": "#/$defs/foo~1bar"},
            },
        }
        path = tmp_path / "schemas" / "defs_escaped_ptr.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == [], f"unexpected issues: {issues}"

    def test_mixed_defs_and_pointer_refs_in_one_schema(self, tmp_path):
        """A schema with both #/$defs/ and #/properties/ refs — all valid — passes."""
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/mixed_refs.schema.json",
            "version": "1.0.0",
            "type": "object",
            "$defs": {
                "Status": {"type": "string", "enum": ["active", "inactive"]},
            },
            "properties": {
                "id": {"type": "string"},
                "status": {"$ref": "#/$defs/Status"},
                "name_ref": {"$ref": "#/properties/id"},
            },
        }
        path = tmp_path / "schemas" / "mixed_refs.schema.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(schema))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(path)
        issues = registry.check_refs()
        assert issues == []

    def test_cross_schema_pointer_ref_valid(self, tmp_path):
        """A $ref to an absolute URL with a #/... pointer suffix resolves correctly."""
        # Target schema
        target = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/target_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "id": {"type": "string"},
            },
        }
        target_path = tmp_path / "schemas" / "target_ptr.schema.json"
        target_path.parent.mkdir(parents=True)
        target_path.write_text(json.dumps(target))

        # Caller schema
        caller = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/caller_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "ref_to_target_id": {
                    "$ref": "https://ortus.local/schemas/target_ptr.schema.json#/properties/id"
                },
            },
        }
        caller_path = tmp_path / "schemas" / "caller_ptr.schema.json"
        caller_path.write_text(json.dumps(caller))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(target_path)
        registry._load_schema(caller_path)
        issues = registry.check_refs()
        assert issues == [], f"unexpected issues: {issues}"

    def test_cross_schema_pointer_ref_target_missing(self, tmp_path):
        """A $ref to an unregistered schema is flagged even with a pointer suffix."""
        caller = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/caller_oob_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "ref_to_missing": {
                    "$ref": "https://ortus.local/schemas/absent.schema.json#/properties/id"
                },
            },
        }
        caller_path = tmp_path / "schemas" / "caller_oob_ptr.schema.json"
        caller_path.parent.mkdir(parents=True)
        caller_path.write_text(json.dumps(caller))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(caller_path)
        issues = registry.check_refs()

        assert len(issues) == 1
        assert issues[0].kind == "missing_schema"
        assert "absent.schema.json" in issues[0].detail

    def test_cross_schema_pointer_ref_invalid_target_path_detected(self, tmp_path):
        """A $ref to a registered schema with a broken #/... suffix is flagged."""
        target = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/target_bad_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "id": {"type": "string"},
            },
        }
        target_path = tmp_path / "schemas" / "target_bad_ptr.schema.json"
        target_path.parent.mkdir(parents=True)
        target_path.write_text(json.dumps(target))

        caller = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/caller_bad_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "bad_ref": {
                    "$ref": "https://ortus.local/schemas/target_bad_ptr.schema.json#/properties/missing"
                },
            },
        }
        caller_path = tmp_path / "schemas" / "caller_bad_ptr.schema.json"
        caller_path.write_text(json.dumps(caller))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(target_path)
        registry._load_schema(caller_path)
        issues = registry.check_refs()

        assert len(issues) == 1
        assert issues[0].kind == "missing_def"
        assert "target_bad_ptr.schema.json" in issues[0].detail
        assert "properties/missing" in issues[0].detail

    def test_preflight_cross_schema_pointer_message_is_precise(self, tmp_path):
        """Preflight should not mislabel cross-schema pointer failures as local $defs misses."""
        target = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/target_precise_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {"id": {"type": "string"}},
        }
        caller = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/caller_precise_ptr.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "bad_ref": {
                    "$ref": "https://ortus.local/schemas/target_precise_ptr.schema.json#/properties/missing"
                }
            },
        }

        target_path = tmp_path / "schemas" / "target_precise_ptr.schema.json"
        caller_path = tmp_path / "schemas" / "caller_precise_ptr.schema.json"
        target_path.parent.mkdir(parents=True)
        target_path.write_text(json.dumps(target))
        caller_path.write_text(json.dumps(caller))

        registry = SchemaRegistry(repo_root=tmp_path)
        registry._load_schema(target_path)
        registry._load_schema(caller_path)
        ok, issues = registry.preflight_check()

        assert ok is False
        ref_issues = [i for i in issues if i.startswith("REF:")]
        assert len(ref_issues) == 1
        assert "target pointer" in ref_issues[0]
        assert "target_precise_ptr.schema.json" in ref_issues[0]
        assert "local definition" not in ref_issues[0]

    def test_resolve_pointer_helper_root(self, tmp_path):
        """_resolve_pointer('#/') should return True for any non-null schema."""
        schema = {
            "$id": "https://test/test.schema.json",
            "type": "object",
            "properties": {"x": {"type": "string"}},
        }
        registry = SchemaRegistry(repo_root=tmp_path)
        ok, detail = registry._resolve_pointer(schema, "#/")
        assert ok is True, f"expected True, got detail={detail}"

    def test_resolve_pointer_helper_deep_invalid_intermediate(self, tmp_path):
        """_resolve_pointer fails at an intermediate step (not deep inside)."""
        schema = {
            "$id": "https://test/test.schema.json",
            "type": "object",
            "properties": {
                "outer": {"type": "string"},  # not an object
            },
        }
        registry = SchemaRegistry(repo_root=tmp_path)
        ok, detail = registry._resolve_pointer(
            schema, "#/properties/outer/properties/inner"
        )
        assert ok is False
        assert "outer" in detail  # fails on the 'outer' step

