"""
F3 Override Governance Guard — Tests.

Run with:  pytest tests/test_override_guard.py -v

Covers:
  - OverrideRecord construction and serialisation
  - validate_dual_approval: passes with both approvers, fails with missing roles
  - validate_dual_approval: ops_approver optional when bypass_cooldown=True
  - check_override_cooldown: no prior records → passes
  - check_override_cooldown: prior record within window → F3G002
  - check_override_cooldown: bypass_cooldown → F3G003 (flagged, not blocked)
  - check_override_cooldown: prior record outside window → passes
  - check_override_cooldown: cooldown_seconds=0 → always passes
  - compute_cooldown_until: returns correct expiry timestamp
  - compute_cooldown_until: no prior records → None
  - emit_governance_notification: produces valid notification artifact
  - emit_governance_notification: cooldown_active reflected in notification
  - emit_governance_notification: cooldown_bypassed reflected in notification
  - guard_override: full guard pass (no errors)
  - guard_override: dual-approval failure raises OverrideGuardError
  - guard_override: cooldown failure raises OverrideGuardError
  - guard_override: governance notification always present even on failure
  - guard_override: dual_approver and cooldown guards both run
  - F3_GOVERNANCE_CODES contains all defined codes
"""

import pytest
from datetime import datetime, timezone, timedelta

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from f3_override_guard import (
    DEFAULT_COOLDOWN_SECONDS,
    F3_GOVERNANCE_CODES,
    OVERRIDE_CODE,
    REASON_COOLDOWN_ACTIVE,
    REASON_COOLDOWN_BYPASSED,
    REASON_DUAL_APPROVAL_MISSING,
    REASON_OVERRIDE_REVOKED,
    OverrideGuardError,
    OverrideRecord,
    check_override_cooldown,
    check_revocation_guard,
    compute_cooldown_until,
    emit_governance_notification,
    guard_override,
    validate_dual_approval,
    REVOCATION_STATUS_ACTIVE,
    REVOCATION_STATUS_EXPIRED,
    REVOCATION_STATUS_REVOKED,
    REVOCATION_STATUS_UNKNOWN,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _iso(shift_seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=shift_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


# ---------------------------------------------------------------------------
# OverrideRecord construction and serialisation
# ---------------------------------------------------------------------------

class TestOverrideRecordConstruction:
    def test_auto_generates_override_id(self):
        r = OverrideRecord(reviewed_artifact_ref="artifacts/test.json")
        assert r.override_id.startswith("ovr_")
        assert len(r.override_id) == 16  # ovr_ (4) + 12 hex chars

    def test_auto_generates_emitted_at(self):
        r = OverrideRecord(reviewed_artifact_ref="artifacts/test.json")
        assert r.emitted_at.endswith("Z")
        datetime.fromisoformat(r.emitted_at.replace("Z", "+00:00"))

    def test_to_dict_roundtrip(self):
        r = OverrideRecord(
            override_id="ovr_test_001",
            reviewed_artifact_ref="artifacts/test.json",
            original_verdict_status="reject",
            original_reason_codes=["POL003"],
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Business critical; risk accepted.",
            review_id="rev_abc123",
            cooldown_seconds=3600,
        )
        d = r.to_dict()
        assert d["override_id"] == "ovr_test_001"
        assert d["reviewed_artifact_ref"] == "artifacts/test.json"
        assert d["original_reason_codes"] == ["POL003"]

    def test_from_dict_roundtrip(self):
        data = {
            "override_id": "ovr_round_001",
            "reviewed_artifact_ref": "artifacts/round.json",
            "original_verdict_status": "needs_review",
            "original_reason_codes": ["QLT001"],
            "ops_approver": "ops@example.com",
            "governance_approver": "gov@example.com",
            "override_reason": "Testing roundtrip.",
            "override_reason_code": "OVR001",
            "emitted_at": "2026-03-26T12:00:00Z",
            "cooldown_seconds": 3600,
            "bypass_cooldown": False,
            "review_id": "rev_round",
            "_cooldown_until": None,
        }
        r = OverrideRecord.from_dict(data)
        assert r.override_id == "ovr_round_001"
        assert r.cooldown_seconds == 3600

    def test_fingerprint_deterministic(self):
        r1 = OverrideRecord(
            override_id="ovr_fp_001",
            reviewed_artifact_ref="artifacts/fp.json",
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Test.",
        )
        r2 = OverrideRecord(
            override_id="ovr_fp_001",
            reviewed_artifact_ref="artifacts/fp.json",
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Test.",
        )
        assert r1.fingerprint() == r2.fingerprint()


# ---------------------------------------------------------------------------
# 1. Dual-approval validation
# ---------------------------------------------------------------------------

class TestDualApprovalValidation:
    def test_passes_with_both_approvers(self):
        r = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Test.",
        )
        assert validate_dual_approval(r) == []

    def test_fails_missing_ops_approver(self):
        r = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver=None,
            governance_approver="gov@example.com",
            override_reason="Test.",
        )
        failures = validate_dual_approval(r)
        assert "F3G001_OPS_MISSING" in failures

    def test_fails_missing_governance_approver(self):
        r = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver="ops@example.com",
            governance_approver=None,
            override_reason="Test.",
        )
        failures = validate_dual_approval(r)
        assert "F3G001_GOV_MISSING" in failures

    def test_fails_both_missing(self):
        r = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver="",
            governance_approver="",
            override_reason="Test.",
        )
        failures = validate_dual_approval(r)
        assert "F3G001_OPS_MISSING" in failures
        assert "F3G001_GOV_MISSING" in failures

    def test_ops_approver_not_required_when_bypass(self):
        r = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver=None,
            governance_approver="gov@example.com",
            override_reason="Emergency bypass.",
            bypass_cooldown=True,
        )
        assert validate_dual_approval(r) == []

    def test_empty_string_fails_approval(self):
        r = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver="  ",
            governance_approver="   ",
            override_reason="Test.",
        )
        failures = validate_dual_approval(r)
        assert "F3G001_OPS_MISSING" in failures
        assert "F3G001_GOV_MISSING" in failures


