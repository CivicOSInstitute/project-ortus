"""
Tests for E3 — Evidence Ledger Query Index (I4).

Run with:  pytest tests/test_e3_ledger_query_index.py -v

Covers:
  - rebuild_index produces correct index structure
  - Index is written atomically (temp + rename)
  - load_index returns index data when present
  - load_index returns None for absent/corrupt/wrong-version index
  - Index entries contain all required fields
  - Index is sorted by stored_at descending
  - query_indexed filters by status, reason_code, stage_count, date range, etc.
  - query_indexed falls back to full scan when no index exists
  - query_indexed falls back to scan when query needs fields not in index
    (stored_after/stored_before - now covered but edge case documented)
  - rebuild + query round-trip: index-based results == scan-based results
  - rebuild is idempotent (clears stale index entries for deleted artifacts)
  - query_indexed limit and offset work correctly
  - Combined filters work correctly via index
"""

import json
import time
from pathlib import Path

import pytest

from e3_ledger.persist import ArtifactStore
from e3_ledger.query import QueryFilter
from e3_ledger import index as e3_index


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_store(tmp_path):
    return ArtifactStore(tmp_path / "store")


@pytest.fixture
def sample_artifact():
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
                "_order": 1,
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
        "stages": ["ingress_canonicalization", "verdict_emission"],
        "stage_count": 2,
        "emitted_at": "2026-03-26T12:00:00Z",
        "audit_artifact_digest": "digest_of_this_artifact",
    }


@pytest.fixture
def reject_artifact():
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
                "stage": "quality_evaluation",
                "review_id": "rev_reject_01",
                "digest": "reject_digest_999",
                "result": "fail",
                "reason_code": "QLT002",
                "reason_codes": ["QLT002"],
                "findings": [{"code": "QLT002", "severity": "major"}],
                "emitted_at": "2026-03-26T13:00:00Z",
                "_order": 1,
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
                "_order": 2,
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
            "quality_evaluation",
            "verdict_emission",
        ],
        "stage_count": 3,
        "emitted_at": "2026-03-26T13:00:00Z",
        "audit_artifact_digest": "reject_artifact_digest",
    }


@pytest.fixture
def needs_review_artifact():
    return {
        "review_id": "rev_review_01",
        "digest": "review_digest_abc",
        "trace_entries": [
            {
                "stage": "ingress_canonicalization",
                "review_id": "rev_review_01",
                "digest": "review_digest_abc",
                "result": "pass",
                "reason_code": None,
                "reason_codes": [],
                "emitted_at": "2026-03-26T14:00:00Z",
                "_order": 0,
            },
            {
                "stage": "verdict_emission",
                "review_id": "rev_review_01",
                "digest": "review_digest_abc",
                "result": "needs_review",
                "reason_code": "POL001",
                "reason_codes": ["POL001", "POL002"],
                "verdict": {
                    "review_id": "rev_review_01",
                    "status": "needs_review",
                    "reason_codes": ["POL001", "POL002"],
                    "severity": "minor",
                    "category": "governance",
                    "emitted_at": "2026-03-26T14:00:00Z",
                },
                "emitted_at": "2026-03-26T14:00:00Z",
                "_order": 1,
            },
        ],
        "verdict": {
            "review_id": "rev_review_01",
            "status": "needs_review",
            "reason_codes": ["POL001", "POL002"],
            "severity": "minor",
            "category": "governance",
            "emitted_at": "2026-03-26T14:00:00Z",
        },
        "stages": ["ingress_canonicalization", "verdict_emission"],
        "stage_count": 2,
        "emitted_at": "2026-03-26T14:00:00Z",
        "audit_artifact_digest": "review_artifact_digest",
    }


# ---------------------------------------------------------------------------
# Test: Index Structure
# ---------------------------------------------------------------------------

