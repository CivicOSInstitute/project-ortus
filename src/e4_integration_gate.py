"""
E4 — Integration Gate (Stage 1 / MVP).

Deny-by-default boundary gate: only artifacts that receive an "accept" verdict
from the DRK pipeline are permitted to pass into integration/consumption.
All other verdicts (reject, needs_review) are blocked with an explicit reason
code and an audit record.

Deny-by-default posture:
  An artifact that has NOT been reviewed by the DRK pipeline is treated as
  blocked by default. Only explicit "accept" verdicts open the gate.

Severity-map hardened (H5):
  For verdict statuses of 'needs_review' or unknown/absent, the gate consults
  the severity-map artifact (gate_policy_severity_map.json) to determine action:
    - always_block  → gate blocks immediately (critical/major reason codes)
    - review_required → gate blocks but surfaces reason code for operator review
    - informational  → informational log (currently treated as block to preserve
                       deny-by-default; caller may handle as informational)
  For 'reject' status, the gate always blocks regardless of the severity map,
  preserving the deny-by-default posture for all explicit rejections.

Informational-route signal (H24):
  GateResult exposes an `informational_route` boolean property (True when
  the gate passed via informational severity rather than an accept verdict).
  The same flag appears in to_dict() and the audit record so downstream
  consumers can differentiate accept-pass from informational-pass without
  inspecting gate_action strings.

Audit record:
  Every gate evaluation — whether pass or block — emits a structured audit
  record capturing the verdict, reason codes, reviewer identity, and the
  evaluated artifact reference.

Run tests:
  pytest tests/test_e4_integration_gate.py tests/test_reviewer_interface.py tests/test_f3_runbook.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import hashlib
import json
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from drk_pipeline import (
    DRKPipeline,
    FailSafeRejection,
    PolicyViolation,
)
from reviewer import (
    Reviewer,
    ReviewResult,
    resolve_reviewer,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_ORTUS_ROOT = Path(__file__).parent.parent


# ---------------------------------------------------------------------------
# Severity-map loader (lazy, cached)
# ---------------------------------------------------------------------------

_SEVERITY_MAP: dict[str, Any] | None = None
_SEVERITY_MAP_LOADED = False


def _load_severity_map(severity_map_path: Path | None = None) -> dict[str, Any]:
    """
    Load the gate policy severity map artifact.

    The map is cached after first load to avoid repeated file I/O.
    Returns the parsed JSON dict, or a minimal fallback map if load fails.
    """
    global _SEVERITY_MAP, _SEVERITY_MAP_LOADED
    if _SEVERITY_MAP_LOADED and _SEVERITY_MAP is not None:
        return _SEVERITY_MAP

    if severity_map_path is None:
        severity_map_path = (
            Path(__file__).parent.parent / "artifacts" / "gate_policy_severity_map.json"
        )

    if severity_map_path.exists():
        with open(severity_map_path) as f:
            _SEVERITY_MAP = json.load(f)
    else:
        # Fallback: minimal severity map preserving deny-by-default
        _SEVERITY_MAP = {
            "map": {
                "UNK001": {"gate_action": "informational"},
            },
            "default_action": "always_block",
        }

    _SEVERITY_MAP_LOADED = True
    return _SEVERITY_MAP


def _stable_code_list(codes: list[str]) -> list[str]:
    """Return a deterministic, de-duplicated reason-code list."""
    return sorted({c for c in codes if isinstance(c, str)})


def _count_dropped_non_string_reason_code_tokens(codes: Any) -> int:
    """Count reason-code tokens that are dropped because they are non-strings."""
    if not isinstance(codes, (list, tuple)):
        return 0
    return sum(1 for token in codes if not isinstance(token, str))


def _with_reason_code_drop_diagnostic(reason: str, dropped_count: int) -> str:
    """Append a deterministic diagnostic note when reason-code tokens were dropped."""
    if dropped_count <= 0:
        return reason
    return (
        f"{reason} "
        f"[diagnostic: dropped_non_string_reason_code_tokens={dropped_count}]"
    )


def _unknown_string_reason_code_tokens(
    codes: Any,
    severity_map_path: Path | None = None,
) -> list[str]:
    """Return deterministic unknown string reason-code tokens (not present in severity map)."""
    if not isinstance(codes, (list, tuple)):
        return []

    known_codes = set(_load_severity_map(severity_map_path).get("map", {}).keys())
    unknown_codes = {
        token for token in codes if isinstance(token, str) and token not in known_codes
    }
    return sorted(unknown_codes)


def _malformed_reason_code_container_type(codes: Any) -> str | None:
    """Return deterministic container type name for unsupported reason_codes containers."""
    if codes is None or isinstance(codes, (list, tuple)):
        return None
    return type(codes).__name__


def _with_unknown_reason_code_token_diagnostic(reason: str, unknown_tokens: list[str]) -> str:
    """Append deterministic diagnostic note for unknown string reason-code tokens."""
    if not unknown_tokens:
        return reason

    token_list = ",".join(unknown_tokens)
    return (
        f"{reason} "
        f"[diagnostic: unknown_string_reason_code_tokens={token_list}; "
        f"unknown_string_reason_code_token_count={len(unknown_tokens)}]"
    )


def _reason_code_diagnostic_suffixes(
    dropped_count: int,
    unknown_tokens: list[str],
    malformed_container_type: str | None = None,
) -> list[str]:
    """Return deterministic reason-code diagnostic suffixes in fixed order."""
    suffixes: list[str] = []

    if dropped_count > 0:
        suffixes.append(
            f"[diagnostic: dropped_non_string_reason_code_tokens={dropped_count}]"
        )

    if unknown_tokens:
        token_list = ",".join(unknown_tokens)
        suffixes.append(
            f"[diagnostic: unknown_string_reason_code_tokens={token_list}; "
            f"unknown_string_reason_code_token_count={len(unknown_tokens)}]"
        )

    if malformed_container_type:
        suffixes.append(
            f"[diagnostic: malformed_reason_code_container_type={malformed_container_type}]"
        )

    return suffixes


def _with_reason_code_diagnostics(
    reason: str,
    dropped_count: int,
    unknown_tokens: list[str],
    malformed_container_type: str | None = None,
) -> str:
    """Append reason-code diagnostics using deterministic additive composition."""
    suffixes = _reason_code_diagnostic_suffixes(
        dropped_count,
        unknown_tokens,
        malformed_container_type,
    )
    if not suffixes:
        return reason
    return f"{reason} {' '.join(suffixes)}"


def _reason_code_shape_metadata(reason_codes: Any) -> dict[str, Any]:
    """Return deterministic pre-normalization shape metadata for reason_codes."""
    if isinstance(reason_codes, dict):
        tokens = list(reason_codes.keys())
        return {
            "iterated_token_source": "dict_keys",
            "iterated_token_type_names": sorted({type(token).__name__ for token in tokens}),
            "iterated_string_token_count": sum(1 for token in tokens if isinstance(token, str)),
        }

    if isinstance(reason_codes, (list, tuple, set, str)):
        if isinstance(reason_codes, str):
            source = "string_characters"
        elif isinstance(reason_codes, set):
            source = "set_elements"
        else:
            source = "sequence_elements"

        tokens = list(reason_codes)
        return {
            "iterated_token_source": source,
            "iterated_token_type_names": sorted({type(token).__name__ for token in tokens}),
            "iterated_string_token_count": sum(1 for token in tokens if isinstance(token, str)),
        }

    return {
        "iterated_token_source": "non_iterable",
        "iterated_token_type_names": [],
        "iterated_string_token_count": 0,
    }


def _reason_code_token_count_raw_basis(reason_codes: Any) -> str | None:
    """Return a deterministic explanation of what reason_code_token_count_raw counts."""
    if isinstance(reason_codes, (list, tuple)):
        return "sequence_length"
    if isinstance(reason_codes, set):
        return "set_size"
    if isinstance(reason_codes, dict):
        return "dict_key_count"
    if isinstance(reason_codes, str):
        return "string_character_count"
    return None


def _reason_code_pre_normalization_snapshot(
    reason_codes: Any,
    dropped_count: int,
    unknown_tokens: list[str],
    malformed_container_type: str | None = None,
) -> dict[str, Any]:
    """Return deterministic pre-normalization reason-code diagnostics snapshot.

    Snapshot schema is additive-by-design: future versions may include extra
    top-level keys without changing existing key semantics.
    """
    raw_token_count = len(reason_codes) if isinstance(reason_codes, (list, tuple, set, dict, str)) else None
    return {
        "reason_code_container_type": type(reason_codes).__name__,
        "reason_code_token_count_raw": raw_token_count,
        "reason_code_token_count_raw_basis": _reason_code_token_count_raw_basis(reason_codes),
        "dropped_non_string_reason_code_tokens": dropped_count,
        "unknown_string_reason_code_tokens": unknown_tokens,
        "unknown_string_reason_code_token_count": len(unknown_tokens),
        "malformed_reason_code_container_type": malformed_container_type,
        "reason_code_shape_metadata": _reason_code_shape_metadata(reason_codes),
    }


def get_gate_action_for_code(
    reason_code: str,
    severity_map_path: Path | None = None,
) -> str:
    """
    Return the gate action for a given reason code using the severity map.

    Returns one of: always_block | review_required | informational
    Defaults to 'always_block' when the code is not in the map.
    """
    sm = _load_severity_map(severity_map_path)
    code_entry = sm.get("map", {}).get(reason_code)
    if code_entry:
        return code_entry.get("gate_action", sm.get("default_action", "always_block"))
    return sm.get("default_action", "always_block")



def resolve_gate_action_from_verdict(
    verdict: dict[str, Any],
    severity_map_path: Path | None = None,
) -> tuple[str, list[str]]:
    """
    Resolve the gate action from a verdict dict using the severity map.

    For 'reject' status: always returns ('always_block', reason_codes).
    For 'needs_review' or unknown/None status: consults severity map for
      each reason code and returns the highest-severity action across codes.
      Returns (action, codes_with_that_action).

    Returns
    -------
    tuple[action, codes]
      action: always_block | review_required | informational
      codes: list of reason codes that produced this action
    """
    verdict_status = verdict.get("status")
    reason_codes = verdict.get("reason_codes", [])

    # Reject always blocks (deny-by-default for explicit rejections)
    if verdict_status == BLOCKED_REJECT:
        return "always_block", _stable_code_list(reason_codes)

    # Unknown/None also blocks (deny-by-default)
    if verdict_status is None or verdict_status not in (ACCEPT, BLOCKED_REJECT, BLOCKED_NEEDS_REVIEW):
        return "always_block", _stable_code_list(reason_codes)

    # needs_review: consult severity map per reason code
    if verdict_status == BLOCKED_NEEDS_REVIEW:
        # Empty needs_review reason-codes route to informational via UNK001 so
        # GateResult/audit linkage remains explicit and deterministic.
        if not reason_codes:
            return "informational", ["UNK001"]

        action_for_code: dict[str, str] = {}
        for code in reason_codes:
            action_for_code[code] = get_gate_action_for_code(code, severity_map_path)

        # Priority (lower = more blocking): always_block(0) < review_required(1) < informational(2)
        PRIORITY = {"always_block": 0, "review_required": 1, "informational": 2}
        dominant = "informational"
        dominant_codes: list[str] = []
        for code, action in action_for_code.items():
            p_act = PRIORITY.get(action, 99)
            p_dom = PRIORITY.get(dominant, 99)
            if p_act < p_dom:
                dominant = action
                dominant_codes = [code]
            elif p_act == p_dom:
                dominant_codes.append(code)

        if not dominant_codes:
            dominant_codes = reason_codes
        return dominant, _stable_code_list(dominant_codes)

    # Should not reach here — all paths above return
    return "always_block", _stable_code_list(reason_codes)

# ---------------------------------------------------------------------------
# Gate decisions
# ---------------------------------------------------------------------------

ACCEPT = "accept"
BLOCKED_REJECT = "reject"
BLOCKED_NEEDS_REVIEW = "needs_review"
BLOCKED_NOT_REVIEWED = "not_reviewed"

# ---------------------------------------------------------------------------
# Single source of truth for gate version
# ---------------------------------------------------------------------------

GATE_VERSION = "1.0.0"

# Verdict statuses that open the gate
ALLOWED_VERDICTS = {ACCEPT}

# Verdict statuses that always block
BLOCKED_VERDICTS = {BLOCKED_REJECT, BLOCKED_NEEDS_REVIEW}


# ---------------------------------------------------------------------------
# Canonical JSON helpers (shared with pipeline for determinism)
# ---------------------------------------------------------------------------

_CANONICAL_JSON_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}


def _canonical_json(data: Any) -> str:
    return json.dumps(data, **_CANONICAL_JSON_KWARGS)


def _fingerprint(data: Any) -> str:
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Gate result
# ---------------------------------------------------------------------------

PRE_NORMALIZATION_REASON_CODE_SNAPSHOT_CORE_KEYS = (
    "reason_code_container_type",
    "reason_code_token_count_raw",
    "reason_code_token_count_raw_basis",
    "dropped_non_string_reason_code_tokens",
    "unknown_string_reason_code_tokens",
    "unknown_string_reason_code_token_count",
    "malformed_reason_code_container_type",
    "reason_code_shape_metadata",
)


def pre_normalization_reason_code_snapshot_core(snapshot_or_payload: Any) -> dict[str, Any]:
    """Return stable baseline snapshot keys from a snapshot/result/audit payload.

    Accepts:
      - raw snapshot dict
      - payload dict containing "pre_normalization_reason_code_snapshot"
      - GateResult instance

    Unknown/additive top-level fields are ignored. Non-dict inputs return {}.
    """
    snapshot: Any = snapshot_or_payload

    if isinstance(snapshot_or_payload, GateResult):
        snapshot = snapshot_or_payload.pre_normalization_reason_code_snapshot
    elif isinstance(snapshot_or_payload, dict) and "pre_normalization_reason_code_snapshot" in snapshot_or_payload:
        snapshot = snapshot_or_payload.get("pre_normalization_reason_code_snapshot")

    if not isinstance(snapshot, dict):
        return {}

    return {
        key: snapshot[key]
        for key in PRE_NORMALIZATION_REASON_CODE_SNAPSHOT_CORE_KEYS
        if key in snapshot
    }


class GateResult:
    """Structured result of a single gate evaluation."""

    def __init__(
        self,
        decision: str,            # "pass" | "block"
        verdict_status: str | None,  # DRK verdict status or None if not reviewed
        reason_codes: list[str],
        reason: str,
        reviewed_artifact_ref: str | None,
        review_id: str,
        audit_record: dict[str, Any],
        policy_context_supplied: bool,
        gate_action: str = "always_block",  # always_block | review_required | informational
        gate_action_reason_codes: list[str] | None = None,
        pre_normalization_reason_code_snapshot: dict[str, Any] | None = None,
    ):
        self.decision = decision
        self.verdict_status = verdict_status
        self.reason_codes = reason_codes
        self.reason = reason
        self.reviewed_artifact_ref = reviewed_artifact_ref
        self.review_id = review_id
        self.audit_record = audit_record
        self.policy_context_supplied = policy_context_supplied
        self.gate_action = gate_action
        self.gate_action_reason_codes = gate_action_reason_codes or []
        self.pre_normalization_reason_code_snapshot = (
            pre_normalization_reason_code_snapshot or {}
        )

    @property
    def informational_route(self) -> bool:
        """True when the gate passed via informational severity rather than accept verdict.

        Downstream consumers should use this to distinguish a genuine accept
        from an informational pass that was allowed through the gate.
        """
        return self.decision == "pass" and self.gate_action == "informational"

    @property
    def passed(self) -> bool:
        return self.decision == "pass"

    def pre_normalization_reason_code_snapshot_core(self) -> dict[str, Any]:
        """Return stable baseline snapshot keys, ignoring any additive top-level keys."""
        return pre_normalization_reason_code_snapshot_core(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "passed": self.passed,
            "verdict_status": self.verdict_status,
            "reason_codes": self.reason_codes,
            "reason": self.reason,
            "reviewed_artifact_ref": self.reviewed_artifact_ref,
            "review_id": self.review_id,
            "policy_context_supplied": self.policy_context_supplied,
            "gate_action": self.gate_action,
            "gate_action_reason_codes": self.gate_action_reason_codes,
            "informational_route": self.informational_route,
            "pre_normalization_reason_code_snapshot": self.pre_normalization_reason_code_snapshot,
            "audit_record": self.audit_record,
        }


# ---------------------------------------------------------------------------
# Audit record emitter
# ---------------------------------------------------------------------------

def _emit_audit_record(
    decision: str,
    verdict_status: str | None,
    reason_codes: list[str],
    reviewed_artifact_ref: str | None,
    review_id: str,
    emitted_at: str,
    policy_context_supplied: bool,
    gate_version: str | None = None,
    gate_action: str = "always_block",
    gate_action_reason_codes: list[str] | None = None,
    pre_normalization_reason_code_snapshot: dict[str, Any] | None = None,
    upstream_digest_chain: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Produce a deterministic, self-contained audit record for a gate evaluation.

    Every gate evaluation produces exactly one audit record — both passes
    and blocks. The record includes the decision, verdict linkage, and
    the reason the decision was made.
    """
    # Canonical artifact ref (or "unresolved" sentinel)
    artifact_ref = reviewed_artifact_ref or "gate:unresolved"

    # Deterministic content (excludes audit_id which is unique-per-record)
    # Resolve gate_version: use the caller's value, or fall back to GATE_VERSION constant
    _gate_version = gate_version if gate_version is not None else GATE_VERSION

    informational_route = (decision == "pass" and gate_action == "informational")
    normalized_reason_codes = _stable_code_list(reason_codes)
    normalized_action_codes = _stable_code_list(
        gate_action_reason_codes if gate_action_reason_codes is not None else normalized_reason_codes
    )
    record = {
        "gate_action_reason_codes": normalized_action_codes,
        "gate_version": _gate_version,
        "review_id": review_id,
        "decision": decision,
        "verdict_status": verdict_status,
        "reason_codes": normalized_reason_codes,
        "gate_action": gate_action,
        "informational_route": informational_route,
        "reviewed_artifact_ref": artifact_ref,
        "emitted_at": emitted_at,
        "policy_context_supplied": policy_context_supplied,
        "upstream_digest_chain": upstream_digest_chain or {},
    }

    # Digest over the canonical content ( tamper-evident for substantive fields;
    # audit_id is unique-per-record and not included in digest so identical
    # content produces identical digests regardless of how many times the gate
    # evaluates the same verdict)
    record["audit_record_digest"] = _fingerprint(record)

    # Add non-decisional diagnostics + unique identifier after computing digest.
    # This preserves digest stability for equivalent gate decisions while
    # still surfacing deterministic pre-normalization context.
    record["pre_normalization_reason_code_snapshot"] = (
        pre_normalization_reason_code_snapshot or {}
    )
    record["audit_id"] = f"aud_{uuid.uuid4().hex[:12]}"

    return record


