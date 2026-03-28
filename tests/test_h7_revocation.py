"""
Tests for H7 — Revocation Artifact and Helper Checks.

Run with:  pytest tests/test_h7_revocation.py -v

Covers:
  - RevocationBundle construction and to_dict / from_dict roundtrip
  - RevocationBundle fingerprint deterministic
  - RevocationStore.create: stores bundle, updates index
  - RevocationStore.create: raises FileExistsError without overwrite
  - RevocationStore.create: overwrite=True replaces bundle
  - RevocationStore.lookup_by_override_id: returns bundle if found
  - RevocationStore.lookup_by_override_id: returns None if not revoked
  - RevocationStore.lookup_by_artifact_ref: returns matching bundles
  - RevocationStore.lookup_by_artifact_ref: empty list if no matches
  - RevocationStore.list_all: returns all bundles sorted by created_at
  - RevocationStore.is_revoked: True for revoked override
  - RevocationStore.is_revoked: False for non-revoked override
  - RevocationStore.is_revoked: False for expired override
  - RevocationStore.is_revoked: False for unknown override
  - RevocationStore.check_status: all status fields present
  - RevocationStore.check_status: STATUS_UNKNOWN for unknown override_id
  - RevocationStore.check_status: STATUS_REVOKED for active revocation
  - RevocationStore.check_status: STATUS_EXPIRED for expired revocation
  - RevocationStore.any_revoked_for_artifact: True if any bundle exists
  - RevocationStore.any_revoked_for_artifact: False if no bundles
  - check_revocation: override_id path returns check_status dict
  - check_revocation: artifact_ref path returns any_revoked dict
  - check_revocation: raises ValueError without either arg
  - is_revoked: boolean convenience
  - create_revocation: creates and stores bundle from override_record dict
  - schema validation: valid bundle passes jsonschema
  - schema validation: invalid bundle raises ValueError
"""

import json
import pytest
from datetime import datetime, timezone, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(REPO_ROOT / "src"))

