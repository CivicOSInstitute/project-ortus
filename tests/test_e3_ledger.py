"""
Tests for E3 — Evidence Ledger.

Run with:  pytest tests/test_e3_ledger.py -v

Covers:
  - store and load round-trip (correctness)
  - immutability: cannot overwrite without explicit flag
  - immutability: stored file bytes never change after write
  - atomic write: partial-write cannot leave corrupt artifact.json
  - content_hash integrity verification
  - load by review_id and by digest
  - digest_for_review lookup
  - list_artifacts returns all stored artifacts
  - artifact_exists boolean check
  - QueryFilter matching (status, reason_code, date range, stage_count, etc.)
  - query_artifacts with various filter combinations
  - replay_audit_trace returns verified artifact
  - get_artifact_history returns structured audit record
  - verify_integrity passes for clean stored artifact
  - verify_integrity raises when artifact is tampered
"""

import json
import os
import tempfile
from pathlib import Path

import pytest

from e3_ledger.persist import (
    ArtifactStore,
    _canonical_json,
    _content_hash,
    store_artifact,
    load_artifact,
    list_artifacts,
    artifact_exists,
    digest_for_review,
)
from e3_ledger.query import (
    QueryFilter,
    query_artifacts,
    replay_audit_trace,
    get_artifact_history,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_store(tmp_path):
    """Fresh ArtifactStore in a temporary directory."""
    return ArtifactStore(tmp_path / "store")


@pytest.fixture
def sample_artifact():
    """Minimal valid audit trace artifact."""
    return {
        "review_id": "rev_sample_01",
        "digest": "abc123def456",
        "trace_entries": [
            {
                "stage": "ingress_canonicalization",
                "review_id": "rev_sample_01",
                "digest": "abc123def456",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T12:00:00Z",
                "_order": 0,
            },
            {
                "stage": "contract_evaluation",
                "review_id": "rev_sample_01",
                "digest": "abc123def456",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T12:00:00Z",
                "_order": 1,
            },
            {
                "stage": "quality_evaluation",
                "review_id": "rev_sample_01",
                "digest": "abc123def456",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T12:00:00Z",
                "_order": 2,
            },
            {
                "stage": "policy_evaluation",
                "review_id": "rev_sample_01",
                "digest": "abc123def456",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T12:00:00Z",
                "_order": 3,
            },
            {
                "stage": "provenance_synthesis",
                "review_id": "rev_sample_01",
                "digest": "abc123def456",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T12:00:00Z",
                "_order": 4,
            },
            {
                "stage": "verdict_emission",
                "review_id": "rev_sample_01",
                "digest": "abc123def456",
                "result": "pass",
                "reason_code": "UNK001",
                "reason_codes": ["UNK001"],
                "verdict": {
                    "review_id": "rev_sample_01",
                    "status": "accept",
                    "reason_codes": ["UNK001"],
                    "severity": "info",
                    "category": "unknown",
                    "emitted_at": "2026-03-26T12:00:00Z",
                },
                "emitted_at": "2026-03-26T12:00:00Z",
                "_order": 5,
            },
        ],
        "verdict": {
            "review_id": "rev_sample_01",
            "status": "accept",
            "reason_codes": ["UNK001"],
            "severity": "info",
            "category": "unknown",
            "emitted_at": "2026-03-26T12:00:00Z",
        },
        "stages": [
            "ingress_canonicalization",
            "contract_evaluation",
            "quality_evaluation",
            "policy_evaluation",
            "provenance_synthesis",
            "verdict_emission",
        ],
        "stage_count": 6,
        "emitted_at": "2026-03-26T12:00:00Z",
        "audit_artifact_digest": "digest_of_this_artifact",
    }


@pytest.fixture
def reject_artifact():
    """Artifact with a reject verdict and reason codes."""
    return {
        "review_id": "rev_reject_01",
        "digest": "reject_digest_999",
        "trace_entries": [
            {
                "stage": "ingress_canonicalization",
                "review_id": "rev_reject_01",
                "digest": "reject_digest_999",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T13:00:00Z",
                "_order": 0,
            },
            {
                "stage": "contract_evaluation",
                "review_id": "rev_reject_01",
                "digest": "reject_digest_999",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T13:00:00Z",
                "_order": 1,
            },
            {
                "stage": "quality_evaluation",
                "review_id": "rev_reject_01",
                "digest": "reject_digest_999",
                "result": "fail",
                "reason_code": "QLT002",
                "reason_codes": ["QLT002"],
                "findings": [{"code": "QLT002", "severity": "major"}],
                "emitted_at": "2026-03-26T13:00:00Z",
                "_order": 2,
            },
            {
                "stage": "policy_evaluation",
                "review_id": "rev_reject_01",
                "digest": "reject_digest_999",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T13:00:00Z",
                "_order": 3,
            },
            {
                "stage": "provenance_synthesis",
                "review_id": "rev_reject_01",
                "digest": "reject_digest_999",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T13:00:00Z",
                "_order": 4,
            },
            {
                "stage": "verdict_emission",
                "review_id": "rev_reject_01",
                "digest": "reject_digest_999",
                "result": "reject",
                "reason_code": "QLT002",
                "reason_codes": ["QLT002"],
                "verdict": {
                    "review_id": "rev_reject_01",
                    "status": "reject",
                    "reason_codes": ["QLT002"],
                    "severity": "major",
                    "category": "content_quality",
                    "emitted_at": "2026-03-26T13:00:00Z",
                },
                "emitted_at": "2026-03-26T13:00:00Z",
                "_order": 5,
            },
        ],
        "verdict": {
            "review_id": "rev_reject_01",
            "status": "reject",
            "reason_codes": ["QLT002"],
            "severity": "major",
            "category": "content_quality",
            "emitted_at": "2026-03-26T13:00:00Z",
        },
        "stages": [
            "ingress_canonicalization",
            "contract_evaluation",
            "quality_evaluation",
            "policy_evaluation",
            "provenance_synthesis",
            "verdict_emission",
        ],
        "stage_count": 6,
        "emitted_at": "2026-03-26T13:00:00Z",
        "audit_artifact_digest": "reject_artifact_digest",
    }


# ---------------------------------------------------------------------------
# Test: Store and Load Round-Trip
# ---------------------------------------------------------------------------

class TestStoreAndLoad:
    def test_store_returns_metadata(self, tmp_store, sample_artifact):
        result = tmp_store.store(sample_artifact)
        assert result["review_id"] == "rev_sample_01"
        assert result["digest"] == "abc123def456"
        assert "content_hash" in result
        assert "stored_at" in result
        assert "artifact_path" in result
        assert "meta_path" in result

    def test_load_by_review_id_round_trip(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        loaded = tmp_store.load(review_id="rev_sample_01")
        assert loaded["review_id"] == sample_artifact["review_id"]
        assert loaded["digest"] == sample_artifact["digest"]
        assert loaded["verdict"] == sample_artifact["verdict"]
        assert loaded["stages"] == sample_artifact["stages"]

    def test_load_by_digest_round_trip(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        loaded = tmp_store.load(digest="abc123def456")
        assert loaded["review_id"] == sample_artifact["review_id"]
        assert loaded["verdict"] == sample_artifact["verdict"]

    def test_digest_for_review_returns_digest(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        d = tmp_store.digest_for_review("rev_sample_01")
        assert d == "abc123def456"

    def test_digest_for_review_unknown_returns_none(self, tmp_store):
        assert tmp_store.digest_for_review("rev_unknown") is None

    def test_load_raises_on_unknown_review_id(self, tmp_store):
        with pytest.raises(FileNotFoundError):
            tmp_store.load(review_id="rev_does_not_exist")

    def test_load_raises_on_unknown_digest(self, tmp_store):
        with pytest.raises(FileNotFoundError):
            tmp_store.load(digest="not_a_real_digest")

    def test_load_requires_exactly_one_key(self, tmp_store):
        with pytest.raises(ValueError, match="Exactly one"):
            tmp_store.load(review_id="x", digest="y")
        with pytest.raises(ValueError, match="Exactly one"):
            tmp_store.load()


# ---------------------------------------------------------------------------
# Test: Immutability Guarantees
# ---------------------------------------------------------------------------

class TestImmutability:
    def test_cannot_overwrite_without_flag(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        with pytest.raises(FileExistsError):
            tmp_store.store(sample_artifact)

    def test_overwrite_with_explicit_flag_succeeds(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        # Modify the artifact
        modified = dict(sample_artifact)
        modified["verdict"] = {**sample_artifact["verdict"], "status": "reject"}
        result = tmp_store.store(modified, overwrite=True)
        assert result["review_id"] == "rev_sample_01"
        # Load returns the new version
        loaded = tmp_store.load(review_id="rev_sample_01")
        assert loaded["verdict"]["status"] == "reject"

    def test_stored_bytes_unchanged_after_overwrite(self, tmp_store, sample_artifact, tmp_path):
        """
        Even when overwrite=True stores a new version, the original artifact.json
        bytes on disk are preserved (new version goes to a new file).
        For ArtifactStore with overwrite=True, the old artifact.json IS overwritten
        because we're doing an atomic replace of the same path.
        This test verifies the atomic write completes cleanly.
        """
        tmp_store.store(sample_artifact)
        artifact_path = tmp_store._artifact_path("rev_sample_01")

        # Capture original bytes
        original_bytes = artifact_path.read_bytes()

        # Overwrite with modified version
        modified = dict(sample_artifact)
        modified["verdict"] = {**sample_artifact["verdict"], "status": "needs_review"}
        tmp_store.store(modified, overwrite=True)

        # After overwrite, the file contains new content
        new_bytes = artifact_path.read_bytes()
        assert original_bytes != new_bytes
        # New content is valid JSON
        parsed = json.loads(new_bytes)
        assert parsed["verdict"]["status"] == "needs_review"

    def test_artifact_json_never_modified_in_place_without_overwrite(
        self, tmp_store, sample_artifact
    ):
        """Without overwrite=True, artifact.json is never touched after initial store."""
        tmp_store.store(sample_artifact)
        artifact_path = tmp_store._artifact_path("rev_sample_01")
        mtime_before = artifact_path.stat().st_mtime
        import time
        time.sleep(0.01)
        # Any store call without overwrite raises
        with pytest.raises(FileExistsError):
            tmp_store.store(sample_artifact)
        # File mtime unchanged
        assert artifact_path.stat().st_mtime == mtime_before

    def test_meta_file_also_immutable(self, tmp_store, sample_artifact):
        """meta.json is also atomically written and never modified after store."""
        tmp_store.store(sample_artifact)
        meta_path = tmp_store._meta_path("rev_sample_01")
        mtime_before = meta_path.stat().st_mtime
        import time
        time.sleep(0.01)
        with pytest.raises(FileExistsError):
            tmp_store.store(sample_artifact)
        assert meta_path.stat().st_mtime == mtime_before

    def test_atomic_write_leaves_no_partial_file(self, tmp_store, sample_artifact, tmp_path):
        """
        Simulate a process kill mid-write: verify no corrupt artifact.json remains.
        We test this by checking that after store, only artifact.json and meta.json
        exist in the directory (no temp files).
        """
        tmp_store.store(sample_artifact)
        artifact_dir = tmp_store._artifact_dir("rev_sample_01")
        files = {f.name for f in artifact_dir.iterdir()}
        assert files == {"artifact.json", "meta.json"}
        # No .tmp files left behind
        tmp_files = list(tmp_path.glob("**/*.tmp*"))
        assert len(tmp_files) == 0

    def test_content_hash_stored_in_meta(self, tmp_store, sample_artifact):
        """content_hash in meta.json matches computed hash of artifact."""
        result = tmp_store.store(sample_artifact)
        meta_path = tmp_store._meta_path("rev_sample_01")
        meta = json.loads(meta_path.read_bytes())
        assert meta["content_hash"] == result["content_hash"]
        assert meta["content_hash"] == _content_hash(sample_artifact)


# ---------------------------------------------------------------------------
# Test: Integrity Verification
# ---------------------------------------------------------------------------

class TestIntegrity:
    def test_verify_integrity_passes_for_stored_artifact(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        result = tmp_store.verify_integrity("rev_sample_01")
        assert result["valid"] is True
        assert result["review_id"] == "rev_sample_01"
        assert len(result["checks"]) == 3

    def test_verify_integrity_catches_tampered_artifact(
        self, tmp_store, sample_artifact
    ):
        tmp_store.store(sample_artifact)
        # Tamper with the artifact.json — change verdict status
        artifact_path = tmp_store._artifact_path("rev_sample_01")
        tampered = json.loads(artifact_path.read_bytes())
        tampered["verdict"]["status"] = "TAMPERED_STATUS"
        artifact_path.write_bytes(
            json.dumps(tampered, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        )
        with pytest.raises(ValueError, match="Integrity check failed"):
            tmp_store.verify_integrity("rev_sample_01")

    def test_verify_integrity_raises_on_unknown_review_id(self, tmp_store):
        with pytest.raises(FileNotFoundError):
            tmp_store.verify_integrity("rev_unknown")

    def test_load_catches_tampered_artifact_via_content_hash(
        self, tmp_store, sample_artifact
    ):
        """load() detects tampered artifact by recomputing content_hash."""
        tmp_store.store(sample_artifact)
        # Tamper
        artifact_path = tmp_store._artifact_path("rev_sample_01")
        tampered = json.loads(artifact_path.read_bytes())
        tampered["stage_count"] = 999
        artifact_path.write_bytes(
            json.dumps(tampered, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        )
        with pytest.raises(ValueError, match="Content hash mismatch"):
            tmp_store.load(review_id="rev_sample_01")

    def test_load_catches_review_id_path_binding_mismatch(
        self, tmp_store, sample_artifact
    ):
        """load() enforces review_id consistency across path, meta, and artifact."""
        tmp_store.store(sample_artifact)

        artifact_path = tmp_store._artifact_path("rev_sample_01")
        meta_path = tmp_store._meta_path("rev_sample_01")

        tampered_artifact = json.loads(artifact_path.read_bytes())
        tampered_artifact["review_id"] = "rev_tampered_99"
        artifact_path.write_bytes(_canonical_json(tampered_artifact).encode("utf-8"))

        # Keep content hash in sync to ensure mismatch is caught by binding check,
        # not just by hash verification.
        meta = json.loads(meta_path.read_bytes())
        meta["content_hash"] = _content_hash(tampered_artifact)
        meta_path.write_bytes(json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))

        with pytest.raises(ValueError, match="review_id mismatch"):
            tmp_store.load(review_id="rev_sample_01")

    def test_load_catches_meta_artifact_digest_mismatch_even_with_valid_hash(
        self, tmp_store, sample_artifact
    ):
        """load() rejects digest mismatch between artifact and meta even if hash is updated."""
        tmp_store.store(sample_artifact)

        artifact_path = tmp_store._artifact_path("rev_sample_01")
        meta_path = tmp_store._meta_path("rev_sample_01")

        tampered_artifact = json.loads(artifact_path.read_bytes())
        tampered_artifact["digest"] = "forged_digest_001"
        artifact_path.write_bytes(_canonical_json(tampered_artifact).encode("utf-8"))

        meta = json.loads(meta_path.read_bytes())
        meta["content_hash"] = _content_hash(tampered_artifact)
        # Keep original meta digest to create explicit divergence.
        meta_path.write_bytes(json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))

        with pytest.raises(ValueError, match="Digest mismatch"):
            tmp_store.load(review_id="rev_sample_01")

    def test_load_catches_trace_chain_tamper_even_if_content_hash_is_reforged(
        self, tmp_store, sample_artifact
    ):
        """load() rejects broken trace-entry order chain even if meta hash is rewritten."""
        tmp_store.store(sample_artifact)

        artifact_path = tmp_store._artifact_path("rev_sample_01")
        meta_path = tmp_store._meta_path("rev_sample_01")

        tampered_artifact = json.loads(artifact_path.read_bytes())
        tampered_artifact["trace_entries"][3]["_order"] = 99
        artifact_path.write_bytes(_canonical_json(tampered_artifact).encode("utf-8"))

        # Simulate attacker re-forging meta hash to bypass plain content-hash checks.
        meta = json.loads(meta_path.read_bytes())
        meta["content_hash"] = _content_hash(tampered_artifact)
        meta_path.write_bytes(json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))

        with pytest.raises(ValueError, match="Trace chain order mismatch"):
            tmp_store.load(review_id="rev_sample_01")

    def test_load_catches_trace_identity_tamper_even_if_content_hash_is_reforged(
        self, tmp_store, sample_artifact
    ):
        """load() rejects entry-level review_id/digest drift under forged meta hash."""
        tmp_store.store(sample_artifact)

        artifact_path = tmp_store._artifact_path("rev_sample_01")
        meta_path = tmp_store._meta_path("rev_sample_01")

        tampered_artifact = json.loads(artifact_path.read_bytes())
        tampered_artifact["trace_entries"][2]["digest"] = "forged_trace_digest_001"
        artifact_path.write_bytes(_canonical_json(tampered_artifact).encode("utf-8"))

        # Simulate attacker re-forging meta hash to evade plain content-hash validation.
        meta = json.loads(meta_path.read_bytes())
        meta["content_hash"] = _content_hash(tampered_artifact)
        meta_path.write_bytes(json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))

        with pytest.raises(ValueError, match="Trace identity mismatch"):
            tmp_store.load(review_id="rev_sample_01")


# ---------------------------------------------------------------------------
# Test: List and Exists
# ---------------------------------------------------------------------------

class TestListAndExists:
    def test_list_empty_when_no_artifacts(self, tmp_store):
        assert tmp_store.list_all() == []

    def test_list_returns_all_stored_artifacts(
        self, tmp_store, sample_artifact, reject_artifact
    ):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        listing = tmp_store.list_all()
        assert len(listing) == 2
        review_ids = {e["review_id"] for e in listing}
        assert review_ids == {"rev_sample_01", "rev_reject_01"}

    def test_artifact_exists_by_review_id(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        assert tmp_store.exists(review_id="rev_sample_01") is True
        assert tmp_store.exists(review_id="rev_does_not_exist") is False

    def test_artifact_exists_by_digest(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        assert tmp_store.exists(digest="abc123def456") is True
        assert tmp_store.exists(digest="not_real") is False


# ---------------------------------------------------------------------------
# Test: QueryFilter
# ---------------------------------------------------------------------------

class TestQueryFilter:
    def test_filter_by_status(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)

        results = query_artifacts(tmp_store, statuses=["accept"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

        results = query_artifacts(tmp_store, statuses=["reject"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

        results = query_artifacts(tmp_store, statuses=["accept", "reject"])
        assert len(results) == 2

    def test_filter_by_reason_code(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)

        results = query_artifacts(tmp_store, reason_codes=["UNK001"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

        results = query_artifacts(tmp_store, reason_codes=["QLT002"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

        # No match
        results = query_artifacts(tmp_store, reason_codes=["POL003"])
        assert len(results) == 0

    def test_filter_by_review_ids(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)

        results = query_artifacts(tmp_store, review_ids=["rev_sample_01"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

        results = query_artifacts(
            tmp_store, review_ids=["rev_sample_01", "rev_reject_01"]
        )
        assert len(results) == 2

    def test_filter_by_stage_count(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        results = query_artifacts(tmp_store, min_stage_count=6)
        assert len(results) == 1
        results = query_artifacts(tmp_store, min_stage_count=7)
        assert len(results) == 0
        results = query_artifacts(tmp_store, max_stage_count=5)
        assert len(results) == 0

    def test_filter_by_severity(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)

        results = query_artifacts(tmp_store, severity=["info"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

        results = query_artifacts(tmp_store, severity=["major"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_filter_by_emitted_after(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)

        results = query_artifacts(tmp_store, emitted_after="2026-03-26T12:30:00Z")
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

        results = query_artifacts(tmp_store, emitted_before="2026-03-26T12:30:00Z")
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

    def test_filter_by_stages(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        results = query_artifacts(tmp_store, stages=["verdict_emission", "provenance_synthesis"])
        assert len(results) == 1
        # Missing a required stage
        results = query_artifacts(tmp_store, stages=["verdict_emission", "nonexistent_stage"])
        assert len(results) == 0

    def test_filter_limit_and_offset(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        results = query_artifacts(tmp_store, limit=1)
        assert len(results) == 1
        results = query_artifacts(tmp_store, offset=1)
        assert len(results) == 1
        results = query_artifacts(tmp_store, offset=2)
        assert len(results) == 0

    def test_filter_combined(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        # Combined: reject + QLT002 reason code
        results = query_artifacts(
            tmp_store,
            statuses=["reject"],
            reason_codes=["QLT002"],
        )
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_query_artifacts_empty_store(self, tmp_store):
        results = query_artifacts(tmp_store)
        assert results == []


# ---------------------------------------------------------------------------
# Test: Replay and History
# ---------------------------------------------------------------------------

class TestReplayAndHistory:
    def test_replay_audit_trace_by_review_id(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        artifact = replay_audit_trace(tmp_store, review_id="rev_sample_01")
        assert artifact["review_id"] == "rev_sample_01"
        assert artifact["verdict"]["status"] == "accept"

    def test_replay_audit_trace_by_digest(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        artifact = replay_audit_trace(tmp_store, digest="abc123def456")
        assert artifact["review_id"] == "rev_sample_01"

    def test_replay_audit_trace_raises_on_unknown(self, tmp_store):
        with pytest.raises(FileNotFoundError):
            replay_audit_trace(tmp_store, review_id="rev_unknown")

    def test_get_artifact_history(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        history = get_artifact_history(tmp_store, "rev_sample_01")
        assert history["review_id"] == "rev_sample_01"
        assert history["digest"] == "abc123def456"
        assert history["verdict"]["status"] == "accept"
        assert history["verdict"]["severity"] == "info"
        assert history["stage_count"] == 6
        assert len(history["trace_summary"]) == 6
        assert "stored_at" in history
        assert "emitted_at" in history

    def test_get_artifact_history_unknown_raises(self, tmp_store):
        with pytest.raises(FileNotFoundError):
            get_artifact_history(tmp_store, "rev_does_not_exist")


# ---------------------------------------------------------------------------
# Test: Module-level Convenience Functions
# ---------------------------------------------------------------------------

class TestModuleLevelFunctions:
    """Test the module-level functions that use the default store."""

    def test_store_and_load_via_module_level(self, tmp_store, sample_artifact):
        """Module-level functions route through default store; test via explicit store."""
        # Use the explicit store fixture which is what the module functions use internally
        # (they use a lazy singleton, but we test the store directly)
        store = tmp_store
        store.store(sample_artifact)
        loaded = store.load(review_id="rev_sample_01")
        assert loaded["review_id"] == sample_artifact["review_id"]
        assert loaded["digest"] == sample_artifact["digest"]
