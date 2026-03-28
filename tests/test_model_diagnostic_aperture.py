"""
Test Model Diagnostic Aperture — script output schema and deterministic keys/order.

Run with:  pytest tests/test_model_diagnostic_aperture.py -v
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ORTUS_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ORTUS_ROOT / "scripts" / "model_diagnostic_aperture.py"


# ---------------------------------------------------------------------------
# Schema — stable top-level keys (in deterministic order)
# ---------------------------------------------------------------------------

# Top-level keys that MUST appear in every report, in this exact order.
REQUIRED_TOP_KEYS = [
    "schema_version",
    "artifact_id",
    "generated_at",
    "generated_by",
    "script_version",
    "ortus_version",
    "gate_version",
    "fixture_digest",
    "policy_digest",
    "overall_passed",
    "total_stages",
    "stages_passed",
    "stages_blocked",
    "stages",
    "dry_run",
]

# Keys that MUST appear in every stage dict, in this exact order.
REQUIRED_STAGE_KEYS = [
    "stage",
    "stage_name",
    "description",
    "verdict_status",
    "gate_decision",
    "gate_passed",
    "gate_action",
    "reason_codes",
    "reason",
    "review_id",
    "informational_route",
    "wall_clock_ms",
    "audit_record",
]

# Valid values for enumeration fields.
VALID_GATE_DECISIONS = {"pass", "block"}
VALID_GATE_ACTIONS = {"always_block", "review_required", "informational"}
VALID_VERDICT_STATUSES = {"accept", "reject", "needs_review"}
VALID_REASON_CODES_STAGE2 = {"DIAG001"}        # accept verdict fixture


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def report_json(tmp_path: Path) -> dict:
    """Run the aperture script and return the parsed JSON report."""
    output_dir = tmp_path / "diagnostics"
    output_dir.mkdir()
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(output_dir)],
        capture_output=True,
        text=True,
        cwd=str(ORTUS_ROOT),
    )
    # Script exits 1 (blocked) — still produces valid JSON
    report_path = output_dir / "model_diagnostic_report.json"
    assert report_path.exists(), (
        f"report not written\nexit: {r.returncode}\nstdout: {r.stdout}\nstderr: {r.stderr}"
    )
    return json.loads(report_path.read_text())


@pytest.fixture
def report_json_dict_output(tmp_path: Path) -> dict:
    """Run the aperture script with --json-output and return parsed JSON."""
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--json-output"],
        capture_output=True,
        text=True,
        cwd=str(ORTUS_ROOT),
    )
    return json.loads(r.stdout)


# ---------------------------------------------------------------------------
# Schema — required keys
# ---------------------------------------------------------------------------

class TestSchemaRequiredKeys:
    """Report must contain all required top-level and stage keys."""

    def test_report_has_all_required_top_keys(self, report_json: dict):
        actual = list(report_json.keys())
        missing = [k for k in REQUIRED_TOP_KEYS if k not in report_json]
        assert not missing, f"missing top-level keys: {missing}"
        assert set(actual) == set(REQUIRED_TOP_KEYS), (
            f"top-level keys mismatch.\n  expected: {REQUIRED_TOP_KEYS}\n  actual:   {actual}"
        )

    def test_report_top_keys_are_in_deterministic_order(self, report_json: dict):
        actual = list(report_json.keys())
        assert actual == REQUIRED_TOP_KEYS, (
            f"top-level key order is not deterministic.\n"
            f"  expected: {REQUIRED_TOP_KEYS}\n  actual:   {actual}"
        )

    def test_each_stage_has_all_required_keys(self, report_json: dict):
        stages = report_json["stages"]
        assert len(stages) == 4, f"expected 4 stages, got {len(stages)}"
        for i, stage in enumerate(stages, start=1):
            missing = [k for k in REQUIRED_STAGE_KEYS if k not in stage]
            assert not missing, (
                f"stage {i} ({stage.get('stage_name')}) missing keys: {missing}"
            )

    def test_each_stage_keys_are_in_deterministic_order(self, report_json: dict):
        stages = report_json["stages"]
        for i, stage in enumerate(stages, start=1):
            actual = list(stage.keys())
            assert actual == REQUIRED_STAGE_KEYS, (
                f"stage {i} ({stage.get('stage_name')}) key order not deterministic.\n"
                f"  expected: {REQUIRED_STAGE_KEYS}\n  actual:   {actual}"
            )

    def test_stages_are_in_deterministic_order_by_stage_number(self, report_json: dict):
        stages = report_json["stages"]
        numbers = [s["stage"] for s in stages]
        assert numbers == [1, 2, 3, 4], (
            f"stages out of order: {numbers}"
        )
        names = [s["stage_name"] for s in stages]
        assert names == [
            "fresh_artifact_gate",
            "pre_verdict_accept_gate",
            "pre_verdict_reject_gate",
            "pre_verdict_needs_review_gate",
        ], f"unexpected stage names: {names}"


# ---------------------------------------------------------------------------
# Schema — value constraints
# ---------------------------------------------------------------------------

class TestSchemaValueConstraints:
    """Top-level and stage fields satisfy their value constraints."""

    def test_schema_version_is_semver_string(self, report_json: dict):
        v = report_json["schema_version"]
        assert isinstance(v, str) and v.startswith("1."), f"schema_version: {v!r}"

    def test_artifact_id_is_model_diagnostic_report(self, report_json: dict):
        assert report_json["artifact_id"] == "model-diagnostic-report"

    def test_generated_by_is_script_name(self, report_json: dict):
        assert report_json["generated_by"] == "model_diagnostic_aperture"

    def test_ortus_version_is_string(self, report_json: dict):
        assert isinstance(report_json["ortus_version"], str)

    def test_gate_version_is_string(self, report_json: dict):
        assert isinstance(report_json["gate_version"], str)

    def test_fixture_digest_is_sha256_hex_64chars(self, report_json: dict):
        d = report_json["fixture_digest"]
        assert isinstance(d, str) and len(d) == 64 and all(c in "0123456789abcdef" for c in d)

    def test_policy_digest_is_sha256_hex_64chars(self, report_json: dict):
        d = report_json["policy_digest"]
        assert isinstance(d, str) and len(d) == 64 and all(c in "0123456789abcdef" for c in d)

    def test_overall_passed_is_boolean(self, report_json: dict):
        assert isinstance(report_json["overall_passed"], bool)

    def test_total_stages_is_4(self, report_json: dict):
        assert report_json["total_stages"] == 4

    def test_stages_passed_plus_blocked_equals_total(self, report_json: dict):
        total = report_json["total_stages"]
        assert report_json["stages_passed"] + report_json["stages_blocked"] == total

    def test_dry_run_is_false_in_file_output(self, report_json: dict):
        assert report_json["dry_run"] is False

    def test_reason_codes_are_sorted_lists(self, report_json: dict):
        for s in report_json["stages"]:
            codes = s["reason_codes"]
            assert isinstance(codes, list), f"stage {s['stage']}: reason_codes not a list"
            assert codes == sorted(codes), f"stage {s['stage']}: reason_codes not sorted: {codes}"

    def test_gate_decision_is_valid_enum(self, report_json: dict):
        for s in report_json["stages"]:
            assert s["gate_decision"] in VALID_GATE_DECISIONS, (
                f"stage {s['stage']}: invalid gate_decision {s['gate_decision']!r}"
            )

    def test_gate_action_is_valid_enum(self, report_json: dict):
        for s in report_json["stages"]:
            assert s["gate_action"] in VALID_GATE_ACTIONS, (
                f"stage {s['stage']}: invalid gate_action {s['gate_action']!r}"
            )

    def test_verdict_status_is_valid_enum(self, report_json: dict):
        for s in report_json["stages"]:
            assert s["verdict_status"] in VALID_VERDICT_STATUSES, (
                f"stage {s['stage']}: invalid verdict_status {s['verdict_status']!r}"
            )

    def test_gate_passed_matches_gate_decision(self, report_json: dict):
        for s in report_json["stages"]:
            expected = s["gate_decision"] == "pass"
            assert s["gate_passed"] == expected, (
                f"stage {s['stage']}: gate_passed={s['gate_passed']} "
                f"but gate_decision={s['gate_decision']}"
            )

    def test_informational_route_is_boolean(self, report_json: dict):
        for s in report_json["stages"]:
            assert isinstance(s["informational_route"], bool)

    def test_wall_clock_ms_is_positive_float(self, report_json: dict):
        for s in report_json["stages"]:
            assert isinstance(s["wall_clock_ms"], (int, float)) and s["wall_clock_ms"] >= 0

    def test_audit_record_is_dict(self, report_json: dict):
        for s in report_json["stages"]:
            assert isinstance(s["audit_record"], dict), (
                f"stage {s['stage']}: audit_record not a dict"
            )

    def test_review_id_is_non_empty_string(self, report_json: dict):
        for s in report_json["stages"]:
            assert isinstance(s["review_id"], str) and s["review_id"]


# ---------------------------------------------------------------------------
# Functional — gate behavior
# ---------------------------------------------------------------------------

class TestGateBehavior:
    """Diagnostic gate stages behave as expected."""

    def test_stage_1_fresh_artifact_blocks(self, report_json: dict):
        s = report_json["stages"][0]
        assert s["stage"] == 1
        assert s["stage_name"] == "fresh_artifact_gate"
        assert s["gate_decision"] == "block"
        assert s["verdict_status"] == "reject"
        assert "SCH001" in s["reason_codes"]

    def test_stage_2_accept_pass(self, report_json: dict):
        s = report_json["stages"][1]
        assert s["stage"] == 2
        assert s["stage_name"] == "pre_verdict_accept_gate"
        assert s["gate_decision"] == "pass"
        assert s["verdict_status"] == "accept"
        assert set(s["reason_codes"]) == VALID_REASON_CODES_STAGE2

    def test_stage_3_reject_blocks(self, report_json: dict):
        s = report_json["stages"][2]
        assert s["stage"] == 3
        assert s["stage_name"] == "pre_verdict_reject_gate"
        assert s["gate_decision"] == "block"
        assert s["verdict_status"] == "reject"

    def test_stage_4_needs_review_blocks(self, report_json: dict):
        s = report_json["stages"][3]
        assert s["stage"] == 4
        assert s["stage_name"] == "pre_verdict_needs_review_gate"
        assert s["gate_decision"] == "block"
        assert s["verdict_status"] == "needs_review"


# ---------------------------------------------------------------------------
# Determinism — same input fixture produces same non-timestamp fields
# ---------------------------------------------------------------------------

class TestDeterminism:
    """Report is deterministic across runs (excluding generated_at)."""

    def test_stages_are_idempotent_across_runs(self, tmp_path: Path):
        output_dir = tmp_path / "diagnostics"
        output_dir.mkdir()

        def _run() -> dict:
            subprocess.run(
                [sys.executable, str(SCRIPT), "--output", str(output_dir)],
                capture_output=True,
                text=True,
                cwd=str(ORTUS_ROOT),
            )
            return json.loads((output_dir / "model_diagnostic_report.json").read_text())

        r1 = _run()
        r2 = _run()

        # Non-timestamp/deterministic fields must match exactly
        non_ts_fields = [
            "schema_version",
            "artifact_id",
            "generated_by",
            "script_version",
            "ortus_version",
            "gate_version",
            "fixture_digest",
            "policy_digest",
            "overall_passed",
            "total_stages",
            "stages_passed",
            "stages_blocked",
            "dry_run",
        ]
        for field in non_ts_fields:
            assert r1[field] == r2[field], f"field {field!r} differs between runs"

        # Stages must be in the same order and have same stage numbers / names
        assert [s["stage"] for s in r1["stages"]] == [s["stage"] for s in r2["stages"]]
        assert [s["stage_name"] for s in r1["stages"]] == [s["stage_name"] for s in r2["stages"]]

        # reason_codes sorted and stable
        for s1, s2 in zip(r1["stages"], r2["stages"]):
            assert s1["reason_codes"] == s2["reason_codes"], (
                f"stage {s1['stage']} reason_codes differ: {s1['reason_codes']} vs {s2['reason_codes']}"
            )


# ---------------------------------------------------------------------------
# CLI — dry-run and --json-output
# ---------------------------------------------------------------------------

class TestCLI:
    """CLI arguments produce correct outputs and exit codes."""

    def test_dry_run_writes_nothing(self, tmp_path: Path):
        # Use a separate output dir so this test never conflicts with prior runs
        output_dir = tmp_path / "diag_dryrun"
        output_dir.mkdir()
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--dry-run", "--output", str(output_dir)],
            capture_output=True,
            text=True,
            cwd=str(ORTUS_ROOT),
        )
        # Exit code 1 is expected (blocked) but not an error
        report_path = output_dir / "model_diagnostic_report.json"
        # dry-run must not write the file
        if report_path.exists():
            pytest.fail(f"dry-run must not write the report file, but wrote: {report_path}")

    def test_json_output_prints_json(self, tmp_path: Path):
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--json-output"],
            capture_output=True,
            text=True,
            cwd=str(ORTUS_ROOT),
        )
        # Must be valid JSON regardless of exit code
        parsed = json.loads(r.stdout)
        assert "stages" in parsed
        assert "schema_version" in parsed

    def test_exit_code_1_when_blocked(self, tmp_path: Path):
        """When overall_passed is False the script exits 1."""
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--dry-run"],
            capture_output=True,
            text=True,
            cwd=str(ORTUS_ROOT),
        )
        # Stage 1 fresh_artifact_gate blocks → overall_passed False → exit 1
        assert r.returncode == 1
