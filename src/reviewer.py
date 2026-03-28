"""
H18 — Pluggable Reviewer Interface.

Minimal reviewer abstraction so the E4 gate can accept any reviewer
implementation without changing existing call sites (DRK as default).

Interface contract (one method):
    review(artifact, policy_context) -> ReviewResult

Default implementation: DRKReviewer (runs the DRK pipeline).
Mock path: pass any callable or ReviewResult-subclass to evaluate_gate().

Usage:
    from reviewer import DRKReviewer, ReviewResult, Reviewer

    # Default: DRK pipeline as reviewer
    reviewer = DRKReviewer()
    result = evaluate_gate(artifact, reviewer=reviewer, ...)

    # Mock: pass a result directly
    mock_result = ReviewResult(status="accept", reason_codes=["UNK001"], ...)
    result = evaluate_gate(artifact, reviewer=mock_result, ...)

Run tests:
    pytest tests/test_reviewer_interface.py -v
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


# ---------------------------------------------------------------------------
# ReviewResult value object
# ---------------------------------------------------------------------------

@dataclass
class ReviewResult:
    """
    Immutable reviewer output. Produced by any reviewer implementation.

    Fields
    ------
    status : str
        DRK verdict status. Must be one of: "accept" | "reject" | "needs_review"
    reason_codes : list[str]
        DRK reason codes associated with this verdict.
    review_id : str
        Unique identifier for this review. Set by the gate if not supplied.
    severity : str, optional
        Highest severity across all stage findings. Defaults to "info".
    category : str, optional
        DRK category. Defaults to "unknown".
    remediation_hint : str | None, optional
        Human-readable remediation guidance.
    reviewed_artifact_ref : str | None, optional
        Artifact reference if provided to the reviewer.
    policy_context_supplied : bool, optional
        Whether a policy_context was supplied to the reviewer.
    drk_version : str, optional
        DRK pipeline version string.
    emitted_at : str, optional
        ISO-8601 UTC timestamp. Set by the reviewer if not supplied.
    ingress_digest : str | None, optional
        Canonical ingress digest from DRK stage 1.
    canonical_input_digest : str | None, optional
        Canonical input digest from DRK provenance payload.
    chain_digest : str | None, optional
        Provenance hash-chain digest from DRK stage 5.
    audit_artifact_digest : str | None, optional
        Optional audit artifact digest when reviewer has A4 context.
    """

    status: str
    reason_codes: list[str] = field(default_factory=list)
    review_id: str = ""
    severity: str = "info"
    category: str = "unknown"
    remediation_hint: str | None = None
    reviewed_artifact_ref: str | None = None
    policy_context_supplied: bool = False
    drk_version: str = "1.0.0"
    emitted_at: str = ""
    ingress_digest: str | None = None
    canonical_input_digest: str | None = None
    chain_digest: str | None = None
    audit_artifact_digest: str | None = None

    def to_verdict_dict(self) -> dict[str, Any]:
        """
        Convert to the verdict dict format consumed by evaluate_gate_with_verdict.

        This is the adapter bridge: any ReviewResult from any reviewer
        implementation is converted to the canonical verdict dict before
        the gate applies severity-map and deny-by-default logic.
        """
        verdict = {
            "status": self.status,
            "reason_codes": self.reason_codes,
            "review_id": self.review_id,
            "severity": self.severity,
            "category": self.category,
            "remediation_hint": self.remediation_hint,
            "reviewed_artifact_ref": self.reviewed_artifact_ref,
            "policy_context_supplied": self.policy_context_supplied,
            "drk_version": self.drk_version,
            "emitted_at": self.emitted_at,
        }

        # Optional digest-linkage anchors for downstream audit chaining (E4/A4).
        if self.ingress_digest:
            verdict["ingress_digest"] = self.ingress_digest
        if self.canonical_input_digest:
            verdict["canonical_input_digest"] = self.canonical_input_digest
        if self.chain_digest:
            verdict["chain_digest"] = self.chain_digest
        if self.audit_artifact_digest:
            verdict["audit_artifact_digest"] = self.audit_artifact_digest

        return verdict


# ---------------------------------------------------------------------------
# Reviewer interface
# ---------------------------------------------------------------------------

class Reviewer:
    """
    Abstract reviewer interface. Implement `review(artifact, policy_context)`.

    The gate calls `reviewer.review(artifact, policy_context)` and expects
    a ReviewResult back. Any callable with the same signature is also
    accepted (duck-typing for mock reviewers).
    """

    def review(
        self,
        artifact: dict[str, Any],
        policy_context: dict[str, Any] | None = None,
    ) -> ReviewResult:
        """
        Review an artifact and return a ReviewResult.

        Parameters
        ----------
        artifact : dict
            The artifact payload to review.
        policy_context : dict | None
            Governance policy context.

        Returns
        -------
        ReviewResult
        """
        raise NotImplementedError


# ---------------------------------------------------------------------------
# DRK Reviewer — default implementation (backward-compatible with existing code)
# ---------------------------------------------------------------------------

class DRKReviewer(Reviewer):
    """
    Default DRK pipeline reviewer.

    Wraps DRKPipeline to produce a ReviewResult, preserving all existing
    DRK behavior (A3 fail-safe, policy evaluation, provenance synthesis).
    This is a thin adapter: no new logic, only the interface contract.
    """

    def __init__(
        self,
        require_policy_context: bool = False,
        require_evidence_refs: bool = False,
        pipeline_version: str = "1.0.0",
        reviewed_artifact_ref: str | None = None,
        skip_schema_check: bool = False,
    ):
        self.require_policy_context = require_policy_context
        self.require_evidence_refs = require_evidence_refs
        self.pipeline_version = pipeline_version
        self.reviewed_artifact_ref = reviewed_artifact_ref
        self.skip_schema_check = skip_schema_check

    def review(
        self,
        artifact: dict[str, Any],
        policy_context: dict[str, Any] | None = None,
        reviewed_artifact_ref: str | None = None,
    ) -> ReviewResult:
        from drk_pipeline import DRKPipeline, FailSafeRejection, PolicyViolation

        _artifact_ref = reviewed_artifact_ref if reviewed_artifact_ref is not None else self.reviewed_artifact_ref
        pipeline = DRKPipeline(
            artifact=artifact,
            policy_context=policy_context,
            require_policy_context=self.require_policy_context,
            require_evidence_refs=self.require_evidence_refs,
            pipeline_version=self.pipeline_version,
            reviewed_artifact_ref=_artifact_ref,
            skip_schema_check=self.skip_schema_check,
        )

        ingress_digest: str | None = None
        canonical_input_digest: str | None = None
        chain_digest: str | None = None

        try:
            result = pipeline.run()
        except FailSafeRejection:
            verdict_status = "reject"
            reason_codes = ["GVN001"]
        except PolicyViolation as exc:
            verdict_status = "reject"
            reason_codes = [v["code"] for v in exc.violations]
        else:
            verdict = result["verdict"]
            verdict_status = verdict.get("status", "reject")
            reason_codes = verdict.get("reason_codes", [])

            # Clean accept: no reason codes when verdict is accept and none were emitted.
            if not reason_codes and verdict_status == "accept":
                reason_codes = []

            # A3: surface any fail-safe codes from the result
            for fc in result.get("fail_safe_reasons", []):
                if fc["code"] not in reason_codes:
                    reason_codes.append(fc["code"])

            ingress = next((t for t in pipeline.trace if t.get("stage") == "ingress_canonicalization"), None)
            provenance = next((t for t in pipeline.trace if t.get("stage") == "provenance_synthesis"), None)
            if ingress and isinstance(ingress.get("fingerprint"), str):
                ingress_digest = ingress["fingerprint"]

            prov_payload = provenance.get("provenance") if isinstance(provenance, dict) else None
            if isinstance(prov_payload, dict):
                if isinstance(prov_payload.get("canonical_input_digest"), str):
                    canonical_input_digest = prov_payload["canonical_input_digest"]
                if isinstance(prov_payload.get("chain_digest"), str):
                    chain_digest = prov_payload["chain_digest"]

        return ReviewResult(
            status=verdict_status,
            reason_codes=reason_codes,
            review_id=pipeline.review_id,
            reviewed_artifact_ref=pipeline.reviewed_artifact_ref,
            policy_context_supplied=pipeline._policy_context_supplied,
            drk_version=self.pipeline_version,
            emitted_at=pipeline.emitted_at,
            ingress_digest=ingress_digest,
            canonical_input_digest=canonical_input_digest,
            chain_digest=chain_digest,
        )


# ---------------------------------------------------------------------------
# Callable reviewer adapter
# ---------------------------------------------------------------------------

def _callable_to_reviewer(
    fn: Callable[[dict[str, Any], dict[str, Any] | None], ReviewResult],
) -> Reviewer:
    """
    Wrap a bare callable as a Reviewer instance (duck-type adapter).

    Enables drop-in mock reviewers without requiring a class definition:
        def my_reviewer(artifact, ctx):
            return ReviewResult(status="accept", reason_codes=["MOCK001"])
        result = evaluate_gate(artifact, reviewer=my_reviewer, ...)
    """
    class _CallableReviewer(Reviewer):
        def review(self, artifact, policy_context):
            return fn(artifact, policy_context)

    return _CallableReviewer()


# ---------------------------------------------------------------------------
# Reviewer resolution utility
# ---------------------------------------------------------------------------

def resolve_reviewer(
    reviewer: Reviewer | ReviewResult | Callable | None,
) -> Reviewer | None:
    """
    Resolve the reviewer argument to a Reviewer instance.

    Adapters applied:
    - None            → None (gate uses DRK pipeline internally, unchanged)
    - ReviewResult    → _ResultReviewer adapter (reviewer reads result directly)
    - Callable        → _CallableReviewer adapter (duck-type)
    - Reviewer        → returned as-is

    This is the single place where reviewer type resolution happens.
    """
    if reviewer is None:
        return None

    if isinstance(reviewer, ReviewResult):
        return _ResultReviewer(reviewer)

    if callable(reviewer) and not isinstance(reviewer, Reviewer):
        return _callable_to_reviewer(reviewer)

    if isinstance(reviewer, Reviewer):
        return reviewer

    raise TypeError(
        f"reviewer must be a Reviewer, ReviewResult, or callable; "
        f"got {type(reviewer).__name__!r} ({reviewer!r})"
    )


class _ResultReviewer(Reviewer):
    """
    Adapter: wraps a pre-computed ReviewResult so it can be passed as
    a reviewer to evaluate_gate().

    Used when the caller already has a verdict (e.g., cached review,
    external reviewer, mock result) and just needs the gate to apply
    severity-map and audit-logic without re-running the pipeline.
    """

    def __init__(self, result: ReviewResult):
        self._result = result

    def review(self, artifact: dict[str, Any], policy_context: dict[str, Any] | None = None) -> ReviewResult:
        return self._result
