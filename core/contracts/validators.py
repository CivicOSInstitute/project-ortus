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

"""Pure-Python contract validators for the four canonical Ortus schema types.

Each validator accepts a parsed dict and returns a list of error strings.
An empty list means the payload satisfies all required contract rules.
Raise ``ContractError`` when strict enforcement is needed.
"""

from __future__ import annotations

import re
from typing import Any

_SHA256_RE = re.compile(r"^[A-Fa-f0-9]{64}$")
_GOV_PACKET_ID_RE = re.compile(r"^gov-[a-z0-9-]+$")

_CONTROL_RESULTS = {"pass", "fail", "waived"}
_APPROVAL_DECISIONS = {"approve", "deny", "hold"}
_GOVERNANCE_STATUSES = {"approved", "conditional", "rejected"}
_TRACE_OUTCOMES = {"success", "degraded", "failure"}
_RECEIPT_RESULTS = {"pass", "fail"}
_GRADE_KEYS = {"A", "B", "C", "D", "F"}


class ContractError(ValueError):
    """Raised when a payload violates one or more contract rules."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def _require(errors: list[str], data: dict, *keys: str, prefix: str = "") -> None:
    for key in keys:
        if key not in data:
            errors.append(f"{prefix}missing required field '{key}'")


def _check_str(errors: list[str], val: Any, field: str) -> bool:
    if not isinstance(val, str):
        errors.append(f"'{field}' must be a string, got {type(val).__name__}")
        return False
    return True


def _check_enum(errors: list[str], val: Any, field: str, choices: set[str]) -> None:
    if isinstance(val, str) and val not in choices:
        errors.append(f"'{field}' must be one of {sorted(choices)}, got '{val}'")


def _check_int_gte(errors: list[str], val: Any, field: str, minimum: int = 0) -> None:
    if not isinstance(val, int) or isinstance(val, bool):
        errors.append(f"'{field}' must be an integer")
    elif val < minimum:
        errors.append(f"'{field}' must be >= {minimum}")


def _check_num_range(
    errors: list[str], val: Any, field: str, lo: float = 0.0, hi: float | None = None
) -> None:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        errors.append(f"'{field}' must be a number")
    else:
        if val < lo:
            errors.append(f"'{field}' must be >= {lo}")
        if hi is not None and val > hi:
            errors.append(f"'{field}' must be <= {hi}")


# ---------------------------------------------------------------------------
# GovernancePacket
# ---------------------------------------------------------------------------


def validate_governance_packet(data: dict) -> list[str]:
    """Validate a GovernancePacket payload dict.

    Required fields: packet_id, run_id, generated_at_utc, controls, approvals, status.
    """
    errors: list[str] = []
    _require(errors, data, "packet_id", "run_id", "generated_at_utc", "controls", "approvals", "status")

    if "packet_id" in data:
        if _check_str(errors, data["packet_id"], "packet_id"):
            if not _GOV_PACKET_ID_RE.match(data["packet_id"]):
                errors.append("'packet_id' must match pattern 'gov-[a-z0-9-]+'")

    if "status" in data:
        _check_enum(errors, data["status"], "status", _GOVERNANCE_STATUSES)

    if "controls" in data:
        if not isinstance(data["controls"], list):
            errors.append("'controls' must be an array")
        else:
            for i, ctrl in enumerate(data["controls"]):
                p = f"controls[{i}]."
                _require(errors, ctrl, "control_id", "name", "result", prefix=p)
                if "result" in ctrl:
                    _check_enum(errors, ctrl["result"], f"{p}result", _CONTROL_RESULTS)

    if "approvals" in data:
        if not isinstance(data["approvals"], list):
            errors.append("'approvals' must be an array")
        else:
            for i, appr in enumerate(data["approvals"]):
                p = f"approvals[{i}]."
                _require(errors, appr, "role", "decision", "timestamp_utc", prefix=p)
                if "decision" in appr:
                    _check_enum(errors, appr["decision"], f"{p}decision", _APPROVAL_DECISIONS)

    return errors


# ---------------------------------------------------------------------------
# GradingSummary
# ---------------------------------------------------------------------------


def validate_grading_summary(data: dict) -> list[str]:
    """Validate a GradingSummary payload dict.

    Required fields: run_id, generated_at_utc, rubric_version, cohorts, totals.
    """
    errors: list[str] = []
    _require(errors, data, "run_id", "generated_at_utc", "rubric_version", "cohorts", "totals")

    if "cohorts" in data:
        if not isinstance(data["cohorts"], list):
            errors.append("'cohorts' must be an array")
        else:
            for i, cohort in enumerate(data["cohorts"]):
                p = f"cohorts[{i}]."
                _require(errors, cohort, "cohort_id", "count", "mean_score", "grade_distribution", prefix=p)
                if "count" in cohort:
                    _check_int_gte(errors, cohort["count"], f"{p}count")
                if "mean_score" in cohort:
                    _check_num_range(errors, cohort["mean_score"], f"{p}mean_score", 0, 100)
                if "grade_distribution" in cohort:
                    gd = cohort["grade_distribution"]
                    if not isinstance(gd, dict):
                        errors.append(f"'{p}grade_distribution' must be an object")
                    else:
                        for gk in _GRADE_KEYS:
                            if gk not in gd:
                                errors.append(f"'{p}grade_distribution' missing key '{gk}'")
                            elif not isinstance(gd[gk], int) or isinstance(gd[gk], bool) or gd[gk] < 0:
                                errors.append(f"'{p}grade_distribution.{gk}' must be a non-negative integer")

    if "totals" in data:
        totals = data["totals"]
        if not isinstance(totals, dict):
            errors.append("'totals' must be an object")
        else:
            _require(errors, totals, "n", "overall_mean", prefix="totals.")
            if "n" in totals:
                _check_int_gte(errors, totals["n"], "totals.n")
            if "overall_mean" in totals:
                _check_num_range(errors, totals["overall_mean"], "totals.overall_mean", 0, 100)

    return errors


# ---------------------------------------------------------------------------
# SimulationTrace
# ---------------------------------------------------------------------------


def validate_simulation_trace(data: dict) -> list[str]:
    """Validate a SimulationTrace payload dict.

    Required fields: run_id, generated_at_utc, scenario_set, traces.
    """
    errors: list[str] = []
    _require(errors, data, "run_id", "generated_at_utc", "scenario_set", "traces")

    if "traces" in data:
        if not isinstance(data["traces"], list):
            errors.append("'traces' must be an array")
        else:
            for i, trace in enumerate(data["traces"]):
                p = f"traces[{i}]."
                _require(errors, trace, "trace_id", "scenario_id", "seed", "outcome", "latency_ms", prefix=p)
                if "outcome" in trace:
                    _check_enum(errors, trace["outcome"], f"{p}outcome", _TRACE_OUTCOMES)
                if "seed" in trace:
                    if not isinstance(trace["seed"], int) or isinstance(trace["seed"], bool):
                        errors.append(f"'{p}seed' must be an integer")
                if "latency_ms" in trace:
                    _check_num_range(errors, trace["latency_ms"], f"{p}latency_ms", 0)

    return errors


# ---------------------------------------------------------------------------
# ValidationReceipts
# ---------------------------------------------------------------------------


def validate_validation_receipts(data: dict) -> list[str]:
    """Validate a ValidationReceipts payload dict.

    Required fields: run_id, generated_at_utc, receipts.
    """
    errors: list[str] = []
    _require(errors, data, "run_id", "generated_at_utc", "receipts")

    if "receipts" in data:
        if not isinstance(data["receipts"], list):
            errors.append("'receipts' must be an array")
        else:
            for i, receipt in enumerate(data["receipts"]):
                p = f"receipts[{i}]."
                _require(errors, receipt, "receipt_id", "asset", "validator", "result", "checksum_sha256", prefix=p)
                if "result" in receipt:
                    _check_enum(errors, receipt["result"], f"{p}result", _RECEIPT_RESULTS)
                if "checksum_sha256" in receipt:
                    if _check_str(errors, receipt["checksum_sha256"], f"{p}checksum_sha256"):
                        if not _SHA256_RE.match(receipt["checksum_sha256"]):
                            errors.append(f"'{p}checksum_sha256' must be a 64-char hex string")

    return errors