from h7_revocation import (
    STATUS_ACTIVE,
    STATUS_EXPIRED,
    STATUS_REVOKED,
    STATUS_UNKNOWN,
    RevocationBundle,
    RevocationStore,
    check_revocation,
    create_revocation,
    is_revoked,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_store(tmp_path):
    """A fresh RevocationStore backed by a temp directory."""
    return RevocationStore(root_dir=tmp_path)


@pytest.fixture
def sample_override_record():
    return {
        "override_id": "ovr_sample_001",
        "reviewed_artifact_ref": "artifacts/sample.json",
        "original_verdict_status": "reject",
        "original_reason_codes": ["POL003"],
        "ops_approver": "ops@example.com",
        "governance_approver": "gov@example.com",
        "override_reason": "Business critical override.",
        "override_reason_code": "OVR001",
        "emitted_at": "2026-03-26T12:00:00Z",
        "cooldown_seconds": 86400,
        "bypass_cooldown": False,
        "review_id": "rev_sample_001",
    }


# ---------------------------------------------------------------------------
# RevocationBundle
# ---------------------------------------------------------------------------

class TestRevocationBundle:
    def test_auto_generates_bundle_id(self):
        b = RevocationBundle()
        assert b.bundle_id.startswith("rvb_")
        assert len(b.bundle_id) == 16

    def test_auto_generates_created_at(self):
        b = RevocationBundle()
        assert b.created_at.endswith("Z")
        datetime.fromisoformat(b.created_at.replace("Z", "+00:00"))

    def test_to_dict_roundtrip(self):
        b = RevocationBundle(
            bundle_id="rvb_test_001",
            override_id="ovr_t_001",
            reviewed_artifact_ref="artifacts/t.json",
            revoked_by="gov@example.com",
            revocation_reason="Incorrect classification.",
            revocation_code="RV1",
            status=STATUS_REVOKED,
        )
        d = b.to_dict()
        assert d["bundle_id"] == "rvb_test_001"
        assert d["override_id"] == "ovr_t_001"

    def test_from_dict_roundtrip(self):
        data = {
            "bundle_id": "rvb_round_001",
            "override_id": "ovr_round_001",
            "reviewed_artifact_ref": "artifacts/round.json",
            "revoked_by": "admin@example.com",
            "revocation_reason": "Test roundtrip.",
            "revocation_code": "RV1",
            "original_override_fingerprint": "a" * 64,
            "created_at": "2026-03-26T12:00:00Z",
            "expires_at": None,
            "status": STATUS_REVOKED,
            "schema_version": "1.0.0",
            "metadata": {},
        }
        b = RevocationBundle.from_dict(data)
        assert b.bundle_id == "rvb_round_001"
        assert b.override_id == "ovr_round_001"

    def test_fingerprint_deterministic(self):
        # bundle_id is auto-generated so omit it from both to test determinism
        b1 = RevocationBundle(
            override_id="ovr_fp",
            reviewed_artifact_ref="a.json",
            revoked_by="gov@example.com",
            revocation_reason="Test.",
            created_at="2026-03-26T12:00:00Z",
        )
        b2 = RevocationBundle(
            override_id="ovr_fp",
            reviewed_artifact_ref="a.json",
            revoked_by="gov@example.com",
            revocation_reason="Test.",
            created_at="2026-03-26T12:00:00Z",
        )
        assert b1.fingerprint() == b2.fingerprint()


# ---------------------------------------------------------------------------
# RevocationStore.create
# ---------------------------------------------------------------------------

class TestRevocationStoreCreate:
    def test_create_stores_bundle(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            bundle_id="rvb_c_001",
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Incorrect override.",
        )
        result = tmp_store.create(bundle)
        assert result["bundle_id"] == "rvb_c_001"
        assert result["override_id"] == sample_override_record["override_id"]
        assert result["stored_at"] is not None

    def test_create_updates_index(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        index = tmp_store._read_index()
        assert bundle.override_id in index
        assert index[bundle.override_id] == bundle.bundle_id

    def test_create_raises_exists_error(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        with pytest.raises(FileExistsError):
            tmp_store.create(bundle)

    def test_create_overwrite_true(self, tmp_store, sample_override_record):
        bundle1 = RevocationBundle(
            bundle_id="rvb_ovr_001",
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin1@example.com",
            revocation_reason="First reason.",
        )
        tmp_store.create(bundle1)
        bundle2 = RevocationBundle(
            bundle_id="rvb_ovr_001",
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin2@example.com",
            revocation_reason="Updated reason.",
        )
        result = tmp_store.create(bundle2, overwrite=True)
        assert result["bundle_id"] == "rvb_ovr_001"


# ---------------------------------------------------------------------------
# RevocationStore.lookup
# ---------------------------------------------------------------------------

class TestRevocationStoreLookup:
    def test_lookup_by_override_id_found(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        found = tmp_store.lookup_by_override_id(sample_override_record["override_id"])
        assert found is not None
        assert found.override_id == sample_override_record["override_id"]

    def test_lookup_by_override_id_not_found(self, tmp_store):
        result = tmp_store.lookup_by_override_id("ovr_nonexistent")
        assert result is None

    def test_lookup_by_artifact_ref(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        results = tmp_store.lookup_by_artifact_ref(sample_override_record["reviewed_artifact_ref"])
        assert len(results) == 1
        assert results[0].override_id == sample_override_record["override_id"]

    def test_lookup_by_artifact_ref_multiple(self, tmp_store):
        ref = "artifacts/shared.json"
        for i in range(3):
            bundle = RevocationBundle(
                override_id=f"ovr_multi_{i}",
                reviewed_artifact_ref=ref,
                revoked_by="admin@example.com",
                revocation_reason=f"Reason {i}.",
            )
            tmp_store.create(bundle)
        results = tmp_store.lookup_by_artifact_ref(ref)
        assert len(results) == 3

    def test_lookup_by_artifact_ref_empty(self, tmp_store):
        results = tmp_store.lookup_by_artifact_ref("artifacts/nonexistent.json")
        assert results == []


# ---------------------------------------------------------------------------
# RevocationStore.list_all
# ---------------------------------------------------------------------------

class TestRevocationStoreListAll:
    def test_list_all_empty(self, tmp_store):
        assert tmp_store.list_all() == []

    def test_list_all_sorted_by_created_at(self, tmp_store):
        ref = "artifacts/list.json"
        for i in range(3):
            bundle = RevocationBundle(
                override_id=f"ovr_list_{i}",
                reviewed_artifact_ref=ref,
                revoked_by="admin@example.com",
                revocation_reason=f"Reason {i}.",
            )
            tmp_store.create(bundle)
        all_bundles = tmp_store.list_all()
        assert len(all_bundles) == 3
        created_ats = [b.created_at for b in all_bundles]
        assert created_ats == sorted(created_ats)


# ---------------------------------------------------------------------------
# RevocationStore.is_revoked / check_status
# ---------------------------------------------------------------------------

class TestRevocationStoreIsRevoked:
    def test_is_revoked_true(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        assert tmp_store.is_revoked(sample_override_record["override_id"]) is True

    def test_is_revoked_false_unknown(self, tmp_store):
        assert tmp_store.is_revoked("ovr_unknown") is False

    def test_is_revoked_false_not_revoked(self, tmp_store):
        # Store a bundle but don't revoke it
        bundle = RevocationBundle(
            override_id="ovr_active_001",
            reviewed_artifact_ref="a.json",
            revoked_by="admin@example.com",
            revocation_reason="Test.",
            status=STATUS_ACTIVE,
        )
        tmp_store.create(bundle)
        assert tmp_store.is_revoked("ovr_active_001") is False

    def test_is_revoked_false_expired(self, tmp_store, sample_override_record):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Expired override.",
            expires_at=past,
        )
        tmp_store.create(bundle)
        assert tmp_store.is_revoked(sample_override_record["override_id"]) is False

    def test_is_revoked_true_no_expiry(self, tmp_store, sample_override_record):
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Not yet expired.",
            expires_at=future,
        )
        tmp_store.create(bundle)
        assert tmp_store.is_revoked(sample_override_record["override_id"]) is True


# ---------------------------------------------------------------------------
# RevocationStore.check_status
# ---------------------------------------------------------------------------

class TestRevocationStoreCheckStatus:
    def test_check_status_unknown_override(self, tmp_store):
        status = tmp_store.check_status("ovr_check_unknown")
        assert status["override_id"] == "ovr_check_unknown"
        assert status["revoked"] is False
        assert status["status"] == STATUS_UNKNOWN
        assert status["bundle_id"] is None

    def test_check_status_revoked(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Revoked.",
        )
        tmp_store.create(bundle)
        status = tmp_store.check_status(sample_override_record["override_id"])
        assert status["revoked"] is True
        assert status["status"] == STATUS_REVOKED
        assert status["bundle_id"] == bundle.bundle_id
        assert status["revoked_by"] == "admin@example.com"

    def test_check_status_expired(self, tmp_store, sample_override_record):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Expired.",
            expires_at=past,
        )
        tmp_store.create(bundle)
        status = tmp_store.check_status(sample_override_record["override_id"])
        assert status["status"] == STATUS_EXPIRED
        assert status["is_expired"] is True

    def test_check_status_all_fields_present(self, tmp_store, sample_override_record):
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test status.",
            expires_at=future,
        )
        tmp_store.create(bundle)
        status = tmp_store.check_status(sample_override_record["override_id"])
        for field in ("override_id", "bundle_id", "revoked", "status",
                      "created_at", "revoked_by", "revocation_reason",
                      "expires_at", "is_expired"):
            assert field in status, f"Missing field: {field}"


# ---------------------------------------------------------------------------
# RevocationStore.any_revoked_for_artifact
# ---------------------------------------------------------------------------

class TestAnyRevokedForArtifact:
    def test_any_revoked_true(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        assert tmp_store.any_revoked_for_artifact(sample_override_record["reviewed_artifact_ref"]) is True

    def test_any_revoked_false(self, tmp_store):
        assert tmp_store.any_revoked_for_artifact("artifacts/nonexistent.json") is False


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------

class TestModuleConvenience:
    def test_check_revocation_by_override_id(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        # Patch default store
        import h7_revocation as h7
        h7._default_store = None
        h7._default_store = tmp_store
        status = check_revocation(override_id=sample_override_record["override_id"])
        assert status["revoked"] is True

    def test_check_revocation_by_artifact_ref(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        import h7_revocation as h7
        h7._default_store = None
        h7._default_store = tmp_store
        status = check_revocation(artifact_ref=sample_override_record["reviewed_artifact_ref"])
        assert status["any_revoked"] is True

    def test_check_revocation_requires_arg(self):
        import h7_revocation as h7
        h7._default_store = None
        with pytest.raises(ValueError):
            check_revocation()

    def test_is_revoked_convenience(self, tmp_store, sample_override_record):
        bundle = RevocationBundle(
            override_id=sample_override_record["override_id"],
            reviewed_artifact_ref=sample_override_record["reviewed_artifact_ref"],
            revoked_by="admin@example.com",
            revocation_reason="Test.",
        )
        tmp_store.create(bundle)
        import h7_revocation as h7
        h7._default_store = None
        h7._default_store = tmp_store
        assert is_revoked(sample_override_record["override_id"]) is True
        assert is_revoked("ovr_unknown") is False

    def test_create_revocation(self, tmp_store, sample_override_record):
        import h7_revocation as h7
        h7._default_store = None
        h7._default_store = tmp_store
        bundle = create_revocation(
            override_record=sample_override_record,
            revoked_by="admin@example.com",
            revocation_reason="Incorrect override.",
        )
        assert bundle.override_id == sample_override_record["override_id"]
        assert bundle.revoked_by == "admin@example.com"
        assert tmp_store.is_revoked(sample_override_record["override_id"]) is True


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

class TestSchemaValidation:
    def test_valid_bundle_passes_schema(self, tmp_path):
        schema_path = REPO_ROOT / "schemas" / "h7_revocation.schema.json"
        if not schema_path.exists():
            pytest.skip("Schema file not found")
        try:
            import jsonschema
        except ImportError:
            pytest.skip("jsonschema not installed")

        bundle = RevocationBundle(
            bundle_id="rvb_000000000001",
            override_id="ovr_schema_001",
            reviewed_artifact_ref="artifacts/s.json",
            revoked_by="admin@example.com",
            revocation_reason="Schema test.",
            revocation_code="RV1",
            original_override_fingerprint="a" * 64,
            status=STATUS_REVOKED,
        )
        bundle_path = tmp_path / "bundle.json"
        bundle_path.write_text(json.dumps(bundle.to_dict()))

        with open(schema_path) as f:
            schema = json.load(f)
        import jsonschema
        jsonschema.Draft202012Validator(schema).validate(bundle.to_dict())

    def test_invalid_bundle_missing_required(self, tmp_path):
        schema_path = REPO_ROOT / "schemas" / "h7_revocation.schema.json"
        if not schema_path.exists():
            pytest.skip("Schema file not found")
        try:
            import jsonschema
        except ImportError:
            pytest.skip("jsonschema not installed")

        bad_bundle = {"bundle_id": "rvb_bad"}  # missing required fields
        with open(schema_path) as f:
            schema = json.load(f)
        import jsonschema
        errors = list(jsonschema.Draft202012Validator(schema).iter_errors(bad_bundle))
        assert len(errors) > 0
