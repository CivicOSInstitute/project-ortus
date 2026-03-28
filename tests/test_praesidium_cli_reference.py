"""
Tests for praesidium_cli reference block schema and validator.

Covers:
    - Valid reference blocks pass validation
    - Required field presence (review_id, digest, audit_artifact_digest,
      verdict, audit_artifact_path, emitted_at)
    - Field type and format validation (digest length/format, verdict enum,
      timestamp ISO-8601, reason_codes array+pattern)
    - Stable key ordering assertion
    - Backward-compatible optional fields (reason_codes absent or [],
      trace_artifact_path absent or null)
    - Forward-compatibility: allow_extra=True tolerates unknown fields
    - Digest format: must be 64 lowercase hex chars (SHA-256)

Run with:  pytest tests/test_praesidium_cli_reference.py -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
SCHEMA_PATH = REPO_ROOT / "schemas" / "praesidium_cli_reference.schema.json"

sys.path.insert(0, str(SRC_ROOT))
from praesidium_cli.reference_validator import (
    SCHEMA_VERSION,
    REFERENCE_KEY_ORDER,
    ValidationError,
    assert_stable_ordering,
    validate_cli_reference,
    validate_cli_reference_full,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def minimal_ref():
    """Minimal valid reference block with only required fields.

    Keys are in sorted (stable contract) order, matching the output of
    json.dumps(ref, sort_keys=True). The source-order here happens to
    be alphabetically sorted for the minimal (no optional fields) case.
    """
    raw = {
        "audit_artifact_digest": "b" * 64,
        "audit_artifact_path": "/tmp/audit/praesidium_audit_trace.json",
        "digest": "a" * 64,
        "emitted_at": "2026-03-28T12:00:00Z",
        "review_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "verdict": "accept",
    }
    return json.loads(json.dumps(raw, sort_keys=True))


@pytest.fixture
def full_ref():
    """Full valid reference block including all optional fields.

    Keys are in sorted (stable contract) order, matching the output of
    json.dumps(ref, sort_keys=True). Optional fields are present.
    """
    raw = {
        "audit_artifact_digest": "b" * 64,
        "audit_artifact_path": "/tmp/audit/praesidium_audit_trace.json",
        "digest": "a" * 64,
        "emitted_at": "2026-03-28T12:00:00Z",
        "reason_codes": ["SCH001", "DRK001"],
        "review_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "summary_artifact_path": "/tmp/audit/praesidium_summary.json",
        "summary_audit_trace_digest": "c" * 64,
        "summary_run_id": "deadbeef",
        "trace_artifact_path": "/tmp/audit/praesidium_trace.json",
        "verdict": "accept",
    }
    return json.loads(json.dumps(raw, sort_keys=True))


# ---------------------------------------------------------------------------
# Schema file
# ---------------------------------------------------------------------------

class TestSchemaFile:
    def test_schema_exists(self):
        assert SCHEMA_PATH.exists(), f"Schema not found at {SCHEMA_PATH}"

    def test_schema_is_valid_json(self):
        with open(SCHEMA_PATH) as f:
            data = json.load(f)
        assert data["$schema"].startswith("https://json-schema.org")
        assert data["title"] == "PRAESIDIUM CLI Reference Block"
        assert data["version"] == SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Field presence — required fields
# ---------------------------------------------------------------------------

class TestRequiredFields:
    @pytest.mark.parametrize("field", [
        "review_id", "digest", "audit_artifact_digest",
        "verdict", "audit_artifact_path", "emitted_at",
    ])
    def test_missing_required_field_raises(self, field, minimal_ref):
        del minimal_ref[field]
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert field in str(exc_info.value)
        assert "missing required" in str(exc_info.value)

    def test_all_required_fields_present_no_error(self, minimal_ref):
        # Should not raise.
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True


# ---------------------------------------------------------------------------
# Field types and formats
# ---------------------------------------------------------------------------

class TestDigestField:
    def test_digest_wrong_length_raises(self, minimal_ref):
        minimal_ref["digest"] = "a" * 63
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "digest" in str(exc_info.value) and "64" in str(exc_info.value)

    def test_digest_uppercase_hex_raises(self, minimal_ref):
        minimal_ref["digest"] = "A" * 64
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "hex" in str(exc_info.value).lower()

    def test_digest_non_hex_raises(self, minimal_ref):
        minimal_ref["digest"] = "g" * 64  # 'g' is not hex
        with pytest.raises(ValidationError):
            validate_cli_reference(minimal_ref)

    def test_digest_non_string_raises(self, minimal_ref):
        minimal_ref["digest"] = 1234567890123456789012345678901234567890123456789012345678901234
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "must be a string" in str(exc_info.value)


class TestAuditArtifactDigestField:
    def test_audit_artifact_digest_wrong_length_raises(self, minimal_ref):
        minimal_ref["audit_artifact_digest"] = "b" * 63
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "audit_artifact_digest" in str(exc_info.value)

    def test_audit_artifact_digest_non_hex_raises(self, minimal_ref):
        minimal_ref["audit_artifact_digest"] = "z" * 64
        with pytest.raises(ValidationError):
            validate_cli_reference(minimal_ref)


class TestVerdictField:
    @pytest.mark.parametrize("verdict", ["accept", "reject", "needs_review"])
    def test_valid_verdicts(self, minimal_ref, verdict):
        minimal_ref["verdict"] = verdict
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_invalid_verdict_raises(self, minimal_ref):
        minimal_ref["verdict"] = "maybe"
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "verdict" in str(exc_info.value)
        # Error message uses repr(value), so enum values appear with quotes.
        assert "'accept'" in str(exc_info.value)
        assert "'reject'" in str(exc_info.value)
        assert "'needs_review'" in str(exc_info.value)

    def test_verdict_non_string_raises(self, minimal_ref):
        minimal_ref["verdict"] = None
        with pytest.raises(ValidationError):
            validate_cli_reference(minimal_ref)


class TestReasonCodesField:
    def test_reason_codes_valid_array(self, minimal_ref):
        minimal_ref["reason_codes"] = ["SCH001", "DRK005"]
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_reason_codes_empty_array_is_valid(self, minimal_ref):
        minimal_ref["reason_codes"] = []
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_reason_codes_non_array_raises(self, minimal_ref):
        minimal_ref["reason_codes"] = "SCH001"
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "reason_codes" in str(exc_info.value) and "array" in str(exc_info.value)

    def test_reason_code_invalid_pattern_raises(self, minimal_ref):
        minimal_ref["reason_codes"] = ["lowercase", "X1", "A*"]
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "reason_codes" in str(exc_info.value)

    def test_reason_codes_non_string_item_raises(self, minimal_ref):
        minimal_ref["reason_codes"] = ["SCH001", 42]
        with pytest.raises(ValidationError):
            validate_cli_reference(minimal_ref)


class TestTraceArtifactPathField:
    def test_trace_artifact_path_null_is_valid(self, minimal_ref):
        minimal_ref["trace_artifact_path"] = None
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_trace_artifact_path_string_is_valid(self, minimal_ref):
        minimal_ref["trace_artifact_path"] = "/tmp/trace.json"
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_trace_artifact_path_non_string_non_null_raises(self, minimal_ref):
        minimal_ref["trace_artifact_path"] = 42
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "trace_artifact_path" in str(exc_info.value)

    def test_trace_artifact_path_absent_is_valid(self, minimal_ref):
        # backward-compatible: trace_artifact_path may be absent entirely.
        assert "trace_artifact_path" not in minimal_ref
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True


class TestTimestampField:
    def test_valid_iso_timestamp(self, minimal_ref):
        minimal_ref["emitted_at"] = "2026-03-28T12:00:00Z"
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_valid_iso_timestamp_with_offset(self, minimal_ref):
        minimal_ref["emitted_at"] = "2026-03-28T12:00:00+00:00"
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_invalid_timestamp_raises(self, minimal_ref):
        minimal_ref["emitted_at"] = "not-a-timestamp"
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(minimal_ref)
        assert "emitted_at" in str(exc_info.value)


class TestReviewIdField:
    def test_review_id_non_empty_string_valid(self, minimal_ref):
        minimal_ref["review_id"] = "rev_test_001"
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_review_id_empty_string_raises(self, minimal_ref):
        minimal_ref["review_id"] = ""
        with pytest.raises(ValidationError):
            validate_cli_reference(minimal_ref)


# ---------------------------------------------------------------------------
# Backward-compatible optional fields
# ---------------------------------------------------------------------------

class TestBackwardCompatibility:
    def test_reason_codes_absent_is_valid(self, minimal_ref):
        """reason_codes may be absent entirely (backward-compatible optional field)."""
        assert "reason_codes" not in minimal_ref
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_reason_codes_null_is_valid(self, minimal_ref):
        """reason_codes may be null (backward-compatible optional field)."""
        minimal_ref["reason_codes"] = None
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_trace_artifact_path_absent_is_valid(self, minimal_ref):
        """trace_artifact_path may be absent entirely (backward-compatible optional field)."""
        assert "trace_artifact_path" not in minimal_ref
        result = validate_cli_reference(minimal_ref)
        assert result["valid"] is True

    def test_full_ref_including_optional_fields_valid(self, full_ref):
        """Reference with all optional fields present is valid."""
        result = validate_cli_reference(full_ref)
        assert result["valid"] is True

    def test_audit_artifact_path_empty_string_raises(self, minimal_ref):
        minimal_ref["audit_artifact_path"] = ""
        with pytest.raises(ValidationError):
            validate_cli_reference(minimal_ref)


# ---------------------------------------------------------------------------
# Stable key ordering
# ---------------------------------------------------------------------------

class TestStableOrdering:
    def test_correct_order_passes(self, full_ref):
        assert_stable_ordering(full_ref)  # should not raise

    def test_swapped_keys_raises(self, full_ref):
        keys = list(full_ref.keys())
        # Swap the first two.
        keys[0], keys[1] = keys[1], keys[0]
        reordered = {k: full_ref[k] for k in keys}
        with pytest.raises(ValidationError) as exc_info:
            assert_stable_ordering(reordered)
        assert "ordering" in str(exc_info.value).lower()

    def test_extra_key_raises(self, full_ref):
        full_ref["unknown_field"] = "ignored"
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(full_ref)
        assert "unknown_field" in str(exc_info.value)

    def test_minimal_ref_correct_order(self, minimal_ref):
        # Only required keys — should already be in correct order.
        assert_stable_ordering(minimal_ref)

    def test_full_validation_includes_ordering(self, full_ref):
        result = validate_cli_reference_full(full_ref)
        assert result["valid"] is True

    def test_reordering_fails_full_validation(self, full_ref):
        keys = list(full_ref.keys())
        keys[0], keys[1] = keys[1], keys[0]
        reordered = {k: full_ref[k] for k in keys}
        with pytest.raises(ValidationError):
            validate_cli_reference_full(reordered)


# ---------------------------------------------------------------------------
# Forward compatibility
# ---------------------------------------------------------------------------

class TestForwardCompatibility:
    def test_allow_extra_passes_with_unknown_fields(self, minimal_ref):
        ref = dict(minimal_ref)
        ref["unknown_field"] = "some value"
        ref["another_extra"] = 42
        # Should not raise when allow_extra=True.
        result = validate_cli_reference(minimal_ref, allow_extra=True)
        assert result["valid"] is True

    def test_extra_fields_raise_by_default(self, minimal_ref):
        ref = dict(minimal_ref)
        ref["future_field"] = "v1"
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference(ref)
        assert "future_field" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Version constant
# ---------------------------------------------------------------------------

class TestSchemaVersion:
    def test_schema_version_matches(self):
        assert SCHEMA_VERSION == "1.0.0"


# ---------------------------------------------------------------------------
# CLI integration — full end-to-end run
# ---------------------------------------------------------------------------

def run_cli(argv: list[str], cwd: Path | None = None):
    import os
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_ROOT)
    proc = subprocess.run(
        [sys.executable, str(SRC_ROOT / "__main__.py"), *argv],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def test_cli_emits_reference_block(tmp_path):
    """praesidium_cli emits a # REFERENCE block after the human summary."""
    artifact = tmp_path / "artifact.json"
    artifact.write_text(json.dumps({
        "day": 1,
        "name": "test-artifact",
        "phase": "test",
        "status": "complete",
        "owner": "test-team",
        "created_at": "2026-01-01T00:00:00Z",
    }))

    rc, stdout, stderr = run_cli([
        "--artifact", str(artifact),
        "--output", str(tmp_path),
    ], cwd=tmp_path)

    assert rc == 0, f"CLI exited non-zero: {rc}\nstderr: {stderr}"
    assert "# REFERENCE — machine-readable" in stdout

    # Extract JSON block after the prefix.
    marker = "# REFERENCE — machine-readable"
    idx = stdout.index(marker) + len(marker)
    ref_text = stdout[idx:].strip()
    ref = json.loads(ref_text)

    # Validate the emitted reference.
    result = validate_cli_reference_full(ref)
    assert result["valid"] is True

    # Spot-check required fields are populated.
    assert ref["review_id"]
    assert len(ref["digest"]) == 64
    assert len(ref["audit_artifact_digest"]) == 64
    assert ref["verdict"] in ("accept", "reject", "needs_review")
    assert ref["audit_artifact_path"]
    assert ref["emitted_at"]


def test_cli_reference_parsing_no_import_error():
    """reference_validator is importable and self-consistent."""
    from praesidium_cli.reference_validator import (
        validate_cli_reference,
        validate_cli_reference_full,
        assert_stable_ordering,
        SCHEMA_VERSION,
        REFERENCE_KEY_ORDER,
    )
    assert SCHEMA_VERSION == "1.0.0"
    assert len(REFERENCE_KEY_ORDER) == 8
    assert REFERENCE_KEY_ORDER[0] == "audit_artifact_digest"
    assert REFERENCE_KEY_ORDER[-1] == "verdict"


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_non_dict_input_raises(self):
        with pytest.raises(ValidationError) as exc_info:
            validate_cli_reference("not a dict")
        assert "JSON object" in str(exc_info.value)

    def test_list_input_raises(self):
        with pytest.raises(ValidationError):
            validate_cli_reference([1, 2, 3])

    def test_none_input_raises(self):
        with pytest.raises(ValidationError):
            validate_cli_reference(None)
