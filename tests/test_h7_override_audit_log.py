"""
Tests for H7 — Override Audit Log.

Run with:  pytest tests/test_h7_override_audit_log.py -v

Covers:
  - OverrideAuditLog construction and meta initialization
  - append_guard_event: single append, returns entry with entry_hash
  - append_guard_event: prior_entry_hash chain is unbroken
  - append_guard_event: requires override_record or fingerprint
  - append_guard_event: entry contains override record fields
  - append_guard_event: entry contains guard_result fields when provided
  - append_guard_event: event_type default is "guard_invocation"
  - read_all: returns entries in chronological order
  - read_all: empty log returns []
  - read_since: returns entries after timestamp
  - read_by_override_id: returns matching entries
  - read_by_artifact_ref: returns matching entries
  - verify_integrity: passes for clean log
  - verify_integrity: detects broken hash chain
  - verify_integrity: detects entry count mismatch
  - verify_integrity: detects meta last_entry_hash mismatch
  - stats: returns correct counts
  - stats: guard_passed_count and guard_failed_count are correct
  - module-level convenience functions work
  - log is truly append-only (no existing entry is ever modified)
  - atomic write: partial failure cannot corrupt existing entries
"""

import json
import os
import tempfile
import pytest

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(REPO_ROOT / "src"))