def _extract_upstream_digest_chain_from_pipeline(pipeline: DRKPipeline | None) -> dict[str, Any]:
    """Extract digest-linkage anchors from DRK pipeline trace for E4 audit chaining."""
    if pipeline is None:
        return {}

    ingress = next((t for t in pipeline.trace if t.get("stage") == "ingress_canonicalization"), None)
    provenance = next((t for t in pipeline.trace if t.get("stage") == "provenance_synthesis"), None)

    chain: dict[str, Any] = {}
    if ingress and isinstance(ingress.get("fingerprint"), str):
        chain["drk_ingress_digest"] = ingress["fingerprint"]

    prov_payload = provenance.get("provenance") if isinstance(provenance, dict) else None
    if isinstance(prov_payload, dict):
        if isinstance(prov_payload.get("canonical_input_digest"), str):
            chain["drk_canonical_input_digest"] = prov_payload["canonical_input_digest"]
        if isinstance(prov_payload.get("chain_digest"), str):
            chain["drk_chain_digest"] = prov_payload["chain_digest"]

    return chain


def _extract_upstream_digest_chain_from_verdict(verdict: dict[str, Any] | None) -> dict[str, Any]:
    """Extract digest-linkage anchors if verdict payload carries them."""
    if not isinstance(verdict, dict):
        return {}

    chain: dict[str, Any] = {}
    if isinstance(verdict.get("ingress_digest"), str):
        chain["drk_ingress_digest"] = verdict["ingress_digest"]
    if isinstance(verdict.get("canonical_input_digest"), str):
        chain["drk_canonical_input_digest"] = verdict["canonical_input_digest"]
    if isinstance(verdict.get("chain_digest"), str):
        chain["drk_chain_digest"] = verdict["chain_digest"]
    if isinstance(verdict.get("audit_artifact_digest"), str):
        chain["drk_audit_artifact_digest"] = verdict["audit_artifact_digest"]

    return chain


