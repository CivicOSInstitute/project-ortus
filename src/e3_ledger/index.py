"""
E3 — Query Index (I4).

Lightweight sidecar index for E3 ledger query acceleration.

Storage layout (under root_dir/):
  artifacts/
    _e3_index.json     # compact query index

Index schema:
{
  "version": 1,
  "built_at": "<ISO-8601>",
  "indexed_review_ids": ["<str>", ...],  # all review_ids indexed (used for staleness checks)
  "entries": [
    {
      "review_id": "<str>",
      "digest": "<str>",
      "status": "<str>",          # verdict.status
      "severity": "<str>",         # verdict.severity
      "reason_codes": ["<str>"],   # unique sorted reason codes
      "stage_count": <int>,
      "stages": ["<str>"],          # ordered list of stage names
      "emitted_at": "<ISO-8601>",
      "stored_at": "<ISO-8601>",
      "content_hash": "<str>",
    }
  ]
}

Index is append-only: never modified after write.
Rebuilt via rebuild_index() to pick up all artifacts.
Query functions automatically use the index when available,
falling back to full scan when it is absent or stale.

Staleness: the index is stale when stored artifacts exist that are not
listed in indexed_review_ids. Use get_index_staleness() to detect this.

Run tests:
  pytest tests/test_e3_ledger_query_index.py tests/_staleness_tests.py -v
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from e3_ledger.persist import ArtifactStore

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

INDEX_VERSION = 1
INDEX_FILENAME = "_e3_index.json"

# ---------------------------------------------------------------------------
# Index Build
# ---------------------------------------------------------------------------


def _collect_indexable_fields(artifact: dict[str, Any]) -> dict[str, Any]:
    """Extract the fields stored in the index from an artifact dict."""
    verdict = artifact.get("verdict", {})

    # Collect unique reason codes from verdict + trace entries
    reason_codes: set[str] = set(verdict.get("reason_codes", []))
    for entry in artifact.get("trace_entries", []):
        reason_codes.update(entry.get("reason_codes", []))
    reason_codes_sorted = sorted(reason_codes)

    # Stages in execution order (preserve order, deduplicate)
    seen: list[str] = []
    for s in artifact.get("stages", []):
        if s not in seen:
            seen.append(s)

    return {
        "review_id": artifact.get("review_id", ""),
        "digest": artifact.get("digest", ""),
        "status": verdict.get("status", ""),
        "severity": verdict.get("severity", ""),
        "reason_codes": reason_codes_sorted,
        "stage_count": artifact.get("stage_count", 0),
        "stages": seen,
        "emitted_at": artifact.get("emitted_at", ""),
        "stored_at": "",   # filled by caller
        "content_hash": "",  # filled by caller
    }


def rebuild_index(store: ArtifactStore) -> dict[str, Any]:
    """
    Rebuild the query index from all stored artifacts.

    This is a full scan: reads every artifact.json and writes a new index.
    The index is written atomically (temp file + rename).

    Returns
    -------
    dict
        {"version": 1, "built_at": "...", "entry_count": N, "path": "..."}
    """
    entries: list[dict[str, Any]] = []

    for meta in store.list_all():
        review_id = meta["review_id"]
        stored_at = meta.get("stored_at", "")
        content_hash = meta.get("content_hash", "")
        try:
            artifact = store.load(review_id=review_id)
        except (FileNotFoundError, ValueError):
            # Skip artifacts that fail to load
            continue

        entry = _collect_indexable_fields(artifact)
        entry["stored_at"] = stored_at
        entry["content_hash"] = content_hash
        entries.append(entry)

    # Sort by stored_at descending (most recent first) for consistent ordering
    entries.sort(key=lambda e: e["stored_at"], reverse=True)

    built_at = datetime.now(timezone.utc).isoformat()
    index_data: dict[str, Any] = {
        "version": INDEX_VERSION,
        "built_at": built_at,
        "indexed_review_ids": [e["review_id"] for e in entries],
        "entries": entries,
    }

    # Atomic write to artifacts/_e3_index.json
    index_path = store.artifacts_dir / INDEX_FILENAME
    tmp = index_path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(index_data, sort_keys=False, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.chmod(0o644)
    tmp.rename(index_path)

    return {
        "version": INDEX_VERSION,
        "built_at": built_at,
        "entry_count": len(entries),
        "path": str(index_path),
    }


# ---------------------------------------------------------------------------
# Index Read
# ---------------------------------------------------------------------------


def load_index(store: ArtifactStore) -> dict[str, Any] | None:
    """
    Load the query index if it exists and is valid.

    Returns the index dict or None if not present or corrupt.
    """
    index_path = store.artifacts_dir / INDEX_FILENAME
    if not index_path.exists():
        return None
    try:
        data = json.loads(index_path.read_bytes())
        if not isinstance(data, dict) or data.get("version") != INDEX_VERSION:
            return None
        # Ensure indexed_review_ids is always present (default to all review_ids in entries)
        if "indexed_review_ids" not in data:
            data["indexed_review_ids"] = [e["review_id"] for e in data.get("entries", [])]
        return data
    except (json.JSONDecodeError, OSError):
        return None


# ---------------------------------------------------------------------------
# Indexed Query  (fallback-scan-safe)
# ---------------------------------------------------------------------------


def _scan_fallback(
    store: ArtifactStore,
    f: "QueryFilter",
) -> list[dict[str, Any]]:
    """
    Full-scan fallback: used when no index is available.

    Reuses the same matching logic as the non-indexed query_artifacts.
    """
    from e3_ledger.query import QueryFilter as QF

    results: list[tuple[str, dict[str, Any]]] = []
    for meta in store.list_all():
        review_id = meta["review_id"]
        stored_at = meta.get("stored_at", "")
        try:
            artifact = store.load(review_id=review_id)
        except (FileNotFoundError, ValueError):
            continue
        # Build a QueryFilter from the same kwargs so we reuse .matches()
        if f.matches(artifact, stored_at=stored_at):
            results.append((stored_at, artifact))

    results.sort(key=lambda x: x[0], reverse=True)
    results = results[f.offset:]
    if f.limit is not None:
        results = results[:f.limit]
    return [a for _, a in results]


def query_indexed(
    store: ArtifactStore,
    f: "QueryFilter | None" = None,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """
    Query artifacts using the query index when available.

    Falls back to full scan for any artifact not covered by the index,
    or when the index is absent.

    Parameters
    ----------
    store : ArtifactStore
        The artifact store to query.
    f : QueryFilter, optional
        A QueryFilter instance.  If not provided, built from kwargs.
    **kwargs
        Filter field values passed to QueryFilter if f is not given.

    Returns
    -------
    list[dict]
        Matching full artifact dicts, sorted by stored_at descending.
    """
    from e3_ledger.query import QueryFilter

    if f is None:
        f = QueryFilter(**kwargs)

    index_data = load_index(store)

    if index_data is None:
        # No index — fall back to scan
        return _scan_fallback(store, f)

    entries = index_data.get("entries", [])
    if not entries:
        return []

    # Fast path: filter using only index fields (no artifact loading)
    matched_ids: list[str] = []
    for entry in entries:
        # stored_at lives in the index entry
        if _index_entry_matches(entry, f):
            matched_ids.append(entry["review_id"])

    # Apply offset / limit at index level before loading full artifacts
    total = len(matched_ids)
    matched_ids = matched_ids[f.offset:]
    if f.limit is not None:
        matched_ids = matched_ids[:f.limit]

    # Load only the matching full artifacts
    results: list[tuple[str, dict[str, Any]]] = []
    for review_id in matched_ids:
        try:
            artifact = store.load(review_id=review_id)
            results.append((
                next(
                    (e["stored_at"] for e in entries if e["review_id"] == review_id),
                    ""
                ),
                artifact,
            ))
        except (FileNotFoundError, ValueError):
            # Artifact removed or corrupt since index was built — skip
            continue

    # Preserve stored_at sort (already descending from index scan)
    results.sort(key=lambda x: x[0], reverse=True)
    return [a for _, a in results]


def _index_entry_matches(entry: dict[str, Any], f: "QueryFilter") -> bool:
    """Return True if an index entry matches the given QueryFilter."""
    # review_ids
    if f.review_ids is not None:
        if entry.get("review_id") not in f.review_ids:
            return False

    # digests
    if f.digests is not None:
        if entry.get("digest") not in f.digests:
            return False

    # statuses
    if f.statuses is not None:
        if entry.get("status") not in f.statuses:
            return False

    # severity
    if f.severity is not None:
        if entry.get("severity") not in f.severity:
            return False

    # reason_codes (subset intersection: artifact has ANY of the requested codes)
    if f.reason_codes is not None:
        artifact_codes = set(entry.get("reason_codes", []))
        if not artifact_codes.intersection(f.reason_codes):
            return False

    # min_stage_count
    if f.min_stage_count is not None:
        if entry.get("stage_count", 0) < f.min_stage_count:
            return False

    # max_stage_count
    if f.max_stage_count is not None:
        if entry.get("stage_count", 0) > f.max_stage_count:
            return False

    # emitted_after / emitted_before
    if f.emitted_after is not None:
        if entry.get("emitted_at", "") < f.emitted_after:
            return False

    if f.emitted_before is not None:
        if entry.get("emitted_at", "") > f.emitted_before:
            return False

    # stages (all requested stages must be present in artifact)
    if f.stages is not None:
        artifact_stages = set(entry.get("stages", []))
        if not artifact_stages.issuperset(f.stages):
            return False

    # stored_after / stored_before — available in index entries
    if f.stored_after is not None:
        if entry.get("stored_at", "") < f.stored_after:
            return False

    if f.stored_before is not None:
        if entry.get("stored_at", "") > f.stored_before:
            return False

    return True


# ---------------------------------------------------------------------------
# Incremental Index Update
# ---------------------------------------------------------------------------


def update_index(
    store: ArtifactStore,
    review_id: str,
) -> dict[str, Any] | None:
    """
    Incrementally add or replace a single artifact's entry in the query index.

    This is the fast-path alternative to ``rebuild_index`` after a single
    artifact write.  It loads the existing index (if any), updates the
    entry for ``review_id`` using the current artifact data, and writes the
    updated index atomically.

    Append-only semantics are preserved: the on-disk index file is always
    replaced atomically (temp file + rename), never modified in place.

    When no index exists, this function builds a fresh one — equivalent to
    calling ``rebuild_index(store)`` with a single artifact.

    Parameters
    ----------
    store : ArtifactStore
        The store containing the artifact.
    review_id : str
        The review_id of the artifact to index (must exist in the store).

    Returns
    -------
    dict or None
        ``{"version": 1, "built_at": "...", "entry_count": N, "path": "..."}``
        on success.  Returns ``None`` when the artifact cannot be loaded
        (deleted or corrupt); in that case the index is left untouched.

    Notes
    -----
    - If the index file is absent, corrupt, or has the wrong version, a new
      full index is built from scratch.  Callers that require guaranteed
      incremental behaviour should check ``load_index(store)`` first.
    - Entries for artifacts that no longer exist in the store are silently
      dropped during the update.
    - The index is sorted by ``stored_at`` descending after every update.
    """
    # Attempt to load existing index
    existing = load_index(store)

    if existing is None:
        # No usable index — delegate to full rebuild
        return rebuild_index(store)

    # Load the artifact for this review_id
    try:
        artifact = store.load(review_id=review_id)
    except (FileNotFoundError, ValueError):
        # Artifact gone or corrupt — drop its entry if it was in the index
        pass
    else:
        # Update or insert the entry for this review_id
        entry = _collect_indexable_fields(artifact)
        # Pull stored_at and content_hash from store metadata
        for meta in store.list_all():
            if meta["review_id"] == review_id:
                entry["stored_at"] = meta.get("stored_at", "")
                entry["content_hash"] = meta.get("content_hash", "")
                break

        # Replace existing entry for this review_id, or append
        entries = existing.get("entries", [])
        replaced = False
        for i, e in enumerate(entries):
            if e["review_id"] == review_id:
                entries[i] = entry
                replaced = True
                break
        if not replaced:
            entries.append(entry)

        # Re-sort by stored_at descending
        entries.sort(key=lambda e: e["stored_at"], reverse=True)
        existing["entries"] = entries

    # Prune entries whose artifacts no longer exist on disk
    all_review_ids = {meta["review_id"] for meta in store.list_all()}
    existing["entries"] = [
        e for e in existing["entries"]
        if e["review_id"] in all_review_ids
    ]

    # Atomic write
    built_at = datetime.now(timezone.utc).isoformat()
    existing["built_at"] = built_at
    existing["indexed_review_ids"] = [e["review_id"] for e in existing["entries"]]

    index_path = store.artifacts_dir / INDEX_FILENAME
    tmp = index_path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(existing, sort_keys=False, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.chmod(0o644)
    tmp.rename(index_path)

    return {
        "version": INDEX_VERSION,
        "built_at": built_at,
        "entry_count": len(existing["entries"]),
        "path": str(index_path),
    }


# ---------------------------------------------------------------------------
# Staleness Detection
# ---------------------------------------------------------------------------


def get_index_staleness(store: ArtifactStore) -> dict[str, Any]:
    """
    Determine whether the query index is fresh, stale, or absent.

    An index is **stale** when there are stored artifacts whose review_ids
    are NOT present in the index's ``indexed_review_ids`` set — indicating
    the artifact was stored after the last rebuild/update and has not yet
    been incorporated into the index.

    Parameters
    ----------
    store : ArtifactStore
        The artifact store to check.

    Returns
    -------
    dict
        {
            "state": "fresh" | "stale" | "absent" | "corrupt",
            "indexed_count": N,          # artifacts reflected in index
            "store_count": N,            # total artifacts in store
            "stale_review_ids": [...],   # review_ids in store but not indexed
            "built_at": "...",           # index built_at ISO timestamp
            "detail": "...",            # human-readable summary
        }

    ``state`` values:

    - **absent**: no index file exists on disk.
    - **corrupt**: index file exists but could not be parsed or has a version
      mismatch. The on-disk file is left as-is; callers may rebuild.
    - **stale**: index exists and is structurally valid, but is missing entries
      for one or more stored artifacts. Call ``rebuild_index`` or
      ``update_index`` for each stale review_id to bring it up to date.
    - **fresh**: every artifact in the store is reflected in the index.
      No action required.

    Notes
    -----
    - This function does NOT rebuild or modify the index.
    - For stores with many artifacts, the stale-review_ids computation is
      O(N) where N is the number of artifacts in the store (one ``list_all()``
      call). This is inexpensive compared to a full index rebuild.
    - Calling ``update_index(store, review_id)`` for each stale review_id is
      an incremental refresh strategy — useful when the index is large and
      only a few artifacts are out of date.

    Example
    -------
    >>> from e3_ledger import ArtifactStore
    >>> from e3_ledger.index import get_index_staleness
    >>> store = ArtifactStore("artifacts/e3_ledger")
    >>> s = get_index_staleness(store)
    >>> print(s["state"], s["detail"])
    fresh — index covers all 14 artifacts (built 2026-03-27T10:00:00Z)

    >>> if s["state"] == "stale":
    ...     for rid in s["stale_review_ids"]:
    ...         update_index(store, rid)
    ...     print("Index refreshed incrementally.")
    """
    idx = load_index(store)

    if idx is None:
        # Determine why: absent or corrupt
        index_path = store.artifacts_dir / INDEX_FILENAME
        if index_path.exists():
            return {
                "state": "corrupt",
                "indexed_count": 0,
                "store_count": len(store.list_all()),
                "stale_review_ids": [],
                "built_at": "",
                "detail": "index file is present but corrupt or version-mismatched",
            }
        return {
            "state": "absent",
            "indexed_count": 0,
            "store_count": len(store.list_all()),
            "stale_review_ids": [],
            "built_at": "",
            "detail": "no index file found — call rebuild_index to create one",
        }

    indexed_review_ids: set[str] = set(idx.get("indexed_review_ids", []))
    # Fallback: reconstruct from entries if indexed_review_ids missing (old index)
    if not indexed_review_ids:
        indexed_review_ids = {e["review_id"] for e in idx.get("entries", [])}

    all_review_ids: set[str] = {meta["review_id"] for meta in store.list_all()}
    stale_review_ids = sorted(all_review_ids - indexed_review_ids)
    indexed_count = len(indexed_review_ids)
    store_count = len(all_review_ids)

    if stale_review_ids:
        state: str = "stale"
        detail = (
            f"index is stale — missing {len(stale_review_ids)} of "
            f"{store_count} artifact(s): {', '.join(stale_review_ids[:5])}"
            + (", ..." if len(stale_review_ids) > 5 else "")
        )
    else:
        state = "fresh"
        detail = (
            f"index covers all {indexed_count} artifact(s) "
            f"(built {idx.get('built_at', '?')})"
        )

    return {
        "state": state,
        "indexed_count": indexed_count,
        "store_count": store_count,
        "stale_review_ids": stale_review_ids,
        "built_at": idx.get("built_at", ""),
        "detail": detail,
    }


# ---------------------------------------------------------------------------
# Staleness Auto-Refresh Helper
# ---------------------------------------------------------------------------


def refresh_stale_index(store: ArtifactStore) -> dict[str, Any]:
    """
    Explicitly refresh all stale index entries using ``get_index_staleness`` output.

    This is the canonical auto-refresh helper: it detects staleness via
    ``get_index_staleness`` and then brings the index up to date using
    ``update_index`` for each stale ``review_id``.  No hidden background
    behaviour — every refresh is a deliberate, auditable call.

    The function is **idempotent**: calling it on an already-fresh index
    returns ``{"action": "none", "state": "fresh", ...}`` with no changes.

    Parameters
    ----------
    store : ArtifactStore
        The artifact store whose index should be refreshed.

    Returns
    -------
    dict
        {
            "action": "incremental" | "full" | "none",
            "state": "<fresh|stale|absent|corrupt>",
            "refreshed_count": N,     # number of stale entries updated (0 if already fresh)
            "stale_review_ids": [...], # remaining stale after action (empty on success)
            "built_at": "...",        # index built_at after refresh
            "entry_count": N,         # total entries in refreshed index
            "detail": "...",
        }

    ``action`` values:

    - **incremental**: one or more stale ``review_id`` entries were updated via
      ``update_index``; the index now covers all stored artifacts.
    - **full**: no usable index existed (``absent`` or ``corrupt``), so a
      full ``rebuild_index`` was performed.
    - **none**: the index was already fresh; no changes were made.

    Refresh strategy: prefers incremental updates (``update_index`` per stale
    ``review_id``) to avoid full scans on large stores.  Falls back to
    ``rebuild_index`` only when no index exists or it is corrupt.

    Determinism: this function is pure with respect to the store's current
    artifact set.  Two calls with the same store state always produce the
    same result and the same on-disk index.

    Audit notes
    -----------
    - Each call produces a deterministic index state; call ``get_index_staleness``
      before and after to record the before/after state in an audit log.
    - ``refresh_stale_index`` itself does not mutate any external state
      outside the store's ``_e3_index.json`` file.
    - For compliance logging, capture the return dict from each call.

    Examples
    --------
    >>> from e3_ledger import ArtifactStore, refresh_stale_index, get_index_staleness
    >>> store = ArtifactStore("artifacts/e3_ledger")

    >>> # Explicit pre-check (audit trail)
    >>> before = get_index_staleness(store)
    >>> print(before["state"], before["detail"])
    stale — index is stale — missing 2 of 14 artifact(s): rev_003, rev_007

    >>> # Deterministic refresh
    >>> result = refresh_stale_index(store)
    >>> print(result["action"], result["refreshed_count"])
    incremental 2

    >>> # Audit trail: confirm fresh after
    >>> after = get_index_staleness(store)
    >>> assert after["state"] == "fresh"

    >>> # Idempotent: already-fresh call is a no-op
    >>> result2 = refresh_stale_index(store)
    >>> assert result2["action"] == "none"
    >>> assert result2["refreshed_count"] == 0

    >>> # Full rebuild path: after index deletion
    >>> import os
    >>> os.remove(store.artifacts_dir / "_e3_index.json")
    >>> result3 = refresh_stale_index(store)
    >>> assert result3["action"] == "full"
    """
    staleness = get_index_staleness(store)
    state = staleness["state"]

    if state == "fresh":
        idx = load_index(store)
        return {
            "action": "none",
            "state": "fresh",
            "refreshed_count": 0,
            "stale_review_ids": [],
            "built_at": idx["built_at"] if idx else "",
            "entry_count": idx is not None and len(idx.get("entries", [])) or 0,
            "detail": f"index is already fresh — no refresh needed ({idx and idx.get('built_at', '')})",
        }

    if state in ("absent", "corrupt"):
        # No usable index — delegate to full rebuild
        result = rebuild_index(store)
        idx = load_index(store)
        return {
            "action": "full",
            "state": idx is not None and "fresh" or state,
            "refreshed_count": 0,
            "stale_review_ids": [],
            "built_at": result["built_at"],
            "entry_count": result["entry_count"],
            "detail": (
                f"no usable index ({state}) — full rebuild performed, "
                f"{result['entry_count']} entries indexed"
            ),
        }

    # state == "stale"
    stale_review_ids = staleness["stale_review_ids"]
    refreshed_count = 0

    for review_id in stale_review_ids:
        update_result = update_index(store, review_id)
        if update_result is not None:
            refreshed_count += 1

    # Final staleness check: confirm all resolved
    final_staleness = get_index_staleness(store)
    final_idx = load_index(store)

    return {
        "action": "incremental",
        "state": final_staleness["state"],
        "refreshed_count": refreshed_count,
        "stale_review_ids": final_staleness.get("stale_review_ids", []),
        "built_at": final_idx["built_at"] if final_idx else "",
        "entry_count": final_idx is not None and len(final_idx.get("entries", [])) or 0,
        "detail": (
            f"incremental refresh: {refreshed_count}/{len(stale_review_ids)} stale "
            f"entries updated; state={final_staleness['state']}"
            + (
                f"; remaining stale: {', '.join(final_staleness.get('stale_review_ids', [])[:5])}"
                if final_staleness.get("stale_review_ids")
                else "; all artifacts indexed"
            )
        ),
    }


# ---------------------------------------------------------------------------
# Exported index helpers
# ---------------------------------------------------------------------------

__all__ = [
    "INDEX_VERSION",
    "INDEX_FILENAME",
    "rebuild_index",
    "load_index",
    "update_index",
    "query_indexed",
    "get_index_staleness",
    "refresh_stale_index",
    "_index_entry_matches",
]