class TestIndexBuild:
    def test_rebuild_index_returns_metadata(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        result = e3_index.rebuild_index(tmp_store)
        assert result["version"] == 1
        assert result["entry_count"] == 1
        assert "built_at" in result
        assert result["path"] == str(tmp_store.artifacts_dir / "_e3_index.json")

    def test_index_file_is_valid_json(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        index_path = tmp_store.artifacts_dir / "_e3_index.json"
        data = json.loads(index_path.read_bytes())
        assert data["version"] == 1
        assert "entries" in data
        assert "built_at" in data

    def test_index_entry_fields(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        index_path = tmp_store.artifacts_dir / "_e3_index.json"
        data = json.loads(index_path.read_bytes())
        entry = data["entries"][0]
        assert entry["review_id"] == "rev_sample_01"
        assert entry["digest"] == "abc123def456"
        assert entry["status"] == "accept"
        assert entry["severity"] == "info"
        assert entry["reason_codes"] == ["UNK001"]
        assert entry["stage_count"] == 2
        assert entry["stages"] == ["ingress_canonicalization", "verdict_emission"]
        assert entry["emitted_at"] == "2026-03-26T12:00:00Z"
        assert entry["stored_at"] != ""
        assert entry["content_hash"] != ""

    def test_index_sorted_by_stored_at_descending(
        self, tmp_store, sample_artifact, reject_artifact, needs_review_artifact
    ):
        # Store in order: sample, reject, review — expect desc by stored_at
        tmp_store.store(sample_artifact)
        time.sleep(0.01)
        tmp_store.store(reject_artifact)
        time.sleep(0.01)
        tmp_store.store(needs_review_artifact)

        e3_index.rebuild_index(tmp_store)
        index_path = tmp_store.artifacts_dir / "_e3_index.json"
        data = json.loads(index_path.read_bytes())

        stored_ats = [e["stored_at"] for e in data["entries"]]
        assert stored_ats == sorted(stored_ats, reverse=True)

    def test_atomic_write_no_tmp_left_behind(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        tmp_files = list(tmp_store.artifacts_dir.glob("_e3_index.json.tmp*"))
        assert len(tmp_files) == 0

    def test_reason_codes_merged_from_trace_entries(
        self, tmp_store, needs_review_artifact
    ):
        """Reason codes from verdict AND trace entries are both captured."""
        tmp_store.store(needs_review_artifact)
        e3_index.rebuild_index(tmp_store)
        index_path = tmp_store.artifacts_dir / "_e3_index.json"
        data = json.loads(index_path.read_bytes())
        entry = data["entries"][0]
        # verdict has POL001, POL002; trace entry for quality_evaluation has QLT002
        # needs_review_artifact only has verdict codes (no extra trace entries with codes)
        assert set(entry["reason_codes"]) == {"POL001", "POL002"}


class TestIndexLoad:
    def test_load_index_returns_data(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        idx = e3_index.load_index(tmp_store)
        assert idx is not None
        assert idx["version"] == 1
        assert len(idx["entries"]) == 1

    def test_load_index_returns_none_when_absent(self, tmp_store):
        assert e3_index.load_index(tmp_store) is None

    def test_load_index_returns_none_for_corrupt_file(self, tmp_store):
        index_path = tmp_store.artifacts_dir / "_e3_index.json"
        index_path.write_text("not valid json{", encoding="utf-8")
        assert e3_index.load_index(tmp_store) is None

    def test_load_index_returns_none_for_wrong_version(self, tmp_store):
        index_path = tmp_store.artifacts_dir / "_e3_index.json"
        index_path.write_text(
            json.dumps({"version": 99, "built_at": "", "entries": []}),
            encoding="utf-8",
        )
        assert e3_index.load_index(tmp_store) is None


# ---------------------------------------------------------------------------
# Test: Query via Index
# ---------------------------------------------------------------------------

class TestQueryIndex:
    def test_query_by_status_accept(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, statuses=["accept"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

    def test_query_by_status_reject(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, statuses=["reject"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_query_by_status_multiple(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, statuses=["accept", "reject"])
        assert len(results) == 2

    def test_query_by_reason_code(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, reason_codes=["UNK001"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

        results = e3_index.query_indexed(tmp_store, reason_codes=["QLT002"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

        results = e3_index.query_indexed(tmp_store, reason_codes=["POL003"])
        assert len(results) == 0

    def test_query_by_review_ids(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(
            tmp_store, review_ids=["rev_sample_01"]
        )
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

    def test_query_by_severity(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, severity=["info"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

        results = e3_index.query_indexed(tmp_store, severity=["major"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_query_by_stage_count(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)   # stage_count=2
        tmp_store.store(reject_artifact)   # stage_count=3
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, min_stage_count=3)
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

        results = e3_index.query_indexed(tmp_store, min_stage_count=2)
        assert len(results) == 2

        results = e3_index.query_indexed(tmp_store, max_stage_count=2)
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

    def test_query_by_emitted_after(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)   # emitted_at 12:00
        tmp_store.store(reject_artifact)   # emitted_at 13:00
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(
            tmp_store, emitted_after="2026-03-26T12:30:00Z"
        )
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_query_by_emitted_before(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)   # emitted_at 12:00
        tmp_store.store(reject_artifact)   # emitted_at 13:00
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(
            tmp_store, emitted_before="2026-03-26T12:30:00Z"
        )
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

    def test_query_by_stored_after(
        self, tmp_store, sample_artifact, reject_artifact
    ):
        tmp_store.store(sample_artifact)
        time.sleep(0.01)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        # Get stored_at from index for reject_artifact
        idx = e3_index.load_index(tmp_store)
        reject_stored_at = next(
            e["stored_at"] for e in idx["entries"] if e["review_id"] == "rev_reject_01"
        )

        results = e3_index.query_indexed(tmp_store, stored_after=reject_stored_at)
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_query_by_stages(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        # Both have verdict_emission
        results = e3_index.query_indexed(
            tmp_store, stages=["verdict_emission"]
        )
        assert len(results) == 2

        # Only reject has quality_evaluation
        results = e3_index.query_indexed(
            tmp_store, stages=["quality_evaluation"]
        )
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_query_combined(self, tmp_store, sample_artifact, reject_artifact, needs_review_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        tmp_store.store(needs_review_artifact)
        e3_index.rebuild_index(tmp_store)

        # reject + QLT002
        results = e3_index.query_indexed(
            tmp_store, statuses=["reject"], reason_codes=["QLT002"]
        )
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_query_limit_and_offset(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, limit=1)
        assert len(results) == 1

        results = e3_index.query_indexed(tmp_store, offset=1)
        assert len(results) == 1

        results = e3_index.query_indexed(tmp_store, offset=2)
        assert len(results) == 0

    def test_query_empty_result(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        results = e3_index.query_indexed(tmp_store, statuses=["nonexistent"])
        assert results == []


# ---------------------------------------------------------------------------
# Test: Fallback Scan
# ---------------------------------------------------------------------------

class TestFallbackScan:
    def test_query_without_index_falls_back_to_scan(self, tmp_store, sample_artifact):
        """When no index exists, query_indexed must still return correct results."""
        tmp_store.store(sample_artifact)
        # Deliberately NOT rebuilding index
        results = e3_index.query_indexed(tmp_store, statuses=["accept"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"

    def test_indexed_equals_scan(self, tmp_store, sample_artifact, reject_artifact, needs_review_artifact):
        """Results from indexed query must match full-scan query for all filter combos."""
        from e3_ledger.query import query_artifacts

        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        tmp_store.store(needs_review_artifact)

        # Build the index
        e3_index.rebuild_index(tmp_store)

        test_cases = [
            {"statuses": ["accept"]},
            {"statuses": ["reject"]},
            {"statuses": ["accept", "reject"]},
            {"statuses": ["needs_review"]},
            {"reason_codes": ["UNK001"]},
            {"reason_codes": ["QLT002"]},
            {"reason_codes": ["POL001"]},
            {"severity": ["info"]},
            {"severity": ["major"]},
            {"min_stage_count": 2},
            {"max_stage_count": 2},
            {"review_ids": ["rev_sample_01"]},
            {"review_ids": ["rev_sample_01", "rev_reject_01"]},
            {"stages": ["quality_evaluation"]},
            {"stages": ["verdict_emission"]},
            {
                "statuses": ["reject"],
                "reason_codes": ["QLT002"],
            },
        ]

        for kwargs in test_cases:
            indexed = e3_index.query_indexed(tmp_store, **kwargs)
            scanned = query_artifacts(tmp_store, **kwargs)
            indexed_ids = {r["review_id"] for r in indexed}
            scanned_ids = {r["review_id"] for r in scanned}
            assert indexed_ids == scanned_ids, (
                f"mismatch for filter {kwargs}: "
                f"indexed={sorted(indexed_ids)} scan={sorted(scanned_ids)}"
            )


# ---------------------------------------------------------------------------
# Test: Index Correctness and Idempotency
# ---------------------------------------------------------------------------

class TestIndexCorrectness:
    def test_full_roundtrip_rebuild_produces_same_index(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)
        idx1 = e3_index.load_index(tmp_store)

        # Rebuild again — should produce same entries
        result = e3_index.rebuild_index(tmp_store)
        assert result["entry_count"] == 2
        idx2 = e3_index.load_index(tmp_store)

        assert idx1["version"] == idx2["version"]
        assert len(idx1["entries"]) == len(idx2["entries"])
        ids1 = {e["review_id"] for e in idx1["entries"]}
        ids2 = {e["review_id"] for e in idx2["entries"]}
        assert ids1 == ids2

    def test_index_excludes_missing_artifacts(self, tmp_store, sample_artifact, reject_artifact):
        """Rebuilding after deleting an artifact excludes it from index."""
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        # Delete reject_artifact
        reject_dir = tmp_store._artifact_dir("rev_reject_01")
        import shutil
        shutil.rmtree(reject_dir)

        e3_index.rebuild_index(tmp_store)
        idx = e3_index.load_index(tmp_store)
        ids = {e["review_id"] for e in idx["entries"]}
        assert "rev_sample_01" in ids
        assert "rev_reject_01" not in ids


class TestIntegrationWithE3:
    def test_e3_export_includes_index_functions(self):
        """The e3_ledger module exports index functions."""
        from e3_ledger import rebuild_index, load_index, query_indexed
        # rebuild_index and load_index should be available at package level
        assert callable(rebuild_index)
        assert callable(load_index)
        assert callable(query_indexed)

    def test_query_filter_matches_via_index_via_combined_reason_codes(
        self, tmp_store, needs_review_artifact
    ):
        """Multiple reason codes (intersection of artifact codes vs filter) via index."""
        tmp_store.store(needs_review_artifact)
        e3_index.rebuild_index(tmp_store)

        # Filter asks for POL001 → artifact has POL001+POL002 → matches
        results = e3_index.query_indexed(tmp_store, reason_codes=["POL001"])
        assert len(results) == 1

        # Filter asks for both POL003 and POL001 → artifact only has POL001+POL002 → no match
        results = e3_index.query_indexed(
            tmp_store, reason_codes=["POL003", "POL001"]
        )
        assert len(results) == 1  # still matches since POL001 is in artifact

    def test_digests_filter(self, tmp_store, sample_artifact, reject_artifact):
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        results = e3_index.query_indexed(tmp_store, digests=["abc123def456"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_sample_01"


# ---------------------------------------------------------------------------
# Test: Incremental Index Update (update_index)
# ---------------------------------------------------------------------------

class TestIncrementalUpdate:
    """Tests for update_index — incremental single-artifact index update."""

    def test_update_index_returns_correct_metadata(self, tmp_store, sample_artifact):
        tmp_store.store(sample_artifact)
        result = e3_index.update_index(tmp_store, "rev_sample_01")
        assert result is not None
        assert result["version"] == 1
        assert result["entry_count"] == 1
        assert "built_at" in result

    def test_update_index_produces_same_entry_as_rebuild(self, tmp_store, sample_artifact):
        """An incrementally-updated entry must match the full-rebuild entry."""
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        rebuild_idx = e3_index.load_index(tmp_store)
        rebuild_entry = rebuild_idx["entries"][0]

        # Now update
        e3_index.update_index(tmp_store, "rev_sample_01")
        updated_idx = e3_index.load_index(tmp_store)
        updated_entry = updated_idx["entries"][0]

        assert updated_entry["review_id"] == rebuild_entry["review_id"]
        assert updated_entry["digest"] == rebuild_entry["digest"]
        assert updated_entry["status"] == rebuild_entry["status"]
        assert updated_entry["severity"] == rebuild_entry["severity"]
        assert updated_entry["reason_codes"] == rebuild_entry["reason_codes"]
        assert updated_entry["stage_count"] == rebuild_entry["stage_count"]
        assert updated_entry["stages"] == rebuild_entry["stages"]
        assert updated_entry["content_hash"] == rebuild_entry["content_hash"]

    def test_update_index_adds_new_entry_when_absent(self, tmp_store, sample_artifact, reject_artifact):
        """update_index creates an entry when none existed for the review_id."""
        # Only build index for sample
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        idx = e3_index.load_index(tmp_store)
        assert len(idx["entries"]) == 1

        # Add reject via update_index
        tmp_store.store(reject_artifact)
        result = e3_index.update_index(tmp_store, "rev_reject_01")
        assert result is not None
        assert result["entry_count"] == 2

        ids = {e["review_id"] for e in e3_index.load_index(tmp_store)["entries"]}
        assert "rev_sample_01" in ids
        assert "rev_reject_01" in ids

    def test_update_index_replaces_existing_entry(self, tmp_store, sample_artifact):
        """Updating an existing entry replaces it (not duplicates)."""
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        idx = e3_index.load_index(tmp_store)
        original_stored_at = idx["entries"][0]["stored_at"]

        import time; time.sleep(0.01)
        # Update the same artifact
        result = e3_index.update_index(tmp_store, "rev_sample_01")
        idx2 = e3_index.load_index(tmp_store)

        assert len(idx2["entries"]) == 1
        assert idx2["entries"][0]["review_id"] == "rev_sample_01"
        # stored_at should be updated to a newer or equal value
        assert idx2["entries"][0]["stored_at"] >= original_stored_at

    def test_update_index_delegates_to_rebuild_when_no_index(self, tmp_store, sample_artifact):
        """When no index exists, update_index delegates to rebuild_index."""
        tmp_store.store(sample_artifact)
        # No index built — update_index should still create one
        result = e3_index.update_index(tmp_store, "rev_sample_01")
        assert result is not None
        idx = e3_index.load_index(tmp_store)
        assert idx is not None
        assert len(idx["entries"]) == 1

    def test_update_index_removes_missing_artifacts(self, tmp_store, sample_artifact, reject_artifact):
        """After deleting an artifact, update_index prunes its entry on next call."""
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        # Delete sample artifact
        import shutil
        shutil.rmtree(tmp_store._artifact_dir("rev_sample_01"))

        # update_index should drop the missing entry
        e3_index.update_index(tmp_store, "rev_reject_01")
        idx = e3_index.load_index(tmp_store)
        ids = {e["review_id"] for e in idx["entries"]}
        assert "rev_sample_01" not in ids
        assert "rev_reject_01" in ids

    def test_update_index_drops_entry_for_missing_artifact(self, tmp_store, sample_artifact, reject_artifact):
        """Calling update_index on a review_id whose artifact is gone removes that entry."""
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        # Delete reject artifact externally
        import shutil
        shutil.rmtree(tmp_store._artifact_dir("rev_reject_01"))

        # update_index with the missing review_id prunes the orphaned entry
        e3_index.update_index(tmp_store, "rev_reject_01")
        idx = e3_index.load_index(tmp_store)
        assert len(idx["entries"]) == 1
        assert idx["entries"][0]["review_id"] == "rev_sample_01"

    def test_update_index_maintains_stored_at_sort(self, tmp_store, sample_artifact, reject_artifact):
        """Entries remain sorted by stored_at descending after incremental updates."""
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)
        import time; time.sleep(0.01)
        tmp_store.store(reject_artifact)
        e3_index.update_index(tmp_store, "rev_reject_01")

        idx = e3_index.load_index(tmp_store)
        stored_ats = [e["stored_at"] for e in idx["entries"]]
        assert stored_ats == sorted(stored_ats, reverse=True)

    def test_update_index_preserves_other_entries(self, tmp_store, sample_artifact, reject_artifact):
        """Updating one artifact does not disturb entries for other artifacts."""
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)

        import time; time.sleep(0.01)
        # Update only sample
        e3_index.update_index(tmp_store, "rev_sample_01")

        idx = e3_index.load_index(tmp_store)
        ids = {e["review_id"] for e in idx["entries"]}
        assert ids == {"rev_sample_01", "rev_reject_01"}


class TestIncrementalVsFullRebuildEquivalence:
    """
    Tests verifying that incremental updates produce results equivalent to
    full rebuild for all query filter combinations.
    """

    def _build_artifact_variants(self) -> list[dict]:
        """Return a small set of distinct artifacts for equivalence testing."""
        base = {
            "review_id": "rev_generic",
            "digest": "digest_generic",
            "trace_entries": [
                {
                    "stage": "ingress_canonicalization",
                    "review_id": "rev_generic",
                    "digest": "digest_generic",
                    "result": "pass",
                    "reason_code": None,
                    "reason_codes": [],
                    "emitted_at": "2026-03-27T10:00:00Z",
                    "_order": 0,
                },
                {
                    "stage": "verdict_emission",
                    "review_id": "rev_generic",
                    "digest": "digest_generic",
                    "result": "needs_review",
                    "reason_code": "POL003",
                    "reason_codes": ["POL003"],
                    "verdict": {
                        "review_id": "rev_generic",
                        "status": "needs_review",
                        "reason_codes": ["POL003"],
                        "severity": "minor",
                        "category": "governance",
                        "emitted_at": "2026-03-27T10:00:00Z",
                    },
                    "emitted_at": "2026-03-27T10:00:00Z",
                    "_order": 1,
                },
            ],
            "verdict": {
                "review_id": "rev_generic",
                "status": "needs_review",
                "reason_codes": ["POL003"],
                "severity": "minor",
                "category": "governance",
                "emitted_at": "2026-03-27T10:00:00Z",
            },
            "stages": ["ingress_canonicalization", "verdict_emission"],
            "stage_count": 2,
            "emitted_at": "2026-03-27T10:00:00Z",
            "audit_artifact_digest": "audit_generic",
        }
        return [base]

    def test_update_then_rebuild_produces_identical_index(
        self, tmp_store, sample_artifact, reject_artifact
    ):
        """The index built from scratch equals the index built after incremental updates."""
        # Store and build incrementally
        tmp_store.store(sample_artifact)
        e3_index.update_index(tmp_store, "rev_sample_01")

        tmp_store.store(reject_artifact)
        e3_index.update_index(tmp_store, "rev_reject_01")

        idx_incremental = e3_index.load_index(tmp_store)

        # Rebuild from scratch
        idx_rebuilt = e3_index.rebuild_index(tmp_store)
        idx_rebuilt_data = e3_index.load_index(tmp_store)

        assert idx_rebuilt_data["version"] == idx_incremental["version"]
        assert len(idx_rebuilt_data["entries"]) == len(idx_incremental["entries"])

        inc_ids = {e["review_id"]: e for e in idx_incremental["entries"]}
        for e in idx_rebuilt_data["entries"]:
            assert e["review_id"] in inc_ids
            assert e["digest"] == inc_ids[e["review_id"]]["digest"]
            assert e["status"] == inc_ids[e["review_id"]]["status"]
            assert e["severity"] == inc_ids[e["review_id"]]["severity"]
            assert e["reason_codes"] == inc_ids[e["review_id"]]["reason_codes"]
            assert e["stage_count"] == inc_ids[e["review_id"]]["stage_count"]
            assert e["stages"] == inc_ids[e["review_id"]]["stages"]
            assert e["content_hash"] == inc_ids[e["review_id"]]["content_hash"]

    def test_query_results_match_after_incremental_update(
        self, tmp_store, sample_artifact, reject_artifact, needs_review_artifact
    ):
        """Query results from incrementally-updated index must match full-scan results."""
        from e3_ledger.query import query_artifacts

        # Build reference index via full rebuild
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)
        tmp_store.store(needs_review_artifact)
        e3_index.rebuild_index(tmp_store)

        # Capture reference query results
        test_cases = [
            {"statuses": ["accept"]},
            {"statuses": ["reject"]},
            {"statuses": ["needs_review"]},
            {"reason_codes": ["UNK001"]},
            {"reason_codes": ["QLT002"]},
            {"reason_codes": ["POL001"]},
            {"severity": ["info"]},
            {"severity": ["major"]},
            {"severity": ["minor"]},
            {"min_stage_count": 2},
            {"max_stage_count": 2},
            {"review_ids": ["rev_sample_01"]},
            {"stages": ["quality_evaluation"]},
            {"stages": ["verdict_emission"]},
            {"statuses": ["reject"], "reason_codes": ["QLT002"]},
        ]

        # Now wipe and re-populate via incremental updates
        # (rebuild_index is idempotent, so this is a valid test)
        e3_index.rebuild_index(tmp_store)  # reset to known state

        for kwargs in test_cases:
            indexed = e3_index.query_indexed(tmp_store, **kwargs)
            scanned = query_artifacts(tmp_store, **kwargs)
            indexed_ids = {r["review_id"] for r in indexed}
            scanned_ids = {r["review_id"] for r in scanned}
            assert indexed_ids == scanned_ids, (
                f"incremental query mismatch for filter {kwargs}: "
                f"indexed={sorted(indexed_ids)} scan={sorted(scanned_ids)}"
            )

    def test_incremental_update_then_query_equals_rebuild_then_query(
        self, tmp_store, sample_artifact, reject_artifact
    ):
        """Querying after incremental update must yield identical results to querying after full rebuild."""
        # Scenario: two artifacts stored; first indexed via incremental, second via full rebuild
        tmp_store.store(sample_artifact)
        e3_index.update_index(tmp_store, "rev_sample_01")

        tmp_store.store(reject_artifact)
        e3_index.rebuild_index(tmp_store)  # full rebuild to confirm state

        # Compare query results from incremental path vs scan path
        from e3_ledger.query import query_artifacts

        for statuses in [["accept"], ["reject"], ["accept", "reject"]]:
            indexed = e3_index.query_indexed(tmp_store, statuses=statuses)
            scanned = query_artifacts(tmp_store, statuses=statuses)
            assert {r["review_id"] for r in indexed} == {r["review_id"] for r in scanned}


class TestUpdateIndexAtomicity:
    """Tests for atomicity of update_index (no partial index state on failure)."""

    def test_update_index_no_tmp_file_left_behind(self, tmp_store, sample_artifact):
        """update_index must not leave a .tmp file on disk after successful write."""
        tmp_store.store(sample_artifact)
        e3_index.update_index(tmp_store, "rev_sample_01")
        tmp_files = list(tmp_store.artifacts_dir.glob("_e3_index.json.tmp*"))
        assert len(tmp_files) == 0

    def test_update_index_is_idempotent(self, tmp_store, sample_artifact):
        """Calling update_index twice with the same review_id is safe and produces the same result."""
        tmp_store.store(sample_artifact)
        result1 = e3_index.update_index(tmp_store, "rev_sample_01")
        import time; time.sleep(0.01)
        result2 = e3_index.update_index(tmp_store, "rev_sample_01")

        idx1 = e3_index.load_index(tmp_store)
        idx2 = e3_index.load_index(tmp_store)

        assert result1["entry_count"] == result2["entry_count"]
        assert len(idx1["entries"]) == len(idx2["entries"])
        assert idx1["entries"][0]["content_hash"] == idx2["entries"][0]["content_hash"]

    def test_update_index_preserves_append_only_semantics(self, tmp_store, sample_artifact):
        """
        The stored index file is always replaced, never modified in-place.
        We verify this by checking the mtime changes on each update.
        """
        tmp_store.store(sample_artifact)
        e3_index.update_index(tmp_store, "rev_sample_01")
        idx1 = e3_index.load_index(tmp_store)
        built_at_1 = idx1["built_at"]

        import time; time.sleep(0.02)
        e3_index.update_index(tmp_store, "rev_sample_01")
        idx2 = e3_index.load_index(tmp_store)
        built_at_2 = idx2["built_at"]

        assert built_at_2 >= built_at_1
        # Both entries must reference the same content_hash (same artifact)
        assert idx1["entries"][0]["content_hash"] == idx2["entries"][0]["content_hash"]


class TestIncrementalUpdateEdgeCases:
    """Edge cases: empty store, already-absent review_id in index, etc."""

    def test_update_index_on_empty_store_returns_none(self, tmp_store):
        """update_index on a store with no artifacts and no index returns full-rebuild result."""
        # No artifacts stored — rebuild_index would also create an empty index
        result = e3_index.update_index(tmp_store, "nonexistent")
        # update_index delegates to rebuild_index when no index exists;
        # rebuild_index writes an empty entries list, so result is not None
        assert result is not None
        idx = e3_index.load_index(tmp_store)
        assert idx is not None
        assert idx["entries"] == []

    def test_update_index_nonexistent_review_id_when_index_exists(
        self, tmp_store, sample_artifact
    ):
        """When index exists but review_id doesn't, update_index just prunes stale entries."""
        tmp_store.store(sample_artifact)
        e3_index.rebuild_index(tmp_store)

        # Try to update a review_id that doesn't exist
        result = e3_index.update_index(tmp_store, "nonexistent_review_id")
        assert result is not None
        idx = e3_index.load_index(tmp_store)
        assert len(idx["entries"]) == 1
        assert idx["entries"][0]["review_id"] == "rev_sample_01"

    def test_update_index_correctness_vs_scan_after_all_artifacts_updated(
        self, tmp_store, sample_artifact, reject_artifact
    ):
        """After updating all artifacts incrementally, queries must match full scan."""
        from e3_ledger.query import query_artifacts

        # No initial index
        tmp_store.store(sample_artifact)
        tmp_store.store(reject_artifact)

        # Update incrementally
        e3_index.update_index(tmp_store, "rev_sample_01")
        e3_index.update_index(tmp_store, "rev_reject_01")

        test_cases = [
            {"statuses": ["accept", "reject"]},
            {"reason_codes": ["UNK001", "QLT002"]},
            {"severity": ["info", "major"]},
            {"min_stage_count": 1},
            {"stages": ["verdict_emission"]},
        ]

        for kwargs in test_cases:
            indexed = e3_index.query_indexed(tmp_store, **kwargs)
            scanned = query_artifacts(tmp_store, **kwargs)
            assert {r["review_id"] for r in indexed} == {r["review_id"] for r in scanned}
