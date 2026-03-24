# Copyright 2026 Ortus contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Tests for core/contracts validators."""

from __future__ import annotations

import pytest

from core.contracts import (
    ContractError,
    validate_governance_packet,
    validate_grading_summary,
    validate_simulation_trace,
    validate_validation_receipts,
)

# ---------------------------------------------------------------------------
# Fixtures — minimal valid payloads
# ---------------------------------------------------------------------------

VALID_GOVERNANCE_PACKET = {
    "packet_id": "gov-abc-123",
    "run_id": "run-001",
    "generated_at_utc": "2026-03-24T00:00:00Z",
    "status": "approved",
    "controls": [
        {"control_id": "ctrl-1", "name": "Integrity Check", "result": "pass"},
    ],
    "approvals": [
        {"role": "reviewer", "decision": "approve", "timestamp_utc": "2026-03-24T01:00:00Z"},
    ],
}

VALID_GRADING_SUMMARY = {
    "run_id": "run-001",
    "generated_at_utc": "2026-03-24T00:00:00Z",
    "rubric_version": "1.0",
    "cohorts": [
        {
            "cohort_id": "cohort-a",
            "count": 30,
            "mean_score": 82.5,
            "grade_distribution": {"A": 10, "B": 12, "C": 5, "D": 2, "F": 1},
        }
    ],
    "totals": {"n": 30, "overall_mean": 82.5},
}

VALID_SIMULATION_TRACE = {
    "run_id": "run-001",
    "generated_at_utc": "2026-03-24T00:00:00Z",
    "scenario_set": "baseline-v1",
    "traces": [
        {
            "trace_id": "tr-001",
            "scenario_id": "sc-001",
            "seed": 42,
            "outcome": "success",
            "latency_ms": 120.5,
        }
    ],
}

VALID_VALIDATION_RECEIPTS = {
    "run_id": "run-001",
    "generated_at_utc": "2026-03-24T00:00:00Z",
    "receipts": [
        {
            "receipt_id": "rcpt-001",
            "asset": "grading_summary.json",
            "validator": "sha256-check",
            "result": "pass",
            "checksum_sha256": "a" * 64,
        }
    ],
}


# ---------------------------------------------------------------------------
# GovernancePacket
# ---------------------------------------------------------------------------


def test_governance_packet_valid() -> None:
    assert validate_governance_packet(VALID_GOVERNANCE_PACKET) == []


def test_governance_packet_missing_required_fields() -> None:
    errors = validate_governance_packet({})
    assert any("packet_id" in e for e in errors)
    assert any("status" in e for e in errors)
    assert any("controls" in e for e in errors)


def test_governance_packet_bad_packet_id_pattern() -> None:
    data = {**VALID_GOVERNANCE_PACKET, "packet_id": "INVALID_ID"}
    errors = validate_governance_packet(data)
    assert any("packet_id" in e for e in errors)


def test_governance_packet_invalid_status() -> None:
    data = {**VALID_GOVERNANCE_PACKET, "status": "pending"}
    errors = validate_governance_packet(data)
    assert any("status" in e for e in errors)


def test_governance_packet_invalid_control_result() -> None:
    data = {
        **VALID_GOVERNANCE_PACKET,
        "controls": [{"control_id": "c1", "name": "Check", "result": "unknown"}],
    }
    errors = validate_governance_packet(data)
    assert any("result" in e for e in errors)


def test_governance_packet_invalid_approval_decision() -> None:
    data = {
        **VALID_GOVERNANCE_PACKET,
        "approvals": [{"role": "r", "decision": "maybe", "timestamp_utc": "2026-03-24T00:00:00Z"}],
    }
    errors = validate_governance_packet(data)
    assert any("decision" in e for e in errors)


# ---------------------------------------------------------------------------
# GradingSummary
# ---------------------------------------------------------------------------


def test_grading_summary_valid() -> None:
    assert validate_grading_summary(VALID_GRADING_SUMMARY) == []


def test_grading_summary_missing_required_fields() -> None:
    errors = validate_grading_summary({})
    assert any("run_id" in e for e in errors)
    assert any("cohorts" in e for e in errors)
    assert any("totals" in e for e in errors)


