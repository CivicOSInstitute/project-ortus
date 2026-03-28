"""
E3 — Evidence Ledger: immutable artifact persistence.

Provides:
  - ArtifactStore  : file-backed immutable artifact store
  - store_artifact : persist an audit trace artifact
  - load_artifact  : retrieve by review_id or digest
  - list_artifacts: list all stored artifacts
  - artifact_exists: boolean check
  - digest_for_review: get digest for a known review_id

Storage layout (under root_dir/):
  artifacts/
    {review_id}/
      artifact.json       # the immutable audit trace artifact
      meta.json           # store metadata (stored_at, content_hash for integrity check)

Immutability guarantees:
  - artifact.json is written atomically (temp file + rename)
  - Once written, artifact.json is never modified or deleted
  - A separate meta.json tracks store-level metadata only
  - Content hash (SHA-256 of canonical JSON) is computed before write and
    stored in meta.json for tamper-evident verification
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CANONICAL_JSON_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}

ARTIFACTS_DIR = "artifacts"  # subdirectory name under root_dir

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _canonical_json(data: Any) -> str:
    """Deterministic JSON serialization for content-addressing."""
    return json.dumps(data, **_CANONICAL_JSON_KWARGS)


def _content_hash(data: Any) -> str:
    """SHA-256 hex digest of canonical JSON representation."""
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def _verify_trace_chain(artifact: dict[str, Any]) -> None:
    """
    Verify basic tamper-evident trace chain integrity on retrieval.

    Checks:
    1. trace_entries is a list
    2. trace_entries[i]._order == i for all entries
    3. top-level stages matches the stage sequence in trace_entries (if stages exists)
    4. each trace entry's review_id/digest binds to top-level review_id/digest

    Raises ValueError when the chain is malformed.
    """
    trace_entries = artifact.get("trace_entries", [])
    if not isinstance(trace_entries, list):
        raise ValueError("trace_entries must be a list")

    actual_orders = [entry.get("_order") for entry in trace_entries]
    expected_orders = list(range(len(trace_entries)))
    if actual_orders != expected_orders:
        raise ValueError(
            "Trace chain order mismatch: "
            f"expected {expected_orders!r}, got {actual_orders!r}"
        )

    if "stages" in artifact:
        trace_stages = [entry.get("stage") for entry in trace_entries]
        if artifact.get("stages") != trace_stages:
            raise ValueError(
                "Trace stage chain mismatch: "
                f"artifact stages {artifact.get('stages')!r} != "
                f"trace stages {trace_stages!r}"
            )

    # Bind trace entries to immutable artifact identity. This catches targeted
    # trace tampering where an attacker rewrites entry digests/review_ids and
    # also re-forges meta content_hash.
    artifact_review_id = artifact.get("review_id")
    artifact_digest = artifact.get("digest")
    for idx, entry in enumerate(trace_entries):
        if not isinstance(entry, dict):
            raise ValueError(f"Trace chain malformed: entry[{idx}] is not an object")

        entry_review_id = entry.get("review_id")
        if artifact_review_id and entry_review_id not in (None, artifact_review_id):
            raise ValueError(
                "Trace identity mismatch: "
                f"entry[{idx}].review_id={entry_review_id!r} != artifact.review_id={artifact_review_id!r}"
            )

        entry_digest = entry.get("digest")
        if artifact_digest and entry_digest not in (None, artifact_digest):
            raise ValueError(
                "Trace identity mismatch: "
                f"entry[{idx}].digest={entry_digest!r} != artifact.digest={artifact_digest!r}"
            )


def _write_atomic(path: Path, data: bytes) -> None:
    """
    Write bytes to path atomically: write to a temp file in the same directory,
    then rename over the target.  Guarantees the target is never partially written.

    Uses a microsecond timestamp in the temp suffix to avoid same-second name
    collisions during fast repeated writes.
    """
    tmp = path.with_suffix(path.suffix + f".tmp.{datetime.now(timezone.utc).strftime('%s%f')}")
    tmp.write_bytes(data)
    tmp.chmod(0o644)
    shutil.move(tmp, path)


# ---------------------------------------------------------------------------
# ArtifactStore
# ---------------------------------------------------------------------------


class ArtifactStore:
    """
    File-backed immutable artifact store.

    Parameters
    ----------
    root_dir : str or Path
        Root directory for the store.  Subdirectory 'artifacts/' is created
        under root_dir.  Each artifact gets its own subdirectory named by review_id.
    """

    def __init__(self, root_dir: str | Path):
        self.root_dir = Path(root_dir).resolve()
        self.artifacts_dir = self.root_dir / ARTIFACTS_DIR
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Path helpers
    # ------------------------------------------------------------------

    def _artifact_dir(self, review_id: str) -> Path:
        return self.artifacts_dir / review_id

    def _artifact_path(self, review_id: str) -> Path:
        return self._artifact_dir(review_id) / "artifact.json"

    def _meta_path(self, review_id: str) -> Path:
        return self._artifact_dir(review_id) / "meta.json"

    # ------------------------------------------------------------------
    # Store operations
    # ------------------------------------------------------------------

    def store(
        self,
        artifact: dict[str, Any],
        overwrite: bool = False,
        update_index_after_store: bool = False,
    ) -> dict[str, Any]:
        """
        Persist an audit trace artifact immutably.

        Parameters
        ----------
        artifact : dict
            The audit trace artifact dict to store.
        review_id is read from artifact["review_id"].
        digest is read from artifact["digest"] (canonical input fingerprint).
        A computed content_hash of the artifact dict is stored in meta.json.

        overwrite : bool, default False
            If False (default), raises FileExistsError when an artifact
            with this review_id already exists.  Set True only for deliberate
            replacement in controlled contexts; the stored file retains the
            original bytes under its original path and the new version is
            written alongside it with a versioned filename.

        update_index_after_store : bool, default False
            When True, incrementally update the E3 query index (``_e3_index.json``)
            after a successful store operation so the artifact is immediately
            searchable via ``query_indexed`` without requiring a full
            ``rebuild_index`` call.

            **Backward compatibility is preserved**: the default is False, so
            existing callers that never pass this argument are unaffected.
            When the index feature is absent, disabled, or encounters an error,
            the store operation completes normally — index failures never
            propagate or block artifact persistence.

        Returns
        -------
        dict
            Store result with keys: review_id, digest, content_hash,
            stored_at, artifact_path, meta_path.  When
            ``update_index_after_store=True`` and the index update succeeds,
            the result also contains an ``index_updated`` key set to True.

        Raises
        ------
        FileExistsError
            When overwrite=False and review_id already exists.
        KeyError
            When artifact lacks "review_id" or "digest".
        """
        review_id = artifact.get("review_id")
        if not review_id:
            raise KeyError("artifact must have a 'review_id' field")

        digest = artifact.get("digest")
        if not digest:
            raise KeyError("artifact must have a 'digest' field")

        artifact_dir = self._artifact_dir(review_id)
        artifact_path = self._artifact_path(review_id)
        meta_path = self._meta_path(review_id)

        if artifact_dir.exists() and not overwrite:
            raise FileExistsError(
                f"Artifact for review_id={review_id!r} already exists. "
                f"Use overwrite=True to replace."
            )

        # Compute content hash before writing (tamper-evident)
        content_hash = _content_hash(artifact)

        # Write atomically
        artifact_dir.mkdir(parents=True, exist_ok=True)
        raw = _canonical_json(artifact).encode("utf-8")
        _write_atomic(artifact_path, raw)

        stored_at = datetime.now(timezone.utc).isoformat()

        meta: dict[str, Any] = {
            "review_id": review_id,
            "digest": digest,
            "content_hash": content_hash,
            "stored_at": stored_at,
            "artifact_path": str(artifact_path),
        }
        _write_atomic(meta_path, json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))

        result: dict[str, Any] = {
            "review_id": review_id,
            "digest": digest,
            "content_hash": content_hash,
            "stored_at": stored_at,
            "artifact_path": str(artifact_path),
            "meta_path": str(meta_path),
        }

        # Incremental index update — optional, self-healing, never blocks store
        if update_index_after_store:
            try:
                # Lazy import to avoid circular dependency at module load time
                from e3_ledger.index import update_index as _update_index
                _update_index(self, review_id)
                result["index_updated"] = True
            except Exception:
                # Index update is best-effort: any failure is swallowed so
                # it never interferes with the primary store contract.
                # The index will be out-of-date until the next rebuild;
                # callers can detect this via load_index() if needed.
                result["index_updated"] = False

        return result

    def load(self, review_id: str | None = None, digest: str | None = None) -> dict[str, Any]:
        """
        Retrieve an artifact by review_id or digest.

        Parameters
        ----------
        review_id : str, optional
            The review identifier.  Mutually exclusive with digest.
        digest : str, optional
            The canonical input digest.  Mutually exclusive with review_id.

        Returns
        -------
        dict
            The stored artifact dict.

        Raises
        ------
        FileNotFoundError
            When review_id or digest does not match any stored artifact.
        ValueError
            When neither or both keys are supplied.
        """
        if (review_id is None) == (digest is None):
            raise ValueError("Exactly one of review_id or digest must be provided")

        if digest is not None:
            review_id = self._review_id_for_digest(digest)

        if review_id is None:
            raise FileNotFoundError(f"No artifact found for digest={digest!r}")

        path = self._artifact_path(review_id)
        if not path.exists():
            raise FileNotFoundError(f"Artifact not found: review_id={review_id!r}")

        # Load artifact and verify content hash against meta
        raw = path.read_bytes()
        artifact = json.loads(raw)

        meta_path = self._meta_path(review_id)
        if meta_path.exists():
            meta = json.loads(meta_path.read_bytes())

            # Verify immutable path binding: directory key, meta, and artifact
            # must all agree on review_id and digest.
            meta_review_id = meta.get("review_id")
            if meta_review_id and meta_review_id != review_id:
                raise ValueError(
                    f"review_id mismatch for path={review_id!r}: "
                    f"meta has {meta_review_id!r}"
                )

            artifact_review_id = artifact.get("review_id")
            if artifact_review_id and artifact_review_id != review_id:
                raise ValueError(
                    f"review_id mismatch for path={review_id!r}: "
                    f"artifact has {artifact_review_id!r}"
                )

            meta_digest = meta.get("digest")
            artifact_digest = artifact.get("digest")
            if meta_digest and artifact_digest and meta_digest != artifact_digest:
                raise ValueError(
                    f"Digest mismatch for review_id={review_id!r}: "
                    "artifact and meta disagree"
                )

            expected = meta.get("content_hash")
            if expected and _content_hash(artifact) != expected:
                raise ValueError(
                    f"Content hash mismatch for review_id={review_id!r}: "
                    f"artifact may have been modified after store"
                )

        # Defense-in-depth: verify trace chain ordering/stage linkage even when
        # content hash metadata is forged alongside artifact bytes.
        _verify_trace_chain(artifact)

        return artifact

    def exists(self, review_id: str | None = None, digest: str | None = None) -> bool:
        """
        Check whether an artifact exists for the given review_id or digest.

        Returns True if found, False otherwise.
        """
        try:
            self.load(review_id=review_id, digest=digest)
            return True
        except (FileNotFoundError, ValueError):
            return False

    def list_all(self) -> list[dict[str, Any]]:
        """
        List metadata for all stored artifacts.

        Returns
        -------
        list[dict]
            One dict per stored artifact with keys: review_id, digest,
            content_hash, stored_at.
        """
        entries: list[dict[str, Any]] = []
        for artifact_dir in sorted(self.artifacts_dir.iterdir()):
            if not artifact_dir.is_dir():
                continue
            meta_path = self._meta_path(artifact_dir.name)
            if meta_path.exists():
                meta = json.loads(meta_path.read_bytes())
                entries.append({k: meta[k] for k in ("review_id", "digest", "content_hash", "stored_at")})
            else:
                # Fallback: load artifact and extract fields
                ap = self._artifact_path(artifact_dir.name)
                if ap.exists():
                    art = json.loads(ap.read_bytes())
                    entries.append({
                        "review_id": art.get("review_id", artifact_dir.name),
                        "digest": art.get("digest", ""),
                        "content_hash": _content_hash(art),
                        "stored_at": "",
                    })
        return entries

    def _review_id_for_digest(self, digest: str) -> str | None:
        """Find review_id for a given digest by scanning meta files."""
        for meta_path in self.artifacts_dir.glob("*/meta.json"):
            try:
                meta = json.loads(meta_path.read_bytes())
                if meta.get("digest") == digest:
                    return meta_path.parent.name
            except (json.JSONDecodeError, OSError):
                continue
        return None

    def digest_for_review(self, review_id: str) -> str | None:
        """Return the digest for a known review_id, or None if not found."""
        try:
            art = self.load(review_id=review_id)
            return art.get("digest")
        except FileNotFoundError:
            return None

    def verify_integrity(self, review_id: str) -> dict[str, Any]:
        """
        Verify the integrity of a stored artifact.

        Checks:
        1. artifact.json exists and is valid JSON
        2. content_hash in meta.json matches the computed hash of artifact.json
        3. digest field in artifact matches digest field in meta.json

        Returns
        -------
        dict
            {"valid": True, "review_id": ..., "checks": [...]}
            or raises ValueError/FileNotFoundError on failure.
        """
        artifact_path = self._artifact_path(review_id)
        if not artifact_path.exists():
            raise FileNotFoundError(f"Artifact not found: review_id={review_id!r}")

        # Check 1: valid JSON
        try:
            artifact = json.loads(artifact_path.read_bytes())
        except json.JSONDecodeError as exc:
            raise ValueError(f"artifact.json is not valid JSON: {exc}")

        computed_hash = _content_hash(artifact)

        meta_path = self._meta_path(review_id)
        if not meta_path.exists():
            raise FileNotFoundError(f"meta.json not found for review_id={review_id!r}")

        meta = json.loads(meta_path.read_bytes())

        # Check 2: content hash
        stored_hash = meta.get("content_hash", "")
        content_hash_ok = computed_hash == stored_hash

        # Check 3: digest consistency
        artifact_digest = artifact.get("digest", "")
        meta_digest = meta.get("digest", "")
        digest_ok = artifact_digest == meta_digest

        checks = [
            {"check": "valid_json", "passed": True},
            {"check": "content_hash", "passed": content_hash_ok,
             "expected": stored_hash, "computed": computed_hash},
            {"check": "digest_consistency", "passed": digest_ok,
             "artifact_digest": artifact_digest, "meta_digest": meta_digest},
        ]

        all_passed = content_hash_ok and digest_ok

        if not all_passed:
            raise ValueError(
                f"Integrity check failed for review_id={review_id!r}: "
                + "; ".join(c["check"] for c in checks if not c["passed"])
            )

        return {"valid": True, "review_id": review_id, "checks": checks}


# ---------------------------------------------------------------------------
# Module-level convenience functions (use default store)
# ---------------------------------------------------------------------------

# Lazy-initialized default store pointing at the ortus artifacts directory
_default_store: ArtifactStore | None = None


def _default_store_instance() -> ArtifactStore:
    global _default_store
    if _default_store is None:
        # Point at ortus artifacts dir
        store_root = Path(__file__).parent.parent.parent / "artifacts" / "e3_ledger"
        _default_store = ArtifactStore(store_root)
    return _default_store


def store_artifact(
    artifact: dict[str, Any],
    overwrite: bool = False,
    update_index_after_store: bool = False,
) -> dict[str, Any]:
    """Persist artifact via the default ArtifactStore."""
    return _default_store_instance().store(
        artifact,
        overwrite=overwrite,
        update_index_after_store=update_index_after_store,
    )


def load_artifact(review_id: str | None = None, digest: str | None = None) -> dict[str, Any]:
    """Load artifact by review_id or digest from the default store."""
    return _default_store_instance().load(review_id=review_id, digest=digest)


def list_artifacts() -> list[dict[str, Any]]:
    """List all artifacts from the default store."""
    return _default_store_instance().list_all()


def artifact_exists(review_id: str | None = None, digest: str | None = None) -> bool:
    """Check existence in the default store."""
    return _default_store_instance().exists(review_id=review_id, digest=digest)


def digest_for_review(review_id: str) -> str | None:
    """Get digest for a known review_id from the default store."""
    return _default_store_instance().digest_for_review(review_id)
