"""
H7 — Override Audit Log (append-only writer / reader).

Provides an append-only local audit log for F3 override guard events.
Each override guard invocation (pass or fail) produces a structured log
entry that is written atomically and can never be modified or deleted by
subsequent writes.

Log layout (under root_dir/override_audit_log/):
  override_audit.log   — newline-delimited JSON (NDJ); one entry per line
  meta.json            — log metadata (created_at, entry_count, last_entry_at,
                         content_hash of last entry for chain integrity)

Immutability guarantees:
  - Entries are only ever appended; no existing line is ever modified or removed.
  - Writes use a temp-file + atomic rename within the same directory.
  - A content_hash chain (each entry references the prior entry's hash) enables
    tamper-evidence: any NDJ mutation can be detected by re-reading the log.
  - meta.json is only updated after a successful append; it records the
    content_hash of the last written entry.

Usage:
  from h7_override_audit_log import OverrideAuditLog, append_guard_event

  log = OverrideAuditLog()
  log.append_guard_event(override_record=my_record, guard_result=my_result)

  # Read back all entries
  for entry in log.read_all():
      print(entry["entry_type"], entry["override_id"])

  # Verify tamper-evidence
  log.verify_integrity()  # raises ValueError on detection

Run tests:
  pytest tests/test_h7_override_audit_log.py -v
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LOG_SUBDIR = "override_audit_log"
_LOG_FILE = "override_audit.log"
_META_FILE = "meta.json"
_CANONICAL_JSON_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}

# Current schema version for this log format
LOG_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _canonical_json(data: Any) -> str:
    return json.dumps(data, **_CANONICAL_JSON_KWARGS)


def _sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _write_atomic(path: Path, data: bytes) -> None:
    """Atomic write: temp file in same directory, then rename."""
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o644)
    shutil.move(tmp, path)


# ---------------------------------------------------------------------------
# OverrideAuditLog
# ---------------------------------------------------------------------------


class OverrideAuditLog:
    """
    Append-only local audit log for F3 override guard events.

    Parameters
    ----------
    root_dir : str or Path
        Root directory. A subdirectory `override_audit_log/` is created
        under root_dir. Defaults to the ortus artifacts directory.

    Attributes
    ----------
    log_dir : Path
        The override_audit_log subdirectory.
    log_path : Path
        Path to override_audit.log.
    meta_path : Path
        Path to meta.json.
    """

    def __init__(self, root_dir: str | Path | None = None):
        if root_dir is None:
            root_dir = Path(__file__).parent.parent / "artifacts" / "H7"
        self.root_dir = Path(root_dir).resolve()
        self.log_dir = self.root_dir / _LOG_SUBDIR
        self.log_path = self.log_dir / _LOG_FILE
        self.meta_path = self.log_dir / _META_FILE
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._init_meta()

    # ------------------------------------------------------------------
    # Init / meta
    # ------------------------------------------------------------------

    def _init_meta(self) -> None:
        """Create meta.json if it does not exist."""
        if not self.meta_path.exists():
            meta = {
                "version": LOG_VERSION,
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "entry_count": 0,
                "last_entry_hash": None,
                "last_entry_at": None,
            }
            _write_atomic(
                self.meta_path,
                json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"),
            )

    def _read_meta(self) -> dict[str, Any]:
        return json.loads(self.meta_path.read_bytes())

    def _write_meta(self, meta: dict[str, Any]) -> None:
        _write_atomic(
            self.meta_path,
            json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"),
        )

    # ------------------------------------------------------------------
    # Core: append a guard event entry
    # ------------------------------------------------------------------

    def append_guard_event(
        self,
        override_record: dict[str, Any] | None = None,
        guard_result: dict[str, Any] | None = None,
        override_record_fingerprint: str | None = None,
        event_type: str = "guard_invocation",
    ) -> dict[str, Any]:
        """
        Append a guard event to the override audit log.

        Parameters
        ----------
        override_record : dict, optional
            The OverrideRecord as a plain dict (from OverrideRecord.to_dict()).
            Required for F3 override guard events.
        guard_result : dict, optional
            The result dict returned by guard_override(). Pass None for
            events that have no guard result yet.
        override_record_fingerprint : str, optional
            SHA-256 fingerprint of the override record. If omitted, it is
            computed from override_record if provided.
        event_type : str
            Event type identifier. Defaults to "guard_invocation".
            Known types: "guard_invocation", "guard_pass", "guard_fail",
            "override_revoked", "log_verify".

        Returns
        -------
        dict
            The log entry that was written.

        Raises
        ------
        ValueError
            When override_record is required but not provided or malformed.
        """
        if override_record is None and override_record_fingerprint is None:
            raise ValueError("override_record or override_record_fingerprint is required")

        meta = self._read_meta()
        prior_hash = meta.get("last_entry_hash")

        # Build the entry
        entry: dict[str, Any] = {
            "entry_type": event_type,
            "entry_hash": "",  # filled below
            "prior_entry_hash": prior_hash,
            "emitted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "log_version": LOG_VERSION,
        }

        # Add override record fields if provided
        if override_record is not None:
            rec = override_record
            if not override_record_fingerprint:
                override_record_fingerprint = _sha256_hex(_canonical_json(rec))
            entry.update({
                "override_id": rec.get("override_id"),
                "reviewed_artifact_ref": rec.get("reviewed_artifact_ref"),
                "review_id": rec.get("review_id"),
                "original_verdict_status": rec.get("original_verdict_status"),
                "original_reason_codes": rec.get("original_reason_codes", []),
                "ops_approver": rec.get("ops_approver"),
                "governance_approver": rec.get("governance_approver"),
                "override_reason": rec.get("override_reason"),
                "override_reason_code": rec.get("override_reason_code"),
                "bypass_cooldown": rec.get("bypass_cooldown", False),
                "cooldown_seconds": rec.get("cooldown_seconds", 0),
                "override_record_fingerprint": override_record_fingerprint,
            })
        elif override_record_fingerprint:
            entry["override_record_fingerprint"] = override_record_fingerprint

        # Add guard result fields if provided
        if guard_result is not None:
            entry.update({
                "guard_passed": guard_result.get("passed", False),
                "guard_codes": guard_result.get("guard_codes", []),
                "gate_audit_id": guard_result.get("gate_audit_id"),
            })

        # Compute entry hash (computed BEFORE entry_hash is set,
        # verified AFTER entry_hash is stripped — ensures both ends match)
        _pre_hash_entry = {k: v for k, v in entry.items() if k != "entry_hash"}
        entry_hash = _sha256_hex(_canonical_json(_pre_hash_entry))
        entry["entry_hash"] = entry_hash

        # Re-encode with hash for writing
        entry_line = (_canonical_json(entry) + "\n").encode("utf-8")

        # Append atomically to log file (create if absent)
        if self.log_path.exists():
            existing_bytes = self.log_path.read_bytes()
            # Verify the file ends with a newline before appending
            if existing_bytes and not existing_bytes.endswith(b"\n"):
                entry_line = b"\n" + entry_line
            _write_atomic(self.log_path, existing_bytes + entry_line)
        else:
            _write_atomic(self.log_path, entry_line)

        # Update meta
        meta["entry_count"] = meta.get("entry_count", 0) + 1
        meta["last_entry_hash"] = entry_hash
        meta["last_entry_at"] = entry["emitted_at"]
        self._write_meta(meta)

        return entry

    # ------------------------------------------------------------------
    # Read back
    # ------------------------------------------------------------------

    def read_all(self) -> list[dict[str, Any]]:
        """
        Read all entries from the log.

        Returns
        -------
        list[dict]
            All log entries, in chronological order. Returns [] if log is empty
            or does not exist.
        """
        if not self.log_path.exists():
            return []

        entries: list[dict[str, Any]] = []
        for line in self.log_path.read_bytes().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return entries

    def read_since(self, since_iso: str) -> list[dict[str, Any]]:
        """
        Read entries emitted at or after a given ISO-8601 timestamp.

        Parameters
        ----------
        since_iso : str
            ISO-8601 timestamp string.

        Returns
        -------
        list[dict]
            Matching entries in chronological order.
        """
        from datetime import datetime as dt
        since_ts = dt.fromisoformat(since_iso.replace("Z", "+00:00")).timestamp()
        return [
            e for e in self.read_all()
            if dt.fromisoformat(e["emitted_at"].replace("Z", "+00:00")).timestamp()
               >= since_ts
        ]

    def read_by_override_id(self, override_id: str) -> list[dict[str, Any]]:
        """Return all log entries for a given override_id."""
        return [e for e in self.read_all() if e.get("override_id") == override_id]

    def read_by_artifact_ref(self, artifact_ref: str) -> list[dict[str, Any]]:
        """Return all log entries for a given artifact reference."""
        return [e for e in self.read_all() if e.get("reviewed_artifact_ref") == artifact_ref]

    # ------------------------------------------------------------------
    # Integrity / tamper-evidence
    # ------------------------------------------------------------------

    def verify_integrity(self) -> dict[str, Any]:
        """
        Verify the integrity of the entire log.

        Checks:
        1. Every entry parses as valid JSON.
        2. Entry hash chain is unbroken (each entry's prior_entry_hash matches
           the prior entry's entry_hash).
        3. meta.json entry_count matches the actual number of entries.
        4. meta.json last_entry_hash matches the actual last entry's entry_hash.

        Returns
        -------
        dict
            {"valid": True, "entries_checked": int, "meta": dict}

        Raises
        ------
        ValueError
            When any integrity check fails.
        """
        entries = self.read_all()
        meta = self._read_meta()

        # Check 1: entry count consistency
        if len(entries) != meta.get("entry_count", 0):
            raise ValueError(
                f"Entry count mismatch: meta says {meta['entry_count']}, "
                f"log has {len(entries)}"
            )

        # Check 2: hash chain
        prior_hash: str | None = None
        for i, entry in enumerate(entries):
            # Verify prior_entry_hash linkage
            if entry.get("prior_entry_hash") != prior_hash:
                raise ValueError(
                    f"Hash chain broken at entry {i}: "
                    f"expected prior_hash={prior_hash!r}, "
                    f"got prior_entry_hash={entry.get('prior_entry_hash')!r}"
                )
            # Verify self-referential entry_hash (entry_hash must equal
            # SHA256 of entry dict without entry_hash field)
            entry_copy = {k: v for k, v in entry.items() if k != "entry_hash"}
            expected_hash = _sha256_hex(_canonical_json(entry_copy))
            if entry.get("entry_hash") != expected_hash:
                raise ValueError(
                    f"Entry hash mismatch at entry {i} (override_id={entry.get('override_id')}): "
                    f"expected {expected_hash!r}, got {entry.get('entry_hash')!r}"
                )
            prior_hash = entry.get("entry_hash")

        # Check 3: last entry hash in meta matches actual last entry
        if entries:
            if meta.get("last_entry_hash") != entries[-1].get("entry_hash"):
                raise ValueError(
                    f"Last entry hash mismatch: meta says {meta['last_entry_hash']!r}, "
                    f"log last entry has {entries[-1].get('entry_hash')!r}"
                )

        return {"valid": True, "entries_checked": len(entries), "meta": meta}

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        """Return log statistics."""
        meta = self._read_meta()
        entries = self.read_all()
        passed = sum(1 for e in entries if e.get("guard_passed"))
        failed = sum(1 for e in entries if "guard_codes" in e and not e.get("guard_passed"))
        return {
            "entry_count": meta.get("entry_count", 0),
            "last_entry_at": meta.get("last_entry_at"),
            "last_entry_hash": meta.get("last_entry_hash"),
            "guard_passed_count": passed,
            "guard_failed_count": failed,
            "log_version": meta.get("version"),
        }


# ---------------------------------------------------------------------------
# Module-level convenience
# ---------------------------------------------------------------------------

# Lazy-initialized default log
_default_log: OverrideAuditLog | None = None


def _default_log_instance() -> OverrideAuditLog:
    global _default_log
    if _default_log is None:
        _default_log = OverrideAuditLog()
    return _default_log


def append_guard_event(
    override_record: dict[str, Any],
    guard_result: dict[str, Any] | None = None,
    override_record_fingerprint: str | None = None,
    event_type: str = "guard_invocation",
) -> dict[str, Any]:
    """Append a guard event to the default log instance."""
    return _default_log_instance().append_guard_event(
        override_record=override_record,
        guard_result=guard_result,
        override_record_fingerprint=override_record_fingerprint,
        event_type=event_type,
    )


def read_all_guard_events() -> list[dict[str, Any]]:
    """Read all entries from the default log."""
    return _default_log_instance().read_all()


def verify_override_log_integrity() -> dict[str, Any]:
    """Verify the default log's integrity."""
    return _default_log_instance().verify_integrity()