def test_grading_summary_mean_score_out_of_range() -> None:
    cohort = {**VALID_GRADING_SUMMARY["cohorts"][0], "mean_score": 110}
    data = {**VALID_GRADING_SUMMARY, "cohorts": [cohort]}
    errors = validate_grading_summary(data)
    assert any("mean_score" in e for e in errors)


def test_grading_summary_missing_grade_key() -> None:
    gd = {k: v for k, v in VALID_GRADING_SUMMARY["cohorts"][0]["grade_distribution"].items() if k != "F"}
    cohort = {**VALID_GRADING_SUMMARY["cohorts"][0], "grade_distribution": gd}
    data = {**VALID_GRADING_SUMMARY, "cohorts": [cohort]}
    errors = validate_grading_summary(data)
    assert any("'F'" in e for e in errors)


def test_grading_summary_negative_count() -> None:
    cohort = {**VALID_GRADING_SUMMARY["cohorts"][0], "count": -1}
    data = {**VALID_GRADING_SUMMARY, "cohorts": [cohort]}
    errors = validate_grading_summary(data)
    assert any("count" in e for e in errors)


# ---------------------------------------------------------------------------
# SimulationTrace
# ---------------------------------------------------------------------------


def test_simulation_trace_valid() -> None:
    assert validate_simulation_trace(VALID_SIMULATION_TRACE) == []


def test_simulation_trace_missing_required_fields() -> None:
    errors = validate_simulation_trace({})
    assert any("run_id" in e for e in errors)
    assert any("traces" in e for e in errors)


def test_simulation_trace_invalid_outcome() -> None:
    trace = {**VALID_SIMULATION_TRACE["traces"][0], "outcome": "unknown"}
    data = {**VALID_SIMULATION_TRACE, "traces": [trace]}
    errors = validate_simulation_trace(data)
    assert any("outcome" in e for e in errors)


def test_simulation_trace_negative_latency() -> None:
    trace = {**VALID_SIMULATION_TRACE["traces"][0], "latency_ms": -1}
    data = {**VALID_SIMULATION_TRACE, "traces": [trace]}
    errors = validate_simulation_trace(data)
    assert any("latency_ms" in e for e in errors)


def test_simulation_trace_missing_trace_fields() -> None:
    data = {**VALID_SIMULATION_TRACE, "traces": [{"trace_id": "x"}]}
    errors = validate_simulation_trace(data)
    assert any("scenario_id" in e for e in errors)
    assert any("outcome" in e for e in errors)


# ---------------------------------------------------------------------------
# ValidationReceipts
# ---------------------------------------------------------------------------


def test_validation_receipts_valid() -> None:
    assert validate_validation_receipts(VALID_VALIDATION_RECEIPTS) == []


def test_validation_receipts_missing_required_fields() -> None:
    errors = validate_validation_receipts({})
    assert any("run_id" in e for e in errors)
    assert any("receipts" in e for e in errors)


def test_validation_receipts_invalid_result_enum() -> None:
    receipt = {**VALID_VALIDATION_RECEIPTS["receipts"][0], "result": "error"}
    data = {**VALID_VALIDATION_RECEIPTS, "receipts": [receipt]}
    errors = validate_validation_receipts(data)
    assert any("result" in e for e in errors)


def test_validation_receipts_bad_checksum_format() -> None:
    receipt = {**VALID_VALIDATION_RECEIPTS["receipts"][0], "checksum_sha256": "not-a-hash"}
    data = {**VALID_VALIDATION_RECEIPTS, "receipts": [receipt]}
    errors = validate_validation_receipts(data)
    assert any("checksum_sha256" in e for e in errors)


def test_validation_receipts_missing_receipt_fields() -> None:
    data = {**VALID_VALIDATION_RECEIPTS, "receipts": [{"receipt_id": "r1"}]}
    errors = validate_validation_receipts(data)
    assert any("asset" in e for e in errors)
    assert any("checksum_sha256" in e for e in errors)


# ---------------------------------------------------------------------------
# ContractError
# ---------------------------------------------------------------------------


def test_contract_error_captures_error_list() -> None:
    errs = ["missing 'run_id'", "missing 'status'"]
    exc = ContractError(errs)
    assert exc.errors == errs
    assert "missing 'run_id'" in str(exc)


def test_contract_error_is_value_error() -> None:
    with pytest.raises(ValueError):
        raise ContractError(["something wrong"])
