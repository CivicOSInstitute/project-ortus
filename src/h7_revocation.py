"""
H7 — Revocation Artifact Baseline and Helper Checks.

Provides:
  - RevocationBundle  : structured revocation artifact (override + evidence + metadata)
  - RevocationStore   : file-backed revocation artifact store (append + lookup)
  - check_revocation  : given an override_id or artifact_ref, is it currently revoked?
  - is_revoked        : boolean helper — returns True if override is revoked
  - create_revocation : create and store a revocation artifact

No external integrations (no OCSP, no CRL network calls, no messaging).

Schema: schemas/h7_revocation.schema.json

Usage:
  from h7_revocation import (
      RevocationBundle,
      RevocationStore,
      check_revocation,
      is_revoked,
      create_revocation,
  )

  # Check revocation status for an override
  status = check_revocation(override_id="ovr_abc123")
  print(status)  # {"revoked": False, "override_id": "ovr_abc123", ...}

  # Check revocation by artifact reference
  if is_revoked(artifact_ref="artifacts/my-doc.json"):
      raise RuntimeError("This artifact's override has been revoked")

  # Create a revocation
  bundle = create_revocation(
      override_record=override_record_dict,
      revoked_by="gov@example.com",
      revocation_reason="Override was based on incorrect classification.",
  )

Run tests:
  pytest tests/test_h7_revocation.py -v
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_SCHEMA_VERSION = "1.0.0"
_STORE_SUBDIR = "revocations"
_BUNDLE_FILE = "bundle.json"
_INDEX_FILE = "index.json"
_CANONICAL_JSON_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}

# Revocation status constants
STATUS_ACTIVE    = "active"     # Override is currently active (not revoked)
STATUS_REVOKED   = "revoked"    # Override has been revoked
STATUS_EXPIRED   = "expired"    # Override TTL has passed
STATUS_UNKNOWN   = "unknown"     # Override not found in store

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _canonical_json(data: Any) -> str:
    return json.dumps(data, **_CANONICAL_JSON_KWARGS)


def _sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------------------
# RevocationBundle
# ---------------------------------------------------------------------------


@dataclass
class RevocationBundle:
    """
    Structured revocation artifact for a revoked override.

    Produced when an authorized governor revokes a prior override.
    The bundle captures who revoked, why, what override, and when.

    Fields
    ------
    bundle_id : str
        Unique identifier. Auto-generated if omitted.
    override_id : str
        ID of the OverrideRecord being revoked.
    reviewed_artifact_ref : str
        Artifact reference from the original override record.
    revoked_by : str
        Identity of the authorized revoker (governance approver).
    revocation_reason : str
        Human-readable justification for revocation.
    revocation_code : str
        Reason code for revocation. Default: "RV1" (revocation category).
    original_override_fingerprint : str
        SHA-256 fingerprint of the original override record at revocation time.
    created_at : str
        ISO-8601 UTC timestamp. Auto-generated.
    expires_at : str, optional
        ISO-8601 UTC expiry timestamp for the revocation. Optional; if omitted
        the revocation is permanent (never expires without explicit revocation).
    status : str
        Current revocation status. Default: STATUS_REVOKED.
    schema_version : str
        Schema version string.
    metadata : dict, optional
        Arbitrary additional structured metadata.
    """

    bundle_id: str = field(default_factory=lambda: f"rvb_{uuid.uuid4().hex[:12]}")
    override_id: str = ""
    reviewed_artifact_ref: str = ""
    revoked_by: str = ""
    revocation_reason: str = ""
    revocation_code: str = "RV1"
    original_override_fingerprint: str = ""
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    expires_at: str | None = None
    status: str = STATUS_REVOKED
    schema_version: str = _SCHEMA_VERSION
    metadata: dict[str, Any] = field(default_factory=dict)

    # Internal: store reference for lookup
    _store_path: Path | None = field(default=None, repr=False)

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_id": self.bundle_id,
            "override_id": self.override_id,
            "reviewed_artifact_ref": self.reviewed_artifact_ref,
            "revoked_by": self.revoked_by,
            "revocation_reason": self.revocation_reason,
            "revocation_code": self.revocation_code,
            "original_override_fingerprint": self.original_override_fingerprint,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "schema_version": self.schema_version,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RevocationBundle:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in known})

    def fingerprint(self) -> str:
        # Exclude auto-generated bundle_id and metadata for stable fingerprinting.
        # All other fields are stable once the revocation is authored.
        return _sha256_hex(_canonical_json({
            "override_id": self.override_id,
            "reviewed_artifact_ref": self.reviewed_artifact_ref,
            "revoked_by": self.revoked_by,
            "revocation_reason": self.revocation_reason,
            "revocation_code": self.revocation_code,
            "original_override_fingerprint": self.original_override_fingerprint,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "schema_version": self.schema_version,
            # metadata is intentionally excluded for fingerprint stability
        }))


# ---------------------------------------------------------------------------
# RevocationStore
# ---------------------------------------------------------------------------


class RevocationStore:
    """
    File-backed revocation artifact store.

    Provides:
      - create(): store a RevocationBundle
      - lookup_by_override_id(): find revocation bundle by override_id
      - lookup_by_artifact_ref(): find all revocation bundles for an artifact ref
      - list_all(): list all revocation bundles
      - is_revoked(): boolean — is the given override_id currently revoked?
      - check_status(): structured status check

    Storage layout (under root_dir/revocations/):
      index.json                   — lookup index (override_id → bundle_id)
      {bundle_id}/
        bundle.json                — the revocation bundle artifact

    Parameters
    ----------
    root_dir : str or Path, optional
        Root directory. Defaults to ortus artifacts/H7/revocations.
    """

    def __init__(self, root_dir: str | Path | None = None):
        if root_dir is None:
            root_dir = Path(__file__).parent.parent / "artifacts" / "H7"
        self.root_dir = Path(root_dir).resolve()
        self.store_dir = self.root_dir / _STORE_SUBDIR
        self.index_path = self.store_dir / _INDEX_FILE
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self._init_index()

    def _init_index(self) -> None:
        if not self.index_path.exists():
            self._write_index({})

    def _read_index(self) -> dict[str, str]:
        return json.loads(self.index_path.read_bytes())

    def _write_index(self, index: dict[str, str]) -> None:
        import shutil, os
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_bytes(json.dumps(index, indent=2, ensure_ascii=False).encode("utf-8"))
        os.chmod(tmp, 0o644)
        shutil.move(tmp, self.index_path)

    def _bundle_path(self, bundle_id: str) -> Path:
        return self.store_dir / bundle_id / _BUNDLE_FILE

    # ------------------------------------------------------------------
    # Create / store
    # ------------------------------------------------------------------

    def create(
        self,
        bundle: RevocationBundle,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Store a revocation bundle.

        Parameters
        ----------
        bundle : RevocationBundle
            The revocation bundle to store.
        overwrite : bool, default False
            If True, allow replacement of an existing bundle with same bundle_id.

        Returns
        -------
        dict
            Store result with keys: bundle_id, override_id, fingerprint,
            stored_at, bundle_path.
        """
        bundle_id = bundle.bundle_id
        bundle_dir = self.store_dir / bundle_id
        bundle_path = self._bundle_path(bundle_id)

        if bundle_dir.exists() and not overwrite:
            raise FileExistsError(f"Bundle {bundle_id!r} already exists. Use overwrite=True.")

        bundle_dir.mkdir(parents=True, exist_ok=True)

        bundle._store_path = bundle_path

        # Write bundle
        bundle_bytes = _canonical_json(bundle.to_dict()).encode("utf-8")
        tmp = bundle_path.with_suffix(".tmp")
        tmp.write_bytes(bundle_bytes)
        import os
        os.chmod(tmp, 0o644)
        import shutil
        shutil.move(tmp, bundle_path)

        # Update index
        index = self._read_index()
        index[bundle.override_id] = bundle_id
        self._write_index(index)

        return {
            "bundle_id": bundle_id,
            "override_id": bundle.override_id,
            "fingerprint": bundle.fingerprint(),
            "stored_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bundle_path": str(bundle_path),
        }

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def _load_bundle(self, bundle_id: str) -> RevocationBundle:
        path = self._bundle_path(bundle_id)
        if not path.exists():
            raise FileNotFoundError(f"Bundle not found: {bundle_id!r}")
        return RevocationBundle.from_dict(json.loads(path.read_bytes()))

    def lookup_by_override_id(self, override_id: str) -> RevocationBundle | None:
        """
        Look up a revocation bundle by override_id.

        Returns the RevocationBundle if found, or None if not revoked.
        """
        index = self._read_index()
        bundle_id = index.get(override_id)
        if not bundle_id:
            return None
        try:
            return self._load_bundle(bundle_id)
        except FileNotFoundError:
            return None

    def lookup_by_artifact_ref(self, artifact_ref: str) -> list[RevocationBundle]:
        """Return all revocation bundles for a given artifact reference."""
        bundles: list[RevocationBundle] = []
        for bundle_dir in self.store_dir.iterdir():
            if not bundle_dir.is_dir() or bundle_dir.name == _INDEX_FILE:
                continue
            bundle_path = bundle_dir / _BUNDLE_FILE
            if not bundle_path.exists():
                continue
            try:
                bundle = RevocationBundle.from_dict(json.loads(bundle_path.read_bytes()))
                if bundle.reviewed_artifact_ref == artifact_ref:
                    bundles.append(bundle)
            except (json.JSONDecodeError, OSError):
                continue
        return bundles

    def list_all(self) -> list[RevocationBundle]:
        """Return all stored revocation bundles."""
        bundles: list[RevocationBundle] = []
        for bundle_dir in self.store_dir.iterdir():
            if not bundle_dir.is_dir() or bundle_dir.name == _INDEX_FILE:
                continue
            bundle_path = bundle_dir / _BUNDLE_FILE
            if not bundle_path.exists():
                continue
            try:
                bundles.append(RevocationBundle.from_dict(json.loads(bundle_path.read_bytes())))
            except (json.JSONDecodeError, OSError):
                continue
        return sorted(bundles, key=lambda b: b.created_at)

    # ------------------------------------------------------------------
    # Status checks
    # ------------------------------------------------------------------

    def is_revoked(self, override_id: str) -> bool:
        """
        Return True if the given override_id is currently revoked.

        A revocation is considered active if:
          - It exists in the store, AND
          - Its status is STATUS_REVOKED, AND
          - It has not expired (expires_at is None or in the future)
        """
        bundle = self.lookup_by_override_id(override_id)
        if bundle is None:
            return False
        if bundle.status != STATUS_REVOKED:
            return False
        if bundle.expires_at is not None:
            expiry = _parse_iso(bundle.expires_at)
            if datetime.now(timezone.utc) > expiry:
                return False
        return True

    def check_status(self, override_id: str) -> dict[str, Any]:
        """
        Return a structured revocation status for an override.

        Returns
        -------
        dict
            {
              "override_id": str,
              "bundle_id": str | None,
              "revoked": bool,
              "status": str,   # STATUS_REVOKED | STATUS_ACTIVE | STATUS_EXPIRED | STATUS_UNKNOWN
              "created_at": str | None,
              "revoked_by": str | None,
              "revocation_reason": str | None,
              "expires_at": str | None,
              "is_expired": bool,
            }
        """
        bundle = self.lookup_by_override_id(override_id)

        if bundle is None:
            return {
                "override_id": override_id,
                "bundle_id": None,
                "revoked": False,
                "status": STATUS_UNKNOWN,
                "created_at": None,
                "revoked_by": None,
                "revocation_reason": None,
                "expires_at": None,
                "is_expired": False,
            }

        is_expired = False
        if bundle.expires_at is not None:
            is_expired = datetime.now(timezone.utc) > _parse_iso(bundle.expires_at)

        actual_status = STATUS_REVOKED
        if is_expired:
            actual_status = STATUS_EXPIRED
        elif bundle.status != STATUS_REVOKED:
            actual_status = bundle.status

        return {
            "override_id": override_id,
            "bundle_id": bundle.bundle_id,
            "revoked": actual_status == STATUS_REVOKED,
            "status": actual_status,
            "created_at": bundle.created_at,
            "revoked_by": bundle.revoked_by,
            "revocation_reason": bundle.revocation_reason,
            "expires_at": bundle.expires_at,
            "is_expired": is_expired,
        }

    # ------------------------------------------------------------------
    # Artifact-ref convenience
    # ------------------------------------------------------------------

    def any_revoked_for_artifact(self, artifact_ref: str) -> bool:
        """
        Return True if any override for the given artifact_ref has been revoked.
        """
        for bundle in self.lookup_by_artifact_ref(artifact_ref):
            if bundle.status == STATUS_REVOKED:
                if bundle.expires_at is None:
                    return True
                if datetime.now(timezone.utc) <= _parse_iso(bundle.expires_at):
                    return True
        return False


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------