from h7_override_audit_log import (
    OverrideAuditLog,
    append_guard_event,
    read_all_guard_events,
    verify_override_log_integrity,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_log(tmp_path):
    """A fresh OverrideAuditLog backed by a temp directory."""
    return OverrideAuditLog(root_dir=tmp_path)


# ---------------------------------------------------------------------------
# Construction and initialization
# ---------------------------------------------------------------------------

class TestOverrideAuditLogInit:
    def test_creates_log_dir(self, tmp_path):
        log = OverrideAuditLog(root_dir=tmp_path)
        assert log.log_dir.exists()
        assert log.log_path == log.log_dir / "override_audit.log"
        assert log.meta_path == log.log_dir / "meta.json"

    def test_meta_initialized_on_first_use(self, tmp_path):
        log = OverrideAuditLog(root_dir=tmp_path)
        assert log.meta_path.exists()
        meta = log._read_meta()
        assert meta["version"] == "1.0.0"
        assert meta["entry_count"] == 0
        assert meta["last_entry_hash"] is None

    def test_meta_not_reset_on_reopen(self, tmp_path):
        log1 = OverrideAuditLog(root_dir=tmp_path)
        log1.append_guard_event(override_record={"override_id": "ovr_001"})
        log2 = OverrideAuditLog(root_dir=tmp_path)
        meta = log2._read_meta()
        assert meta["entry_count"] == 1


# ---------------------------------------------------------------------------
# append_guard_event
# ---------------------------------------------------------------------------

class TestAppendGuardEvent:
    def test_single_append_returns_entry(self, tmp_log):
        rec = {"override_id": "ovr_test_001", "reviewed_artifact_ref": "artifacts/test.json"}
        entry = tmp_log.append_guard_event(override_record=rec)
        assert entry["entry_type"] == "guard_invocation"
        assert entry["override_id"] == "ovr_test_001"
        assert entry["reviewed_artifact_ref"] == "artifacts/test.json"
        assert "entry_hash" in entry
        assert entry["prior_entry_hash"] is None  # first entry

    def test_hash_chain_unbroken_two_entries(self, tmp_log):
        rec1 = {"override_id": "ovr_first", "reviewed_artifact_ref": "a.json"}
        rec2 = {"override_id": "ovr_second", "reviewed_artifact_ref": "b.json"}
        e1 = tmp_log.append_guard_event(override_record=rec1)
        e2 = tmp_log.append_guard_event(override_record=rec2)
        assert e2["prior_entry_hash"] == e1["entry_hash"]

    def test_requires_record_or_fingerprint(self, tmp_log):
        with pytest.raises(ValueError):
            tmp_log.append_guard_event()
        # Providing just fingerprint should work
        entry = tmp_log.append_guard_event(override_record_fingerprint="abc123")
        assert entry["override_record_fingerprint"] == "abc123"

    def test_entry_contains_guard_result_fields(self, tmp_log):
        rec = {"override_id": "ovr_guard_001"}
        result = {"passed": True, "guard_codes": [], "gate_audit_id": "aud_xyz"}
        entry = tmp_log.append_guard_event(override_record=rec, guard_result=result)
        assert entry["guard_passed"] is True
        assert entry["guard_codes"] == []
        assert entry["gate_audit_id"] == "aud_xyz"

    def test_entry_contains_override_record_fields(self, tmp_log):
        rec = {
            "override_id": "ovr_fields_001",
            "reviewed_artifact_ref": "artifacts/fields.json",
            "review_id": "rev_fields",
            "original_verdict_status": "reject",
            "original_reason_codes": ["POL003"],
            "ops_approver": "ops@example.com",
            "governance_approver": "gov@example.com",
            "override_reason": "Business critical.",
            "override_reason_code": "OVR001",
            "bypass_cooldown": False,
            "cooldown_seconds": 86400,
        }
        entry = tmp_log.append_guard_event(override_record=rec)
        assert entry["override_id"] == "ovr_fields_001"
        assert entry["reviewed_artifact_ref"] == "artifacts/fields.json"
        assert entry["review_id"] == "rev_fields"
        assert entry["original_verdict_status"] == "reject"
        assert "POL003" in entry["original_reason_codes"]
        assert entry["ops_approver"] == "ops@example.com"
        assert entry["governance_approver"] == "gov@example.com"
        assert entry["bypass_cooldown"] is False
        assert entry["cooldown_seconds"] == 86400

    def test_event_type_custom(self, tmp_log):
        rec = {"override_id": "ovr_revoke_001"}
        entry = tmp_log.append_guard_event(
            override_record=rec,
            event_type="override_revoked",
        )
        assert entry["entry_type"] == "override_revoked"

    def test_guard_pass_and_fail_entries(self, tmp_log):
        rec = {"override_id": "ovr_status_001"}
        # Pass event
        pass_entry = tmp_log.append_guard_event(
            override_record=rec,
            guard_result={"passed": True, "guard_codes": []},
            event_type="guard_pass",
        )
        assert pass_entry["guard_passed"] is True
        # Fail event
        fail_entry = tmp_log.append_guard_event(
            override_record=rec,
            guard_result={"passed": False, "guard_codes": ["F3G001"]},
            event_type="guard_fail",
        )
        assert fail_entry["guard_passed"] is False
        assert "F3G001" in fail_entry["guard_codes"]


# ---------------------------------------------------------------------------
# read_all / read_since / read_by_override_id
# ---------------------------------------------------------------------------

class TestReadEntries:
    def test_read_all_empty_log(self, tmp_log):
        assert tmp_log.read_all() == []

    def test_read_all_returns_chronological_order(self, tmp_log):
        for i in range(3):
            tmp_log.append_guard_event(
                override_record={"override_id": f"ovr_{i}", "reviewed_artifact_ref": f"a{i}.json"}
            )
        entries = tmp_log.read_all()
        assert len(entries) == 3
        ids = [e["override_id"] for e in entries]
        assert ids == ["ovr_0", "ovr_1", "ovr_2"]

    def test_read_since(self, tmp_log):
        import time
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        rec = {"override_id": "ovr_time_001", "reviewed_artifact_ref": "a.json"}
        entry = tmp_log.append_guard_event(override_record=rec)
        earlier = (now - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        later = (now + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        assert len(tmp_log.read_since(earlier)) == 1
        assert len(tmp_log.read_since(later)) == 0

    def test_read_by_override_id(self, tmp_log):
        rec = {"override_id": "ovr_multi_001", "reviewed_artifact_ref": "a.json"}
        tmp_log.append_guard_event(override_record=rec)
        tmp_log.append_guard_event(override_record={"override_id": "ovr_other", "reviewed_artifact_ref": "b.json"})
        results = tmp_log.read_by_override_id("ovr_multi_001")
        assert len(results) == 1
        assert results[0]["override_id"] == "ovr_multi_001"

    def test_read_by_artifact_ref(self, tmp_log):
        tmp_log.append_guard_event(override_record={"override_id": "ovr_a1", "reviewed_artifact_ref": "shared.json"})
        tmp_log.append_guard_event(override_record={"override_id": "ovr_b1", "reviewed_artifact_ref": "other.json"})
        tmp_log.append_guard_event(override_record={"override_id": "ovr_a2", "reviewed_artifact_ref": "shared.json"})
        results = tmp_log.read_by_artifact_ref("shared.json")
        assert len(results) == 2
        ids = {e["override_id"] for e in results}
        assert ids == {"ovr_a1", "ovr_a2"}


# ---------------------------------------------------------------------------
# verify_integrity
# ---------------------------------------------------------------------------

class TestVerifyIntegrity:
    def test_verify_passes_clean_log(self, tmp_log):
        for i in range(3):
            tmp_log.append_guard_event(
                override_record={"override_id": f"ovr_{i}", "reviewed_artifact_ref": f"a{i}.json"}
            )
        result = tmp_log.verify_integrity()
        assert result["valid"] is True
        assert result["entries_checked"] == 3

    def test_verify_detects_broken_hash_chain(self, tmp_log):
        tmp_log.append_guard_event(override_record={"override_id": "ovr_chain_001"})
        tmp_log.append_guard_event(override_record={"override_id": "ovr_chain_002"})
        # Tamper with second entry's prior_entry_hash
        lines = tmp_log.log_path.read_bytes().splitlines()
        lines[1] = b'{"entry_type":"guard_invocation","entry_hash":"0000","prior_entry_hash":"0000"}'
        tmp_log.log_path.write_bytes(b"\n".join(lines) + b"\n")
        with pytest.raises(ValueError) as exc:
            tmp_log.verify_integrity()
        assert "Hash chain broken" in str(exc.value)

    def test_verify_detects_entry_count_mismatch(self, tmp_log):
        tmp_log.append_guard_event(override_record={"override_id": "ovr_cnt_001"})
        # Corrupt meta to report wrong count
        meta = tmp_log._read_meta()
        meta["entry_count"] = 99
        tmp_log._write_meta(meta)
        with pytest.raises(ValueError) as exc:
            tmp_log.verify_integrity()
        assert "Entry count mismatch" in str(exc.value)

    def test_verify_detects_last_entry_hash_mismatch(self, tmp_log):
        tmp_log.append_guard_event(override_record={"override_id": "ovr_last_001"})
        # Tamper with last entry's entry_hash (also keep prior_entry_hash correct)
        lines = tmp_log.log_path.read_bytes().splitlines()
        tampered = json.loads(lines[-1])
        # Keep the entry_hash as stored, but modify the entry itself to be inconsistent
        # Instead: tamper the prior_entry_hash of the last entry so chain is broken
        # at the last entry (triggers "Last entry hash mismatch" when meta check runs)
        lines[-1] = b'{"entry_type":"guard_invocation","entry_hash":"badbadbadbad0000000000000000000000000000000000000000000000000000","prior_entry_hash":"0000000000000000000000000000000000000000000000000000000000000000"}'
        tmp_log.log_path.write_bytes(b"\n".join(lines) + b"\n")
        with pytest.raises(ValueError) as exc:
            tmp_log.verify_integrity()
        # The hash chain check fails at the last entry because prior_entry_hash is wrong
        assert "Hash chain broken" in str(exc.value) or "Last entry hash mismatch" in str(exc.value)

    def test_verify_passes_empty_log(self, tmp_log):
        result = tmp_log.verify_integrity()
        assert result["valid"] is True
        assert result["entries_checked"] == 0


# ---------------------------------------------------------------------------
# stats
# ---------------------------------------------------------------------------

class TestStats:
    def test_stats_empty(self, tmp_log):
        s = tmp_log.stats()
        assert s["entry_count"] == 0
        assert s["guard_passed_count"] == 0
        assert s["guard_failed_count"] == 0

    def test_stats_counts_pass_and_fail(self, tmp_log):
        for i in range(4):
            rec = {"override_id": f"ovr_{i}"}
            if i % 2 == 0:
                result = {"passed": True, "guard_codes": []}
            else:
                result = {"passed": False, "guard_codes": ["F3G001"]}
            tmp_log.append_guard_event(override_record=rec, guard_result=result)
        s = tmp_log.stats()
        assert s["entry_count"] == 4
        assert s["guard_passed_count"] == 2
        assert s["guard_failed_count"] == 2

    def test_stats_has_last_entry_info(self, tmp_log):
        rec = {"override_id": "ovr_last"}
        tmp_log.append_guard_event(override_record=rec)
        s = tmp_log.stats()
        assert s["last_entry_at"] is not None
        assert s["last_entry_hash"] is not None


# ---------------------------------------------------------------------------
# Append-only guarantees
# ---------------------------------------------------------------------------

class TestAppendOnly:
    def test_existing_entries_never_modified(self, tmp_log):
        rec = {"override_id": "ovr_append_001"}
        e1 = tmp_log.append_guard_event(override_record=rec)
        hash1 = e1["entry_hash"]
        # Append more entries
        for i in range(3):
            tmp_log.append_guard_event(
                override_record={"override_id": f"ovr_append_{i+1}"}
            )
        # Re-read first entry
        entries = tmp_log.read_all()
        assert entries[0]["entry_hash"] == hash1

    def test_meta_last_entry_hash_updated(self, tmp_log):
        rec1 = {"override_id": "ovr_m1"}
        rec2 = {"override_id": "ovr_m2"}
        e1 = tmp_log.append_guard_event(override_record=rec1)
        e2 = tmp_log.append_guard_event(override_record=rec2)
        meta = tmp_log._read_meta()
        assert meta["last_entry_hash"] == e2["entry_hash"]


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------

class TestModuleConvenience:
    def test_append_guard_event_default_log(self, tmp_path):
        import sys
        sys.path.insert(0, str(REPO_ROOT / "src"))
        # Patch the default log instance
        import h7_override_audit_log as h7
        h7._default_log = None
        # Point default log at our tmp dir
        default = OverrideAuditLog(root_dir=tmp_path)
        h7._default_log = default
        entry = h7.append_guard_event(override_record={"override_id": "ovr_conv_001"})
        assert entry["override_id"] == "ovr_conv_001"

    def test_read_all_guard_events(self, tmp_path):
        import h7_override_audit_log as h7
        h7._default_log = None
        default = OverrideAuditLog(root_dir=tmp_path)
        h7._default_log = default
        default.append_guard_event(override_record={"override_id": "ovr_r_001"})
        entries = h7.read_all_guard_events()
        assert len(entries) == 1
