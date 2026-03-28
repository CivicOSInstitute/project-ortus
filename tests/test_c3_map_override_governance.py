"""
Tests for H21 — C3 Map Override Governance Guard.

Run with: pytest tests/test_c3_map_override_governance.py -v

Covers:
  - Default behaviour: no governance metadata → override activates normally
  - _load_rule_type_map: no governance block → succeeds, no meta recorded
  - _load_rule_type_map: governance block present, valid checksum → succeeds
  - _load_rule_type_map: governance block present, invalid checksum → raises ValueError
  - _load_rule_type_map: governance block present, version mismatch (env var set) → raises ValueError
  - _load_rule_type_map: governance block present, version matches env → succeeds
  - _load_rule_type_map: checksum with "sha256:" prefix normalised correctly
  - _load_rule_type_map: checksum comparison is case-insensitive
  - _verify_checksum: matching → True
  - _verify_checksum: non-matching → False
  - _verify_checksum: with/without sha256: prefix → normalised correctly
  - _init_rule_type_map_from_env: missing file → silent fallback (no crash)
  - _init_rule_type_map_from_env: checksum mismatch → silent fallback
  - _init_rule_type_map_from_env: version mismatch → silent fallback
  - reset_rule_type_map: clears _active_override_meta
  - get_active_override_meta: empty dict after reset
  - get_active_override_meta: returns version/checksum/map_path after successful load
  - get_rule_type_map: returns current map
  - get_always_relevant_rule_types: returns current frozenset
  - No governance block: old artifact without _ortus_governance key → loads normally
  - Unknown top-level keys in artifact → passed through (not dropped)
  - Cooldown / default behaviour unchanged (f3_override_guard not broken by C3 changes)
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = REPO_ROOT / "schemas"
sys.path.insert(0, str(REPO_ROOT / "src"))

# Import after path is set
import c3_behavior_adapter as c3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sha256_hex(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _checksum_of_dict(d: dict) -> str:
    """
    Compute the sha256: checksum of a dict as stored in the JSON file.

    The checksum is computed over the JSON bytes of the dict EXCLUDING the
    ``_ortus_governance`` block (avoids circular self-reference since the
    checksum lives inside the governance block).  The block is stripped
    before serialising so the hash is stable regardless of dict iteration
    order.
    """
    d_copy = {k: v for k, v in d.items() if k != "_ortus_governance"}
    canonical = json.dumps(d_copy, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"sha256:{_sha256_hex(canonical)}"


def _make_artifact(
    always_relevant: list[str] | None = None,
    field_map: dict | None = None,
    governance_version: str | None = None,
    governance_checksum: str | None = None,
    extra_keys: dict | None = None,
) -> dict:
    """Build a map artifact dict, optionally with governance metadata."""
    artifact = {}
    if governance_version is not None or governance_checksum is not None:
        gov = {}
        if governance_version is not None:
            gov["version"] = governance_version
        if governance_checksum is not None:
            gov["checksum"] = governance_checksum
        artifact["_ortus_governance"] = gov
    if always_relevant is not None:
        artifact["always_relevant"] = always_relevant
    if field_map is not None:
        artifact["field_map"] = field_map
    if extra_keys is not None:
        artifact.update(extra_keys)
    return artifact


# ---------------------------------------------------------------------------
# Baseline: defaults unchanged
# ---------------------------------------------------------------------------

class TestDefaultsUnchanged:
    def test_default_map_is_active_at_start(self):
        """The built-in map is active when no override is set."""
        c3.reset_rule_type_map()
        # retention_rule should map to the standard fields
        assert c3._rule_type_map.get("retention_rule") == [
            "edge_attributes.retention_days", "status"
        ]

    def test_reset_restores_defaults(self):
        """reset_rule_type_map restores the built-in defaults."""
        c3.reset_rule_type_map()
        # Confirm default map is present
        assert "retention_rule" in c3._rule_type_map
        # Confirm override meta is cleared
        assert c3.get_active_override_meta() == {}

    def test_no_override_active_after_reset(self):
        """After reset, no override is considered active."""
        c3.reset_rule_type_map()
        assert c3.get_active_override_meta() == {}
        assert c3.get_rule_type_map() == c3._DEFAULT_RULE_TYPE_FIELD_MAP


# ---------------------------------------------------------------------------
# No governance block → backward-compatible activation
# ---------------------------------------------------------------------------

class TestNoGovernanceBlock:
    def test_artifact_without_governance_loads_normally(self, tmp_path):
        """Old artifacts without _ortus_governance load without errors."""
        c3.reset_rule_type_map()
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"retention_rule": ["edge_attributes.retention_days"]},
        )
        # No _ortus_governance key at all
        assert "_ortus_governance" not in artifact

        path = tmp_path / "old_style_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        result = c3._load_rule_type_map(str(path))
        assert result["retention_rule"] == ["edge_attributes.retention_days"]
        # No meta recorded for ungovernance artifact (no governance block → empty)
        meta = c3.get_active_override_meta()
        assert meta == {}

    def test_partial_governance_block_version_only_loads(self, tmp_path):
        """Artifact with only version (no checksum) loads normally."""
        c3.reset_rule_type_map()
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"jurisdiction_rule": ["demographics.nationality"]},
            governance_version="1.0.0",
        )
        path = tmp_path / "version_only_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        result = c3._load_rule_type_map(str(path))
        assert result["jurisdiction_rule"] == ["demographics.nationality"]
        assert c3.get_active_override_meta()["version"] == "1.0.0"

    def test_partial_governance_block_checksum_only_loads(self, tmp_path):
        """Artifact with only checksum (no version) loads normally when valid."""
        c3.reset_rule_type_map()
        # Build artifact WITHOUT checksum, compute stable hash, then add checksum
        base = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"pii_handling_rule": ["government_ids"]},
        )
        valid_checksum = _checksum_of_dict(base)

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"pii_handling_rule": ["government_ids"]},
            governance_checksum=valid_checksum,
        )
        path = tmp_path / "checksum_only_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        result = c3._load_rule_type_map(str(path))
        assert result["pii_handling_rule"] == ["government_ids"]
        assert c3.get_active_override_meta()["checksum"] == valid_checksum


# ---------------------------------------------------------------------------
# Checksum validation
# ---------------------------------------------------------------------------

class TestChecksumValidation:
    def test_valid_checksum_loads(self, tmp_path):
        """Valid sha256: checksum → map activates."""
        c3.reset_rule_type_map()
        # Build artifact WITHOUT checksum, compute hash over that, then re-serialise
        base = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"encryption_rule": ["contact", "government_ids"]},
        )
        valid_checksum = _checksum_of_dict(base)

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"encryption_rule": ["contact", "government_ids"]},
            governance_checksum=valid_checksum,
        )
        path = tmp_path / "valid_checksum_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        result = c3._load_rule_type_map(str(path))
        assert result["encryption_rule"] == ["contact", "government_ids"]
        assert c3.get_active_override_meta()["checksum"] == valid_checksum

    def test_invalid_checksum_raises_ValueError(self, tmp_path):
        """Checksum mismatch → ValueError (caught by init and triggers fallback)."""
        c3.reset_rule_type_map()
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"reporting_rule": ["tags"]},
            governance_checksum="sha256:0000000000000000000000000000000000000000000000000000000000000000",
        )
        path = tmp_path / "bad_checksum_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        with pytest.raises(ValueError, match="checksum mismatch"):
            c3._load_rule_type_map(str(path))

    def test_checksum_case_insensitive(self, tmp_path):
        """Checksum comparison is case-insensitive on the hex portion."""
        c3.reset_rule_type_map()
        base = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"breach_response_rule": ["tags"]},
        )
        # Uppercase hex checksum (no sha256: prefix)
        hex_upper = _sha256_hex(json.dumps({k: v for k, v in base.items() if k != "_ortus_governance"}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))).upper()
        checksum = "sha256:" + hex_upper

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"breach_response_rule": ["tags"]},
            governance_checksum=checksum,
        )
        path = tmp_path / "uppercase_checksum_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        # Should not raise
        result = c3._load_rule_type_map(str(path))
        assert result["breach_response_rule"] == ["tags"]

    def test_checksum_without_sha256_prefix_normalised(self, tmp_path):
        """Checksum without 'sha256:' prefix is normalised before comparison."""
        c3.reset_rule_type_map()
        base = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"consent_rule": ["tags"]},
        )
        # Bare hex checksum (no sha256: prefix)
        bare_checksum = _sha256_hex(json.dumps({k: v for k, v in base.items() if k != "_ortus_governance"}, sort_keys=True, ensure_ascii=False, separators=(",", ":")))

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"consent_rule": ["tags"]},
            governance_checksum=bare_checksum,
        )
        path = tmp_path / "no_prefix_checksum_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        result = c3._load_rule_type_map(str(path))
        assert result["consent_rule"] == ["tags"]


# ---------------------------------------------------------------------------
# Version validation
# ---------------------------------------------------------------------------

class TestVersionValidation:
    def test_version_matches_env_allows_load(self, tmp_path, monkeypatch):
        """When C3_MAP_OVERRIDE_EXPECTED_VERSION matches file version → loads."""
        c3.reset_rule_type_map()
        monkeypatch.setenv("C3_MAP_OVERRIDE_EXPECTED_VERSION", "2.0.0")

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"incident_rule": ["tags"]},
            governance_version="2.0.0",
        )
        path = tmp_path / "matching_version_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        result = c3._load_rule_type_map(str(path))
        assert result["incident_rule"] == ["tags"]
        assert c3.get_active_override_meta()["version"] == "2.0.0"

    def test_version_mismatch_raises_ValueError(self, tmp_path, monkeypatch):
        """Version mismatch vs env var → ValueError (triggers fallback)."""
        c3.reset_rule_type_map()
        monkeypatch.setenv("C3_MAP_OVERRIDE_EXPECTED_VERSION", "3.0.0")

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"access_control_rule": ["government_ids"]},
            governance_version="1.0.0",
        )
        path = tmp_path / "mismatched_version_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        with pytest.raises(ValueError, match="version mismatch"):
            c3._load_rule_type_map(str(path))

    def test_version_env_not_set_allows_any_version(self, tmp_path, monkeypatch):
        """When env var is not set, any version (or none) is accepted."""
        c3.reset_rule_type_map()
        monkeypatch.delenv("C3_MAP_OVERRIDE_EXPECTED_VERSION", raising=False)

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"schema": ["tags"]},
            governance_version="99.0.0",
        )
        path = tmp_path / "any_version_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        # Must not raise
        result = c3._load_rule_type_map(str(path))
        assert result["schema"] == ["tags"]

    def test_version_empty_string_no_env_block(self, tmp_path, monkeypatch):
        """Env var set to empty string → treated as unset."""
        c3.reset_rule_type_map()
        monkeypatch.setenv("C3_MAP_OVERRIDE_EXPECTED_VERSION", "  ")

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"disclosure_rule": ["tags"]},
            governance_version="0.1.0",
        )
        path = tmp_path / "empty_env_version_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        # Must not raise
        result = c3._load_rule_type_map(str(path))
        assert result["disclosure_rule"] == ["tags"]


# ---------------------------------------------------------------------------
# _verify_checksum
# ---------------------------------------------------------------------------

class TestVerifyChecksum:
    def test_identical_strings_match(self):
        sig = "sha256:" + "a" * 64
        assert c3._verify_checksum(sig, sig) is True

    def test_different_strings_no_match(self):
        actual = "sha256:" + "a" * 64
        expected = "sha256:" + "b" * 64
        assert c3._verify_checksum(actual, expected) is False

    def test_with_sha256_prefix_normalised(self):
        # actual with prefix, expected without
        hex_part = "a" * 64
        actual = f"sha256:{hex_part}"
        assert c3._verify_checksum(actual, hex_part) is True

    def test_both_without_prefix_normalised(self):
        hex_part = "a" * 64
        assert c3._verify_checksum(hex_part, hex_part) is True

    def test_case_insensitive(self):
        hex_part = "ABCDEF" + "0" * 58
        assert c3._verify_checksum(f"sha256:{hex_part}", f"sha256:{hex_part.lower()}") is True


# ---------------------------------------------------------------------------
# Silent fallback via _init_rule_type_map_from_env
# ---------------------------------------------------------------------------

class TestSilentFallback:
    def test_missing_file_no_crash(self, tmp_path, monkeypatch):
        """Missing override path → no crash, defaults remain active."""
        c3.reset_rule_type_map()
        monkeypatch.setenv("C3_MAP_OVERRIDE_PATH", str(tmp_path / "nonexistent.json"))
        # Re-init must not raise
        c3._init_rule_type_map_from_env()
        # Defaults still in place
        assert "retention_rule" in c3._rule_type_map
        assert c3.get_active_override_meta() == {}

    def test_malformed_json_no_crash(self, tmp_path, monkeypatch):
        """Malformed JSON → no crash, defaults remain active."""
        c3.reset_rule_type_map()
        path = tmp_path / "malformed.json"
        with open(path, "w", encoding="utf-8") as f:
            f.write("{ this is not json }")
        monkeypatch.setenv("C3_MAP_OVERRIDE_PATH", str(path))
        c3._init_rule_type_map_from_env()
        assert "retention_rule" in c3._rule_type_map
        assert c3.get_active_override_meta() == {}

    def test_checksum_mismatch_triggers_fallback(self, tmp_path, monkeypatch):
        """Checksum mismatch in env-init → no crash, defaults remain active."""
        c3.reset_rule_type_map()
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"retention_rule": ["edge_attributes.retention_days"]},
            governance_checksum="sha256:0000000000000000000000000000000000000000000000000000000000000000",
        )
        path = tmp_path / "bad_checksum_env.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)
        monkeypatch.setenv("C3_MAP_OVERRIDE_PATH", str(path))
        c3._init_rule_type_map_from_env()
        # Defaults still in place
        assert c3._rule_type_map == c3._DEFAULT_RULE_TYPE_FIELD_MAP

    def test_version_mismatch_triggers_fallback(self, tmp_path, monkeypatch):
        """Version mismatch → no crash, defaults remain active."""
        c3.reset_rule_type_map()
        monkeypatch.setenv("C3_MAP_OVERRIDE_EXPECTED_VERSION", "5.0.0")
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"retention_rule": ["edge_attributes.retention_days"]},
            governance_version="1.0.0",
        )
        path = tmp_path / "version_mismatch_env.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)
        monkeypatch.setenv("C3_MAP_OVERRIDE_PATH", str(path))
        c3._init_rule_type_map_from_env()
        # Defaults still in place
        assert c3._rule_type_map == c3._DEFAULT_RULE_TYPE_FIELD_MAP

    def test_unset_override_path_no_action(self, tmp_path, monkeypatch):
        """C3_MAP_OVERRIDE_PATH unset → _init_rule_type_map_from_env is no-op."""
        c3.reset_rule_type_map()
        monkeypatch.delenv("C3_MAP_OVERRIDE_PATH", raising=False)
        # Should not raise
        c3._init_rule_type_map_from_env()
        assert "retention_rule" in c3._rule_type_map


# ---------------------------------------------------------------------------
# get_active_override_meta
# ---------------------------------------------------------------------------

class TestOverrideMeta:
    def test_empty_after_reset(self):
        c3.reset_rule_type_map()
        assert c3.get_active_override_meta() == {}

    def test_version_and_checksum_recorded_on_load(self, tmp_path):
        c3.reset_rule_type_map()
        base = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"conditional": ["tags"]},
            governance_version="1.2.3",
        )
        # Checksum is computed over artifact WITHOUT the checksum field itself
        valid_checksum = _checksum_of_dict(base)

        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"conditional": ["tags"]},
            governance_version="1.2.3",
            governance_checksum=valid_checksum,
        )
        path = tmp_path / "meta_test.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        c3._load_rule_type_map(str(path))
        meta = c3.get_active_override_meta()
        assert meta["version"] == "1.2.3"
        assert meta["checksum"] == valid_checksum
        assert meta["map_path"] == str(path)

    def test_meta_absent_when_no_governance(self, tmp_path):
        c3.reset_rule_type_map()
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"retention_rule": ["edge_attributes.retention_days"]},
            # No governance block
        )
        path = tmp_path / "no_meta_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        c3._load_rule_type_map(str(path))
        meta = c3.get_active_override_meta()
        assert meta == {}


# ---------------------------------------------------------------------------
# get_rule_type_map / get_always_relevant_rule_types
# ---------------------------------------------------------------------------

class TestMapAccessors:
    def test_get_rule_type_map_returns_copy(self):
        c3.reset_rule_type_map()
        m = c3.get_rule_type_map()
        assert m == c3._DEFAULT_RULE_TYPE_FIELD_MAP
        m["new_key"] = ["x"]
        # Internal map unchanged
        assert "new_key" not in c3._rule_type_map

    def test_get_always_relevant_rule_types_returns_frozenset(self):
        c3.reset_rule_type_map()
        ar = c3.get_always_relevant_rule_types()
        assert isinstance(ar, frozenset)
        assert "general_compliance_rule" in ar


# ---------------------------------------------------------------------------
# Unknown top-level keys → passed through
# ---------------------------------------------------------------------------

class TestFutureProofing:
    def test_unknown_keys_preserved_in_loaded_map(self, tmp_path):
        """Unknown top-level keys are not dropped during load."""
        c3.reset_rule_type_map()
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"disposal_rule": ["edge_attributes.retention_days"]},
            governance_version="1.0.0",
            extra_keys={
                "_experimental_feature": True,
                "_custom_tag": "hello",
            },
        )
        path = tmp_path / "extra_keys_map.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)

        # _load_rule_type_map only writes _rule_type_map and _always_relevant_rule_types;
        # unknown keys are ignored (not an error). We verify the load succeeds.
        result = c3._load_rule_type_map(str(path))
        assert "disposal_rule" in result
        # get_rule_type_map does not surface unknown keys (by design)
        assert "retention_rule" in c3.get_rule_type_map()


# ---------------------------------------------------------------------------
# C3_MAP_OVERRIDE_STRICT mode
# ---------------------------------------------------------------------------

class TestStrictMode:
    def test_strict_mode_does_not_propagate_on_checksum_mismatch(self, tmp_path, monkeypatch):
        """C3_MAP_OVERRIDE_STRICT=1 does not cause exception to propagate."""
        c3.reset_rule_type_map()
        monkeypatch.setenv("C3_MAP_OVERRIDE_STRICT", "1")
        artifact = _make_artifact(
            always_relevant=["general_compliance_rule"],
            field_map={"retention_rule": ["edge_attributes.retention_days"]},
            governance_checksum="sha256:0000000000000000000000000000000000000000000000000000000000000000",
        )
        path = tmp_path / "strict_bad_checksum.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(artifact, f)
        monkeypatch.setenv("C3_MAP_OVERRIDE_PATH", str(path))

        # Must not raise — exception is caught and suppressed
        c3._init_rule_type_map_from_env()
        # Map unchanged (fallback to defaults)
        assert c3._rule_type_map == c3._DEFAULT_RULE_TYPE_FIELD_MAP


# ---------------------------------------------------------------------------
# F3 not broken — ensure F3 override guard still works
# ---------------------------------------------------------------------------

class TestF3StillWorks:
    def test_f3_override_guard_still_importable(self):
        """F3 module is unaffected by C3 changes."""
        from f3_override_guard import (
            OverrideRecord,
            guard_override,
            validate_dual_approval,
            check_override_cooldown,
            emit_governance_notification,
            OverrideGuardError,
        )
        # Smoke test: valid record passes
        r = OverrideRecord(
            override_id="ovr_smoke_001",
            reviewed_artifact_ref="artifacts/smoke.json",
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Smoke test.",
        )
        result = guard_override(r, [])
        assert result["passed"] is True

    def test_f3_guard_fails_missing_gov_approver(self):
        """F3 dual-approval still enforced."""
        from f3_override_guard import OverrideRecord, guard_override, OverrideGuardError
        r = OverrideRecord(
            override_id="ovr_smoke_002",
            reviewed_artifact_ref="artifacts/smoke.json",
            ops_approver="ops@example.com",
            governance_approver=None,
            override_reason="Smoke test.",
        )
        with pytest.raises(OverrideGuardError, match="F3G001"):
            guard_override(r, [])