# ---------------------------------------------------------------------------
# 2. Cooldown guard
# ---------------------------------------------------------------------------

class TestCooldownGuard:
    def test_no_prior_records_passes(self):
        r = OverrideRecord(reviewed_artifact_ref="artifacts/test.json")
        result = check_override_cooldown(r, [])
        assert result is None

    def test_prior_record_outside_window_passes(self):
        now = _iso(0)
        prior = OverrideRecord(
            override_id="ovr_prior_old",
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Old override.",
            emitted_at=_iso(-DEFAULT_COOLDOWN_SECONDS - 1),
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        record = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=now,
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        result = check_override_cooldown(record, [prior])
        assert result is None

    def test_prior_record_within_window_blocks(self):
        now = _iso(0)
        # Prior 1 hour ago — well within 24h cooldown
        prior = OverrideRecord(
            override_id="ovr_prior_recent",
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Recent override.",
            emitted_at=_iso(-1800),  # 30 minutes ago
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        record = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=now,
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        result = check_override_cooldown(record, [prior])
        assert result == REASON_COOLDOWN_ACTIVE

    def test_bypass_cooldown_flags_f3g003(self):
        now = _iso(0)
        prior = OverrideRecord(
            override_id="ovr_prior_recent2",
            reviewed_artifact_ref="artifacts/test.json",
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Recent override.",
            emitted_at=_iso(-600),  # 10 minutes ago
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        record = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=now,
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
            bypass_cooldown=True,
            governance_approver="gov@example.com",
        )
        result = check_override_cooldown(record, [prior])
        assert result == REASON_COOLDOWN_BYPASSED

    def test_different_artifact_not_checked(self):
        prior = OverrideRecord(
            override_id="ovr_other",
            reviewed_artifact_ref="artifacts/other.json",
            emitted_at=_iso(-60),
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        record = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=_iso(0),
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        result = check_override_cooldown(record, [prior])
        assert result is None

    def test_cooldown_zero_disabled(self):
        prior = OverrideRecord(
            override_id="ovr_zero",
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=_iso(-1),
            cooldown_seconds=0,
        )
        record = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=_iso(0),
            cooldown_seconds=0,
        )
        result = check_override_cooldown(record, [prior])
        assert result is None

    def test_prior_record_as_dict(self):
        # Supports both OverrideRecord and plain dicts
        prior = {
            "override_id": "ovr_dict",
            "reviewed_artifact_ref": "artifacts/test.json",
            "emitted_at": _iso(-600),
            "cooldown_seconds": DEFAULT_COOLDOWN_SECONDS,
        }
        record = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=_iso(0),
            cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        )
        result = check_override_cooldown(record, [prior])
        assert result == REASON_COOLDOWN_ACTIVE


class TestComputeCooldownUntil:
    def test_returns_expiry_timestamp(self):
        prior = OverrideRecord(
            override_id="ovr_expiry",
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=_iso(0),
            cooldown_seconds=3600,
        )
        record = OverrideRecord(
            reviewed_artifact_ref="artifacts/test.json",
            emitted_at=_iso(10),
            cooldown_seconds=3600,
        )
        until = compute_cooldown_until(record, [prior])
        assert until is not None
        # Should be approximately 1 hour from prior emitted_at
        from datetime import datetime, timezone
        expiry = datetime.fromisoformat(until.replace("Z", "+00:00"))
        prior_dt = datetime.fromisoformat(_iso(0).replace("Z", "+00:00"))
        assert (expiry - prior_dt).total_seconds() == pytest.approx(3600, abs=2)

    def test_no_prior_records_returns_none(self):
        record = OverrideRecord(reviewed_artifact_ref="artifacts/new.json")
        assert compute_cooldown_until(record, []) is None


# ---------------------------------------------------------------------------
# 3. Governance notification stub
# ---------------------------------------------------------------------------

class TestGovernanceNotification:
    def _make_record(self, **kw) -> OverrideRecord:
        defaults = dict(
            override_id="ovr_notif_001",
            reviewed_artifact_ref="artifacts/test.json",
            original_verdict_status="reject",
            original_reason_codes=["POL003"],
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Business critical override.",
            review_id="rev_notif_001",
        )
        defaults.update(kw)
        return OverrideRecord(**defaults)

    def test_notification_artifact_structure(self):
        r = self._make_record()
        n = emit_governance_notification(r)
        assert n["event_type"] == "governance.override.applied"
        assert n["override_id"] == "ovr_notif_001"
        assert n["reviewed_artifact_ref"] == "artifacts/test.json"
        assert n["original_verdict_status"] == "reject"
        assert "POL003" in n["original_reason_codes"]
        assert n["cooldown_status"] == "no_cooldown"
        assert n["dual_approval"]["ops_approver_present"] is True
        assert n["dual_approval"]["governance_approver_present"] is True
        assert "event_id" in n
        assert "governance_version" in n

    def test_notification_reflects_cooldown_active(self):
        r = self._make_record()
        n = emit_governance_notification(r)
        # With no prior records, cooldown is not active
        assert n["cooldown_status"] == "no_cooldown"

    def test_notification_gate_audit_id_linked(self):
        r = self._make_record()
        n = emit_governance_notification(r, gate_audit_id="aud_abc123")
        assert n["gate_audit_id"] == "aud_abc123"

    def test_notification_updates_record(self):
        r = self._make_record()
        n = emit_governance_notification(r)
        assert r.governance_notification is n

    def test_governance_codes_in_notification(self):
        r = self._make_record(override_reason_code="OVR001")
        n = emit_governance_notification(r)
        assert "OVR001" in n["governance_codes"]


# ---------------------------------------------------------------------------
# Full guard_override
# ---------------------------------------------------------------------------

class TestGuardOverride:
    def _record(self, **kw) -> OverrideRecord:
        defaults = dict(
            reviewed_artifact_ref="artifacts/test.json",
            original_verdict_status="needs_review",
            original_reason_codes=["QLT001"],
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Business critical.",
            review_id="rev_guard_001",
        )
        defaults.update(kw)
        return OverrideRecord(**defaults)

    def test_guard_passes_full_approval(self):
        r = self._record()
        result = guard_override(r, [])
        assert result["passed"] is True
        assert result["guard_codes"] == []
        assert "governance_notification" in result
        assert r.governance_notification is not None

    def test_guard_fails_missing_governance_approver(self):
        r = self._record(governance_approver=None)
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(r, [])
        assert "F3G001" in str(exc_info.value)

    def test_guard_fails_cooldown_active(self):
        prior = self._record(
            override_id="ovr_prior_guard",
            emitted_at=_iso(-600),
        )
        r = self._record(override_id="ovr_new_guard")
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(r, [prior])
        assert "F3G002" in str(exc_info.value)

    def test_guard_fails_dual_approval_and_cooldown(self):
        # Missing gov approver AND within cooldown window
        prior = self._record(
            override_id="ovr_prior_both",
            emitted_at=_iso(-600),
        )
        r = self._record(
            override_id="ovr_new_both",
            governance_approver=None,
        )
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(r, [prior])
        err_str = str(exc_info.value)
        assert "F3G001" in err_str
        assert "F3G002" in err_str

    def test_notification_present_even_on_failure(self):
        r = self._record(governance_approver=None)
        try:
            guard_override(r, [])
        except OverrideGuardError:
            pass
        # Notification should still be attached to the record
        assert r.governance_notification is not None
        assert "OVR001" in r.governance_notification["governance_codes"]

    def test_guard_with_bypass_cooldown_flags_f3g003(self):
        prior = self._record(
            override_id="ovr_prior_bypass",
            emitted_at=_iso(-600),
        )
        r = self._record(
            override_id="ovr_new_bypass",
            bypass_cooldown=True,
        )
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(r, [prior])
        assert "F3G003" in str(exc_info.value)

    def test_notification_reflects_cooldown_active_on_guard_failure(self):
        prior = self._record(
            override_id="ovr_prior_cd_notif",
            emitted_at=_iso(-600),
        )
        r = self._record(override_id="ovr_new_cd_notif")
        with pytest.raises(OverrideGuardError):
            guard_override(r, [prior])
        assert r.governance_notification is not None
        assert r.governance_notification["cooldown_status"] == "cooldown_active"

    def test_notification_reflects_cooldown_bypassed_on_guard_failure(self):
        prior = self._record(
            override_id="ovr_prior_cd_bypass_notif",
            emitted_at=_iso(-600),
        )
        r = self._record(
            override_id="ovr_new_cd_bypass_notif",
            bypass_cooldown=True,
        )
        with pytest.raises(OverrideGuardError):
            guard_override(r, [prior])
        assert r.governance_notification is not None
        assert r.governance_notification["cooldown_status"] == "cooldown_bypassed"

    def test_guard_includes_gate_audit_id_in_notification(self):
        r = self._record()
        result = guard_override(r, [], gate_audit_id="aud_xyz789")
        assert result["governance_notification"]["gate_audit_id"] == "aud_xyz789"


# ---------------------------------------------------------------------------
# Constants and codes
# ---------------------------------------------------------------------------

class TestConstants:
    def test_f3_governance_codes_complete(self):
        assert OVERRIDE_CODE == "OVR001"
        assert REASON_DUAL_APPROVAL_MISSING == "F3G001"
        assert REASON_COOLDOWN_ACTIVE == "F3G002"
        assert REASON_COOLDOWN_BYPASSED == "F3G003"
        assert REASON_OVERRIDE_REVOKED == "F3G004"
        assert F3_GOVERNANCE_CODES == {"OVR001", "F3G001", "F3G002", "F3G003", "F3G004"}

    def test_default_cooldown_is_24h(self):
        assert DEFAULT_COOLDOWN_SECONDS == 86_400


# ---------------------------------------------------------------------------
# H7 Revocation integration
# ---------------------------------------------------------------------------

class TestRevocationConstants:
    def test_revocation_status_constants(self):
        assert REVOCATION_STATUS_ACTIVE == "active"
        assert REVOCATION_STATUS_REVOKED == "revoked"
        assert REVOCATION_STATUS_EXPIRED == "expired"
        assert REVOCATION_STATUS_UNKNOWN == "unknown"


class TestCheckRevocationGuard:
    """Tests for the H7 revocation check wired into the F3 guard path."""

    def test_no_store_returns_none(self):
        """Backward-compatible: no revocation store means revocation check is skipped."""
        result = check_revocation_guard("ovr_any", None)
        assert result is None

    def test_unknown_override_not_revoked(self, tmp_path, sample_override_record):
        """Override not in store → not revoked → pass (None)."""
        import h7_revocation as h7
        store = h7.RevocationStore(root_dir=tmp_path)
        result = check_revocation_guard(sample_override_record["override_id"], store)
        assert result is None

    def test_revoked_override_blocks_with_f3g004(self, tmp_path, sample_override_record):
        """Revoked override → F3G004 blocking code returned."""
        import h7_revocation as h7
        store = h7.RevocationStore(root_dir=tmp_path)
        bundle = h7.RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Incorrect override.",
        )
        store.create(bundle)
        result = check_revocation_guard(sample_override_record["override_id"], store)
        assert result == REASON_OVERRIDE_REVOKED

    def test_expired_revocation_not_blocked(self, tmp_path, sample_override_record):
        """Expired revocation bundle → not revoked → pass (None)."""
        import h7_revocation as h7
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        store = h7.RevocationStore(root_dir=tmp_path)
        bundle = h7.RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Expired.",
            expires_at=past,
        )
        store.create(bundle)
        result = check_revocation_guard(sample_override_record["override_id"], store)
        assert result is None

    def test_active_revocation_blocks(self, tmp_path, sample_override_record):
        """Non-expired revocation → blocks."""
        import h7_revocation as h7
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        store = h7.RevocationStore(root_dir=tmp_path)
        bundle = h7.RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Still active.",
            expires_at=future,
        )
        store.create(bundle)
        result = check_revocation_guard(sample_override_record["override_id"], store)
        assert result == REASON_OVERRIDE_REVOKED


