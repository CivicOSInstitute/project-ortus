"""
K1: Staleness Detection Tests — appended to test_e3_ledger_query_index.py
Run with: pytest tests/test_e3_ledger_query_index.py -v -k staleness
"""

import json
import time
import shutil
import pytest
from src.e3_ledger import index as e3_index


# ---------------------------------------------------------------------------
# Fixtures (re-declared here for self-contained run)
# ---------------------------------------------------------------------------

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
# Test: Index Staleness Detection (K1)
# ---------------------------------------------------------------------------

class TestIndexStaleness:
    """Tests for get_index_staleness — staleness detection marker."""

    def test_stale_when_no_index_exists(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        s = e3_index.get_index_staleness(store)
        assert s["state"] == "absent"
        assert s["indexed_count"] == 0
        assert s["store_count"] == 1
        assert s["stale_review_ids"] == []
        assert "no index file" in s["detail"]

    def test_fresh_after_full_rebuild(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        s = e3_index.get_index_staleness(store)
        assert s["state"] == "fresh"
        assert s["indexed_count"] == 1
        assert s["store_count"] == 1
        assert s["stale_review_ids"] == []
        assert "built" in s["detail"]

    def test_fresh_after_incremental_update(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.update_index(store, "rev_sample_01")
        s = e3_index.get_index_staleness(store)
        assert s["state"] == "fresh"
        assert s["indexed_count"] == 1
        assert s["store_count"] == 1

    def test_stale_after_store_without_index_update(
        self, tmp_path, sample_artifact, reject_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)

        s = e3_index.get_index_staleness(store)
        assert s["state"] == "stale"
        assert s["indexed_count"] == 1
        assert s["store_count"] == 2
        assert s["stale_review_ids"] == ["rev_reject_01"]
        assert "rev_reject_01" in s["detail"]

    def test_stale_with_many_stale_artifacts(
        self, tmp_path, sample_artifact, reject_artifact, needs_review_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)
        store.store(needs_review_artifact)

        s = e3_index.get_index_staleness(store)
        assert s["state"] == "stale"
        assert set(s["stale_review_ids"]) == {"rev_reject_01", "rev_review_01"}
        assert "rev_reject_01" in s["detail"]
        assert "rev_review_01" in s["detail"]
        assert "..." not in s["detail"]

    def test_corrupt_index_file(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        index_path = store.artifacts_dir / "_e3_index.json"
        index_path.write_text("not valid json{", encoding="utf-8")

        s = e3_index.get_index_staleness(store)
        assert s["state"] == "corrupt"
        assert "corrupt" in s["detail"]

    def test_wrong_version_index_file(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        index_path = store.artifacts_dir / "_e3_index.json"
        index_path.write_text(
            json.dumps({"version": 99, "built_at": "", "entries": []}),
            encoding="utf-8",
        )

        s = e3_index.get_index_staleness(store)
        assert s["state"] == "corrupt"

    def test_empty_store_with_no_index(self, tmp_path):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        s = e3_index.get_index_staleness(store)
        assert s["state"] == "absent"
        assert s["indexed_count"] == 0
        assert s["store_count"] == 0
        assert s["stale_review_ids"] == []

    def test_empty_store_after_rebuild(self, tmp_path):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        e3_index.rebuild_index(store)
        s = e3_index.get_index_staleness(store)
        assert s["state"] == "fresh"
        assert s["indexed_count"] == 0
        assert s["store_count"] == 0
        assert s["stale_review_ids"] == []

    def test_stale_review_ids_sorted_alphanumeric(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        extra = dict(sample_artifact)
        extra["review_id"] = "rev_zz_top"
        extra["digest"] = "digest_zz"
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(extra)

        s = e3_index.get_index_staleness(store)
        assert s["stale_review_ids"] == sorted(s["stale_review_ids"])

    def test_built_at_matches_index(self, tmp_path, sample_artifact, reject_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        time.sleep(0.02)
        store.store(reject_artifact)
        e3_index.rebuild_index(store)

        s = e3_index.get_index_staleness(store)
        idx = e3_index.load_index(store)
        assert s["built_at"] == idx["built_at"]


class TestIndexStalenessIntegration:
    """Integration: staleness detection with the full e3_ledger package."""

    def test_get_index_staleness_exported_from_e3_ledger(self):
        from src.e3_ledger import get_index_staleness
        assert callable(get_index_staleness)

    def test_stale_triggers_incremental_refresh(self, tmp_path, sample_artifact, reject_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)

        store.store(reject_artifact)
        s = e3_index.get_index_staleness(store)
        assert s["state"] == "stale"
        assert "rev_reject_01" in s["stale_review_ids"]

        for rid in s["stale_review_ids"]:
            e3_index.update_index(store, rid)

        s2 = e3_index.get_index_staleness(store)
        assert s2["state"] == "fresh"
        assert s2["stale_review_ids"] == []

    def test_full_rebuild_clears_staleness(self, tmp_path, sample_artifact, reject_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)

        store.store(reject_artifact)
        s = e3_index.get_index_staleness(store)
        assert s["state"] == "stale"

        e3_index.rebuild_index(store)
        s2 = e3_index.get_index_staleness(store)
        assert s2["state"] == "fresh"

    def test_indexed_review_ids_in_index_file(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)

        idx = e3_index.load_index(store)
        assert "indexed_review_ids" in idx
        assert idx["indexed_review_ids"] == ["rev_sample_01"]

    def test_indexed_review_ids_updated_after_incremental(
        self, tmp_path, sample_artifact, reject_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)
        e3_index.update_index(store, "rev_reject_01")

        idx = e3_index.load_index(store)
        assert set(idx["indexed_review_ids"]) == {"rev_sample_01", "rev_reject_01"}

    def test_backward_compat_old_index_without_indexed_review_ids(
        self, tmp_path, sample_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)

        idx = e3_index.load_index(store)
        del idx["indexed_review_ids"]
        index_path = store.artifacts_dir / "_e3_index.json"
        index_path.write_text(
            json.dumps(idx, sort_keys=False, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        idx2 = e3_index.load_index(store)
        assert idx2 is not None
        assert set(idx2.get("indexed_review_ids", [])) == {"rev_sample_01"}

        s = e3_index.get_index_staleness(store)
        assert s["state"] == "fresh"