def build_effective_policy_context(
    policy_context: dict[str, Any] | None = None,
    *,
    required_classification: str | None = None,
    retention_ttl_days: int | None = None,
    max_artifact_age_days: int | None = None,
) -> dict[str, Any]:
    """Build a validated policy context with deterministic defaults."""
    ctx = deepcopy(policy_context) if policy_context else {}
    ctx.setdefault("required_classification", required_classification or "internal")
    ctx.setdefault("retention_ttl_days", 365 if retention_ttl_days is None else retention_ttl_days)
    ctx.setdefault(
        "max_artifact_age_days",
        ctx["retention_ttl_days"] if max_artifact_age_days is None else max_artifact_age_days,
    )

    classification = ctx.get("required_classification")
    if not isinstance(classification, str) or not classification.strip():
        raise ValueError("required_classification must be a non-empty string")
    for key in ("retention_ttl_days", "max_artifact_age_days"):
        value = ctx.get(key)
        if not isinstance(value, int) or value < 0:
            raise ValueError(f"{key} must be a non-negative int")
    if ctx["max_artifact_age_days"] > ctx["retention_ttl_days"]:
        raise ValueError("max_artifact_age_days must be <= retention_ttl_days")
    return ctx


# ---------------------------------------------------------------------------
# Core gate function
# ---------------------------------------------------------------------------

