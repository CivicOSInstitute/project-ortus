"""
PRAESIDIUM MVP Output Contract — Emitter and Validator.

Provides the canonical output contract for a PRAESIDIUM MVP run.

Schema: schemas/praesidium_summary.schema.json

Emits:
    PRAESIDIUMSummary — structured output artifact conforming to the contract.
    Contains: run_id, DRK verdict, pipeline integrity, gate status, ledger ref,
    and run statistics.

Validates:
    validate_summary(artifact) — validates an incoming summary against the schema
    and runs cross-field consistency checks.

Run tests:
    pytest tests/test_praesidium_contract.py -v

Run preflight:
    python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import jsonschema
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False

# DRK pipeline integration — uses the existing pipeline to produce the verdict.
try:
    from drk_pipeline import DRKPipeline, STAGE_INDEX
    _HAS_DRK_PIPELINE = True
except ImportError:
    _HAS_DRK_PIPELINE = False
    DRKPipeline = None

# Audit trace — to capture digest of the linked audit artifact.
try:
    from audit_trace import emit_audit_trace
    _HAS_AUDIT_TRACE = True
except ImportError:
    _HAS_AUDIT_TRACE = False
    emit_audit_trace = None


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION = "1.0.0"
STAGE = "PRAESIDIUM_MVP_RUN"
STAGE_ORDER = (
    "ingress_canonicalization",
    "contract_evaluation",
    "quality_evaluation",
    "policy_evaluation",
    "provenance_synthesis",
    "verdict_emission",
)


# ---------------------------------------------------------------------------
# Schema path helper
# ---------------------------------------------------------------------------

def _default_schema_path() -> Path:
    return Path(__file__).parent.parent / "schemas" / "praesidium_summary.schema.json"


# ---------------------------------------------------------------------------
# Canonical JSON helpers (mirrors drk_pipeline / audit_trace patterns)
# ---------------------------------------------------------------------------

_CANONICAL_JSON_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}


def _canonical_json(data: Any) -> str:
    """Deterministic JSON serialization."""
    return json.dumps(data, **_CANONICAL_JSON_KWARGS)


def _fingerprint(data: Any) -> str:
    """SHA-256 hex digest of canonical JSON representation."""
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def _generate_run_id() -> str:
    """Generate a short 8-char hex run identifier."""
    return secrets.token_hex(4)


# ---------------------------------------------------------------------------
# Cross-artifact consistency validation
# ---------------------------------------------------------------------------

def _assert_audit_trace_cross_check(
    summary: dict[str, Any],
    audit_trace_artifact: dict[str, Any],
) -> None:
    """
    Verify digest linkage and run_id/review_id consistency between summary
    and the linked audit trace artifact.

    Raises ValueError on any inconsistency.
    """
    # 1. audit_trace_digest must equal the canonical digest of the audit artifact.
    provided_digest = summary.get("audit_trace_digest")
    if provided_digest is None:
        raise ValueError(
            "Summary consistency failed: audit_trace_digest is absent but "
            "audit_trace_artifact was provided to validate_summary"
        )

    safe_artifact = {
        k: v for k, v in audit_trace_artifact.items()
        if k != "audit_artifact_digest"
    }
    expected_digest = _fingerprint(safe_artifact)

    if provided_digest != expected_digest:
        raise ValueError(
            f"Summary consistency failed: summary.audit_trace_digest "
            f"({provided_digest!r}) does not match the canonical digest of "
            f"the audit trace artifact ({expected_digest!r}); the artifact may "
            "have been modified after the summary was produced"
        )

    # 2. run_id (8-char hex) must be derivable from verdict.review_id.
    #    Mirrors the CLI's own derivation: if review_id is already 8 hex chars
    #    it is used verbatim; otherwise it is SHA-256 truncated to 8 chars.
    run_id = summary.get("run_id")
    verdict = summary.get("verdict", {})
    verdict_review_id = verdict.get("review_id")

    if verdict_review_id is None:
        raise ValueError(
            "Summary consistency failed: verdict.review_id is absent"
        )

    def _is_8hex(s: str) -> bool:
        return len(s) == 8 and all(c in "0123456789abcdef" for c in s.lower())

    if _is_8hex(verdict_review_id):
        expected_run_id = verdict_review_id.lower()
    else:
        expected_run_id = hashlib.sha256(verdict_review_id.encode()).hexdigest()[:8]

    if run_id != expected_run_id:
        raise ValueError(
            f"Summary consistency failed: summary.run_id ({run_id!r}) "
            f"does not match the derived run_id ({expected_run_id!r}) "
            f"from verdict.review_id ({verdict_review_id!r})"
        )


# ---------------------------------------------------------------------------
# Cross-field consistency validation
# ---------------------------------------------------------------------------

def _assert_summary_consistency(summary: dict[str, Any]) -> None:
    """Enforce cross-field consistency beyond schema shape."""
    verdict = summary.get("verdict", {})
    pipeline = summary.get("pipeline_integrity", {})
    gate = summary.get("gate_status", {})
    ledger = summary.get("ledger_ref", {})
    run_stats = summary.get("run_stats", {})

    # ── 1. Ledger consistency (no pipeline dependency) ──────────────────────
    if ledger.get("status") == "inscribed" and not ledger.get("content_hash"):
        raise ValueError(
            "Summary consistency failed: ledger_ref.status is inscribed but no content_hash provided"
        )

    # ── 2. Audit trace digest format ───────────────────────────────────────
    audit_digest = summary.get("audit_trace_digest")
    if audit_digest:
        if not isinstance(audit_digest, str):
            raise ValueError(
                f"Summary consistency failed: audit_trace_digest must be a string, "
                f"got {type(audit_digest).__name__}"
            )
        if len(audit_digest) != 64:
            raise ValueError(
                f"Summary consistency failed: audit_trace_digest must be 64 hex chars, "
                f"got length {len(audit_digest)}"
            )

    # ── 3. Run stats cardinality ───────────────────────────────────────────
    total = run_stats.get("total_artifacts_reviewed")
    accepted_s = run_stats.get("artifacts_accepted", 0)
    rejected_s = run_stats.get("artifacts_rejected", 0)
    needs_review_s = run_stats.get("artifacts_needs_review", 0)
    if isinstance(total, int):
        if accepted_s + rejected_s + needs_review_s > total:
            raise ValueError(
                "Summary consistency failed: sum of run_stats outcome counts "
                "exceeds total_artifacts_reviewed"
            )

    # ── 4. Gate consistency with verdict (no pipeline dependency) ─────────────
    status = verdict.get("status")
    gate_passed = gate.get("passed")
    if gate_passed is True and status == "reject":
        raise ValueError(
            "Summary consistency failed: gate_status.passed=True but verdict status is reject"
        )

    # ── 5. Pipeline integrity ───────────────────────────────────────────────
    stages_completed = pipeline.get("stages_completed", [])
    stage_count = pipeline.get("stage_count")
    all_stages_passed = pipeline.get("all_stages_passed", False)

    # Stage count must match length of stages_completed.
    if isinstance(stage_count, int) and len(stages_completed) != stage_count:
        raise ValueError(
            f"Summary consistency failed: pipeline_integrity.stage_count ({stage_count}) "
            f"does not match len(stages_completed) ({len(stages_completed)})"
        )

    # all_stages_passed=True requires verdict status to be accept.
    if all_stages_passed and status == "reject":
        raise ValueError(
            "Summary consistency failed: all_stages_passed=True but verdict status is reject"
        )

    # A verdict of "accept" requires all 6 stages to have completed.
    if status == "accept" and len(stages_completed) < 6:
        raise ValueError(
            "Summary consistency failed: verdict status is accept but fewer than 6 stages completed"
        )


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

def _validate_schema(summary: dict[str, Any], schema_path: Path | None = None) -> list[str]:
    """
    Validate summary against the JSON schema.

    Returns a list of error strings (empty = valid).
    Does not raise — accumulates all errors.
    """
    if not _HAS_JSONSCHEMA:
        return []  # Best-effort: skip jsonschema validation if unavailable

    path = schema_path or _default_schema_path()
    if not path.exists():
        return [f"Schema not found at {path}"]

    with open(path) as f:
        schema = json.load(f)

    validator = jsonschema.Draft202012Validator(schema)
    errors = list(validator.iter_errors(summary))
    return [
        f"{e.json_path}: {e.message}" for e in errors
    ]


# ---------------------------------------------------------------------------
# Public emitter
# ---------------------------------------------------------------------------

def emit_praesidium_summary(
    run_id: str | None = None,
    run_label: str | None = None,
    verdict: dict[str, Any] | None = None,
    audit_trace_artifact: dict[str, Any] | None = None,
    stages_completed: list[str] | None = None,
    early_termination: str | None = None,
    fail_safe_triggered: bool = False,
    gate_status: str = "not_run",
    gate_passed: bool = False,
    gate_version: str | None = None,
    gate_reason_codes: list[str] | None = None,
    digest_chain_valid: bool | None = None,
    ledger_status: str = "not_required",
    ledger_version: str | None = None,
    ledger_inscribed_at: str | None = None,
    ledger_content_hash: str | None = None,
    total_artifacts: int = 1,
    artifacts_accepted: int = 0,
    artifacts_rejected: int = 0,
    artifacts_needs_review: int = 0,
    run_duration_ms: int | None = None,
    pipeline_version: str = "1.0.0",
    artifact: dict[str, Any] | None = None,
    policy_context: dict[str, Any] | None = None,
    schema_path: str | Path | None = None,
    _start_time: float | None = None,
    _run_at: str | None = None,
) -> dict[str, Any]:
    """
    Emit a PRAESIDIUM MVP run summary artifact.

    This function wraps the DRK pipeline to produce a verdict (if not supplied),
    then assembles and validates the full summary contract artifact.

    Parameters
    ----------
    run_id : str, optional
        8-char hex run identifier. Auto-generated if omitted.
    run_label : str, optional
        Human-readable run label.
    verdict : dict, optional
        Pre-built DRK verdict dict. If omitted, runs the DRK pipeline on `artifact`.
    audit_trace_artifact : dict, optional
        Pre-built audit trace artifact. If omitted, produced alongside the verdict.
    stages_completed : list of str, optional
        Ordered list of completed stage names. Inferred from verdict if omitted.
    early_termination : str, optional
        Stage at which the pipeline terminated early, if any.
    fail_safe_triggered : bool, default False
        Whether a fail-safe gate was triggered.
    gate_status : str, default "not_run"
        E4 gate status: "pass", "fail", "bypass", "not_run".
    gate_passed : bool, default False
        Whether the gate passed.
    gate_version : str, optional
        Version of the gate module.
    gate_reason_codes : list of str, optional
        Reason codes produced at the gate.
    digest_chain_valid : bool, optional
        Whether the digest chain integrity check passed at the gate.
    ledger_status : str, default "not_required"
        E3 ledger inscription status.
    ledger_version : str, optional
        Version of the ledger module.
    ledger_inscribed_at : str, optional
        ISO-8601 timestamp of ledger inscription.
    ledger_content_hash : str, optional
        SHA-256 content hash of the ledger entry.
    total_artifacts : int, default 1
        Total artifacts reviewed in this run.
    artifacts_accepted : int, default 0
        Artifacts with accept verdict.
    artifacts_rejected : int, default 0
        Artifacts with reject verdict.
    artifacts_needs_review : int, default 0
        Artifacts with needs_review verdict.
    run_duration_ms : int, optional
        Wall-clock duration of this run in milliseconds.
    pipeline_version : str, default "1.0.0"
        Version of the DRK pipeline.
    artifact : dict, optional
        Artifact to submit to the DRK pipeline (used when verdict is None).
    policy_context : dict, optional
        Policy context supplied to the DRK pipeline.
    schema_path : str or Path, optional
        Override path to praesidium_summary.schema.json.
    _start_time : float, optional
        Internal: start timestamp for duration measurement.
    _run_at : str, optional
        Internal: wall-clock timestamp for run_at. When supplied, suppresses
        the default ``datetime.now(timezone.utc)`` call so that repeated calls
        with the same verdict and run_id produce identical output (determinism).
        The caller is responsible for supplying a stable timestamp from its
        own capture point (e.g. the CLI's ``emitted_at``).

    Returns
    -------
    dict
        Validated PRAESIDIUM MVP run summary artifact.
    """
    if run_id is None:
        run_id = _generate_run_id()

    if run_label is None:
        run_label = f"praesidium-mvp-run-{run_id}"

    run_at = _run_at or datetime.now(timezone.utc).isoformat()

    # ── Produce DRK verdict ────────────────────────────────────────────────
    if verdict is None:
        if not _HAS_DRK_PIPELINE or DRKPipeline is None:
            raise RuntimeError(
                "praesidium_contract.emit_praesidium_summary requires drk_pipeline "
                "when verdict is not supplied. Install dependencies or pass verdict explicitly."
            )
        if artifact is None:
            raise ValueError(
                "praesidium_contract.emit_praesidium_summary requires either verdict "
                "or artifact (to run the DRK pipeline)"
            )
        start = _start_time or time.time()
        pipeline = DRKPipeline(
            artifact=artifact,
            review_id=run_id,
            emitted_at=run_at,
            policy_context=policy_context,
        )
        pipeline.run()
        # DRK pipeline stores verdict as the verdict_emission trace entry's verdict sub-field.
        verdict_outcome = pipeline.trace[STAGE_INDEX["verdict_emission"]].get("verdict")
        verdict = verdict_outcome

        # Produce audit trace artifact if not provided.
        if audit_trace_artifact is None and _HAS_AUDIT_TRACE:
            try:
                audit_trace_artifact = emit_audit_trace(pipeline)
            except Exception:
                pass  # Best-effort: non-fatal

        if run_duration_ms is None:
            run_duration_ms = int((time.time() - start) * 1000)

    # ── Derive pipeline integrity ──────────────────────────────────────────
    if stages_completed is None:
        # Infer from verdict if all 6 stages are present.
        trace_entries = (
            audit_trace_artifact.get("trace_entries", [])
            if audit_trace_artifact
            else []
        )
        stages_completed = [entry["stage"] for entry in trace_entries] if trace_entries else []
        if not stages_completed and verdict.get("status") == "accept":
            # Fall back: assume full pipeline for clean accept verdicts.
            stages_completed = list(STAGE_ORDER)

    stage_count = len(stages_completed)
    all_stages_passed = (
        stage_count == len(STAGE_ORDER)
        and verdict.get("status") == "accept"
        and not fail_safe_triggered
    )

    # ── Derive audit trace digest ──────────────────────────────────────────
    audit_trace_digest: str | None = None
    if audit_trace_artifact:
        # Compute the digest of the audit artifact itself (deterministic).
        safe_artifact = {k: v for k, v in audit_trace_artifact.items() if k != "audit_artifact_digest"}
        audit_trace_digest = _fingerprint(safe_artifact)

    # ── Gate status ───────────────────────────────────────────────────────
    gate_status_record: dict[str, Any] = {
        "gate": "E4_INTEGRATION_GATE",
        "status": gate_status,
        "passed": gate_passed,
    }
    if gate_version:
        gate_status_record["gate_version"] = gate_version
    if gate_reason_codes:
        gate_status_record["reason_codes"] = gate_reason_codes
    if digest_chain_valid is not None:
        gate_status_record["digest_chain_valid"] = digest_chain_valid

    # ── Ledger ref ────────────────────────────────────────────────────────
    ledger_ref: dict[str, Any] = {
        "review_id": run_id,
        "status": ledger_status,
    }
    if ledger_version:
        ledger_ref["ledger_version"] = ledger_version
    if ledger_inscribed_at:
        ledger_ref["inscribed_at"] = ledger_inscribed_at
    if ledger_content_hash:
        ledger_ref["content_hash"] = ledger_content_hash

    # ── Run stats ─────────────────────────────────────────────────────────
    run_stats: dict[str, Any] = {
        "total_artifacts_reviewed": total_artifacts,
        "artifacts_accepted": artifacts_accepted,
        "artifacts_rejected": artifacts_rejected,
        "artifacts_needs_review": artifacts_needs_review,
    }
    if run_duration_ms is not None:
        run_stats["run_duration_ms"] = run_duration_ms

    # ── Assemble summary ──────────────────────────────────────────────────
    summary: dict[str, Any] = {
        "run_id": run_id,
        "schema_version": SCHEMA_VERSION,
        "stage": STAGE,
        "run_label": run_label,
        "run_at": run_at,
        "pipeline_version": pipeline_version,
        "verdict": verdict,
        "pipeline_integrity": {
            "stages_completed": stages_completed,
            "stage_count": stage_count,
            "all_stages_passed": all_stages_passed,
            "early_termination": early_termination,
            "fail_safe_triggered": fail_safe_triggered,
        },
        "gate_status": gate_status_record,
        "ledger_ref": ledger_ref,
        "run_stats": run_stats,
    }

    if audit_trace_digest:
        summary["audit_trace_digest"] = audit_trace_digest

    # ── Validate ──────────────────────────────────────────────────────────
    schema_errs = _validate_schema(summary, Path(schema_path) if schema_path else None)
    if schema_errs:
        raise ValueError(
            f"PRAESIDIUM summary schema validation failed: " + "; ".join(schema_errs)
        )

    _assert_summary_consistency(summary)

    return summary


# ---------------------------------------------------------------------------
# Public validator
# ---------------------------------------------------------------------------

def validate_summary(
    summary: dict[str, Any],
    schema_path: str | Path | None = None,
    assert_consistency: bool = True,
    audit_trace_artifact: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Validate a PRAESIDIUM MVP run summary artifact.

    Parameters
    ----------
    summary : dict
        The summary artifact to validate.
    schema_path : str or Path, optional
        Override path to praesidium_summary.schema.json.
    assert_consistency : bool, default True
        Also run cross-field consistency checks.
    audit_trace_artifact : dict, optional
        The linked audit trace artifact. When provided, cross-checks that
        ``summary.audit_trace_digest`` matches the canonical digest of the
        artifact and that ``summary.run_id`` maps consistently to
        ``summary.verdict.review_id`` (8-char hex suffix of the full review
        identifier).

    Returns
    -------
    dict
        {"valid": True, "summary": <summary>} on success.

    Raises
    ------
    ValueError
        When schema or consistency validation fails.
    """
    path = Path(schema_path) if schema_path else _default_schema_path()

    # Schema validation (best-effort when jsonschema unavailable).
    schema_errs = _validate_schema(summary, path)
    if schema_errs:
        raise ValueError(
            f"PRAESIDIUM summary schema validation failed: " + "; ".join(schema_errs)
        )

    # Core shape checks (defense-in-depth even without jsonschema).
    required_top_level = [
        "run_id", "schema_version", "stage", "run_label", "run_at",
        "verdict", "pipeline_integrity", "gate_status",
    ]
    missing = [k for k in required_top_level if k not in summary]
    if missing:
        raise ValueError(
            f"PRAESIDIUM summary missing required field(s): {', '.join(missing)}"
        )

    # Stage must be the PRAESIDIUM sentinel value.
    if summary.get("stage") != STAGE:
        raise ValueError(
            f"PRAESIDIUM summary stage must be {STAGE!r}, got {summary.get('stage')!r}"
        )

    # Schema version must match.
    if summary.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"PRAESIDIUM summary schema_version must be {SCHEMA_VERSION!r}, "
            f"got {summary.get('schema_version')!r}"
        )

    # Ledger ref must be present.
    if "ledger_ref" not in summary:
        raise ValueError("PRAESIDIUM summary missing ledger_ref")

    # ── Cross-artifact consistency checks ────────────────────────────────
    if audit_trace_artifact is not None:
        _assert_audit_trace_cross_check(summary, audit_trace_artifact)

    if assert_consistency:
        _assert_summary_consistency(summary)

    return {"valid": True, "summary": summary}


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def _main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Emit a PRAESIDIUM MVP run summary artifact.")
    parser.add_argument("--run-id", type=str, help="8-char hex run identifier")
    parser.add_argument("--label", type=str, help="Human-readable run label")
    parser.add_argument("--gate-status", default="not_run",
                        choices=["pass", "fail", "bypass", "not_run"])
    parser.add_argument("--gate-passed", action="store_true")
    parser.add_argument("--output", "-o", type=str, help="Output path (default: stdout)")
    args = parser.parse_args()

    summary = emit_praesidium_summary(
        run_id=args.run_id,
        run_label=args.label,
        gate_status=args.gate_status,
        gate_passed=args.gate_passed,
    )

    text = _canonical_json(summary)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Written: {args.output}")
    else:
        print(text)


if __name__ == "__main__":
    _main()
