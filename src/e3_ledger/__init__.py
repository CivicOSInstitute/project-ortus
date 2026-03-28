"""
E3 — Evidence Ledger (MVP).

Immutable persistence and retrieval of DRK review artifacts by review_id and digest.

Run tests:
  pytest tests/test_e3_ledger.py tests/test_e3_ledger_query_index.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict
"""

from e3_ledger.persist import (
    ArtifactStore,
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

from e3_ledger.index import (
    rebuild_index,
    load_index,
    update_index,
    query_indexed,
    get_index_staleness,
    refresh_stale_index,
)

__all__ = [
    # persist
    "ArtifactStore",
    "store_artifact",
    "load_artifact",
    "list_artifacts",
    "artifact_exists",
    "digest_for_review",
    # query
    "QueryFilter",
    "query_artifacts",
    "replay_audit_trace",
    "get_artifact_history",
    # index (I4)
    "rebuild_index",
    "load_index",
    "update_index",
    "query_indexed",
    "get_index_staleness",
    "refresh_stale_index",
]
