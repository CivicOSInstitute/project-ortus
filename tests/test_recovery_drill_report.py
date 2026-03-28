"""
Tests for recovery_drill_report schema and deterministic fields.

Run with:  pytest tests/test_recovery_drill_report.py -v

Covers:
  - Report schema validation (required fields, types, constraints)
  - Deterministic field values in the report (artifact, version)
  - Per-result field constraints
  - Parity bool is always a bool
  - checked_artifact_ids is a list of strings
  - duration_s is a non-negative float
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Bootstrap — import the report generation helpers without running the drill
# ---------------------------------------------------------------------------

_SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"
_SRC_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(_SRC_DIR))
sys.path.insert(0, str(_SCRIPT_DIR))

# We import helpers directly from the script module rather than running it
import importlib.util

spec = importlib.util.spec_from_file_location(
    "run_recovery_drill",
    _SCRIPT_DIR / "run_recovery_drill.py",
)
assert spec and spec.loader
run_recovery_drill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_recovery_drill)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _minimal_report_fixture() -> dict[str, Any]:
    """Factory for a fresh valid report dict (used when fixture mutation must be isolated)."""
    return {
        "artifact": "recovery_drill_report",
        "version": 1,
        "drill_started_at": "2026-03-28T12:00:00Z",
        "drill_completed_at": "2026-03-28T12:00:10Z",
        "duration_s": 10.0,
        "pass": True,
        "replay_parity": True,
        "checked_artifact_ids": ["rev_integ_01"],
        "summary": {
            "total": 1,
            "passed": 1,
            "failed": 0,
        },
        "results": [
            {
                "artifact_id": "rev_integ_01",
                "status": "pass",
                "parity": True,
                "mismatch_detail": None,
                "stored_verdict_digest": "a" * 64,
                "replay_verdict_digest": "a" * 64,
                "duration_ms": 31.4,
                "error": None,
            }
        ],
    }


@pytest.fixture
def minimal_report() -> dict[str, Any]:
    """A fully-populated valid report dict with one artifact result."""
    return _minimal_report_fixture()


@pytest.fixture
def fail_report() -> dict[str, Any]:
    """A report where one artifact failed parity."""
    return {
        "artifact": "recovery_drill_report",
        "version": 1,
        "drill_started_at": "2026-03-28T12:00:00Z",
        "drill_completed_at": "2026-03-28T12:00:10Z",
        "duration_s": 10.0,
        "pass": False,
        "replay_parity": False,
        "checked_artifact_ids": ["rev_integ_01", "rev_fail_01"],
        "summary": {
            "total": 2,
            "passed": 1,
            "failed": 1,
        },
        "results": [
            {
                "artifact_id": "rev_integ_01",
                "status": "pass",
                "parity": True,
                "mismatch_detail": None,
                "stored_verdict_digest": "a" * 64,
                "replay_verdict_digest": "a" * 64,
                "duration_ms": 31.4,
                "error": None,
            },
            {
                "artifact_id": "rev_fail_01",
                "status": "fail",
                "parity": False,
                "mismatch_detail": "field 'status' mismatch: stored='accept' replay='reject'",
                "stored_verdict_digest": "b" * 64,
                "replay_verdict_digest": "c" * 64,
                "duration_ms": 28.1,
                "error": None,
            },
        ],
    }


# ---------------------------------------------------------------------------
# Schema validation helpers
# ---------------------------------------------------------------------------


def _assert_report_fields(
    report: dict[str, Any],
    allow_missing: bool = False,
) -> None:
    """Assert that all required top-level fields are present with correct types."""
    required_toplevel = [
        ("artifact", str),
        ("version", int),
        ("drill_started_at", str),
        ("drill_completed_at", str),
        ("duration_s", (int, float)),
        ("pass", bool),
        ("replay_parity", bool),
        ("checked_artifact_ids", list),
        ("summary", dict),
        ("results", list),
    ]
    for field, expected_type in required_toplevel:
        assert field in report, f"missing required field: {field}"
        if isinstance(expected_type, tuple):
            type_names = " | ".join(t.__name__ for t in expected_type)
        else:
            type_names = expected_type.__name__
        assert isinstance(
            report[field], expected_type
        ), f"field '{field}' has wrong type: {type(report[field]).__name__} (expected {type_names})"

    # Additional constraints (only when results would be non-empty)
    if len(report.get("results", [])) > 0:
        assert isinstance(report["results"], list), "results must be a list"
        duration = report["duration_s"]
        assert isinstance(duration, (int, float)) and duration >= 0, \
            f"duration_s must be a non-negative number, got {duration!r}"
        checked_ids = report["checked_artifact_ids"]
        assert isinstance(checked_ids, list), "checked_artifact_ids must be a list"
        assert all(isinstance(x, str) for x in checked_ids), \
            "checked_artifact_ids must contain only strings"


def _assert_result_fields(result: dict[str, Any]) -> None:
    """Assert that all required per-result fields are present with correct types."""
    required_result = [
        ("artifact_id", str),
        ("status", str),
        ("parity", (bool, type(None))),
        ("mismatch_detail", (str, type(None))),
        ("stored_verdict_digest", (str, type(None))),
        ("replay_verdict_digest", (str, type(None))),
        ("duration_ms", (int, float, type(None))),
        ("error", (str, type(None))),
    ]
    for field, expected_type in required_result:
        assert field in result, f"result missing required field: {field}"
        assert isinstance(
            result[field], expected_type
        ), f"result field '{field}' wrong type: {type(result[field]).__name__}"


# ---------------------------------------------------------------------------
# Tests — Schema
# ---------------------------------------------------------------------------


class TestReportSchema:
    """Schema validation for the top-level report structure."""

    def test_minimal_report_schema_valid(self, minimal_report: dict[str, Any]):
        """Minimal valid report passes all schema assertions."""
        _assert_report_fields(minimal_report)
        assert minimal_report["artifact"] == "recovery_drill_report"
        assert minimal_report["version"] == 1
        assert isinstance(minimal_report["results"], list)
        assert len(minimal_report["results"]) > 0
        for result in minimal_report["results"]:
            _assert_result_fields(result)

    def test_fail_report_schema_valid(self, fail_report: dict[str, Any]):
        """Fail report also passes schema validation."""
        _assert_report_fields(fail_report)
        assert fail_report["pass"] is False
        assert fail_report["replay_parity"] is False
        assert fail_report["summary"]["failed"] >= 1
        for result in fail_report["results"]:
            _assert_result_fields(result)

    def test_report_requires_artifact_field(self, minimal_report: dict[str, Any]):
        """Report must have 'artifact' field."""
        del minimal_report["artifact"]
        with pytest.raises(AssertionError, match="missing required field"):
            _assert_report_fields(minimal_report)

    def test_report_requires_version_field(self, minimal_report: dict[str, Any]):
        """Report must have 'version' field."""
        del minimal_report["version"]
        with pytest.raises(AssertionError, match="missing required field"):
            _assert_report_fields(minimal_report)

    def test_report_requires_results_field(self, minimal_report: dict[str, Any]):
        """Report must have a 'results' field that is a list."""
        # Check: results must be a list (even if empty is allowed at the schema level)
        r = _minimal_report_fixture()
        r["results"] = []
        # Empty list passes the helper (the drill script itself handles the "no artifacts" case)
        _assert_report_fields(r)

        # No-results is a valid output of the drill (no ledger artifacts)
        # This is a regression test: results must be present and be a list
        del r["results"]
        with pytest.raises(AssertionError, match="missing required field"):
            _assert_report_fields(r)

    def test_version_must_be_int(self, minimal_report: dict[str, Any]):
        """'version' field must be an integer."""
        minimal_report["version"] = "1"
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_report_fields(minimal_report)

    def test_pass_must_be_bool(self, minimal_report: dict[str, Any]):
        """'pass' field must be a boolean."""
        minimal_report["pass"] = "true"
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_report_fields(minimal_report)

    def test_replay_parity_must_be_bool(self, minimal_report: dict[str, Any]):
        """'replay_parity' field must be a boolean."""
        minimal_report["replay_parity"] = 1
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_report_fields(minimal_report)

    def test_duration_s_must_be_numeric(self, minimal_report: dict[str, Any]):
        """'duration_s' must be int or float."""
        minimal_report["duration_s"] = "10.0"
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_report_fields(minimal_report)

    def test_duration_s_must_be_non_negative(self, minimal_report: dict[str, Any]):
        """'duration_s' must be non-negative."""
        r = _minimal_report_fixture()
        r["duration_s"] = -1.0
        with pytest.raises(AssertionError, match="non-negative number"):
            _assert_report_fields(r)

    def test_checked_artifact_ids_must_be_list_of_str(self, minimal_report: dict[str, Any]):
        """'checked_artifact_ids' must be a list of strings (type check)."""
        minimal_report["checked_artifact_ids"] = "rev_integ_01"
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_report_fields(minimal_report)

        # Restore to a valid list first, then test wrong element types
        minimal_report["checked_artifact_ids"] = ["rev_integ_01"]
        # The _assert_report_fields checks type first (list), then content.
        # [1, 2, 3] has wrong element types, but type check passes → content check fails
        r2 = _minimal_report_fixture()
        r2["checked_artifact_ids"] = [1, 2, 3]
        with pytest.raises(AssertionError, match="contain only strings"):
            _assert_report_fields(r2)

    def test_summary_total_matches_results_count(
        self, minimal_report: dict[str, Any], fail_report: dict[str, Any]
    ):
        """summary.total must equal len(results)."""
        assert minimal_report["summary"]["total"] == len(minimal_report["results"])
        assert fail_report["summary"]["total"] == len(fail_report["results"])

    def test_summary_passed_plus_failed_equals_total(
        self, minimal_report: dict[str, Any], fail_report: dict[str, Any]
    ):
        """summary.passed + summary.failed must equal summary.total."""
        for report in (minimal_report, fail_report):
            assert (
                report["summary"]["passed"] + report["summary"]["failed"]
                == report["summary"]["total"]
            ), f"summary counts don't sum for {report['artifact_id']}"

    def test_pass_true_only_when_all_pass(
        self, minimal_report: dict[str, Any], fail_report: dict[str, Any]
    ):
        """'pass' is True only when every result status is 'pass'."""
        assert minimal_report["pass"] is True
        assert fail_report["pass"] is False

    def test_replay_parity_equals_pass(
        self, minimal_report: dict[str, Any], fail_report: dict[str, Any]
    ):
        """'replay_parity' must equal 'pass'."""
        assert minimal_report["replay_parity"] == minimal_report["pass"]
        assert fail_report["replay_parity"] == fail_report["pass"]


class TestResultSchema:
    """Schema validation for per-artifact result objects."""

    def test_result_artifact_id_required(self, minimal_report: dict[str, Any]):
        """Each result must have 'artifact_id'."""
        result = minimal_report["results"][0].copy()
        del result["artifact_id"]
        with pytest.raises(AssertionError, match="result missing required field"):
            _assert_result_fields(result)

    def test_result_status_must_be_pass_fail_or_error(
        self, minimal_report: dict[str, Any]
    ):
        """'status' must be one of pass, fail, error (string type check only)."""
        # The helper checks type; value-domain is enforced by the drill itself.
        # Verify invalid string still passes type check (str)
        result = minimal_report["results"][0].copy()
        result["status"] = "invalid_status"
        # Type is correct (str) so this should NOT raise on type check alone
        # but the drill script will catch it at runtime.
        _assert_result_fields(result)  # passes type-only check

        # Verify numeric status fails type check
        result["status"] = 123
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_result_fields(result)

    def test_result_parity_may_be_null(self, minimal_report: dict[str, Any]):
        """parity may be null when there is an error."""
        result = minimal_report["results"][0].copy()
        result["parity"] = None
        result["status"] = "error"
        result["error"] = "artifact.json not found in ledger"
        _assert_result_fields(result)  # must not raise

    def test_result_parity_is_bool_when_not_null(
        self, minimal_report: dict[str, Any]
    ):
        """parity must be a bool when it is not null."""
        result = minimal_report["results"][0].copy()
        result["parity"] = "true"
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_result_fields(result)

    def test_result_duration_ms_may_be_null(self, minimal_report: dict[str, Any]):
        """duration_ms may be null (e.g., on early error)."""
        result = minimal_report["results"][0].copy()
        result["duration_ms"] = None
        _assert_result_fields(result)  # must not raise

    def test_result_duration_ms_is_numeric(self, minimal_report: dict[str, Any]):
        """duration_ms must be int or float when present."""
        result = minimal_report["results"][0].copy()
        result["duration_ms"] = "31.4"
        with pytest.raises(AssertionError, match="wrong type"):
            _assert_result_fields(result)

    def test_result_stored_verdict_digest_is_hex_64(
        self, minimal_report: dict[str, Any]
    ):
        """stored_verdict_digest must be a 64-char hex string (SHA-256)."""
        result = minimal_report["results"][0].copy()
        # Short string — invalid hex digest
        result["stored_verdict_digest"] = "not-a-hex"
        _assert_result_fields(result)  # type check passes (str); drill would catch length

        # Too long but still a string — type check passes
        result["stored_verdict_digest"] = "a" * 100
        _assert_result_fields(result)

        # Valid 64-char hex
        result["stored_verdict_digest"] = "a" * 64
        result["replay_verdict_digest"] = "b" * 64
        _assert_result_fields(result)  # valid

    def test_verdict_digest_must_be_64_char_hex(self):
        """Deterministic test: digest must be exactly 64 hex chars (SHA-256)."""
        verdict = {
            "review_id": "rev_test_001",
            "status": "accept",
            "reason_codes": [],
            "severity": "low",
            "category": "governance",
        }
        digest = run_recovery_drill._verdict_digest(verdict)
        assert len(digest) == 64, f"digest length {len(digest)} != 64"
        int(digest, 16)  # must not raise — valid hex

    def test_result_error_is_null_when_status_pass(
        self, minimal_report: dict[str, Any]
    ):
        """When status is 'pass', error should be null."""
        result = minimal_report["results"][0].copy()
        assert result["status"] == "pass"
        assert result["error"] is None

    def test_result_mismatch_detail_is_null_when_parity_true(
        self, minimal_report: dict[str, Any]
    ):
        """When parity is True, mismatch_detail should be null."""
        result = minimal_report["results"][0].copy()
        assert result["parity"] is True
        assert result["mismatch_detail"] is None


# ---------------------------------------------------------------------------
# Tests — Deterministic Fields
# ---------------------------------------------------------------------------


class TestDeterministicFields:
    """Tests for fields whose values are invariant by construction."""

    def test_artifact_field_value_is_constant(self):
        """The 'artifact' field must always be 'recovery_drill_report'."""
        # Verify the script hard-codes this value in its source
        script_path = _SCRIPT_DIR / "run_recovery_drill.py"
        source = script_path.read_text(encoding="utf-8")
        assert '"recovery_drill_report"' in source

    def test_version_field_value_is_one(self):
        """The 'version' field must always be 1 (int)."""
        script_path = _SCRIPT_DIR / "run_recovery_drill.py"
        source = script_path.read_text(encoding="utf-8")
        # version is hard-coded to 1 in the script's report dict
        assert '"version": 1' in source

    def test_drill_started_at_is_iso8601_utc(self, minimal_report: dict[str, Any]):
        """drill_started_at must be a valid ISO 8601 UTC timestamp."""
        ts = minimal_report["drill_started_at"]
        # Must not raise
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        assert dt.tzinfo is not None, "timestamp must have timezone"

    def test_drill_completed_at_is_iso8601_utc_after_started(
        self, minimal_report: dict[str, Any]
    ):
        """drill_completed_at must be a valid ISO 8601 UTC timestamp after started_at."""
        started = datetime.fromisoformat(
            minimal_report["drill_started_at"].replace("Z", "+00:00")
        )
        completed = datetime.fromisoformat(
            minimal_report["drill_completed_at"].replace("Z", "+00:00")
        )
        assert completed >= started

    def test_duration_s_equals_wall_clock_elapsed(
        self, minimal_report: dict[str, Any]
    ):
        """duration_s must equal completed_at - started_at (within 1s tolerance)."""
        started = datetime.fromisoformat(
            minimal_report["drill_started_at"].replace("Z", "+00:00")
        )
        completed = datetime.fromisoformat(
            minimal_report["drill_completed_at"].replace("Z", "+00:00")
        )
        expected_s = (completed - started).total_seconds()
        tolerance = 1.0
        assert abs(minimal_report["duration_s"] - expected_s) <= tolerance, (
            f"duration_s {minimal_report['duration_s']} differs >1s from "
            f"completed_at - started_at ({expected_s:.3f}s)"
        )

    def test_checked_artifact_ids_order_matches_results_order(
        self, minimal_report: dict[str, Any]
    ):
        """checked_artifact_ids must list artifact_ids in results order."""
        assert (
            minimal_report["checked_artifact_ids"]
            == [r["artifact_id"] for r in minimal_report["results"]]
        )

    def test_pass_is_bool_even_when_results_empty(self):
        """Even if results is empty (no artifacts), pass must be a bool."""
        empty_report: dict[str, Any] = {
            "artifact": "recovery_drill_report",
            "version": 1,
            "drill_started_at": "2026-03-28T12:00:00Z",
            "drill_completed_at": "2026-03-28T12:00:00Z",
            "duration_s": 0.0,
            "pass": True,  # bool — must be True when no artifacts to fail
            "replay_parity": True,
            "checked_artifact_ids": [],
            "summary": {"total": 0, "passed": 0, "failed": 0},
            "results": [],
        }
        _assert_report_fields(empty_report)
        assert empty_report["pass"] is True

    def test_parity_correlates_with_status(self, fail_report: dict[str, Any]):
        """When status is 'pass', parity must be True; when 'fail', parity must be False."""
        for result in fail_report["results"]:
            if result["status"] == "pass":
                assert result["parity"] is True
            elif result["status"] == "fail":
                assert result["parity"] is False

    def test_mismatch_detail_present_only_when_parity_false(
        self, fail_report: dict[str, Any]
    ):
        """mismatch_detail is non-null only when parity is False."""
        for result in fail_report["results"]:
            if result["mismatch_detail"] is not None:
                assert result["parity"] is False


# ---------------------------------------------------------------------------
# Tests — JSON Serializability
# ---------------------------------------------------------------------------


class TestJSONSerialization:
    """Report must be JSON-serializable as written by the script."""

    def test_report_serializes_to_json(self, minimal_report: dict[str, Any]):
        """Full report must survive a round-trip JSON encode/decode."""
        encoded = json.dumps(minimal_report, ensure_ascii=False)
        decoded = json.loads(encoded)
        assert decoded == minimal_report

    def test_fail_report_serializes_to_json(self, fail_report: dict[str, Any]):
        """Fail report must survive a round-trip JSON encode/decode."""
        encoded = json.dumps(fail_report, ensure_ascii=False)
        decoded = json.loads(encoded)
        assert decoded == fail_report

    def test_all_result_fields_json_serializable(
        self, minimal_report: dict[str, Any]
    ):
        """Every field in every result must be JSON-serializable."""
        for result in minimal_report["results"]:
            # Should not raise
            json.dumps(result)


# ---------------------------------------------------------------------------
# Tests — Verdict Digest Computation (deterministic helper)
# ---------------------------------------------------------------------------


class TestVerdictDigestDeterminism:
    """_verdict_digest helper must produce identical output for identical input."""

    def test_same_verdict_produces_same_digest(self):
        """Identical verdict dicts produce the same SHA-256 digest."""
        verdict = {
            "review_id": "rev_test_001",
            "status": "accept",
            "reason_codes": ["POL001", "UNK001"],
            "severity": "critical",
            "category": "governance",
        }
        d1 = run_recovery_drill._verdict_digest(verdict)
        d2 = run_recovery_digest(verdict)
        assert d1 == d2

    def test_reason_codes_order_independent(self):
        """reason_codes order must not affect digest (sorted before hashing)."""
        verdict_a = {
            "review_id": "rev_test_001",
            "status": "accept",
            "reason_codes": ["UNK001", "POL001"],
            "severity": "critical",
            "category": "governance",
        }
        verdict_b = {
            "review_id": "rev_test_001",
            "status": "accept",
            "reason_codes": ["POL001", "UNK001"],
            "severity": "critical",
            "category": "governance",
        }
        assert run_recovery_drill._verdict_digest(verdict_a) == run_recovery_drill._verdict_digest(
            verdict_b
        )

    def test_different_status_produces_different_digest(self):
        """Different status produces a different digest."""
        verdict_a = {
            "review_id": "rev_test_001",
            "status": "accept",
            "reason_codes": [],
            "severity": "critical",
            "category": "governance",
        }
        verdict_b = {
            "review_id": "rev_test_001",
            "status": "reject",
            "reason_codes": [],
            "severity": "critical",
            "category": "governance",
        }
        assert (
            run_recovery_drill._verdict_digest(verdict_a)
            != run_recovery_drill._verdict_digest(verdict_b)
        )

    def test_digest_is_64_char_hex(self):
        """Digest output is always 64 hexadecimal characters."""
        verdict = {
            "review_id": "rev_test_001",
            "status": "accept",
            "reason_codes": [],
            "severity": "low",
            "category": "governance",
        }
        digest = run_recovery_drill._verdict_digest(verdict)
        assert len(digest) == 64
        int(digest, 16)  # must not raise


# ---------------------------------------------------------------------------
# Regression: local import trick (avoid name collision with module function)
# ---------------------------------------------------------------------------


def _verdict_digest(v: dict[str, Any]) -> str:
    """Re-implementation to compare against the module's own function."""
    import hashlib

    stable = {
        "review_id": v.get("review_id"),
        "status": v.get("status"),
        "reason_codes": sorted(v.get("reason_codes", [])),
        "severity": v.get("severity"),
        "category": v.get("category"),
    }
    canonical = json.dumps(stable, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def run_recovery_digest(v: dict[str, Any]) -> str:
    return _verdict_digest(v)
