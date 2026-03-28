#!/usr/bin/env python3
"""
run_recovery_drill.py — Backup & Recovery Drill for Project Ortus.

Executes a timed restore/replay drill against existing ledger artifacts and
emits artifacts/ops/recovery_drill_report.json with:
  - drill_started_at / drill_completed_at / duration_s
  - pass / fail
  - replay_parity: whether each ledger entry reproduces identical output
  - checked_artifact_ids: list of review_ids inspected

Artifact sources used (in priority order):
  1. artifacts/e3_ledger/artifacts/<review_id>/artifact.json
  2. artifacts/e3_ledger/artifacts/<review_id>/meta.json
  3. artifacts/e3_ledger/artifacts/_e3_index.json  (catalog)

Replays are performed using the DRKPipeline with the original artifact
content pinned to its stored emitted_at timestamp and policy_context
extracted from the artifact (or a sensible default).

Exit codes:
    0 — drill passed (all artifacts replayed with parity)
    1 — drill failed (parity mismatch, missing artifact, or runtime error)
    2 — usage / setup error

Usage:
    python scripts/run_recovery_drill.py [--verbose] [--artifact-id <id>] [--output <path>]

    --artifact-id   Restrict drill to a single review_id (default: all in ledger index)
    --output        Output report path
                    (default: artifacts/ops/recovery_drill_report.json)
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

_SCRIPT_DIR = Path(__file__).resolve().parent
_ORTUS_ROOT = _SCRIPT_DIR.parent
_SRC_DIR = _ORTUS_ROOT / "src"

sys.path.insert(0, str(_SRC_DIR))

from drk_pipeline import DRKPipeline

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

LEDGER_INDEX_PATH = _ORTUS_ROOT / "artifacts" / "e3_ledger" / "artifacts" / "_e3_index.json"
DEFAULT_OUTPUT_PATH = _ORTUS_ROOT / "artifacts" / "ops" / "recovery_drill_report.json"
ARTIFACT_BASE = _ORTUS_ROOT / "artifacts"

# Default policy context when artifact carries none
_DEFAULT_POLICY_CONTEXT = {
    "required_classification": "internal",
    "retention_ttl_days": 365,
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _canonical_json(data: dict) -> str:
    """Stable JSON string for a dict (sorted keys, ascii-safe)."""
    return json.dumps(data, sort_keys=True, ensure_ascii=False)


def _dict_digest(data: dict) -> str:
    """SHA-256 hex of canonical JSON representation."""
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Artifact loading
# ---------------------------------------------------------------------------


def _load_ledger_index() -> list[dict[str, Any]]:
    """Load the e3 ledger index. Returns entries list or empty list on error."""
    if not LEDGER_INDEX_PATH.exists():
        return []
    try:
        raw = json.loads(LEDGER_INDEX_PATH.read_text(encoding="utf-8"))
        return list(raw.get("entries", []))
    except (json.JSONDecodeError, OSError):
        return []


def _load_artifact_file(review_id: str) -> dict[str, Any] | None:
    """Load artifact.json for a given review_id, or None if not found."""
    path = ARTIFACT_BASE / "e3_ledger" / "artifacts" / review_id / "artifact.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _load_artifact_meta(review_id: str) -> dict[str, Any] | None:
    """Load meta.json for a given review_id, or None if not found."""
    path = ARTIFACT_BASE / "e3_ledger" / "artifacts" / review_id / "meta.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------


def _extract_artifact_body(artifact_json: dict[str, Any]) -> dict[str, Any]:
    """
    Extract the core artifact body from a ledger artifact.json.

    Ledger artifact.json wraps everything under a 'verdict' / 'trace_entries' envelope.
    We extract the part that would have been presented to the DRK pipeline originally.
    """
    # The artifact field carries the content submitted for review
    if "artifact" in artifact_json:
        body = artifact_json["artifact"]
        if isinstance(body, dict):
            return body
    # Fallback: return everything except envelope keys
    envelope_keys = {"verdict", "trace_entries", "audit_artifact_digest", "stored_at"}
    return {k: v for k, v in artifact_json.items() if k not in envelope_keys}


def _build_pipeline(artifact_body: dict[str, Any], emitted_at: str, review_id: str):
    """
    Instantiate DRKPipeline with the artifact body and metadata.

    Policy context is extracted from the artifact if present, otherwise defaulted.
    """
    policy_context = artifact_body.get("policy_context") or _DEFAULT_POLICY_CONTEXT.copy()

    # reviewed_artifact_ref is set to the ledger path for provenance
    artifact_ref = (
        f"artifacts/e3_ledger/artifacts/{review_id}/artifact.json"
    )

    return DRKPipeline(
        artifact=artifact_body,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context=policy_context,
        reviewed_artifact_ref=artifact_ref,
        require_policy_context=False,  # use whatever was stored / default
        require_evidence_refs=False,
    )


def _verdict_digest(verdict: dict[str, Any]) -> str:
    """Stable digest of the stable verdict fields."""
    stable = {
        "review_id": verdict.get("review_id"),
        "status": verdict.get("status"),
        "reason_codes": sorted(verdict.get("reason_codes", [])),
        "severity": verdict.get("severity"),
        "category": verdict.get("category"),
    }
    return _dict_digest(stable)


def _replay_parity(stored_verdict: dict[str, Any], replay_verdict: dict[str, Any]) -> tuple[bool, str | None]:
    """
    Compare stored verdict against replay verdict for parity.

    Returns (parity, mismatch_detail).  parity is True when the stable
    verdict fields (status, reason_codes, severity, category) match.
    """
    for field in ("review_id", "status", "reason_codes", "severity", "category"):
        stored_val = stored_verdict.get(field)
        replay_val = replay_verdict.get(field)
        if stored_val != replay_val:
            detail = (
                f"field '{field}' mismatch: stored={stored_val!r} replay={replay_val!r}"
            )
            return False, detail

    # Additionally check reason_codes as a sorted set comparison
    stored_rcs = sorted(stored_verdict.get("reason_codes", []))
    replay_rcs = sorted(replay_verdict.get("reason_codes", []))
    if stored_rcs != replay_rcs:
        detail = (
            f"reason_codes mismatch after sort: stored={stored_rcs!r} replay={replay_rcs!r}"
        )
        return False, detail

    return True, None


# ---------------------------------------------------------------------------
# Drill execution
# ---------------------------------------------------------------------------


def _drill_single(
    review_id: str,
    verbose: bool = False,
) -> dict[str, Any]:
    """
    Run the recovery drill for one artifact.

    Returns a dict with:
      artifact_id, status (pass|fail|error), parity (bool|null),
      mismatch_detail (str|null), stored_verdict_digest (str|null),
      replay_verdict_digest (str|null), duration_ms (float|null),
      error (str|null)
    """
    entry: dict[str, Any] = {
        "artifact_id": review_id,
        "status": "error",
        "parity": None,
        "mismatch_detail": None,
        "stored_verdict_digest": None,
        "replay_verdict_digest": None,
        "duration_ms": None,
        "error": None,
    }

    # Load artifact.json
    artifact_json = _load_artifact_file(review_id)
    if artifact_json is None:
        entry["error"] = "artifact.json not found in ledger"
        entry["status"] = "fail"
        return entry

    # Load meta.json
    meta = _load_artifact_meta(review_id)

    # Extract emitted_at — prefer meta, then artifact
    emitted_at = (
        meta.get("emitted_at")
        if meta
        else artifact_json.get("emitted_at")
    )
    if not emitted_at:
        emitted_at = artifact_json.get("verdict", {}).get("emitted_at", "2026-03-27T10:00:00Z")

    # Extract stored verdict
    stored_verdict = artifact_json.get("verdict")
    if not stored_verdict:
        entry["error"] = "no verdict found in artifact.json"
        entry["status"] = "fail"
        return entry

    entry["stored_verdict_digest"] = _verdict_digest(stored_verdict)

    # Build artifact body for replay
    artifact_body = _extract_artifact_body(artifact_json)

    # Run pipeline replay
    start = time.monotonic()
    try:
        pipeline = _build_pipeline(artifact_body, emitted_at, review_id)
        result = pipeline.run()
    except Exception as exc:  # pragma: no cover — unexpected runtime failure
        entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["status"] = "error"
        entry["duration_ms"] = (time.monotonic() - start) * 1000
        return entry

    duration_ms = (time.monotonic() - start) * 1000
    entry["duration_ms"] = round(duration_ms, 2)

    replay_verdict = result.get("verdict", {})
    entry["replay_verdict_digest"] = _verdict_digest(replay_verdict)

    parity, mismatch = _replay_parity(stored_verdict, replay_verdict)
    entry["parity"] = parity
    entry["mismatch_detail"] = mismatch

    if parity:
        entry["status"] = "pass"
    else:
        entry["status"] = "fail"

    if verbose:
        print(
            f"  [{entry['status'].upper():4s}] {review_id}  "
            f"parity={parity}  {duration_ms:.1f}ms"
        )
        if mismatch:
            print(f"           !! {mismatch}")

    return entry


def _collect_review_ids(requested_id: str | None) -> list[str]:
    """Return the list of review_ids to drill."""
    if requested_id:
        return [requested_id]

    index_entries = _load_ledger_index()
    if index_entries:
        return [e["review_id"] for e in index_entries if "review_id" in e]

    # Fallback: scan the ledger directory
    ledger_dir = ARTIFACT_BASE / "e3_ledger" / "artifacts"
    if not ledger_dir.exists():
        return []
    return [
        d.name
        for d in ledger_dir.iterdir()
        if d.is_dir() and not d.name.startswith("_")
    ]


def run_drill(
    requested_artifact_id: str | None = None,
    output_path: Path | None = None,
    verbose: bool = False,
) -> dict[str, Any]:
    """
    Execute the full recovery drill and return the report dict.

    The report is also written to output_path.
    """
    started_at = _utcnow()
    drill_start = time.monotonic()

    output_path = output_path or DEFAULT_OUTPUT_PATH
    review_ids = _collect_review_ids(requested_artifact_id)

    if verbose:
        print(f"[Recovery Drill] Starting — {len(review_ids)} artifact(s) to check")
        print(f"[Recovery Drill] Ledger index: {LEDGER_INDEX_PATH}")

    results: list[dict[str, Any]] = []
    for rid in review_ids:
        results.append(_drill_single(rid, verbose=verbose))

    duration_s = time.monotonic() - drill_start
    completed_at = _utcnow()

    passed = sum(1 for r in results if r["status"] == "pass")
    failed = sum(1 for r in results if r["status"] in ("fail", "error"))

    # Top-level pass/fail
    drill_pass = all(r["status"] == "pass" for r in results) if results else False

    checked_artifact_ids = [r["artifact_id"] for r in results]

    report: dict[str, Any] = {
        "artifact": "recovery_drill_report",
        "version": 1,
        "drill_started_at": started_at,
        "drill_completed_at": completed_at,
        "duration_s": round(duration_s, 3),
        "pass": drill_pass,
        "replay_parity": drill_pass,
        "checked_artifact_ids": checked_artifact_ids,
        "summary": {
            "total": len(results),
            "passed": passed,
            "failed": failed,
        },
        "results": results,
    }

    # Write report
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]

    verbose = "--verbose" in argv or "-v" in argv
    requested_id: str | None = None
    output_path: Path | None = None

    for i, arg in enumerate(argv):
        if arg == "--artifact-id" and i + 1 < len(argv):
            requested_id = argv[i + 1]
        elif arg == "--output" and i + 1 < len(argv):
            output_path = Path(argv[i + 1])
        elif arg == "--help" or arg == "-h":
            print(__doc__)
            return 0

    try:
        report = run_drill(
            requested_artifact_id=requested_id,
            output_path=output_path,
            verbose=verbose,
        )
    except Exception as exc:  # pragma: no cover
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    status_word = "PASS" if report["pass"] else "FAIL"
    print(
        f"[Recovery Drill] {status_word} — "
        f"{report['summary']['passed']}/{report['summary']['total']} artifacts passed, "
        f"duration={report['duration_s']}s"
    )
    print(f"[Recovery Drill] Report: {output_path or DEFAULT_OUTPUT_PATH}")

    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(_main())
