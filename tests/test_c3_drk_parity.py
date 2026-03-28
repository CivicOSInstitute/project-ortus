"""
Tests for K3 — C3 / DRK Schema Parity Checker.

Run with: pytest tests/test_c3_drk_parity.py -v

Covers:
  - ParityReport: deterministic to_dict(), __eq__
  - check_parity(): loads real schemas, identifies intentional gaps and parity risks
  - Determinism: same schemas → same report
  - CLI: verbose flag, exit codes
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = REPO_ROOT / "schemas"
sys.path.insert(0, str(REPO_ROOT / "src"))

from c3_drk_parity import (
    ParityReport,
    EnumDivergence,
    RequiredFieldGap,
    TypeDivergence,
    PropertyGap,
    check_parity,
    INTENTIONAL_GAPS,
    main as parity_main,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def c3_schema():
    return json.loads((SCHEMA_ROOT / "c3_decision.schema.json").read_text())


@pytest.fixture
def drk_schema():
    return json.loads((SCHEMA_ROOT / "drk_verdict.schema.json").read_text())


# ---------------------------------------------------------------------------
# ParityReport
# ---------------------------------------------------------------------------


class TestParityReport:
    def test_report_to_dict_contains_expected_keys(self):
        report = ParityReport(
            c3_schema_id="https://ortus.local/schemas/c3_decision.schema.json",
            c3_version="1.0.0",
            drk_schema_id="https://ortus.local/schemas/drk_verdict.schema.json",
            drk_version="1.1.0",
            intentional_gaps=[
                EnumDivergence(
                    field="drk_version",
                    c3_values=["drk_version"],
                    drk_values=[],
                    kind="required_difference",
                    note="documented",
                ),
            ],
            parity_risks=[],
            all_fields_covered=True,
            status="PASS",
            summary="All gaps are intentional.",
        )
        d = report.to_dict()
        assert "c3_schema_id" in d
        assert "drk_version" in d
        assert d["status"] == "PASS"
        assert d["all_fields_covered"] is True
        assert len(d["intentional_gaps"]) == 1
        assert d["intentional_gaps"][0]["field"] == "drk_version"

    def test_report_equality_deterministic(self):
        gaps = [
            EnumDivergence(
                field="severity",
                c3_values=["critical", "major", "minor", "info", None],
                drk_values=["critical", "major", "minor", "info"],
                kind="superset_null",
                note="documented",
            ),
        ]
        report_a = ParityReport(
            c3_version="1.0.0",
            drk_version="1.1.0",
            intentional_gaps=gaps,
            parity_risks=[],
            all_fields_covered=True,
            status="PASS",
            summary="OK",
        )
        report_b = ParityReport(
            c3_version="1.0.0",
            drk_version="1.1.0",
            intentional_gaps=gaps,
            parity_risks=[],
            all_fields_covered=True,
            status="PASS",
            summary="OK",
        )
        assert report_a == report_b

    def test_report_inequality_on_status(self):
        gaps = [
            EnumDivergence(
                field="severity",
                c3_values=["critical", "major", "minor", "info", None],
                drk_values=["critical", "major", "minor", "info"],
                kind="superset_null",
                note="documented",
            ),
        ]
        report_a = ParityReport(
            c3_version="1.0.0",
            drk_version="1.1.0",
            intentional_gaps=gaps,
            parity_risks=[],
            all_fields_covered=True,
            status="PASS",
            summary="OK",
        )
        report_b = ParityReport(
            c3_version="1.0.0",
            drk_version="1.1.0",
            intentional_gaps=gaps,
            parity_risks=[],
            all_fields_covered=True,
            status="WARN",
            summary="WARN",
        )
        assert report_a != report_b

    def test_report_inequality_on_risk_count(self):
        report_a = ParityReport(
            c3_version="1.0.0",
            drk_version="1.1.0",
            intentional_gaps=[],
            parity_risks=[],
            all_fields_covered=True,
            status="PASS",
            summary="OK",
        )
        report_b = ParityReport(
            c3_version="1.0.0",
            drk_version="1.1.0",
            intentional_gaps=[],
            parity_risks=[TypeDivergence("some_field", "string", None, "missing")],
            all_fields_covered=False,
            status="WARN",
            summary="WARN",
        )
        assert report_a != report_b


# ---------------------------------------------------------------------------
# check_parity
# ---------------------------------------------------------------------------


class TestCheckParity:
    def test_loads_c3_and_drk_schemas(self):
        report = check_parity(schemas_root=SCHEMA_ROOT)
        assert report.c3_version != "unknown"
        assert report.drk_version != "unknown"

    def test_status_is_not_unknown(self):
        report = check_parity(schemas_root=SCHEMA_ROOT)
        assert report.status in ("PASS", "WARN", "ALERT")
        assert report.status != "UNKNOWN"

    def test_intentional_gaps_identified(self):
        """severity, category, drk_version should appear as intentional gaps."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        gap_fields = {g.field for g in report.intentional_gaps}
        # These fields are known intentional gaps per K3 baseline
        assert "severity" in gap_fields
        assert "drk_version" in gap_fields

    def test_status_enum_identical_no_risk(self):
        """status enum must be identical with no parity risk."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        status_risks = [
            r for r in report.parity_risks
            if isinstance(r, EnumDivergence) and r.field == "status"
        ]
        assert status_risks == [], f"status enum should not be a risk: {status_risks}"

    def test_reason_codes_pattern_no_risk(self):
        """reason_codes pattern ^[A-Z][A-Z0-9]{{2,6}}$ should be identical."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        rc_risks = [r for r in report.parity_risks if r.field == "reason_codes"]
        assert rc_risks == [], f"reason_codes pattern should not be a risk: {rc_risks}"

    def test_no_unexpected_parity_risks(self):
        """With current known baseline, no undocumented risks should exist."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        # All risks should be documented intentional gaps
        assert report.all_fields_covered, (
            f"Unexpected parity risks found: {report.parity_risks}"
        )
        assert report.status in ("PASS", "WARN"), (
            f"Expected PASS or WARN but got {report.status}. "
            f"Risks: {report.parity_risks}"
        )

    def test_deterministic_same_schemas_same_report(self):
        """Two calls to check_parity with the same schemas_root produce equal reports."""
        report_a = check_parity(schemas_root=SCHEMA_ROOT)
        report_b = check_parity(schemas_root=SCHEMA_ROOT)
        assert report_a == report_b

    def test_deterministic_field_values(self):
        """Report must not include timestamps or other non-deterministic values."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        d = report.to_dict()
        # No runtime timestamps
        assert "checked_at" not in d
        assert "run_at" not in d
        # Version strings are stable
        assert isinstance(d["c3_version"], str)
        assert isinstance(d["drk_version"], str)
        # Status is an enum value
        assert d["status"] in ("PASS", "WARN", "ALERT")

    def test_intentional_gaps_contains_documented_fields(self):
        """All fields in INTENTIONAL_GAPS should appear in the report."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        gap_fields = {g.field for g in report.intentional_gaps}
        expected_doc_gaps = {g["field"] for g in INTENTIONAL_GAPS}
        # Every documented gap should be in the report
        missing = expected_doc_gaps - gap_fields
        assert missing == set(), (
            f"Documented gaps missing from report: {missing}"
        )

    def test_adapt_output_would_validate_against_both_schemas(self, c3_schema, drk_schema):
        """adapt_to_drk() output always satisfies both schemas via null-coalescence."""
        try:
            import jsonschema
        except ImportError:
            pytest.skip("jsonschema not installed")

        from c3_decision_artifact import (
            C3DecisionArtifact,
            C3Status,
            adapt_to_drk,
        )

        # Build artifact with all optional fields omitted (worst case)
        art = C3DecisionArtifact(
            review_id="rev-parity-test-001",
            profile_id="prof-parity-test-001",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
            # severity=None, category=None, remediation_hint=None
        )
        from c3_decision_artifact import load_taxonomy
        taxonomy = load_taxonomy()
        drk_payload = adapt_to_drk(art, taxonomy)

        # Must validate against c3_decision schema
        jsonschema.validate(drk_payload, c3_schema)
        # Must also validate against drk_verdict schema
        jsonschema.validate(drk_payload, drk_schema)

    def test_intentional_gaps_resolved_by_null_coalescence(self):
        """
        For each intentional gap where c3 allows null and drk requires non-null,
        adapt_to_drk() always populates the field — null never reaches DRK.
        """
        try:
            import jsonschema
        except ImportError:
            pytest.skip("jsonschema not installed")

        from c3_decision_artifact import (
            C3DecisionArtifact,
            C3Status,
            adapt_to_drk,
            load_taxonomy,
        )

        taxonomy = load_taxonomy()
        # Build a bare artifact — no explicit severity/category/remediation_hint
        art = C3DecisionArtifact(
            review_id="rev-null-coal-001",
            profile_id="prof-null-coal-001",
            status=C3Status.VIOLATING,
            reason_codes=["POL001"],
            severity=None,
            category=None,
        )
        drk_payload = adapt_to_drk(art, taxonomy)

        # These fields must not be null after adapt_to_drk()
        assert drk_payload.get("severity") is not None, (
            "severity must not be null after adapt_to_drk()"
        )
        assert drk_payload.get("category") is not None, (
            "category must not be null after adapt_to_drk()"
        )
        assert drk_payload.get("remediation_hint") is not None, (
            "remediation_hint must not be null after adapt_to_drk()"
        )

    def test_severity_enum_superset_no_risk(self):
        """severity enum in c3 is a superset of drk (includes null) — not a risk."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        sev_gaps = [g for g in report.intentional_gaps if g.field == "severity"]
        assert len(sev_gaps) >= 1
        sev_gap = sev_gaps[0]
        assert sev_gap.kind == "superset_null"
        assert None in sev_gap.c3_values
        assert None not in sev_gap.drk_values

    def test_category_enum_superset_no_risk(self):
        """category enum in c3 is a superset of drk (includes null) — not a risk."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        cat_gaps = [g for g in report.intentional_gaps if g.field == "category"]
        assert len(cat_gaps) >= 1
        cat_gap = cat_gaps[0]
        assert cat_gap.kind == "superset_null"

    def test_drk_version_required_in_c3_not_in_drk(self):
        """drk_version is required in c3_decision but optional in drk_verdict."""
        report = check_parity(schemas_root=SCHEMA_ROOT)
        ver_gaps = [g for g in report.intentional_gaps if g.field == "drk_version"]
        assert len(ver_gaps) >= 1, "drk_version required_difference not found"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class TestCLI:
    def test_verbose_flag_shows_notes(self, capsys):
        sys.argv = ["c3_drk_parity", "--verbose"]
        try:
            parity_main()
        except SystemExit:
            pass
        captured = capsys.readouterr()
        assert "Intentional gaps" in captured.out
        assert "note" in captured.out.lower() or "documented" in captured.out.lower() or "resolved" in captured.out.lower()

    def test_exit_code_zero_on_pass(self):
        sys.argv = ["c3_drk_parity"]
        with pytest.raises(SystemExit) as exc_info:
            parity_main()
        assert exc_info.value.code == 0, "Expected exit 0 on PASS status"

    def test_summary_contains_version_info(self, capsys):
        sys.argv = ["c3_drk_parity"]
        try:
            parity_main()
        except SystemExit:
            pass
        captured = capsys.readouterr()
        assert "1.0.0" in captured.out or "1.1.0" in captured.out

    def test_output_contains_status(self, capsys):
        sys.argv = ["c3_drk_parity"]
        try:
            parity_main()
        except SystemExit:
            pass
        captured = capsys.readouterr()
        assert "Status" in captured.out
        assert "PASS" in captured.out or "WARN" in captured.out or "ALERT" in captured.out
