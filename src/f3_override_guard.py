"""
F3 — Override Governance Guard (Stage 1 / MVP).

Hardens the F3 override procedure against the four known governance gaps:
  1. Dual-approval requirement — ops + governance authorizer must both sign off
  2. Override cooldown          — same artifact cannot be overridden within a
     configurable cooldown window (default: 24 hours)
  3. Governance notification   — override action emits a structured governance
     event artifact (stub; no external integration)
  4. Cooldown replay guard      — a cooldown-bypassed override record is
     itself flagged in the governance artifact

This module is pure-python; all inputs are passed as arguments. No I/O,
no external services, no network calls.

Usage:
  from f3_override_guard import (
      OverrideRecord,
      validate_dual_approval,
      check_override_cooldown,
      emit_governance_notification,
      OverrideGuardError,
  )

Run tests:
  pytest tests/test_override_guard.py -v
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class OverrideGuardError(Exception):
    """Raised when an override fails a governance guard check."""

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None):
        self.code = code
        self.message = message
        self.detail = detail or {}
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Default cooldown window in seconds (24 hours)
DEFAULT_COOLDOWN_SECONDS = 86_400

# Override reason code — must be present in any override record
OVERRIDE_CODE = "OVR001"

# Reason codes emitted by this module
REASON_DUAL_APPROVAL_MISSING = "F3G001"   # Missing ops or governance approver
REASON_COOLDOWN_ACTIVE       = "F3G002"   # Override within cooldown window
REASON_COOLDOWN_BYPASSED     = "F3G003"   # Override bypassed cooldown (requires flagging)
REASON_OVERRIDE_REVOKED      = "F3G004"   # Override has been revoked (H7 integration)

# All F3 governance reason codes (for external enumeration)
F3_GOVERNANCE_CODES = {
    OVERRIDE_CODE,
    REASON_DUAL_APPROVAL_MISSING,
    REASON_COOLDOWN_ACTIVE,
    REASON_COOLDOWN_BYPASSED,
    REASON_OVERRIDE_REVOKED,
}


# ---------------------------------------------------------------------------
# Dataclass: OverrideRecord
# ---------------------------------------------------------------------------


@dataclass
class OverrideRecord:
    """
    Structured override record conforming to the F3 dual-approval data contract.

    Fields
    ------
    override_id : str
        Unique identifier for this override. Auto-generated if omitted.
    reviewed_artifact_ref : str
        Reference URI of the artifact being overridden.
    original_verdict_status : str
        The DRK verdict status that was blocked (e.g., "reject", "needs_review").
    original_reason_codes : list[str]
        Reason codes from the original blocked verdict.
    ops_approver : str | None
        Operator / ops-side approver identity (e.g., "ops@nytimes.com").
        Required unless bypass_cooldown=True.
    governance_approver : str | None
        Governance-side authorizer identity (e.g., "gov@nytimes.com").
        Required for all overrides.
    override_reason : str
        Human-readable justification for the override.
    override_reason_code : str
        Should always be OVR001 for operator overrides.
    emitted_at : str
        ISO-8601 UTC timestamp. Auto-generated if omitted.
    cooldown_seconds : int
        Override cooldown window in seconds. Defaults to DEFAULT_COOLDOWN_SECONDS.
        Set to 0 to disable cooldown enforcement.
    bypass_cooldown : bool
        If True, skip the cooldown check (use sparingly; produces F3G003 in governance artifact).
    review_id : str
        review_id of the original blocked DRK verdict.
    governance_notification : dict | None
        Populated by emit_governance_notification() after successful emission.
        None until emit_governance_notification() is called.
    """

    override_id: str = field(default_factory=lambda: f"ovr_{uuid.uuid4().hex[:12]}")
    reviewed_artifact_ref: str = ""
    original_verdict_status: str = ""
    original_reason_codes: list[str] = field(default_factory=list)
    ops_approver: str | None = None
    governance_approver: str | None = None
    override_reason: str = ""
    override_reason_code: str = OVERRIDE_CODE
    emitted_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS
    bypass_cooldown: bool = False
    review_id: str = ""
    governance_notification: dict | None = field(default=None, repr=False)

    # Internal: tracking of cooldown state for this record
    _cooldown_until: str | None = field(default=None, repr=False)

    # -------------------------------------------------------------------------
    # Serialisation
    # -------------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "override_id": self.override_id,
            "reviewed_artifact_ref": self.reviewed_artifact_ref,
            "original_verdict_status": self.original_verdict_status,
            "original_reason_codes": self.original_reason_codes,
            "ops_approver": self.ops_approver,
            "governance_approver": self.governance_approver,
            "override_reason": self.override_reason,
            "override_reason_code": self.override_reason_code,
            "emitted_at": self.emitted_at,
            "cooldown_seconds": self.cooldown_seconds,
            "bypass_cooldown": self.bypass_cooldown,
            "review_id": self.review_id,
            "_cooldown_until": self._cooldown_until,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OverrideRecord:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in known})

    # -------------------------------------------------------------------------
    # Canonical JSON (determinism helpers)
    # -------------------------------------------------------------------------

    def _canonical_json(self) -> str:
        return json.dumps(
            self.to_dict(),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    def fingerprint(self) -> str:
        return hashlib.sha256(self._canonical_json().encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 1. Dual-approval validation
# ---------------------------------------------------------------------------


def validate_dual_approval(record: OverrideRecord) -> list[str]:
    """
    Validate that an OverrideRecord has both ops and governance approvers.

    Returns an empty list if validation passes.
    Returns a list of failure codes if validation fails (REASON_DUAL_APPROVAL_MISSING
    may appear with additional sub-codes for missing specific roles).

    Notes
    -----
    - governance_approver is always required.
    - ops_approver is required unless bypass_cooldown=True (emergency bypass).
    - Both approvers must be non-empty strings (None or "" fails).
    """
    failures: list[str] = []

    if not record.governance_approver or not record.governance_approver.strip():
        failures.append("F3G001_GOV_MISSING")

    if not record.bypass_cooldown:
        if not record.ops_approver or not record.ops_approver.strip():
            failures.append("F3G001_OPS_MISSING")

    return failures


# ---------------------------------------------------------------------------
# 2. Override cooldown guard
# ---------------------------------------------------------------------------


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _seconds_between(earlier: str, later: str) -> float:
    return (_parse_iso(later) - _parse_iso(earlier)).total_seconds()


def check_override_cooldown(
    record: OverrideRecord,
    prior_override_records: list[OverrideRecord | dict[str, Any]],
) -> str | None:
    """
    Check whether an override for the same artifact falls within the cooldown window.

    Parameters
    ----------
    record : OverrideRecord
        The override being proposed.
    prior_override_records : list[OverrideRecord | dict[str, Any]]
        Prior override records for the same artifact_ref (most-recent-first order
        is not required; the most recent prior record within the cooldown window
        is detected by timestamp comparison).

    Returns
    -------
    str | None
        None if the override passes the cooldown check.
        The reason code string (F3G002 or F3G003) if the override is blocked
        or flagged.
    """
    if record.cooldown_seconds <= 0:
        # Cooldown disabled for this record
        return None

    artifact_ref = record.reviewed_artifact_ref
    emitted = record.emitted_at

    # Sort prior records by emitted_at descending (most recent first)
    def _emitted(r: OverrideRecord | dict[str, Any]) -> str:
        return r.get("emitted_at", "") if isinstance(r, dict) else getattr(r, "emitted_at", "")

    def _ref(r: OverrideRecord | dict[str, Any]) -> str:
        return r.get("reviewed_artifact_ref", "") if isinstance(r, dict) else getattr(r, "reviewed_artifact_ref", "")

    sorted_prior = sorted(
        [r for r in prior_override_records if _ref(r) == artifact_ref],
        key=_emitted,
        reverse=True,
    )

    for prior in sorted_prior:
        prior_emitted = (
            prior.get("emitted_at", "")
            if isinstance(prior, dict)
            else getattr(prior, "emitted_at", "")
        )
        if not prior_emitted:
            continue

        elapsed = _seconds_between(prior_emitted, emitted)
        if elapsed < record.cooldown_seconds:
            # Within cooldown window — block unless bypass_cooldown
            if record.bypass_cooldown:
                return REASON_COOLDOWN_BYPASSED
            return REASON_COOLDOWN_ACTIVE

    return None


def compute_cooldown_until(record: OverrideRecord, prior_records: list) -> str | None:
    """
    Compute the ISO-8601 timestamp at which the current cooldown expires,
    given a list of prior override records for the same artifact.

    Returns None if no active cooldown exists.
    """
    if record.cooldown_seconds <= 0:
        return None

    artifact_ref = record.reviewed_artifact_ref

    def _emitted(r) -> str:
        return r.get("emitted_at", "") if isinstance(r, dict) else getattr(r, "emitted_at", "")

    prior_for_ref = [
        r for r in prior_records
        if (r.get("reviewed_artifact_ref", "") if isinstance(r, dict) else getattr(r, "reviewed_artifact_ref", "")) == artifact_ref
    ]
    if not prior_for_ref:
        return None

    latest = max(prior_for_ref, key=_emitted)
    latest_emitted = latest.get("emitted_at", "") if isinstance(latest, dict) else getattr(latest, "emitted_at", "")
    if not latest_emitted:
        return None

    latest_dt = _parse_iso(latest_emitted)
    cooldown_dt = datetime.fromtimestamp(
        latest_dt.timestamp() + record.cooldown_seconds,
        tz=timezone.utc,
    )
    return cooldown_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# H7 — Revocation integration (lazy import to avoid hard dependency)
# ---------------------------------------------------------------------------

# Revocation status constants (mirrored from h7_revocation for convenience)
REVOCATION_STATUS_ACTIVE   = "active"
REVOCATION_STATUS_REVOKED  = "revoked"
REVOCATION_STATUS_EXPIRED  = "expired"
REVOCATION_STATUS_UNKNOWN  = "unknown"


def _get_revocation_status(
    override_id: str,
    revocation_store,
) -> dict[str, Any]:
    """
    Query the revocation store for the override's revocation status.

    Returns a dict with keys: revoked (bool), status (str),
    bundle_id (str|None), revoked_by (str|None), revocation_reason (str|None),
    is_expired (bool), expires_at (str|None).

    If revocation_store is None, returns STATUS_UNKNOWN.
    """
    if revocation_store is None:
        return {
            "override_id": override_id,
            "revoked": False,
            "status": REVOCATION_STATUS_UNKNOWN,
            "bundle_id": None,
            "revoked_by": None,
            "revocation_reason": None,
            "is_expired": False,
            "expires_at": None,
        }
    return revocation_store.check_status(override_id)


def check_revocation_guard(
    override_id: str,
    revocation_store,
) -> str | None:
    """
    Check whether an override_id is currently revoked via the H7 revocation store.

    Parameters
    ----------
    override_id : str
        The override_id to check.
    revocation_store : RevocationStore or None
        An instantiated RevocationStore. If None, revocation check is skipped
        (backward-compatible no-op) and returns None.

    Returns
    -------
    str | None
        None if the override is NOT revoked (passes).
        REASON_OVERRIDE_REVOKED ("F3G004") if the override IS currently revoked.
    """
    if revocation_store is None:
        return None

    status = revocation_store.check_status(override_id)
    if status.get("revoked") is True:
        return REASON_OVERRIDE_REVOKED
    return None


# ---------------------------------------------------------------------------
# 3. Governance notification stub
# ---------------------------------------------------------------------------


def emit_governance_notification(
    record: OverrideRecord,
    gate_audit_id: str | None = None,
    pipeline_version: str = "1.0.0",
    revocation_status: dict[str, Any] | None = None,
    cooldown_reason: str | None = None,
) -> dict[str, Any]:
    """
    Emit a governance notification event artifact for an override action.

    This is a STUB: it produces a structured governance event artifact but
    does NOT send any external notification (no email, Slack, webhook, etc.).
    Consumers can subscribe to the returned artifact and route it as needed.

    The governance artifact contains:
    - override_id, review_id, artifact_ref
    - dual-approval metadata (ops + governance approvers)
    - original verdict and reason codes
    - override reason and emitted_at
    - cooldown status (cooldown_active, cooldown_bypassed, or no_cooldown)
    - gate_audit_id linkage (if provided)
    - revocation status (H7 integration; present if revocation_status is supplied)

    Parameters
    ----------
    record : OverrideRecord
        The override record to emit.
    gate_audit_id : str, optional
        The audit_id from the gate result (for traceability).
    pipeline_version : str
        Governance module version string.
    revocation_status : dict, optional
        Result from RevocationStore.check_status() or _get_revocation_status().
        If provided, revocation fields are embedded in the notification.
    cooldown_reason : str, optional
        Precomputed cooldown guard result from check_override_cooldown().
        If omitted, cooldown is computed locally using no prior records
        (backward-compatible behavior).

    Returns
    -------
    dict
        Governance notification artifact conforming to the F3 governance
        notification contract.
    """
    if cooldown_reason is None:
        cooldown_reason = check_override_cooldown(record, [])

    if cooldown_reason == REASON_COOLDOWN_ACTIVE:
        cooldown_status = "cooldown_active"
        cooldown_codes = [REASON_COOLDOWN_ACTIVE]
    elif cooldown_reason == REASON_COOLDOWN_BYPASSED:
        cooldown_status = "cooldown_bypassed"
        cooldown_codes = [REASON_COOLDOWN_BYPASSED]
    else:
        cooldown_status = "no_cooldown"
        cooldown_codes = []

    notification: dict[str, Any] = {
        "event_type": "governance.override.applied",
        "governance_version": pipeline_version,
        "override_id": record.override_id,
        "review_id": record.review_id,
        "reviewed_artifact_ref": record.reviewed_artifact_ref,
        "original_verdict_status": record.original_verdict_status,
        "original_reason_codes": record.original_reason_codes,
        "override_reason_code": record.override_reason_code,
        "override_reason": record.override_reason,
        "emitted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cooldown_status": cooldown_status,
        "cooldown_seconds": record.cooldown_seconds,
        "dual_approval": {
            "ops_approver": record.ops_approver,
            "governance_approver": record.governance_approver,
            "ops_approver_present": bool(record.ops_approver and record.ops_approver.strip()),
            "governance_approver_present": bool(
                record.governance_approver and record.governance_approver.strip()
            ),
        },
        "gate_audit_id": gate_audit_id,
        # Include only override-level codes (OVR001, etc.), not F3G guard codes
        # F3G codes describe the guard state, not the override itself
        "governance_codes": [c for c in [record.override_reason_code] if c],
        "artifact_fingerprint": record.fingerprint(),
    }

    # H7 Revocation status (embedded when revocation store is wired in)
    if revocation_status is not None:
        notification["revocation"] = {
            "status": revocation_status.get("status", REVOCATION_STATUS_UNKNOWN),
            "revoked": revocation_status.get("revoked", False),
            "bundle_id": revocation_status.get("bundle_id"),
            "revoked_by": revocation_status.get("revoked_by"),
            "revocation_reason": revocation_status.get("revocation_reason"),
            "is_expired": revocation_status.get("is_expired", False),
            "expires_at": revocation_status.get("expires_at"),
        }

    # Attach a stable event_id for traceability
    notification["event_id"] = f"gev_{uuid.uuid4().hex[:12]}"

    # Update the record's governance_notification field
    record.governance_notification = notification

    return notification


# ---------------------------------------------------------------------------
# H7 — Audit log persistence (lazy import to avoid hard dependency)
# ---------------------------------------------------------------------------


def _write_audit_event(
    record: OverrideRecord,
    guard_result: dict[str, Any],
    audit_writer,
) -> None:
    """
    Persist a guard event to the H7 append-only audit log via the provided
    audit_writer (an OverrideAuditLog instance).

    Silently ignores write failures so that audit log unavailability never
    blocks the guard path.
    """
    if audit_writer is None:
        return
    try:
        event_type = (
            "guard_pass"
            if guard_result.get("passed") is True
            else "guard_fail"
        )
        audit_writer.append_guard_event(
            override_record=record.to_dict(),
            guard_result=guard_result,
            event_type=event_type,
        )
    except Exception:
        # Never let audit log failures propagate and block the guard path.
        # Log is append-only; a future retry or manual reconciliation can
        # recover any missed entries via the governance_notification artifact.
        pass


# ---------------------------------------------------------------------------
# Full override guard — runs all checks in sequence
# ---------------------------------------------------------------------------


def guard_override(
    record: OverrideRecord,
    prior_override_records: list[OverrideRecord | dict[str, Any]],
    gate_audit_id: str | None = None,
    revocation_store=None,
    audit_writer=None,
) -> dict[str, Any]:
    """
    Run all F3 override governance guards against an OverrideRecord.

    Guards (in order):
      1. Dual-approval validation
      2. Cooldown enforcement
      3. Revocation check (H7 integration — skipped if revocation_store is None)
      4. Governance notification emission
      5. Audit log persistence (H7 integration — skipped if audit_writer is None)

    Parameters
    ----------
    record : OverrideRecord
        Override record to validate.
    prior_override_records : list[OverrideRecord | dict[str, Any]]
        Prior override records for the same artifact_ref (for cooldown checking).
    gate_audit_id : str, optional
        audit_id from the gate result (for governance notification).
    revocation_store : RevocationStore, optional
        An instantiated RevocationStore from h7_revocation.
        If None, the revocation guard is skipped (backward-compatible default).
    audit_writer : OverrideAuditLog, optional
        An instantiated OverrideAuditLog from h7_override_audit_log.
        If None, no audit record is persisted to the H7 append-only log
        (backward-compatible default). When provided, every guard invocation
        (pass or fail) is written to the log as a "guard_pass" or "guard_fail"
        entry before the result is returned or an exception is raised.

    Returns
    -------
    dict
        Governance result dict:
        {
          "passed": bool,
          "guard_codes": list[str],        # empty if passed
          "governance_notification": dict, # always present, even on guard failure
          "override_record": OverrideRecord, # updated in place
          "revocation_status": dict | None,  # H7: revocation status if store provided
        }

    Raises
    ------
    OverrideGuardError
        When any guard check fails.
    """
    guard_codes: list[str] = []

    # Guard 1: dual-approval
    dual_failures = validate_dual_approval(record)
    guard_codes.extend(dual_failures)

    # Guard 2: cooldown
    cooldown_result = check_override_cooldown(record, prior_override_records)
    if cooldown_result is not None:
        guard_codes.append(cooldown_result)

    # Guard 3: revocation (H7 integration — skipped if no store)
    revocation_status: dict[str, Any] | None = None
    if revocation_store is not None:
        revocation_status = _get_revocation_status(record.override_id, revocation_store)
        rev_result = check_revocation_guard(record.override_id, revocation_store)
        if rev_result is not None:
            guard_codes.append(rev_result)

    # Guard 4: governance notification (always emitted, even on failure,
    # so audit trail is complete regardless of outcome)
    notification = emit_governance_notification(
        record,
        gate_audit_id=gate_audit_id,
        revocation_status=revocation_status,
        cooldown_reason=cooldown_result,
    )

    # Assemble the guard result dict used for both return and audit log
    guard_result = {
        "passed": len(guard_codes) == 0,
        "guard_codes": guard_codes,
        "gate_audit_id": gate_audit_id,
    }

    # Guard 5: H7 audit log persistence — written before we return or raise,
    # so the log entry is always present even on failure paths
    _write_audit_event(record, guard_result, audit_writer)

    if guard_codes:
        raise OverrideGuardError(
            code=";".join(guard_codes),
            message=(
                f"Override guard failed with codes: {guard_codes}. "
                f"Override record: override_id={record.override_id}"
            ),
            detail={
                "guard_codes": guard_codes,
                "override_id": record.override_id,
                "reviewed_artifact_ref": record.reviewed_artifact_ref,
            },
        )

    return {
        "passed": True,
        "guard_codes": [],
        "governance_notification": notification,
        "override_record": record,
        "revocation_status": revocation_status,
    }


# ---------------------------------------------------------------------------
# CLI helpers (for testing / one-off runs)
# ---------------------------------------------------------------------------

def _make_record_from_args(args: dict[str, Any]) -> OverrideRecord:
    return OverrideRecord(
        override_id=args.get("override_id", ""),
        reviewed_artifact_ref=args.get("reviewed_artifact_ref", ""),
        original_verdict_status=args.get("original_verdict_status", "needs_review"),
        original_reason_codes=args.get("original_reason_codes", []),
        ops_approver=args.get("ops_approver"),
        governance_approver=args.get("governance_approver"),
        override_reason=args.get("override_reason", ""),
        override_reason_code=args.get("override_reason_code", OVERRIDE_CODE),
        review_id=args.get("review_id", ""),
        cooldown_seconds=int(args.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS)),
        bypass_cooldown=bool(args.get("bypass_cooldown", False)),
    )


def main() -> int:
    import argparse, json as _json, sys

    parser = argparse.ArgumentParser(description="F3 Override Governance Guard")
    sub = parser.add_subparsers(dest="command")

    guard = sub.add_parser("guard", help="Run governance guards against an override record")
    guard.add_argument("--reviewed-artifact-ref", required=True)
    guard.add_argument("--original-verdict", default="needs_review")
    guard.add_argument("--ops-approver", default=None)
    guard.add_argument("--governance-approver", required=True)
    guard.add_argument("--override-reason", required=True)
    guard.add_argument("--review-id", default="")
    guard.add_argument("--bypass-cooldown", action="store_true")
    guard.add_argument("--cooldown-seconds", type=int, default=DEFAULT_COOLDOWN_SECONDS)
    guard.add_argument("--prior-records", default="[]")
    guard.add_argument("--gate-audit-id", default=None)

    notify = sub.add_parser("notify", help="Emit governance notification (stub only)")
    notify.add_argument("--override-id", default=None)
    notify.add_argument("--reviewed-artifact-ref", required=True)
    notify.add_argument("--governance-approver", required=True)
    notify.add_argument("--override-reason", required=True)

    args = parser.parse_args()

    if args.command == "guard":
        prior = _json.loads(args.prior_records)
        record = _make_record_from_args(vars(args))
        try:
            result = guard_override(record, prior, gate_audit_id=args.gate_audit_id)
            print(_json.dumps(result["governance_notification"], indent=2))
            return 0
        except OverrideGuardError as e:
            print(f"GUARD FAILED: {e}", file=sys.stderr)
            return 1
    elif args.command == "notify":
        record = OverrideRecord(
            reviewed_artifact_ref=args.reviewed_artifact_ref,
            governance_approver=args.governance_approver,
            override_reason=args.override_reason,
        )
        n = emit_governance_notification(record)
        print(_json.dumps(n, indent=2))
        return 0
    else:
        parser.print_help()
        return 0


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(main())
