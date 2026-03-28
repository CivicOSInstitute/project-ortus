"""
A4 — DRK Audit Trace Artifact.

Produces a structured per-review audit trace artifact containing:
- All stage outcomes with reason codes
- Linkage to review_id and canonical digest
- Deterministic serialization (sorted keys, stable encoding)

Schema: schemas/drk_audit_trace.schema.json

Run tests:
  pytest tests/test_drk_audit_trace.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from drk_pipeline import (
    DRKPipeline,
    FailSafeRejection,
    PolicyViolation,
    STAGE_ORDER,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CANONICAL_JSON_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}


def _canonical_json(data: Any) -> str:
    """Deterministic JSON serialization."""
    return json.dumps(data, **_CANONICAL_JSON_KWARGS)


def _fingerprint(data: Any) -> str:
    """SHA-256 hex digest of canonical JSON representation."""
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def _normalize_stage_hint(stage_name: str) -> str:
    """Normalize stage-name punctuation for diagnostics (no acceptance semantics)."""
    # Diagnostic-only normalization: transliterate unicode accents/compat glyphs and
    # collapse punctuation/separator runs to underscores so hints remain robust across
    # variants like spaces, dashes, dots, slashes, and common unicode punctuation.
    normalized_unicode = unicodedata.normalize("NFKD", stage_name.strip().lower())
    normalized_without_marks = "".join(
        ch for ch in normalized_unicode if not unicodedata.combining(ch)
    )
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized_without_marks)
    return normalized.strip("_")


def _script_groups_for_token(token: str) -> list[str]:
    """Return sorted script groups observed in alphabetic code points."""
    groups: set[str] = set()
    for ch in token:
        if not ch.isalpha():
            continue
        name = unicodedata.name(ch, "")
        if "LATIN" in name:
            groups.add("LATIN")
        elif "CYRILLIC" in name:
            groups.add("CYRILLIC")
        elif "GREEK" in name:
            groups.add("GREEK")
        elif "CJK" in name:
            groups.add("CJK")
        elif "HIRAGANA" in name:
            groups.add("HIRAGANA")
        elif "KATAKANA" in name:
            groups.add("KATAKANA")
        elif "HANGUL" in name:
            groups.add("HANGUL")
        elif "HEBREW" in name:
            groups.add("HEBREW")
        elif "ARABIC" in name:
            groups.add("ARABIC")
        elif "DEVANAGARI" in name:
            groups.add("DEVANAGARI")
        elif "THAI" in name:
            groups.add("THAI")
        else:
            groups.add("OTHER")
    return sorted(groups)


def _non_ascii_alpha_codepoints(token: str) -> list[str]:
    """Return deterministic non-ASCII alphabetic codepoint diagnostics for a token."""
    points = {
        f"U+{ord(ch):04X}:{unicodedata.name(ch, 'UNKNOWN')}"
        for ch in token
        if ch.isalpha() and ord(ch) > 127
    }
    return sorted(points)


def _non_ascii_alpha_codepoint_counts(token: str) -> list[str]:
    """Return deterministic repeated non-ASCII alphabetic codepoint diagnostics for a token."""
    counts: Counter[str] = Counter(
        f"U+{ord(ch):04X}:{unicodedata.name(ch, 'UNKNOWN')}"
        for ch in token
        if ch.isalpha() and ord(ch) > 127
    )
    # Compactness refinement: only surface counted diagnostics when repetition
    # adds information beyond the deduplicated codepoint list.
    return [f"{point} x{counts[point]}" for point in sorted(counts) if counts[point] > 1]


def _unknown_stage_non_ascii_diagnostic_suffixes(token: str) -> list[str]:
    """Return ordered optional non-ASCII diagnostic suffixes for unknown stage tokens."""
    suffixes: list[str] = []
    non_ascii_points = _non_ascii_alpha_codepoints(token)
    if non_ascii_points:
        suffixes.append(
            " (diagnostic: non_ascii_alpha_codepoints="
            f"{non_ascii_points!r})"
        )

    # Optional-presence refinement: only include count diagnostics when
    # repetition adds information beyond the deduplicated codepoint list.
    non_ascii_point_counts = _non_ascii_alpha_codepoint_counts(token)
    if non_ascii_point_counts:
        suffixes.append(
            " (diagnostic: non_ascii_alpha_codepoint_counts="
            f"{non_ascii_point_counts!r})"
        )

    return suffixes


# ---------------------------------------------------------------------------
# Stage-outcome → trace-entry normalizer
# ---------------------------------------------------------------------------

def _normalize_trace_entry(
    stage_outcome: dict[str, Any],
    review_id: str,
    digest: str,
    emitted_at: str,
) -> dict[str, Any]:
    """
    Normalize a raw stage outcome dict into a canonical trace-entry format
    suitable for the audit artifact.

    review_id, digest, and emitted_at are taken from the artifact-level authority
    (not from the stage outcome) to ensure linkage integrity across all entries.

    Each trace entry carries:
      - stage: stage name
      - review_id: linked review identifier (artifact-level authority)
      - digest: ingress canonical fingerprint (shared across all entries)
      - result: stage result string (pass/fail/warn/skipped/blocking_violations/fail_safe_rejected)
      - reason_code: primary DRK reason code; null if no codes
      - reason_codes: full list of reason codes from this stage
      - emitted_at: ISO-8601 UTC timestamp of the review (artifact-level authority)
      - _order: position in trace (for determinism verification)
    """
    # Resolve result — ingress and provenance always "pass" structurally
    stage = stage_outcome["stage"]
    raw_result = stage_outcome.get("result", "unknown")
    if stage in ("ingress_canonicalization", "provenance_synthesis"):
        result = "pass"
    elif stage == "verdict_emission":
        verdict_status = stage_outcome.get("verdict", {}).get("status")
        result = verdict_status if verdict_status else raw_result
    else:
        result = raw_result

    reason_codes: list[str] = []
    primary_reason_code: str | None = None

    # Collect reason codes based on stage type
    if stage_outcome["stage"] == "contract_evaluation":
        if result == "fail":
            reason_codes = ["SCH001"]
            primary_reason_code = "SCH001"
        elif result == "skipped":
            reason_codes = ["UNK001"]
            primary_reason_code = "UNK001"

    elif stage_outcome["stage"] == "quality_evaluation":
        reason_codes = [f["code"] for f in stage_outcome.get("findings", [])]
        if reason_codes:
            primary_reason_code = reason_codes[0]

    elif stage_outcome["stage"] == "policy_evaluation":
        # May have violations injected (from PolicyViolation handler) or fail-safe entry
        if stage_outcome.get("fail_safe_rejected"):
            reason_codes = stage_outcome.get("reason_codes", ["GVN001"])
            primary_reason_code = reason_codes[0] if reason_codes else "GVN001"
        elif stage_outcome.get("violations"):
            reason_codes = [v["code"] for v in stage_outcome["violations"]]
            primary_reason_code = reason_codes[0] if reason_codes else None
        elif result in ("warn", "pass"):
            reason_codes = [v["code"] for v in stage_outcome.get("non_blocking_violations", [])]
            primary_reason_code = reason_codes[0] if reason_codes else None

    elif stage_outcome["stage"] == "verdict_emission":
        reason_codes = stage_outcome.get("verdict", {}).get("reason_codes", [])
        # Include fail-safe codes from verdict stage
        fail_safe_codes = stage_outcome.get("fail_safe_codes", [])
        for fc in fail_safe_codes:
            if fc["code"] not in reason_codes:
                reason_codes.append(fc["code"])
        if reason_codes:
            primary_reason_code = reason_codes[0]

    elif stage_outcome["stage"] == "ingress_canonicalization":
        # Ingress has no reason codes — it's always "pass" (normalization)
        reason_codes = []
        primary_reason_code = None

    elif stage_outcome["stage"] == "provenance_synthesis":
        # Provenance has no reason codes in the happy path
        reason_codes = []
        primary_reason_code = None

    # Deduplicate while preserving order
    seen = set()
    deduped = []
    for c in reason_codes:
        if c not in seen:
            seen.add(c)
            deduped.append(c)
    reason_codes = deduped

    # Determine primary reason code if none selected yet
    if primary_reason_code is None and reason_codes:
        primary_reason_code = reason_codes[0]

    entry: dict[str, Any] = {
        "stage": stage_outcome["stage"],
        "review_id": review_id,
        "digest": digest,
        "result": result,
        "reason_code": primary_reason_code,
        "reason_codes": reason_codes,
        "emitted_at": emitted_at,
        "_order": STAGE_ORDER.index(stage_outcome["stage"]) if stage_outcome["stage"] in STAGE_ORDER else -1,
    }

    # Include stage-specific detail payloads (non-empty only)
    if stage_outcome["stage"] == "contract_evaluation" and stage_outcome.get("errors"):
        entry["errors"] = stage_outcome["errors"]
    if stage_outcome["stage"] == "quality_evaluation" and stage_outcome.get("findings"):
        entry["findings"] = stage_outcome["findings"]
    if stage_outcome["stage"] == "policy_evaluation":
        if stage_outcome.get("violations"):
            entry["violations"] = stage_outcome["violations"]
        if stage_outcome.get("non_blocking_violations"):
            entry["non_blocking_violations"] = stage_outcome["non_blocking_violations"]
        if stage_outcome.get("policies_checked"):
            entry["policies_checked"] = stage_outcome["policies_checked"]
        if stage_outcome.get("fail_safe_rejected"):
            entry["fail_safe_rejected"] = True
            entry["fail_safe_reason"] = stage_outcome.get("fail_safe_reason")
    if stage_outcome["stage"] == "provenance_synthesis":
        entry["provenance"] = stage_outcome.get("provenance", {})
    if stage_outcome["stage"] == "verdict_emission":
        entry["verdict"] = stage_outcome.get("verdict", {})
        if stage_outcome.get("fail_safe_codes"):
            entry["fail_safe_codes"] = stage_outcome["fail_safe_codes"]

    return entry


# ---------------------------------------------------------------------------
# A4 core: emit_audit_trace
# ---------------------------------------------------------------------------

def emit_audit_trace(
    artifact: dict[str, Any],
    review_id: str | None = None,
    emitted_at: str | None = None,
    policy_context: dict[str, Any] | None = None,
    reviewed_artifact_ref: str | None = None,
    require_policy_context: bool = False,
    require_evidence_refs: bool = False,
    schema_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    Execute the DRK pipeline and emit a structured audit trace artifact.

    The audit artifact contains:
      - review_id: linked review identifier
      - digest: SHA-256 of the canonical ingress payload (links to provenance chain)
      - trace_entries: ordered list of per-stage outcomes with reason codes
      - verdict: final DRK verdict dict
      - stages: ordered list of stage names that were attempted
      - stage_count: number of stages
      - audit_artifact_digest: SHA-256 of the canonical trace artifact itself
      - emitted_at: UTC timestamp of artifact emission

    Parameters
    ----------
    artifact : dict
        The artifact payload to review.
    review_id : str, optional
        Review identifier. Auto-generated if not provided.
    emitted_at : str, optional
        ISO-8601 timestamp. Auto-generated (UTC) if not provided.
    policy_context : dict, optional
        Governance policy context.
    reviewed_artifact_ref : str, optional
        Reference URI for the artifact under review.
    require_policy_context : bool, default False
        Enforce non-acceptance default when policy_context absent.
    require_evidence_refs : bool, default False
        Enforce evidence requirement in verdict.
    schema_path : str or Path, optional
        Override path to drk_audit_trace.schema.json.

    Returns
    -------
    dict
        Audit trace artifact dict.

    Raises
    ------
    FailSafeRejection
        When require_policy_context=True and no policy_context supplied.
    PolicyViolation
        When a blocking policy violation is found.
    PipelineStageError
        When an unexpected stage error occurs.
    """
    emitted_at = emitted_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Execute the pipeline
    pipeline = DRKPipeline(
        artifact=artifact,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context=policy_context,
        reviewed_artifact_ref=reviewed_artifact_ref,
        require_policy_context=require_policy_context,
        require_evidence_refs=require_evidence_refs,
    )

    # Attempt full run; capture trace even on expected exceptions
    exception_raised = False
    try:
        result = pipeline.run()
    except FailSafeRejection:
        exception_raised = True
        result = None
    except PolicyViolation:
        exception_raised = True
        result = None
    # fall through to build artifact from partial trace

    # Build trace entries from whatever was captured
    trace_entries: list[dict[str, Any]] = []
    verdict: dict[str, Any] | None = None
    stages_attempted: list[str] = []

    # Canonical digest: fingerprint of the ingress canonical form
    # Used as the authoritative digest for ALL trace entries (ensures linkage integrity)
    ingress_entry = next(
        (t for t in pipeline.trace if t.get("stage") == "ingress_canonicalization"), None
    )
    digest = ingress_entry["fingerprint"] if ingress_entry else None

    for stage_name in STAGE_ORDER:
        stage_outcome = next(
            (t for t in pipeline.trace if t.get("stage") == stage_name), None
        )
        if stage_outcome is not None:
            stages_attempted.append(stage_name)
            trace_entries.append(_normalize_trace_entry(
                stage_outcome,
                review_id=pipeline.review_id,
                digest=digest,
                emitted_at=emitted_at,
            ))
            if stage_name == "verdict_emission":
                verdict = stage_outcome.get("verdict")

    # If pipeline raised before verdict stage, inject a synthetic verdict
    if verdict is None:
        # Determine status from trace
        if exception_raised:
            # Check if it's a fail-safe rejection (raised before policy_evaluation)
            fail_safe_entry = next(
                (t for t in pipeline.trace if t.get("fail_safe_rejected")), None
            )
            if fail_safe_entry:
                verdict = {
                    "review_id": pipeline.review_id,
                    "status": "reject",
                    "reason_codes": fail_safe_entry.get("reason_codes", ["GVN001"]),
                    "severity": "major",
                    "category": "governance",
                    "remediation_hint": "Supply explicit policy_context to authorize this review.",
                    "emitted_at": emitted_at,
                }
            else:
                # PolicyViolation — best-effort verdict from the violation entry
                policy_entry = next(
                    (t for t in pipeline.trace if t["stage"] == "policy_evaluation"), None
                )
                if policy_entry and policy_entry.get("violations"):
                    codes = [v["code"] for v in policy_entry["violations"]]
                    sev = policy_entry["violations"][0].get("severity", "major")
                    verdict = {
                        "review_id": pipeline.review_id,
                        "status": "reject",
                        "reason_codes": codes,
                        "severity": sev,
                        "category": "policy_violation",
                        "emitted_at": emitted_at,
                    }
                else:
                    verdict = {
                        "review_id": pipeline.review_id,
                        "status": "reject",
                        "reason_codes": ["UNK001"],
                        "severity": "info",
                        "category": "unknown",
                        "emitted_at": emitted_at,
                    }
        else:
            verdict = {
                "review_id": pipeline.review_id,
                "status": "reject",
                "reason_codes": ["UNK001"],
                "severity": "info",
                "category": "unknown",
                "emitted_at": emitted_at,
            }

    # Build fail_safe_reasons list if verdict or trace contain fail-safe entries
    fail_safe_reasons: list[dict[str, str]] = []
    for t in pipeline.trace:
        if t.get("fail_safe_codes"):
            for fc in t["fail_safe_codes"]:
                if fc not in fail_safe_reasons:
                    fail_safe_reasons.append(fc)
        if t.get("fail_safe_rejected") and t.get("reason_codes"):
            for code in t["reason_codes"]:
                if not any(r["code"] == code for r in fail_safe_reasons):
                    fail_safe_reasons.append({"code": code, "reason": t.get("fail_safe_reason", "")})

    # Assemble the artifact
    artifact_out: dict[str, Any] = {
        "review_id": pipeline.review_id,
        "digest": digest,
        "trace_entries": trace_entries,
        "verdict": verdict,
        "stages": stages_attempted,
        "stage_count": len(stages_attempted),
        "emitted_at": emitted_at,
    }

    if fail_safe_reasons:
        artifact_out["fail_safe_reasons"] = fail_safe_reasons

    # Compute the audit artifact's own deterministic digest
    artifact_out["audit_artifact_digest"] = _fingerprint(artifact_out)

    return artifact_out


