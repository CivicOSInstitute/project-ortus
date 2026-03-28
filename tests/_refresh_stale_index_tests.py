"""
K7: Auto-Refresh Helper Tests (refresh_stale_index)

Run with: pytest tests/test_e3_ledger_query_index.py -v -k refresh
Or:      pytest tests/_refresh_stale_index_tests.py -v
"""

import os
import time

import pytest

from src.e3_ledger import index as e3_index


# ---------------------------------------------------------------------------
# Fixtures (self-contained — mirrored from test_e3_ledger_query_index.py)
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
# K7: Auto-Refresh Helper Tests
# ---------------------------------------------------------------------------

class TestRefreshStaleIndex:
    """Tests for refresh_stale_index — explicit staleness auto-refresh helper."""

    def test_refresh_stale_index_is_exported(self):
        from src.e3_ledger import refresh_stale_index
        assert callable(refresh_stale_index)

    def test_refresh_absent_index_triggers_full_rebuild(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "full"
        assert result["state"] == "fresh"
        assert result["refreshed_count"] == 0
        assert result["stale_review_ids"] == []
        assert e3_index.get_index_staleness(store)["state"] == "fresh"

    def test_refresh_corrupt_index_triggers_full_rebuild(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        index_path = store.artifacts_dir / "_e3_index.json"
        index_path.write_text("not valid json{", encoding="utf-8")
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "full"
        assert result["state"] == "fresh"
        assert e3_index.get_index_staleness(store)["state"] == "fresh"

    def test_refresh_stale_index_incremental(self, tmp_path, sample_artifact, reject_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)
        assert e3_index.get_index_staleness(store)["state"] == "stale"
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "incremental"
        assert result["state"] == "fresh"
        assert result["refreshed_count"] == 1
        assert result["stale_review_ids"] == []
        assert e3_index.get_index_staleness(store)["state"] == "fresh"

    def test_refresh_multiple_stale_artifacts(
        self, tmp_path, sample_artifact, reject_artifact, needs_review_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)
        store.store(needs_review_artifact)
        assert e3_index.get_index_staleness(store)["state"] == "stale"
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "incremental"
        assert result["state"] == "fresh"
        assert result["refreshed_count"] == 2
        assert result["stale_review_ids"] == []
        assert e3_index.get_index_staleness(store)["state"] == "fresh"

    def test_refresh_fresh_index_returns_none_action(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        assert e3_index.get_index_staleness(store)["state"] == "fresh"
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "none"
        assert result["state"] == "fresh"
        assert result["refreshed_count"] == 0
        assert result["stale_review_ids"] == []
        idx_before = e3_index.load_index(store)
        built_at_before = idx_before["built_at"]
        time.sleep(0.02)
        result2 = e3_index.refresh_stale_index(store)
        idx_after = e3_index.load_index(store)
        assert idx_after["built_at"] == built_at_before

    def test_refresh_idempotent_multiple_calls(
        self, tmp_path, sample_artifact, reject_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)
        result1 = e3_index.refresh_stale_index(store)
        assert result1["action"] == "incremental"
        assert result1["state"] == "fresh"
        result2 = e3_index.refresh_stale_index(store)
        assert result2["action"] == "none"
        assert result2["state"] == "fresh"
        result3 = e3_index.refresh_stale_index(store)
        assert result3["action"] == "none"
        assert e3_index.get_index_staleness(store)["state"] == "fresh"
        idx = e3_index.load_index(store)
        assert len(idx["entries"]) == 2

    def test_refresh_reports_correct_entry_count(
        self, tmp_path, sample_artifact, reject_artifact, needs_review_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)
        store.store(needs_review_artifact)
        result = e3_index.refresh_stale_index(store)
        assert result["entry_count"] == 3
        idx = e3_index.load_index(store)
        assert len(idx["entries"]) == 3

    def test_refresh_after_store_without_index(
        self, tmp_path, sample_artifact, reject_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        store.store(reject_artifact)
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "incremental"
        assert result["refreshed_count"] == 1
        results = e3_index.query_indexed(store, statuses=["reject"])
        assert len(results) == 1
        assert results[0]["review_id"] == "rev_reject_01"

    def test_refresh_empty_store_absent_index(self, tmp_path):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "full"
        assert result["state"] == "fresh"
        assert result["entry_count"] == 0

    def test_refresh_empty_store_fresh_index(self, tmp_path):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        e3_index.rebuild_index(store)
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "none"
        assert result["state"] == "fresh"


class TestRefreshIdempotency:
    """Idempotency and audit-safety properties of refresh_stale_index."""

    def test_refresh_preserves_fresh_index_on_noop(self, tmp_path, sample_artifact):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        content_before = (store.artifacts_dir / "_e3_index.json").read_bytes()
        time.sleep(0.02)
        result = e3_index.refresh_stale_index(store)
        assert result["action"] == "none"
        content_after = (store.artifacts_dir / "_e3_index.json").read_bytes()
        assert content_before == content_after

    def test_refresh_after_each_store_equals_rebuild(
        self, tmp_path, sample_artifact, reject_artifact, needs_review_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.refresh_stale_index(store)
        store.store(reject_artifact)
        e3_index.refresh_stale_index(store)
        store.store(needs_review_artifact)
        e3_index.refresh_stale_index(store)
        idx_incremental = e3_index.load_index(store)
        e3_index.rebuild_index(store)
        idx_rebuilt = e3_index.load_index(store)
        assert len(idx_incremental["entries"]) == len(idx_rebuilt["entries"])
        inc_ids = {e["review_id"] for e in idx_incremental["entries"]}
        rebuilt_ids = {e["review_id"] for e in idx_rebuilt["entries"]}
        assert inc_ids == rebuilt_ids
        inc_by_id = {e["review_id"]: e for e in idx_incremental["entries"]}
        for e in idx_rebuilt["entries"]:
            assert e["content_hash"] == inc_by_id[e["review_id"]]["content_hash"]

    def test_refresh_query_equivalence_after_refresh(
        self, tmp_path, sample_artifact, reject_artifact, needs_review_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        from src.e3_ledger.query import query_artifacts
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        store.store(reject_artifact)
        store.store(needs_review_artifact)
        e3_index.refresh_stale_index(store)
        test_cases = [
            {"statuses": ["accept"]},
            {"statuses": ["reject"]},
            {"statuses": ["needs_review"]},
            {"reason_codes": ["UNK001"]},
            {"reason_codes": ["QLT002"]},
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
        for kwargs in test_cases:
            indexed = e3_index.query_indexed(store, **kwargs)
            scanned = query_artifacts(store, **kwargs)
            assert {r["review_id"] for r in indexed} == {r["review_id"] for r in scanned}, (
                f"query mismatch for {kwargs}"
            )

    def test_refresh_deterministic_multiple_stores(
        self, tmp_path, sample_artifact, reject_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore

        def setup(path):
            s = ArtifactStore(path)
            s.store(sample_artifact)
            s.store(reject_artifact)
            e3_index.refresh_stale_index(s)
            return e3_index.load_index(s)

        idx_a = setup(tmp_path / "store_a")
        idx_b = setup(tmp_path / "store_b")
        assert len(idx_a["entries"]) == len(idx_b["entries"])
        ids_a = sorted(e["review_id"] for e in idx_a["entries"])
        ids_b = sorted(e["review_id"] for e in idx_b["entries"])
        assert ids_a == ids_b

    def test_refresh_no_hidden_state_or_side_effects(
        self, tmp_path, sample_artifact, reject_artifact
    ):
        from src.e3_ledger.persist import ArtifactStore
        store = ArtifactStore(tmp_path / "store")
        store.store(sample_artifact)
        e3_index.rebuild_index(store)
        artifact_dirs_before = set()
        for root, dirs, files in os.walk(store.artifacts_dir):
            for d in dirs:
                artifact_dirs_before.add(os.path.join(root, d))
        store.store(reject_artifact)
        result = e3_index.refresh_stale_index(store)
        artifact_dirs_after = set()
        for root, dirs, files in os.walk(store.artifacts_dir):
            for d in dirs:
                artifact_dirs_after.add(os.path.join(root, d))
        new_dirs = artifact_dirs_after - artifact_dirs_before
        assert any("rev_reject_01" in d for d in new_dirs)
        assert len(new_dirs) == 1
        assert result["state"] == "fresh"
        assert result["refreshed_count"] == 1