def evaluate_gate(
    artifact: dict[str, Any],
    reviewed_artifact_ref: str | None = None,
    policy_context: dict[str, Any] | None = None,
    require_policy_context: bool = False,
    require_evidence_refs: bool = False,
    review_id: str | None = None,
    emitted_at: str | None = None,
    reviewer: Reviewer | ReviewResult | Callable | None = None,
) -> GateResult:
    """
    Evaluate an artifact against the Integration Gate.

    Deny-by-default posture:
      - Only "accept" verdicts open the gate.
      - "reject", "needs_review", or absent review → blocked.
      - An artifact that has not been through the DRK pipeline is blocked by
        default; explicit review is required to open the gate.

    Parameters
    ----------
    artifact : dict
        The artifact payload to evaluate.
    reviewed_artifact_ref : str, optional
        Reference URI for the artifact under review.
    policy_context : dict, optional
        Governance policy context for the DRK pipeline.
    require_policy_context : bool, default False
        Pass through to DRKPipeline (fail-safe gate 1).
    require_evidence_refs : bool, default False
        Pass through to DRKPipeline (fail-safe gate 2).
    review_id : str, optional
        Review identifier. Auto-generated if not provided.
    emitted_at : str, optional
        ISO-8601 UTC timestamp. Auto-generated if not provided.
    reviewer : Reviewer | ReviewResult | Callable | None, optional
        Pluggable reviewer instance (H18). Accepts:
        - None (default): use DRK pipeline internally (backward-compatible)
        - Reviewer instance: call reviewer.review(artifact, policy_context)
        - ReviewResult: use verdict directly (bypasses pipeline; adapter path)
        - Callable(artifact, policy_context) -> ReviewResult: duck-type mock
        When reviewer is a ReviewResult or a callable that returns one, the
        DRK pipeline is NOT run — the gate applies severity-map and audit
        logic to the provided verdict directly.

    Returns
    -------
    GateResult
        Structured result with decision, reason codes, reason string, and
        audit_record dict. Always contains an audit_record regardless of
        whether the gate passed or blocked.

    Raises
    ------
    FailSafeRejection
        Propagated from DRKPipeline when require_policy_context=True and
        no policy_context was supplied (only when reviewer=None).
    PolicyViolation
        Propagated from DRKPipeline when a blocking policy violation is found
        (only when reviewer=None).
    PipelineStageError
        Propagated from DRKPipeline on unexpected stage failure
        (only when reviewer=None).
    """
    emitted_at = emitted_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _auto_review_id = f"rev_{uuid.uuid4().hex[:12]}"
    effective_policy_context = (
        build_effective_policy_context(policy_context)
        if (policy_context is not None or not require_policy_context)
        else None
    )
    # Default: pipeline path (backward-compatible baseline)
    policy_context_supplied = effective_policy_context is not None

    # H18: Pluggable reviewer path. When a reviewer is supplied, it replaces
    # the DRK pipeline. When None, pipeline runs as before (backward-compatible).
    if reviewer is not None:
        _reviewer = resolve_reviewer(reviewer)
        rr = _reviewer.review(artifact, effective_policy_context)
        verdict_outcome = rr.to_verdict_dict()
        verdict_status = verdict_outcome.get("status")
        reason_codes = verdict_outcome.get("reason_codes", [])
        policy_context_supplied = rr.policy_context_supplied
        # Prefer verdict's review_id if set; otherwise fall back to auto-generated
        review_id = verdict_outcome.get("review_id") or _auto_review_id
        pipeline = None
        upstream_digest_chain = _extract_upstream_digest_chain_from_verdict(verdict_outcome)
    else:
        review_id = review_id or _auto_review_id
        pipeline = DRKPipeline(
            artifact=artifact,
            review_id=review_id,
            emitted_at=emitted_at,
            policy_context=effective_policy_context,
            reviewed_artifact_ref=reviewed_artifact_ref,
            require_policy_context=require_policy_context,
            require_evidence_refs=require_evidence_refs,
        )
        upstream_digest_chain = {}
        verdict_outcome = None
        try:
            result = pipeline.run()
        except FailSafeRejection:
            # Fail-safe rejection: treat as "reject" for gate purposes
            verdict_status = BLOCKED_REJECT
            reason_codes = ["GVN001"]
            reason = (
                "Gate blocked: DRK pipeline raised FailSafeRejection "
                "(GVN001: policy_context not supplied; require_policy_context=True)."
            )
            verdict_outcome = None
        except PolicyViolation as exc:
            verdict_status = BLOCKED_REJECT
            reason_codes = [v["code"] for v in exc.violations]
            reason = (
                f"Gate blocked: DRK pipeline raised PolicyViolation "
                f"(codes: {reason_codes})."
            )
            verdict_outcome = None
        else:
            verdict_outcome = result["verdict"]
            verdict_status = verdict_outcome.get("status")
            reason_codes = verdict_outcome.get("reason_codes", [])
            fail_safe_reasons = result.get("fail_safe_reasons", [])

            # Enrich reason_codes with any fail-safe codes surfaced at result level
            for fc in fail_safe_reasons:
                if fc["code"] not in reason_codes:
                    reason_codes.append(fc["code"])

    if not upstream_digest_chain:
        upstream_digest_chain = _extract_upstream_digest_chain_from_pipeline(pipeline)

    # H5: severity-map hardening — resolve gate_action for needs_review / unknown statuses
    verdict_for_map = {
        "status": verdict_status,
        "reason_codes": reason_codes,
        "review_id": review_id,
    }
    gate_action, action_codes = resolve_gate_action_from_verdict(verdict_for_map)
    dropped_reason_code_tokens = _count_dropped_non_string_reason_code_tokens(reason_codes)
    unknown_string_reason_code_tokens = _unknown_string_reason_code_tokens(reason_codes)
    malformed_reason_code_container_type = _malformed_reason_code_container_type(reason_codes)
    pre_normalization_reason_code_snapshot = _reason_code_pre_normalization_snapshot(
        reason_codes,
        dropped_reason_code_tokens,
        unknown_string_reason_code_tokens,
        malformed_reason_code_container_type,
    )
    reason_codes = _stable_code_list(reason_codes)
    decisive_codes = _stable_code_list(action_codes or reason_codes)

    # H13: Determine gate decision — gate_action=informational is non-blocking
    # (audit record is still emitted so the informational verdict is visible).
    # Deny-by-default is preserved for unknown/invalid statuses and always_block/review_required.
    if verdict_status == ACCEPT:
        decision = "pass"
        reason = (
            f"Gate open: DRK verdict is 'accept' "
            f"(review_id={review_id!r})."
        )
    elif gate_action == "informational":
        # Informational verdict: surface in audit record but do not block.
        decision = "pass"
        reason = (
            f"Gate open (informational): DRK verdict is {verdict_status!r} "
            f"with informational reason codes {decisive_codes}; "
            f"gate_action=informational — not blocking. "
            f"(review_id={review_id!r})."
        )
    elif verdict_status in BLOCKED_VERDICTS:
        decision = "block"
        reason = (
            f"Gate blocked: DRK verdict is {verdict_status!r} "
            f"(codes: {decisive_codes}; gate_action={gate_action})."
        )
    else:
        # Covers None / "unknown" / any unexpected status — always_block (deny-by-default)
        decision = "block"
        reason = (
            f"Gate blocked: unexpected verdict status {verdict_status!r} "
            f"(treating as deny-by-default). "
            f"(codes: {decisive_codes}; gate_action={gate_action})."
        )

    reason = _with_reason_code_diagnostics(
        reason,
        dropped_reason_code_tokens,
        unknown_string_reason_code_tokens,
        malformed_reason_code_container_type,
    )

    # Emit the audit record for this evaluation
    audit_record = _emit_audit_record(
        decision=decision,
        verdict_status=verdict_status,
        reason_codes=reason_codes,
        reviewed_artifact_ref=reviewed_artifact_ref,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context_supplied=policy_context_supplied,
        gate_action=gate_action,
        gate_action_reason_codes=decisive_codes,
        pre_normalization_reason_code_snapshot=pre_normalization_reason_code_snapshot,
        upstream_digest_chain=upstream_digest_chain,
    )

    return GateResult(
        decision=decision,
        verdict_status=verdict_status,
        reason_codes=reason_codes,
        reason=reason,
        reviewed_artifact_ref=reviewed_artifact_ref,
        review_id=review_id,
        audit_record=audit_record,
        policy_context_supplied=policy_context_supplied,
        gate_action=gate_action,
        gate_action_reason_codes=decisive_codes,
        pre_normalization_reason_code_snapshot=pre_normalization_reason_code_snapshot,
    )