# ---------------------------------------------------------------------------
# Artifact validation helpers
# ---------------------------------------------------------------------------

def validate_audit_trace_artifact(
    artifact: dict[str, Any],
    schema_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    Validate an audit trace artifact against its schema.

    Also runs structural integrity checks:
    - All 6 stages present (or trace terminated early due to exception)
    - All trace entries link to the artifact's review_id
    - All trace entries carry the artifact's digest

    Parameters
    ----------
    artifact : dict
        The audit trace artifact to validate.
    schema_path : str or Path, optional
        Override path to drk_audit_trace.schema.json.

    Returns
    -------
    dict
        {"valid": True, "artifact": <artifact>} on success.

    Raises
    ------
    ValueError
        When schema validation fails or linkage integrity checks fail.
    """
    schema_path = schema_path or (
        Path(__file__).parent.parent / "schemas" / "drk_audit_trace.schema.json"
    )

    # Schema validation (best-effort): structural guards below always run,
    # even when jsonschema is unavailable.
    try:
        import jsonschema
    except ImportError:
        jsonschema = None

    if jsonschema is not None:
        with open(schema_path) as f:
            schema = json.load(f)

        validator = jsonschema.Draft202012Validator(schema)
        errors = list(validator.iter_errors(artifact))
        if errors:
            raise ValueError(
                f"Audit trace artifact schema validation failed: "
                + "; ".join(f"{e.json_path}: {e.message}" for e in errors)
            )

    trace_entries = artifact.get("trace_entries", [])

    # Core shape checks for fallback mode (and defense-in-depth in normal mode).
    required_top_level_fields = [
        "review_id",
        "digest",
        "trace_entries",
        "verdict",
        "stages",
        "stage_count",
        "emitted_at",
        "audit_artifact_digest",
    ]
    missing_fields = [k for k in required_top_level_fields if k not in artifact]
    if missing_fields:
        raise ValueError(f"Audit trace artifact missing required field(s): {', '.join(missing_fields)}")

    if not isinstance(trace_entries, list):
        raise ValueError("Audit trace artifact trace_entries must be a list")

    for i, entry in enumerate(trace_entries):
        if not isinstance(entry, dict):
            raise ValueError(f"trace_entries[{i}] must be an object")
        missing_entry_fields = [k for k in ("stage", "review_id", "digest", "_order") if k not in entry]
        if missing_entry_fields:
            raise ValueError(
                f"trace_entries[{i}] missing required field(s): {', '.join(missing_entry_fields)}"
            )

    # Structural integrity: stages/stage_count must align with trace_entries.
    trace_stages = [entry.get("stage") for entry in trace_entries]
    if artifact.get("stages") != trace_stages:
        raise ValueError(
            f"Artifact stages {artifact.get('stages')!r} do not match trace entry stages {trace_stages!r}"
        )

    if artifact.get("stage_count") != len(trace_entries):
        raise ValueError(
            f"Artifact stage_count {artifact.get('stage_count')!r} does not match "
            f"trace_entries length {len(trace_entries)!r}"
        )

    # Integrity: all trace entries share the artifact's review_id
    for entry in trace_entries:
        if entry.get("review_id") != artifact.get("review_id"):
            raise ValueError(
                f"Trace entry stage={entry['stage']!r} has review_id "
                f"{entry['review_id']!r} ≠ artifact review_id {artifact['review_id']!r}"
            )

    # Integrity: all trace entries share the artifact's digest
    for entry in trace_entries:
        if entry.get("digest") != artifact.get("digest"):
            raise ValueError(
                f"Trace entry stage={entry['stage']!r} has digest "
                f"{entry['digest']!r} ≠ artifact digest {artifact['digest']!r}"
            )

    # Deterministic cardinality/linkage: each stage appears at most once and
    # every _order value is unique and consistent with STAGE_ORDER.
    unknown_stage_entries = [
        (idx, stage) for idx, stage in enumerate(trace_stages) if stage not in STAGE_ORDER
    ]
    if unknown_stage_entries:
        unknown_details: list[str] = []
        canonical_lower = {s.lower(): s for s in STAGE_ORDER}
        canonical_separator_normalized = {_normalize_stage_hint(s): s for s in STAGE_ORDER}

        for idx, stage in unknown_stage_entries:
            detail = f"trace_entries[{idx}]={stage!r}"

            if isinstance(stage, str):
                script_groups = _script_groups_for_token(stage)
                for suffix in _unknown_stage_non_ascii_diagnostic_suffixes(stage):
                    detail += suffix
                if len(script_groups) > 1:
                    detail += f" (diagnostic: mixed-script token={script_groups!r})"
                    if "LATIN" in script_groups and (
                        "CYRILLIC" in script_groups or "GREEK" in script_groups
                    ):
                        detail += " (diagnostic: potential confusable-script hint)"

                normalized = stage.strip().lower()
                normalized_hint = canonical_lower.get(normalized)
                normalized_sep = ""
                if normalized_hint is None:
                    normalized_sep = _normalize_stage_hint(stage)
                    normalized_hint = canonical_separator_normalized.get(normalized_sep)

                if normalized_hint and normalized_hint != stage:
                    detail += f" (normalized canonical: {normalized_hint!r})"
                else:
                    nearest = difflib.get_close_matches(stage, list(STAGE_ORDER), n=1, cutoff=0.6)
                    if nearest:
                        detail += f" (nearest canonical: {nearest[0]!r})"
                    elif normalized_sep == "":
                        detail += (
                            " (diagnostic: normalization collapsed to empty token; "
                            "stage hint may be non-latin or symbol-only)"
                        )
            else:
                nearest = difflib.get_close_matches(str(stage), list(STAGE_ORDER), n=1, cutoff=0.6)
                if nearest:
                    detail += f" (nearest canonical: {nearest[0]!r})"

            unknown_details.append(detail)

        formatted_unknown = ", ".join(unknown_details)
        raise ValueError(
            "Unknown stage name(s) in trace_entries: "
            f"{formatted_unknown}; allowed stages are {list(STAGE_ORDER)!r}"
        )

    stage_counts = Counter(trace_stages)
    duplicate_stages = sorted(stage for stage, count in stage_counts.items() if count > 1)
    if duplicate_stages:
        raise ValueError(
            "Duplicate stage entries found in trace_entries: "
            f"{duplicate_stages!r}"
        )

    trace_orders = [entry.get("_order") for entry in trace_entries]
    order_counts = Counter(trace_orders)
    duplicate_orders = sorted(order for order, count in order_counts.items() if count > 1)
    if duplicate_orders:
        raise ValueError(
            "Duplicate _order values found in trace_entries: "
            f"{duplicate_orders!r}"
        )

    for entry in trace_entries:
        stage = entry.get("stage")
        expected_order = STAGE_ORDER.index(stage)
        if entry.get("_order") != expected_order:
            raise ValueError(
                f"Trace entry stage={stage!r} has _order {entry.get('_order')!r} "
                f"but expected {expected_order!r}"
            )

    # Semantic sequence guard: trace must follow the canonical DRK stage order
    # and represent a contiguous prefix of STAGE_ORDER (full run or early-stop run).
    canonical_prefix = list(STAGE_ORDER[: len(trace_stages)])
    if trace_stages != canonical_prefix:
        mismatch_index = next(
            (idx for idx, (actual, expected) in enumerate(zip(trace_stages, canonical_prefix)) if actual != expected),
            None,
        )
        if mismatch_index is None:
            mismatch_index = min(len(trace_stages), len(canonical_prefix))

        expected_stage = canonical_prefix[mismatch_index] if mismatch_index < len(canonical_prefix) else None
        actual_stage = trace_stages[mismatch_index] if mismatch_index < len(trace_stages) else None

        raise ValueError(
            "Trace stages must match canonical prefix "
            f"{canonical_prefix!r}, got {trace_stages!r}; first mismatch at index "
            f"{mismatch_index}: expected {expected_stage!r}, got {actual_stage!r}"
        )

    # Replay↔audit seam linkage: verdict must be bound to artifact identity/timestamp.
    verdict = artifact.get("verdict", {})
    if verdict.get("review_id") != artifact.get("review_id"):
        raise ValueError(
            f"Verdict review_id {verdict.get('review_id')!r} ≠ artifact review_id {artifact.get('review_id')!r}"
        )
    if verdict.get("emitted_at") != artifact.get("emitted_at"):
        raise ValueError(
            f"Verdict emitted_at {verdict.get('emitted_at')!r} ≠ artifact emitted_at {artifact.get('emitted_at')!r}"
        )

    # Deep parity: top-level verdict must match the verdict_emission trace payload.
    verdict_entries = [e for e in trace_entries if e.get("stage") == "verdict_emission"]
    if len(verdict_entries) > 1:
        raise ValueError(
            f"Expected at most one verdict_emission trace entry, found {len(verdict_entries)}"
        )
    if verdict_entries:
        trace_verdict = verdict_entries[0].get("verdict")
        if trace_verdict != verdict:
            raise ValueError(
                "Verdict parity mismatch: top-level artifact verdict does not match "
                "trace_entries verdict_emission payload"
            )

    # Deterministic self-integrity: verify the audit artifact digest matches
    # the canonical hash of the artifact content (excluding the digest field itself).
    provided_audit_digest = artifact.get("audit_artifact_digest")
    artifact_without_digest = dict(artifact)
    artifact_without_digest.pop("audit_artifact_digest", None)
    expected_audit_digest = _fingerprint(artifact_without_digest)
    if provided_audit_digest != expected_audit_digest:
        raise ValueError(
            "audit_artifact_digest mismatch: "
            f"provided {provided_audit_digest!r} ≠ expected {expected_audit_digest!r}"
        )

    return {"valid": True, "artifact": artifact}