class TestGuardOverrideWithRevocation:
    """Full guard_override() with revocation store wired in."""

    def _record(self, **kw):
        defaults = dict(
            override_id="ovr_guard_rev_001",
            reviewed_artifact_ref="artifacts/rev-test.json",
            original_verdict_status="needs_review",
            original_reason_codes=["QLT001"],
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Business critical.",
            review_id="rev_guard_rev_001",
        )
        defaults.update(kw)
        return OverrideRecord(**defaults)

    def test_guard_passes_with_revocation_store_no_revocation(self, tmp_path):
        """Store exists but override not revoked → guard passes."""
        import h7_revocation as h7
        store = h7.RevocationStore(root_dir=tmp_path)
        r = self._record(override_id="ovr_guard_rev_pass")
        result = guard_override(r, [], revocation_store=store)
        assert result["passed"] is True
        assert result["guard_codes"] == []
        # revocation_status should be present (not revoked)
        assert result["revocation_status"] is not None
        assert result["revocation_status"]["revoked"] is False

    def test_guard_fails_revoked_override(self, tmp_path):
        """Revoked override → guard raises F3G004."""
        import h7_revocation as h7
        store = h7.RevocationStore(root_dir=tmp_path)
        bundle = h7.RevocationBundle(
            override_id="ovr_guard_rev_fail",
            reviewed_artifact_ref="artifacts/rev-test.json",
            revoked_by="admin@example.com",
            revocation_reason="Incorrect.",
        )
        store.create(bundle)
        r = self._record(override_id="ovr_guard_rev_fail")
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(r, [], revocation_store=store)
        assert "F3G004" in str(exc_info.value)

    def test_guard_fails_revoked_and_dual_approval(self, tmp_path):
        """Revoked override AND missing gov approver → F3G001 + F3G004."""
        import h7_revocation as h7
        store = h7.RevocationStore(root_dir=tmp_path)
        bundle = h7.RevocationBundle(
            override_id="ovr_guard_rev_both",
            reviewed_artifact_ref="artifacts/rev-test.json",
            revoked_by="admin@example.com",
            revocation_reason="Incorrect.",
        )
        store.create(bundle)
        r = self._record(
            override_id="ovr_guard_rev_both",
            governance_approver=None,
        )
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(r, [], revocation_store=store)
        err_str = str(exc_info.value)
        assert "F3G001" in err_str
        assert "F3G004" in err_str

    def test_guard_passes_with_none_store_backward_compat(self):
        """revocation_store=None → backward-compatible pass (no revocation check)."""
        r = self._record()
        result = guard_override(r, [], revocation_store=None)
        assert result["passed"] is True
        assert result["revocation_status"] is None

    def test_guard_revoked_expired_not_blocked(self, tmp_path):
        """Expired revocation bundle → guard passes (revocation not active)."""
        import h7_revocation as h7
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        store = h7.RevocationStore(root_dir=tmp_path)
        bundle = h7.RevocationBundle(
            override_id="ovr_guard_rev_expired",
            reviewed_artifact_ref="artifacts/rev-test.json",
            revoked_by="admin@example.com",
            revocation_reason="Expired.",
            expires_at=past,
        )
        store.create(bundle)
        r = self._record(override_id="ovr_guard_rev_expired")
        result = guard_override(r, [], revocation_store=store)
        assert result["passed"] is True
        assert result["revocation_status"]["revoked"] is False
        assert result["revocation_status"]["status"] == REVOCATION_STATUS_EXPIRED

    def test_notification_contains_revocation_status(self, tmp_path):
        """Governance notification includes revocation block when store provided."""
        import h7_revocation as h7
        store = h7.RevocationStore(root_dir=tmp_path)
        bundle = h7.RevocationBundle(
            override_id="ovr_guard_rev_notif",
            reviewed_artifact_ref="artifacts/rev-test.json",
            revoked_by="admin@example.com",
            revocation_reason="Revoked override.",
        )
        store.create(bundle)
        r = self._record(override_id="ovr_guard_rev_notif")
        with pytest.raises(OverrideGuardError):
            guard_override(r, [], revocation_store=store)
        # Even on failure, notification is attached
        assert r.governance_notification is not None
        assert "revocation" in r.governance_notification
        rev_block = r.governance_notification["revocation"]
        assert rev_block["revoked"] is True
        assert rev_block["bundle_id"] == bundle.bundle_id
        assert rev_block["revoked_by"] == "admin@example.com"

    def test_notification_revocation_absent_when_no_store(self):
        """When revocation_store=None, notification has no revocation block."""
        r = self._record()
        try:
            guard_override(r, [], revocation_store=None)
        except OverrideGuardError:
            pass
        assert r.governance_notification is not None
        assert "revocation" not in r.governance_notification