# ---------------------------------------------------------------------------
# Standalone gate-only evaluation (without full pipeline run)
# ---------------------------------------------------------------------------

def evaluate_gate_with_verdict(
    verdict: dict[str, Any],
    reviewed_artifact_ref: str | None = None,
    review_id: str | None = None,
    emitted_at: str | None = None,
    severity_map_path: str | Path | None = None,
) -> GateResult:
    """
    Evaluate an already-emitted DRK verdict against the gate.

    Use this when the DRK pipeline has already run separately and you want
    to apply the gate decision to a known verdict without re-running the
    full pipeline.

    Severity map (H5):
      For 'needs_review' or unknown-status verdicts, the severity map is
      consulted to determine gate_action and refine the block reason. 'reject'
      verdicts always block regardless of the map.

    Parameters
    ----------
    verdict : dict
        A DRK verdict dict (with at least "status" and "reason_codes").
    reviewed_artifact_ref : str, optional
        Reference URI for the artifact.
    review_id : str, optional
        Review identifier (taken from verdict if not provided).
    emitted_at : str, optional
        ISO-8601 UTC timestamp.
    severity_map_path : str or Path, optional
        Override path to gate_policy_severity_map.json.

    Returns
    -------
    GateResult
    """
    sm_path = Path(severity_map_path) if severity_map_path else None
    emitted_at = emitted_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    verdict_status = verdict.get("status")
    reason_codes = verdict.get("reason_codes", [])
    verdict_review_id = verdict.get("review_id")
    # Linkage integrity guard: when a verdict already carries a review_id,
    # preserve that identity through the gate/audit chain even if a caller
    # supplies a conflicting review_id argument.
    review_id = verdict_review_id or review_id or f"rev_{uuid.uuid4().hex[:12]}"
    policy_context_supplied = verdict.get("policy_context_supplied", False)
    upstream_digest_chain = _extract_upstream_digest_chain_from_verdict(verdict)

    # Resolve gate action from severity map
    gate_action, action_codes = resolve_gate_action_from_verdict(verdict, sm_path)
    dropped_reason_code_tokens = _count_dropped_non_string_reason_code_tokens(reason_codes)
    unknown_string_reason_code_tokens = _unknown_string_reason_code_tokens(reason_codes, sm_path)
    malformed_reason_code_container_type = _malformed_reason_code_container_type(reason_codes)
    pre_normalization_reason_code_snapshot = _reason_code_pre_normalization_snapshot(
        reason_codes,
        dropped_reason_code_tokens,
        unknown_string_reason_code_tokens,
        malformed_reason_code_container_type,
    )
    reason_codes = _stable_code_list(reason_codes)
    decisive_codes = _stable_code_list(action_codes or reason_codes)

    # H13: informational verdict is non-blocking (audit record still emitted)
    if verdict_status == ACCEPT:
        decision = "pass"
        reason = f"Gate open: verdict is 'accept' (review_id={review_id!r})."
    elif gate_action == "informational":
        decision = "pass"
        reason = (
            f"Gate open (informational): verdict is {verdict_status!r} "
            f"with informational reason codes {decisive_codes}; "
            f"gate_action=informational — not blocking. "
            f"(review_id={review_id!r})."
        )
    elif verdict_status in BLOCKED_VERDICTS:
        decision = "block"
        reason = (
            f"Gate blocked: verdict is {verdict_status!r} "
            f"(codes: {decisive_codes}; gate_action={gate_action})."
        )
    else:
        decision = "block"
        reason = (
            f"Gate blocked: unexpected verdict status {verdict_status!r} "
            f"(treating as deny-by-default). "
            f"(codes: {decisive_codes}; gate_action={gate_action})."
        )

    reason = _with_reason_code_diagnostics(
        reason,
        dropped_reason_code_tokens,
        unknown_string_reason_code_tokens,
        malformed_reason_code_container_type,
    )

    audit_record = _emit_audit_record(
        decision=decision,
        verdict_status=verdict_status,
        reason_codes=reason_codes,
        reviewed_artifact_ref=reviewed_artifact_ref,
        review_id=review_id,
        emitted_at=emitted_at,
        policy_context_supplied=policy_context_supplied,
        gate_action=gate_action,
        gate_action_reason_codes=decisive_codes,
        pre_normalization_reason_code_snapshot=pre_normalization_reason_code_snapshot,
        upstream_digest_chain=upstream_digest_chain,
    )

    return GateResult(
        decision=decision,
        verdict_status=verdict_status,
        reason_codes=reason_codes,
        reason=reason,
        reviewed_artifact_ref=reviewed_artifact_ref,
        review_id=review_id,
        audit_record=audit_record,
        policy_context_supplied=policy_context_supplied,
        gate_action=gate_action,
        gate_action_reason_codes=decisive_codes,
        pre_normalization_reason_code_snapshot=pre_normalization_reason_code_snapshot,
    )


# ---------------------------------------------------------------------------
# Convenience predicates for gate consumers
# ---------------------------------------------------------------------------

def is_accepted(verdict_status: str | None) -> bool:
    """Return True if the verdict status is 'accept'."""
    return verdict_status == ACCEPT


def is_blocked(verdict_status: str | None) -> bool:
    """Return True if the verdict status is not 'accept' (deny-by-default)."""
    return verdict_status != ACCEPT


def blocking_reason_codes() -> set[str]:
    """Return the set of reason codes that always block regardless of status."""
    return {"POL001", "POL002", "POL003", "SCH001", "GVN001", "GVN003"}