_default_store: RevocationStore | None = None


def _default_store_instance() -> RevocationStore:
    global _default_store
    if _default_store is None:
        _default_store = RevocationStore()
    return _default_store


def check_revocation(override_id: str | None = None, artifact_ref: str | None = None) -> dict[str, Any]:
    """
    Check revocation status.

    Provide either override_id or artifact_ref (not both).

    Returns the check_status dict.
    """
    if override_id is not None:
        return _default_store_instance().check_status(override_id)
    if artifact_ref is not None:
        any_revoked = _default_store_instance().any_revoked_for_artifact(artifact_ref)
        return {
            "artifact_ref": artifact_ref,
            "any_revoked": any_revoked,
            "revoked": any_revoked,
        }
    raise ValueError("override_id or artifact_ref is required")


def is_revoked(override_id: str) -> bool:
    """Return True if the given override_id is currently revoked."""
    return _default_store_instance().is_revoked(override_id)


def create_revocation(
    override_record: dict[str, Any],
    revoked_by: str,
    revocation_reason: str,
    revocation_code: str = "RV1",
    expires_at: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> RevocationBundle:
    """
    Create and store a revocation bundle for a given override record.

    Parameters
    ----------
    override_record : dict
        The OverrideRecord dict (from OverrideRecord.to_dict()).
    revoked_by : str
        Identity of the authorized revoker.
    revocation_reason : str
        Human-readable revocation justification.
    revocation_code : str
        Reason code. Defaults to "RV1".
    expires_at : str, optional
        ISO-8601 expiry timestamp. None = permanent revocation.
    metadata : dict, optional
        Additional structured metadata.

    Returns
    -------
    RevocationBundle
        The created bundle (also stored in the default RevocationStore).
    """
    # Compute fingerprint from override record
    fingerprint = _sha256_hex(_canonical_json(override_record))

    bundle = RevocationBundle(
        override_id=override_record.get("override_id", ""),
        reviewed_artifact_ref=override_record.get("reviewed_artifact_ref", ""),
        revoked_by=revoked_by,
        revocation_reason=revocation_reason,
        revocation_code=revocation_code,
        original_override_fingerprint=fingerprint,
        expires_at=expires_at,
        metadata=metadata or {},
    )

    _default_store_instance().create(bundle)
    return bundle