# ---------------------------------------------------------------------------
# H7 Audit Log Persistence Integration
# ---------------------------------------------------------------------------

class TestGuardOverrideWithAuditLog:
    """
    Tests for the H7 audit log persistence wired into guard_override().

    Covers:
      - guard_override with audit_writer=None: backward-compatible (no log written)
      - guard_override with audit_writer: guard_pass entry persisted
      - guard_override with audit_writer: guard_fail entry persisted on failure
      - Persisted entry contains override_id, guard outcome, reason codes,
        gate_action/revocation status when available
      - Content shape is deterministic: same record + same guard_result →
        same override_record_fingerprint in the log entry
      - audit_writer errors do not propagate (guarded by try/except)
    """

    def _record(self, **kw):
        defaults = dict(
            override_id="ovr_audit_001",
            reviewed_artifact_ref="artifacts/audit-test.json",
            original_verdict_status="needs_review",
            original_reason_codes=["QLT001"],
            ops_approver="ops@example.com",
            governance_approver="gov@example.com",
            override_reason="Business critical.",
            review_id="rev_audit_001",
        )
        defaults.update(kw)
        return OverrideRecord(**defaults)

    # ── backward compatibility ───────────────────────────────────────────────

    def test_no_audit_writer_backward_compat(self):
        """audit_writer=None: guard passes without writing to log."""
        r = self._record()
        result = guard_override(r, [], audit_writer=None)
        assert result["passed"] is True
        assert result["guard_codes"] == []

    def test_no_audit_writer_on_failure_backward_compat(self):
        """audit_writer=None: guard failure still raises, no log write attempted."""
        r = self._record(governance_approver=None)
        with pytest.raises(OverrideGuardError) as exc_info:
            guard_override(r, [], audit_writer=None)
        assert "F3G001" in str(exc_info.value)

    # ── guard_pass path ─────────────────────────────────────────────────────

    def test_guard_pass_entry_persisted(self, tmp_path):
        """Passing guard → guard_pass entry in H7 log."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        r = self._record(override_id="ovr_pass_001")
        result = guard_override(r, [], audit_writer=writer)
        assert result["passed"] is True
        entries = writer.read_all()
        assert len(entries) == 1
        entry = entries[0]
        assert entry["entry_type"] == "guard_pass"
        assert entry["override_id"] == "ovr_pass_001"
        assert entry["guard_passed"] is True
        assert entry["guard_codes"] == []

    def test_guard_pass_entry_contains_required_fields(self, tmp_path):
        """Passing entry has all required fields: override_id, guard outcome,
        reason codes, gate_action linkage."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        r = self._record(
            override_id="ovr_fields_001",
            original_reason_codes=["QLT001", "POL003"],
            ops_approver="ops@ex.com",
            governance_approver="gov@ex.com",
            review_id="rev_fields_001",
        )
        guard_override(r, [], gate_audit_id="aud_test_01", audit_writer=writer)
        entry = writer.read_by_override_id("ovr_fields_001")[0]
        # Required fields from scope
        assert entry["override_id"] == "ovr_fields_001"
        assert entry["guard_passed"] is True
        assert entry["guard_codes"] == []
        assert entry["gate_audit_id"] == "aud_test_01"
        # Override record fields present
        assert entry["reviewed_artifact_ref"] == "artifacts/audit-test.json"
        assert entry["review_id"] == "rev_fields_001"
        assert entry["original_reason_codes"] == ["QLT001", "POL003"]
        assert entry["ops_approver"] == "ops@ex.com"
        assert entry["governance_approver"] == "gov@ex.com"
        # Fingerprint present and deterministic
        assert "override_record_fingerprint" in entry

    def test_guard_pass_entry_deterministic_fingerprint(self, tmp_path):
        """Same record + guard_result → same override_record_fingerprint."""
        import h7_override_audit_log as h7
        writer_a = h7.OverrideAuditLog(root_dir=tmp_path / "a")
        writer_b = h7.OverrideAuditLog(root_dir=tmp_path / "b")
        r1 = self._record(
            override_id="ovr_det_001",
            reviewed_artifact_ref="artifacts/det.json",
            ops_approver="ops@ex.com",
            governance_approver="gov@ex.com",
            override_reason="Test.",
            original_reason_codes=["QLT001"],
            review_id="rev_det",
        )
        r2 = self._record(
            override_id="ovr_det_001",
            reviewed_artifact_ref="artifacts/det.json",
            ops_approver="ops@ex.com",
            governance_approver="gov@ex.com",
            override_reason="Test.",
            original_reason_codes=["QLT001"],
            review_id="rev_det",
        )
        guard_override(r1, [], audit_writer=writer_a)
        guard_override(r2, [], audit_writer=writer_b)
        fp_a = writer_a.read_by_override_id("ovr_det_001")[0]["override_record_fingerprint"]
        fp_b = writer_b.read_by_override_id("ovr_det_001")[0]["override_record_fingerprint"]
        assert fp_a == fp_b

    def test_guard_pass_entry_chain_integrity(self, tmp_path):
        """guard_pass entries form unbroken hash chain in H7 log."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        for i in range(3):
            r = self._record(override_id=f"ovr_chain_{i}")
            guard_override(r, [], audit_writer=writer)
        result = writer.verify_integrity()
        assert result["valid"] is True
        assert result["entries_checked"] == 3

    # ── guard_fail path ─────────────────────────────────────────────────────

    def test_guard_fail_entry_persisted_on_dual_approval_failure(self, tmp_path):
        """Failed guard → guard_fail entry with F3G001 in guard_codes."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        r = self._record(governance_approver=None, override_id="ovr_fail_001")
        with pytest.raises(OverrideGuardError):
            guard_override(r, [], audit_writer=writer)
        entries = writer.read_all()
        assert len(entries) == 1
        entry = entries[0]
        assert entry["entry_type"] == "guard_fail"
        assert entry["override_id"] == "ovr_fail_001"
        assert entry["guard_passed"] is False
        assert "F3G001_GOV_MISSING" in entry["guard_codes"]

    def test_guard_fail_entry_persisted_on_cooldown_failure(self, tmp_path):
        """Failed guard (cooldown) → guard_fail entry with F3G002 in guard_codes."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        prior = self._record(override_id="ovr_prior_fail", emitted_at=_iso(-600))
        r = self._record(override_id="ovr_fail_cd_001")
        with pytest.raises(OverrideGuardError):
            guard_override(r, [prior], audit_writer=writer)
        entries = writer.read_all()
        assert len(entries) == 1
        entry = entries[0]
        assert entry["entry_type"] == "guard_fail"
        assert entry["override_id"] == "ovr_fail_cd_001"
        assert entry["guard_passed"] is False
        assert "F3G002" in entry["guard_codes"]

    def test_guard_fail_entry_contains_revocation_status(self, tmp_path):
        """guard_fail entry includes revocation block when revocation_store provided."""
        import h7_override_audit_log as h7
        import h7_revocation as h7rev
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        store = h7rev.RevocationStore(root_dir=tmp_path)
        bundle = h7rev.RevocationBundle(
            override_id="ovr_fail_rev_001",
            reviewed_artifact_ref="artifacts/audit-test.json",
            revoked_by="admin@ex.com",
            revocation_reason="Incorrect.",
        )
        store.create(bundle)
        r = self._record(override_id="ovr_fail_rev_001")
        with pytest.raises(OverrideGuardError):
            guard_override(r, [], revocation_store=store, audit_writer=writer)
        entry = writer.read_by_override_id("ovr_fail_rev_001")[0]
        assert entry["entry_type"] == "guard_fail"
        assert entry["guard_passed"] is False
        assert "F3G004" in entry["guard_codes"]

    def test_guard_fail_multiple_codes(self, tmp_path):
        """Multiple guard failures → all codes present in guard_codes."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        prior = self._record(override_id="ovr_prior_multi", emitted_at=_iso(-600))
        r = self._record(governance_approver=None, override_id="ovr_multi_fail_001")
        with pytest.raises(OverrideGuardError):
            guard_override(r, [prior], audit_writer=writer)
        entry = writer.read_all()[0]
        codes = entry["guard_codes"]
        assert "F3G001_GOV_MISSING" in codes  # missing gov approver
        assert "F3G002" in codes  # active cooldown

    # ── error isolation ─────────────────────────────────────────────────────

    def test_audit_writer_error_does_not_propagate(self, tmp_path):
        """If append_guard_event raises, the exception is swallowed and guard
        result is returned normally."""
        import h7_override_audit_log as h7

        class BadWriter:
            def append_guard_event(self, **kwargs):
                raise RuntimeError("simulated log failure")

        r = self._record()
        # Must not raise — error is caught inside guard_override
        result = guard_override(r, [], audit_writer=BadWriter())
        assert result["passed"] is True

    def test_audit_writer_none_does_not_raise(self):
        """audit_writer=None is the safe default; no attribute errors."""
        r = self._record()
        result = guard_override(r, [], audit_writer=None)
        assert result["passed"] is True

    # ── guard result dict shape ─────────────────────────────────────────────

    def test_guard_result_dict_pass_shape(self, tmp_path):
        """On pass, the guard_result dict has passed=True and empty guard_codes."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        r = self._record(override_id="ovr_shape_pass")
        guard_override(r, [], audit_writer=writer)
        entry = writer.read_by_override_id("ovr_shape_pass")[0]
        assert entry["guard_passed"] is True
        assert entry["guard_codes"] == []

    def test_guard_result_dict_fail_shape(self, tmp_path):
        """On fail, guard_passed=False and guard_codes contains failure codes."""
        import h7_override_audit_log as h7
        writer = h7.OverrideAuditLog(root_dir=tmp_path)
        r = self._record(governance_approver=None, override_id="ovr_shape_fail")
        with pytest.raises(OverrideGuardError):
            guard_override(r, [], audit_writer=writer)
        entry = writer.read_by_override_id("ovr_shape_fail")[0]
        assert entry["guard_passed"] is False
        assert len(entry["guard_codes"]) > 0


# Fixture: shared sample_override_record for revocation tests
@pytest.fixture
def sample_override_record():
    return {
        "override_id": "ovr_sample_rev_001",
        "reviewed_artifact_ref": "artifacts/sample-rev.json",
        "original_verdict_status": "reject",
        "original_reason_codes": ["POL003"],
        "ops_approver": "ops@example.com",
        "governance_approver": "gov@example.com",
        "override_reason": "Business critical override.",
        "override_reason_code": "OVR001",
        "emitted_at": "2026-03-26T12:00:00Z",
        "cooldown_seconds": 86400,
        "bypass_cooldown": False,
        "review_id": "rev_sample_rev_001",
    }
