"""
E3 — Evidence Ledger: retrieval and query helpers.

Provides:
  - QueryFilter    : filter criteria for artifact queries
  - query_artifacts: filter stored artifacts by review_id, digest, verdict,
                     reason_codes, stage_count, date range
  - replay_audit_trace: retrieve and replay the DRK pipeline for a stored
                        audit trace (validates integrity and returns artifact)
  - get_artifact_history: get the timeline/history of a specific review

Usage:
  from e3_ledger import ArtifactStore, QueryFilter, query_artifacts, replay_audit_trace

  store = ArtifactStore(root_dir="artifacts/e3_ledger")
  results = query_artifacts(
      store,
      review_ids=["rev_001", "rev_002"],
      statuses=["accept", "needs_review"],
      reason_codes=["POL003"],
  )
  for r in results:
      print(r["review_id"], r["verdict"]["status"])

  artifact = replay_audit_trace(store, review_id="rev_001")
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from e3_ledger.persist import ArtifactStore


# ---------------------------------------------------------------------------
# QueryFilter
# ---------------------------------------------------------------------------


@dataclass
class QueryFilter:
    """
    Filter criteria for artifact queries.

    All fields are optional.  An artifact matches the filter when it matches
    every non-None field that is set.
    """
    review_ids: list[str] | None = None           # include only these review_ids
    digests: list[str] | None = None              # include only these digests
    statuses: list[str] | None = None             # verdict status in this list
    reason_codes: list[str] | None = None          # artifact has any of these codes
    min_stage_count: int | None = None             # stage_count >= this value
    max_stage_count: int | None = None             # stage_count <= this value
    stored_after: str | None = None               # ISO-8601; artifact stored after this time
    stored_before: str | None = None               # ISO-8601; artifact stored before this time
    emitted_after: str | None = None              # review emitted after this UTC time
    emitted_before: str | None = None              # review emitted before this UTC time
    stages: list[str] | None = None                # all these stages present
    severity: list[str] | None = None             # verdict severity in this list
    limit: int | None = None                      # max results to return
    offset: int = 0                                # skip first N results

    def matches(self, artifact: dict[str, Any], stored_at: str = "") -> bool:
        """Return True if the artifact matches all active filter criteria."""
        verdict = artifact.get("verdict", {})

        if self.review_ids is not None:
            if artifact.get("review_id") not in self.review_ids:
                return False

        if self.digests is not None:
            if artifact.get("digest") not in self.digests:
                return False

        if self.statuses is not None:
            if verdict.get("status") not in self.statuses:
                return False

        if self.reason_codes is not None:
            codes = set(verdict.get("reason_codes", []))
            # Also check trace entries for reason codes
            for entry in artifact.get("trace_entries", []):
                codes.update(entry.get("reason_codes", []))
            if not codes.intersection(self.reason_codes):
                return False

        if self.min_stage_count is not None:
            if artifact.get("stage_count", 0) < self.min_stage_count:
                return False

        if self.max_stage_count is not None:
            if artifact.get("stage_count", 0) > self.max_stage_count:
                return False

        if self.stored_after is not None:
            if stored_at < self.stored_after:
                return False

        if self.stored_before is not None:
            if stored_at > self.stored_before:
                return False

        if self.emitted_after is not None:
            if artifact.get("emitted_at", "") < self.emitted_after:
                return False

        if self.emitted_before is not None:
            if artifact.get("emitted_at", "") > self.emitted_before:
                return False

        if self.stages is not None:
            artifact_stages = set(artifact.get("stages", []))
            if not artifact_stages.issuperset(self.stages):
                return False

        if self.severity is not None:
            if verdict.get("severity") not in self.severity:
                return False

        return True


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------


def query_artifacts(
    store: ArtifactStore,
    f: QueryFilter | None = None,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """
    Query stored artifacts using filter criteria.

    Parameters
    ----------
    store : ArtifactStore
        The artifact store to query.
    f : QueryFilter, optional
        A QueryFilter instance.  If not provided, a filter is built from kwargs.
    **kwargs
        Filter field values used to construct a QueryFilter if f is not given.
        Supported: review_ids, digests, statuses, reason_codes, min_stage_count,
        max_stage_count, stored_after, stored_before, emitted_after, emitted_before,
        stages, severity, limit, offset.

    Returns
    -------
    list[dict]
        Matching artifact dicts (full artifact content), sorted by stored_at descending.
    """
    if f is None:
        f = QueryFilter(**kwargs)

    results: list[tuple[str, dict[str, Any]]] = []

    for meta in store.list_all():
        review_id = meta["review_id"]
        stored_at = meta.get("stored_at", "")
        try:
            artifact = store.load(review_id=review_id)
        except (FileNotFoundError, ValueError):
            # Skip artifacts that fail to load or integrity check
            continue

        if f.matches(artifact, stored_at=stored_at):
            results.append((stored_at, artifact))

    # Sort by stored_at descending (most recent first)
    results.sort(key=lambda x: x[0], reverse=True)

    # Apply offset + limit
    total = len(results)
    results = results[f.offset:]
    if f.limit is not None:
        results = results[:f.limit]

    # Return artifacts only
    artifacts = [a for _, a in results]
    return artifacts


# ---------------------------------------------------------------------------
# Replay helpers
# ---------------------------------------------------------------------------


def replay_audit_trace(
    store: ArtifactStore,
    review_id: str | None = None,
    digest: str | None = None,
) -> dict[str, Any]:
    """
    Retrieve a stored audit trace artifact and validate its integrity.

    This is the primary entry point for replay and audit lookups:
      1. Loads the artifact by review_id or digest
      2. Runs integrity verification (content hash, digest consistency)
      3. Returns the artifact dict ready for replay/audit use

    Parameters
    ----------
    store : ArtifactStore
        The artifact store.
    review_id : str, optional
        The review identifier.  Mutually exclusive with digest.
    digest : str, optional
        The canonical input digest.  Mutually exclusive with review_id.

    Returns
    -------
    dict
        The verified artifact dict.

    Raises
    ------
    FileNotFoundError
        When the artifact is not found.
    ValueError
        When integrity checks fail (artifact may have been modified).
    """
    if (review_id is None) == (digest is None):
        raise ValueError("Exactly one of review_id or digest must be provided")

    # Load and verify
    artifact = store.load(review_id=review_id, digest=digest)

    # Verify integrity
    rid = artifact["review_id"]
    result = store.verify_integrity(rid)
    if not result.get("valid"):
        raise ValueError(f"Integrity check failed for review_id={rid!r}")

    return artifact


def get_artifact_history(
    store: ArtifactStore,
    review_id: str,
) -> dict[str, Any]:
    """
    Get the full history/audit record for a specific review.

    Returns a summary dict with:
      - review_id
      - digest
      - verdict summary (status, reason_codes, severity, category)
      - stages that were executed
      - emitted_at (when the review ran)
      - stored_at (when the artifact was persisted)
      - provenance from the audit trace
      - all trace entry summaries

    This is a read-only audit lookup; it does not re-run the pipeline.
    """
    artifact = replay_audit_trace(store, review_id=review_id)

    # Get stored_at from meta
    stored_at = ""
    for meta in store.list_all():
        if meta["review_id"] == review_id:
            stored_at = meta.get("stored_at", "")
            break

    verdict = artifact.get("verdict", {})

    # Build trace summary
    trace_summary = []
    for entry in artifact.get("trace_entries", []):
        trace_summary.append({
            "stage": entry.get("stage"),
            "result": entry.get("result"),
            "reason_code": entry.get("reason_code"),
            "reason_codes": entry.get("reason_codes", []),
        })

    history: dict[str, Any] = {
        "review_id": artifact.get("review_id"),
        "digest": artifact.get("digest"),
        "audit_artifact_digest": artifact.get("audit_artifact_digest"),
        "verdict": {
            "status": verdict.get("status"),
            "reason_codes": verdict.get("reason_codes", []),
            "severity": verdict.get("severity"),
            "category": verdict.get("category"),
            "remediation_hint": verdict.get("remediation_hint"),
        },
        "stages": artifact.get("stages", []),
        "stage_count": artifact.get("stage_count"),
        "emitted_at": artifact.get("emitted_at"),
        "stored_at": stored_at,
        "trace_summary": trace_summary,
    }

    # Include fail_safe_reasons if present
    if artifact.get("fail_safe_reasons"):
        history["fail_safe_reasons"] = artifact["fail_safe_reasons"]

    # Include provenance if present
    prov_entries = [
        e.get("provenance", {}) for e in artifact.get("trace_entries", [])
        if e.get("stage") == "provenance_synthesis"
    ]
    if prov_entries:
        history["provenance"] = prov_entries[0] if prov_entries else {}

    return history
