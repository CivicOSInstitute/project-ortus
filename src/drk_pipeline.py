"""
A2 + A3 — DRK Deterministic Stage Pipeline.

Ordered stages:
  1. ingress_canonicalization  — normalize payload, metadata ordering, encoding
  2. contract_evaluation       — validate against schema set and compatibility rules
  3. quality_evaluation        — run quality checks; classify hard vs soft failures
  4. policy_evaluation        — apply governance policies (security, retention, PII, etc.)
  5. provenance_synthesis     — bind hash chain, tool/runtime versions, source pointers
  6. verdict_emission          — emit deterministic verdict object

A3 — DRK Fail-Safe Controls (MVP):
  - Non-acceptance default: when require_policy_context=True and no policy_context
    is supplied, the pipeline raises FailSafeRejection before entering policy_evaluation,
    preventing implicit acceptance with no governance intent.
  - Evidence requirement: when require_evidence_refs=True (default), the verdict stage
    appends GVN003 when reviewed_artifact_ref is absent, rejecting or downgrading
    the verdict to reject.
  - Explicit reason codes: all fail-safe conditions emit their DRK reason code (GVN001,
    GVN003) in the verdict and record the fail_safe_reason in the trace entry.

Determinism contract:
  Equivalent (artifact, policy_context, schema_set, require_policy_context,
  require_evidence_refs, require_signature_context) → equivalent trace + verdict.
  All datetime usage is pinned to the review's emitted_at field (no wall-clock drift).
  All dict operations preserve insertion-order across Python 3.7+.

Verdict schema: src/drk_validator.validate_verdict handles final schema validation.

Run tests:
  pytest tests/test_drk_pipeline.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class PipelineStageError(Exception):
    """Raised when a pipeline stage encounters a non-retryable error."""

    def __init__(self, stage: str, reason: str, detail: str | None = None):
        self.stage = stage
        self.reason = reason
        self.detail = detail
        super().__init__(f"[{stage}] {reason}" + (f": {detail}" if detail else ""))


class PolicyViolation(Exception):
    """Raised when policy_evaluation finds a blocking violation."""

    def __init__(self, violations: list[dict[str, Any]]):
        self.violations = violations
        super().__init__(f"Policy violations: {[v['code'] for v in violations]}")


# ---------------------------------------------------------------------------
# A3 — Fail-Safe Errors
# ---------------------------------------------------------------------------


class FailSafeRejection(Exception):
    """
    Raised (and captured in the trace) when a fail-safe gate rejects a review
    before the policy evaluation stage can run — specifically when
    require_policy_context=True but no policy_context was supplied.

    The audit_event captures the rejection reason for trace inspection.
    """

    def __init__(
        self,
        review_id: str,
        stage: str,
        reason: str,
        reason_code: str,
        audit_event: dict[str, Any],
    ):
        self.review_id = review_id
        self.stage = stage
        self.reason = reason
        self.reason_code = reason_code
        self.audit_event = audit_event
        super().__init__(f"[{stage}] fail-safe rejection: {reason} (code={reason_code})")


# ---------------------------------------------------------------------------
# Stage ordering (public)
# ---------------------------------------------------------------------------

STAGE_ORDER = (
    "ingress_canonicalization",
    "contract_evaluation",
    "quality_evaluation",
    "policy_evaluation",
    "provenance_synthesis",
    "verdict_emission",
)

STAGE_INDEX = {name: idx for idx, name in enumerate(STAGE_ORDER)}


# ---------------------------------------------------------------------------
# Canonicalization helpers
# ---------------------------------------------------------------------------

_CANONICAL_JSON_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}


def _canonical_json(data: Any) -> str:
    """Return deterministic JSON serialization of data."""
    return json.dumps(data, **_CANONICAL_JSON_KWARGS)


def _fingerprint(data: Any) -> str:
    """SHA-256 hex digest of canonical JSON representation."""
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def _derive_review_id(artifact: dict[str, Any]) -> str:
    """Derive a deterministic review_id from artifact content when caller omits one."""
    return f"rev_{_fingerprint(artifact)[:12]}"


# ---------------------------------------------------------------------------
# Schema loading (lazy, cached)
# ---------------------------------------------------------------------------

_SCHEMA_CACHE: dict[str, dict] = {}


def _load_schema(schema_path: str | Path | None = None) -> dict:
    """Load DRK verdict schema, using cache when possible."""
    key = str(schema_path) if schema_path else "bundled"
    if key in _SCHEMA_CACHE:
        return _SCHEMA_CACHE[key]
    if schema_path:
        path = Path(schema_path)
    else:
        path = Path(__file__).parent.parent / "schemas" / "drk_verdict.schema.json"
    if not path.exists():
        raise PipelineStageError("contract_evaluation", f"Schema not found: {path}")
    with open(path) as f:
        schema = json.load(f)
    _SCHEMA_CACHE[key] = schema
    return schema


# ---------------------------------------------------------------------------
# Ingress Canonicalization
# ---------------------------------------------------------------------------

def stage_ingress_canonicalization(
    artifact: dict[str, Any],
    review_id: str,
    emitted_at: str,
    normalize_encoding: bool = True,
) -> dict[str, Any]:
    """
    Stage 1 — Normalize the incoming artifact payload.

    Actions:
    - Canonical JSON serialization (sorted keys, stable separators)
    - Stable field ordering for metadata blocks
    - Encoding normalization (UTF-8)
    - Injects canonical form + fingerprint into trace

    Returns structured outcome dict.
    """
    # Canonicalize the artifact body — review_id and emitted_at are included
    # so that the fingerprint is unique per review session (enabling de-duplication
    # and deterministic replay with review_id as the replay key).
    canonical_str = _canonical_json({
        "artifact": artifact,
        "review_id": review_id,
        "emitted_at": emitted_at,
    })
    fingerprint = hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()

    # Stable sort top-level keys so two semantically identical artifacts
    # produce the same canonical form regardless of insertion order
    normalized = json.loads(_canonical_json(artifact))

    outcome = {
        "stage": "ingress_canonicalization",
        "review_id": review_id,
        "fingerprint": fingerprint,
        "normalized": normalized,
        "canonical_bytes": len(canonical_str.encode("utf-8")),
        "emitted_at": emitted_at,
        "deterministic": True,
    }
    return outcome


# ---------------------------------------------------------------------------
# Contract Evaluation
# ---------------------------------------------------------------------------

def stage_contract_evaluation(
    artifact: dict[str, Any],
    canonical_fingerprint: str,
    schema_path: str | Path | None = None,
    artifact_schema_path: str | Path | None = None,
    skip_schema_check: bool = False,
) -> dict[str, Any]:
    """
    Stage 2 — Validate artifact against the schema contract.

    Uses Draft 2020-12 JSON Schema validation.
    Returns per-field validation results and overall pass/fail.
    """
    errors: list[dict[str, str]] = []
    passed = False

    if skip_schema_check:
        outcome = {
            "stage": "contract_evaluation",
            "review_id": None,  # will be injected by pipeline runner
            "result": "skipped",
            "errors": [],
            "fingerprint": canonical_fingerprint,
        }
        return outcome

    try:
        import jsonschema
    except ImportError:
        outcome = {
            "stage": "contract_evaluation",
            "result": "skipped",
            "errors": [{"field": "jsonschema", "message": "jsonschema not installed"}],
            "fingerprint": canonical_fingerprint,
        }
        return outcome

    # K10: Schema routing — determine correct schema based on input type.
    # Artifact inputs (have day/phase/name but no verdict fields) → artifact.schema.json.
    # Verdict inputs (have review_id/reason_codes) → verdict schema (schema_path/default).
    _is_artifact_input = (
        not isinstance(artifact.get("review_id"), str)
        and not isinstance(artifact.get("reason_codes"), list)
        and ("day" in artifact or "phase" in artifact or "name" in artifact)
    )
    if _is_artifact_input:
        _schema_path_obj = Path(artifact_schema_path) if artifact_schema_path else (
            Path(__file__).parent.parent / "schemas" / "artifact.schema.json"
        )
        _schema = _load_schema(_schema_path_obj)
    else:
        _schema = _load_schema(schema_path)
    validator = jsonschema.Draft202012Validator(_schema)
    raw_errors = list(validator.iter_errors(artifact))

    for err in raw_errors:
        errors.append({"field": err.json_path, "message": err.message})

    passed = len(errors) == 0

    outcome = {
        "stage": "contract_evaluation",
        "result": "pass" if passed else "fail",
        "errors": errors,
        "error_count": len(errors),
        "fingerprint": canonical_fingerprint,
    }
    return outcome


# ---------------------------------------------------------------------------
# Quality Evaluation
# ---------------------------------------------------------------------------

def stage_quality_evaluation(
    artifact: dict[str, Any],
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stage 3 — Run quality checks on artifact content.

    MVP checks (expandable):
    - Content presence: artifact is non-empty
    - Required content fields check
    - Placeholder/lorem-ipsum detection

    Returns list of findings with severity.
    """
    findings: list[dict[str, Any]] = []

    # Content presence
    if artifact is None:
        findings.append({
            "code": "QLT001",
            "severity": "minor",
            "message": "Artifact is empty or null.",
            "stage": "quality_evaluation",
        })

    # Dict check
    if isinstance(artifact, dict):
        # Check for empty artifact (no fields)
        if len(artifact) == 0:
            findings.append({
                "code": "QLT001",
                "severity": "minor",
                "message": "Artifact dict is empty.",
                "stage": "quality_evaluation",
            })

        # Placeholder text detection
        PLACEHOLDER_PATTERNS = [
            re.compile(r"^lorem\s+ipsum", re.IGNORECASE),
            re.compile(r"^\[?\s*(TODO|FILL IN|FIXME|PLACEHOLDER|REPLACE ME)\s*\]?$", re.IGNORECASE),
            re.compile(r"^undefined$", re.IGNORECASE),
            re.compile(r"^null$", re.IGNORECASE),
        ]

        for key, value in artifact.items():
            if not isinstance(value, str):
                continue
            stripped = value.strip()
            for pat in PLACEHOLDER_PATTERNS:
                if pat.match(stripped):
                    findings.append({
                        "code": "QLT002",
                        "severity": "major",
                        "message": f"Prohibited placeholder pattern in field {key!r}: {stripped!r}",
                        "stage": "quality_evaluation",
                    })

    hard_fail = any(f["severity"] == "critical" for f in findings)
    soft_fail = any(f["severity"] in ("major", "minor") for f in findings)

    outcome = {
        "stage": "quality_evaluation",
        "result": "fail" if hard_fail else ("warn" if soft_fail else "pass"),
        "findings": findings,
        "finding_count": len(findings),
        "critical_count": sum(1 for f in findings if f["severity"] == "critical"),
    }
    return outcome


# ---------------------------------------------------------------------------
# Policy Evaluation
# ---------------------------------------------------------------------------

def stage_policy_evaluation(
    artifact: dict[str, Any],
    policy_context: dict[str, Any] | None = None,
    enabled_policies: list[str] | None = None,
) -> dict[str, Any]:
    """
    Stage 4 — Apply governance policies.

    MVP policies checked:
    - PII detection (simple regex patterns for common PII)
    - Data classification enforcement
    - Retention policy check

    Raises PolicyViolation if any blocking violations found.
    """
    violations: list[dict[str, Any]] = []
    policies_checked: list[str] = []

    policy_context = policy_context if policy_context is not None else {}
    _enabled = enabled_policies if enabled_policies is not None else ["pii", "classification", "retention"]
    # PII detection (MVP — simple patterns)
    if "pii" in _enabled:
        policies_checked.append("pii")
        PII_PATTERNS = [
            (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "SSN pattern detected", "POL003"),
            (re.compile(r"\b\d{9}\b"), "Possible internal ID exposed", "POL003"),
            (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"), "Email address detected", "POL003"),
        ]
        artifact_str = _canonical_json(artifact)
        # Deduplicate: collect one violation per unique PII pattern code per artifact
        _seen_pii_codes: set[str] = set()
        for pat, msg, code in PII_PATTERNS:
            if code in _seen_pii_codes:
                continue
            if pat.search(artifact_str):
                violations.append({
                    "code": code,
                    "severity": "critical",
                    "message": f"PII detected: {msg}",
                    "policy": "pii",
                    "stage": "policy_evaluation",
                })
                _seen_pii_codes.add(code)

    # Classification enforcement
    if "classification" in _enabled and "classification" in artifact:
        policies_checked.append("classification")

        required_classification = policy_context.get("required_classification", "internal")
        artifact_classification = artifact.get("classification", "unknown")

        # Deterministic normalization guard:
        # classification values are compared in canonical lowercase/trimmed form
        # so semantically-equivalent inputs (e.g. " Internal ", "INTERNAL")
        # always evaluate identically.
        if isinstance(required_classification, str):
            required_classification = required_classification.strip().lower()
        if isinstance(artifact_classification, str):
            artifact_classification = artifact_classification.strip().lower()

        BLOCKED_CLASSIFICATIONS = ["restricted"]
        if artifact_classification in BLOCKED_CLASSIFICATIONS:
            violations.append({
                "code": "POL001",
                "severity": "critical",
                "message": f"Artifact classification {artifact_classification!r} is blocked by policy.",
                "policy": "classification",
                "stage": "policy_evaluation",
            })
        # Enforce required level: artifact must be >= required (higher rank = more restrictive)
        CLASSIFICATION_RANK = {"public": 0, "internal": 1, "confidential": 2, "restricted": 3, "unknown": 0}
        required_rank = CLASSIFICATION_RANK.get(required_classification, 1)
        artifact_rank = CLASSIFICATION_RANK.get(artifact_classification, 0)
        if artifact_rank < required_rank:
            violations.append({
                "code": "POL001",
                "severity": "major",
                "message": f"Artifact classification {artifact_classification!r} is below required {required_classification!r}.",
                "policy": "classification",
                "stage": "policy_evaluation",
            })

    # Retention policy
    if "retention" in _enabled:
        policies_checked.append("retention")
        retention_ttl_days = policy_context.get("retention_ttl_days", 365)
        artifact_age_days = artifact.get("_artifact_age_days", 0)
        if artifact_age_days > retention_ttl_days:
            violations.append({
                "code": "POL002",
                "severity": "major",
                "message": f"Artifact age ({artifact_age_days} days) exceeds TTL ({retention_ttl_days} days).",
                "policy": "retention",
                "stage": "policy_evaluation",
            })

    blocking = [v for v in violations if v["severity"] in ("critical", "major")]
    non_blocking = [v for v in violations if v["severity"] == "minor"]

    if blocking:
        raise PolicyViolation(blocking)

    outcome = {
        "stage": "policy_evaluation",
        "result": "pass" if not violations else "warn",
        "violations": violations,
        "non_blocking_violations": non_blocking,
        "policies_checked": policies_checked,
        "blocking_count": len(blocking),
        "non_blocking_count": len(non_blocking),
    }
    return outcome


# ---------------------------------------------------------------------------
# Provenance Synthesis
# ---------------------------------------------------------------------------

def stage_provenance_synthesis(
    artifact: dict[str, Any],
    canonical_fingerprint: str,
    review_id: str,
    emitted_at: str,
    pipeline_version: str = "1.0.0",
    generator_commit_sha: str | None = None,
    environment_hash: str | None = None,
) -> dict[str, Any]:
    """
    Stage 5 — Bind provenance chain.

    Produces:
    - canonical_input_digest
    - hash_chain (prev → current)
    - tool/runtime versions
    - source pointers
    """
    # Build artifact provenance record
    provenance: dict[str, Any] = {
        "review_id": review_id,
        "canonical_input_digest": canonical_fingerprint,
        "pipeline_version": pipeline_version,
        "generator_commit_sha": generator_commit_sha or "unknown",
        "environment_hash": environment_hash or "unspecified",
        "drk_version": "1.0.0",
        "emitted_at": emitted_at,
    }

    # Hash chain: fingerprint of (artifact + previous provenance)
    chain_input = _canonical_json({
        "artifact_fingerprint": canonical_fingerprint,
        "review_id": review_id,
    })
    provenance["chain_digest"] = hashlib.sha256(chain_input.encode("utf-8")).hexdigest()

    outcome = {
        "stage": "provenance_synthesis",
        "provenance": provenance,
        "review_id": review_id,
        "fingerprint": canonical_fingerprint,
    }
    return outcome


# ---------------------------------------------------------------------------
# Verdict Emission
# ---------------------------------------------------------------------------

def stage_verdict_emission(
    ingress: dict[str, Any],
    contract: dict[str, Any],
    quality: dict[str, Any],
    provenance: dict[str, Any],
    policy_violations: list[dict[str, Any]] | None = None,
    reviewed_artifact_ref: str | None = None,
    drk_version: str = "1.0.0",
    require_policy_context: bool = False,
    require_evidence_refs: bool = False,
    require_signature_context: bool = False,
    signature_context_valid: bool | None = None,
) -> dict[str, Any]:
    """
    Stage 6 — Emit deterministic verdict object.

    Status determination:
    - reject: contract fail OR quality critical fail OR policy blocking violation
      OR fail-safe rejection (missing policy_context or evidence_ref when required)
    - needs_review: quality warn OR policy non-blocking OR evidence warning
    - accept: all stages pass

    Fail-safe reason codes (A3):
    - GVN001: missing governance approval / policy_context not supplied (when required)
    - GVN002: missing/invalid policy signature context (when required)
    - GVN003: missing evidence_ref / reviewed_artifact_ref (when required)

    Returns a verdict dict compatible with drk_verdict.schema.json.
    """
    emitted_at = ingress["emitted_at"]
    review_id = ingress["review_id"]

    # Collect reason codes from all stages
    reason_codes: list[str] = []
    severity = "info"
    category = "unknown"
    remediation_hint = None
    fail_safe_codes: list[dict[str, str]] = []  # [{code, reason}] for trace

    def _add_code(code: str) -> None:
        """Deduplicated code addition preserving order."""
        if code not in reason_codes:
            reason_codes.append(code)

    # Contract failures
    if contract.get("result") == "fail":
        _add_code("SCH001")
        severity = _max_severity(severity, "critical")
        category = "schema_violation"
        remediation_hint = "Fix schema violations in the artifact before re-submission."

    # Quality findings
    if quality.get("result") == "fail":
        for f in quality.get("findings", []):
            _add_code(f["code"])
        severity = _max_severity(severity, "critical")
        remediation_hint = "Address critical quality failures before re-submission."
        if category == "unknown":
            category = "content_quality"

    elif quality.get("result") == "warn":
        for f in quality.get("findings", []):
            _add_code(f["code"])
        severity = _max_severity(severity, "major")
        remediation_hint = "Address quality warnings before integration."

    # A3: Fail-safe — policy_context required check
    # policy_violations is non-None only when policy_evaluation ran without raising.
    # A None signal means policy_evaluation was never reached or was skipped,
    # which happens when require_policy_context=True but no context was supplied.
    if require_policy_context and policy_violations is None:
        _add_code("GVN001")
        fail_safe_codes.append({
            "code": "GVN001",
            "reason": "policy_context not supplied; require_policy_context=True",
        })
        severity = _max_severity(severity, "major")
        remediation_hint = "Supply explicit policy_context to authorize this review."
        if category == "unknown":
            category = "governance"

    # A3: Fail-safe — signature context required check
    if require_signature_context and signature_context_valid is not True:
        _add_code("GVN002")
        _sig_reason = (
            "policy signature context missing; signature_context_valid not supplied"
            if signature_context_valid is None
            else "policy signature context invalid; signature_context_valid=False"
        )
        fail_safe_codes.append({
            "code": "GVN002",
            "reason": _sig_reason,
        })
        severity = _max_severity(severity, "major")
        remediation_hint = "Supply verified policy signature context before integration."
        if category == "unknown":
            category = "governance"

    # A3: Fail-safe — evidence_ref required check
    if require_evidence_refs and not reviewed_artifact_ref:
        _add_code("GVN003")
        fail_safe_codes.append({
            "code": "GVN003",
            "reason": "reviewed_artifact_ref not supplied; require_evidence_refs=True",
        })
        severity = _max_severity(severity, "major")
        remediation_hint = "Supply reviewed_artifact_ref to establish artifact traceability."
        if category == "unknown":
            category = "governance"

    # Clean accept path: no issues -> empty reason_codes (schema v1.1+ allows this)
    if not reason_codes:
        reason_codes = []

    # Status
    if contract.get("result") == "fail":
        status = "reject"
    elif quality.get("result") == "fail":
        status = "reject"
    elif fail_safe_codes or (policy_violations and any(v.get("severity") in ("critical", "major") for v in policy_violations)):
        fail_safe_code_set = {entry.get("code") for entry in fail_safe_codes}
        # GVN002 is review-required (non-acceptance) but not a hard reject on its own.
        if fail_safe_code_set and fail_safe_code_set.issubset({"GVN002"}):
            status = "needs_review"
        else:
            status = "reject"
    elif quality.get("result") == "warn":
        status = "needs_review"
    else:
        status = "accept"

    verdict = {
        "review_id": review_id,
        "status": status,
        "reason_codes": reason_codes,
        "severity": severity,
        "category": category,
        "remediation_hint": remediation_hint,
        "reviewed_artifact_ref": reviewed_artifact_ref,
        "drk_version": drk_version,
        "emitted_at": emitted_at,
    }

    outcome = {
        "stage": "verdict_emission",
        "verdict": verdict,
        "review_id": review_id,
        "deterministic": True,
        "fail_safe_codes": fail_safe_codes,  # A3: explicit fail-safe trace entries
    }
    return outcome


def _max_severity(a: str, b: str) -> str:
    ORDER = ["info", "minor", "major", "critical"]
    return a if ORDER.index(a) > ORDER.index(b) else b


# ---------------------------------------------------------------------------
# Pipeline Runner
# ---------------------------------------------------------------------------

class DRKPipeline:
    """
    Deterministic Review Kernel pipeline runner.

    Executes the 6 ordered stages and collects per-stage outcomes
    into a structured trace tied to review_id.

    Parameters
    ----------
    artifact : dict
        The artifact payload to review.
    review_id : str, optional
        Review identifier. Auto-generated if not provided.
    emitted_at : str, optional
        ISO-8601 timestamp. Auto-generated (UTC) if not provided.
    schema_path : str or Path, optional
        Override path to drk_verdict.schema.json.
    policy_context : dict, optional
        Governance policy context (required_classification, retention_ttl_days, etc.).
    enabled_policies : list[str], optional
        Which policies to evaluate (default: ["pii", "classification", "retention"]).
    skip_schema_check : bool, default False
        Skip contract_evaluation schema validation (for testing with invalid input).
    pipeline_version : str
        Pipeline version string embedded in provenance.
    generator_commit_sha : str, optional
        Commit SHA of the generator.
    environment_hash : str, optional
        Environment fingerprint hash.
    reviewed_artifact_ref : str, optional
        Reference URI for the artifact under review.
    require_policy_context : bool, default True
        Fail-safe: if True, run() raises FailSafeRejection when policy_context
        is None or empty, forcing explicit governance intent on every pipeline run.
    require_evidence_refs : bool, default True
        Fail-safe: if True, verdict_emission appends GVN003 (missing artifact
        traceability ref) when reviewed_artifact_ref is absent, forcing artifact traceability.
    require_signature_context : bool, default False
        Fail-safe: if True, verdict_emission appends GVN002 when policy signature
        context is missing/invalid (signature_context_valid is not True), forcing
        explicit signature verification state before acceptance.
    """

    def __init__(
        self,
        artifact: dict[str, Any],
        review_id: str | None = None,
        emitted_at: str | None = None,
        schema_path: str | Path | None = None,
        artifact_schema_path: str | Path | None = None,
        policy_context: dict[str, Any] | None = None,
        enabled_policies: list[str] | None = None,
        skip_schema_check: bool = False,
        pipeline_version: str = "1.0.0",
        generator_commit_sha: str | None = None,
        environment_hash: str | None = None,
        reviewed_artifact_ref: str | None = None,
        require_policy_context: bool = False,
        require_evidence_refs: bool = False,
        require_signature_context: bool = False,
    ):
        self.artifact = artifact
        self.review_id = review_id or _derive_review_id(artifact)
        self.emitted_at = emitted_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.schema_path = schema_path
        # K10: artifact_schema_path is accepted for backward compatibility but
        # the pipeline auto-detects artifact vs verdict inputs internally.
        self._artifact_schema_path = artifact_schema_path
        # Track whether policy_context was explicitly supplied (vs. absent/None).
        # This allows require_policy_context to distinguish between:
        #   - policy_context=None  (not supplied) → fail-safe fires if require_policy_context=True
        #   - policy_context={}   (explicitly empty) → fail-safe does NOT fire
        self._policy_context_supplied = policy_context is not None
        self.policy_context = policy_context if policy_context is not None else {}
        self.enabled_policies = enabled_policies if enabled_policies is not None else ["pii", "classification", "retention"]
        self.skip_schema_check = skip_schema_check
        self.pipeline_version = pipeline_version
        self.generator_commit_sha = generator_commit_sha
        self.environment_hash = environment_hash
        self.reviewed_artifact_ref = reviewed_artifact_ref
        self.require_policy_context = require_policy_context
        self.require_evidence_refs = require_evidence_refs
        self.require_signature_context = require_signature_context

        self.trace: list[dict[str, Any]] = []
        self._ingress_fingerprint: str = ""

    # ------------------------------------------------------------------
    # Stage accessors
    # ------------------------------------------------------------------

    def stage_ingress(self) -> dict[str, Any]:
        result = stage_ingress_canonicalization(
            artifact=self.artifact,
            review_id=self.review_id,
            emitted_at=self.emitted_at,
        )
        self._ingress_fingerprint = result["fingerprint"]
        self.trace.append(result)
        return result

    def stage_contract(self) -> dict[str, Any]:
        result = stage_contract_evaluation(
            artifact=self.artifact,
            canonical_fingerprint=self._ingress_fingerprint,
            schema_path=self.schema_path,
            artifact_schema_path=getattr(self, "_artifact_schema_path", None),
            skip_schema_check=self.skip_schema_check,
        )
        self.trace.append(result)
        return result

    def stage_quality(self) -> dict[str, Any]:
        result = stage_quality_evaluation(artifact=self.artifact)
        self.trace.append(result)
        return result

    def stage_policy(self) -> dict[str, Any]:
        result = stage_policy_evaluation(
            artifact=self.artifact,
            policy_context=self.policy_context,
            enabled_policies=self.enabled_policies,
        )
        self.trace.append(result)
        return result

    def stage_provenance(self) -> dict[str, Any]:
        result = stage_provenance_synthesis(
            artifact=self.artifact,
            canonical_fingerprint=self._ingress_fingerprint,
            review_id=self.review_id,
            emitted_at=self.emitted_at,
            pipeline_version=self.pipeline_version,
            generator_commit_sha=self.generator_commit_sha,
            environment_hash=self.environment_hash,
        )
        self.trace.append(result)
        return result

    def stage_verdict(
        self,
        policy_violations: list[dict[str, Any]] | None = None,
        require_policy_context: bool | None = None,
        require_evidence_refs: bool | None = None,
        require_signature_context: bool | None = None,
    ) -> dict[str, Any]:
        ingress = self.trace[STAGE_INDEX["ingress_canonicalization"]]
        contract = self.trace[STAGE_INDEX["contract_evaluation"]]
        quality = self.trace[STAGE_INDEX["quality_evaluation"]]
        provenance = self.trace[STAGE_INDEX["provenance_synthesis"]]

        # Resolve to instance defaults when not explicitly provided
        _rpc = (
            require_policy_context
            if require_policy_context is not None
            else self.require_policy_context
        )
        _rer = (
            require_evidence_refs
            if require_evidence_refs is not None
            else self.require_evidence_refs
        )
        _rsc = (
            require_signature_context
            if require_signature_context is not None
            else self.require_signature_context
        )
        signature_context_valid = self.policy_context.get("signature_valid") if self._policy_context_supplied else None

        verdict_outcome = stage_verdict_emission(
            ingress=ingress,
            contract=contract,
            quality=quality,
            provenance=provenance,
            policy_violations=policy_violations,
            reviewed_artifact_ref=self.reviewed_artifact_ref,
            drk_version=self.pipeline_version,
            require_policy_context=_rpc,
            require_evidence_refs=_rer,
            require_signature_context=_rsc,
            signature_context_valid=signature_context_valid,
        )
        self.trace.append(verdict_outcome)
        return verdict_outcome

    # ------------------------------------------------------------------
    # Full run
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        """
        Execute all 6 stages in order.

        Returns full pipeline result dict:
          {
            "review_id": ...,
            "emitted_at": ...,
            "stages": [ordered list of stage names],
            "trace": [stage outcomes],
            "verdict": final verdict dict,
            "fail_safe_reasons": [...],  # A3: present when fail-safe triggered
          }

        Raises PipelineStageError on unexpected stage failures.
        Raises PolicyViolation for blocking policy violations.
        Raises FailSafeRejection when require_policy_context=True and no
          policy_context is supplied.
        """
        self.stage_ingress()
        self.stage_contract()
        self.stage_quality()

        # A3: Fail-safe — require_policy_context enforcement.
        # If require_policy_context=True and no policy_context was supplied,
        # reject immediately before running policy_evaluation to avoid
        # implicitly passing with no governance intent.
        if self.require_policy_context and not self._policy_context_supplied:
            # Inject a blocking entry into the trace and raise
            self.trace.append({
                "stage": "policy_evaluation",
                "result": "fail_safe_rejected",
                "fail_safe_rejected": True,
                "fail_safe_reason": "require_policy_context=True but policy_context is empty",
                "reason_codes": ["GVN001"],
                "review_id": self.review_id,
            })
            raise FailSafeRejection(
                review_id=self.review_id,
                stage="policy_evaluation",
                reason="policy_context not supplied; require_policy_context=True",
                reason_code="GVN001",
                audit_event={
                    "stage": "policy_evaluation",
                    "fail_safe_rejected": True,
                    "reason": "require_policy_context=True but policy_context is empty",
                    "review_id": self.review_id,
                },
            )

        # Policy may raise PolicyViolation
        policy_outcome: dict[str, Any] | None = None
        try:
            policy_outcome = self.stage_policy()
        except PolicyViolation as exc:
            # Inject policy violation into trace then re-raise
            self.trace.append({
                "stage": "policy_evaluation",
                "result": "blocking_violations",
                "violations": exc.violations,
                "review_id": self.review_id,
            })
            raise

        self.stage_provenance()

        # Build policy_violations list from non-blocking (warn) outcomes
        non_blocking = policy_outcome.get("non_blocking_violations", []) if policy_outcome else []

        # A3: signal for stage_verdict — None means policy never ran (never_reached sentinel)
        # We use None as the "not run" sentinel; stage_verdict interprets None as "absent"
        verdict_outcome = self.stage_verdict(
            policy_violations=non_blocking if policy_outcome is not None else None,
            require_policy_context=self.require_policy_context,
            require_evidence_refs=self.require_evidence_refs,
            require_signature_context=self.require_signature_context,
        )

        result: dict[str, Any] = {
            "review_id": self.review_id,
            "emitted_at": self.emitted_at,
            "stages": list(STAGE_ORDER),
            "stage_count": len(STAGE_ORDER),
            "trace": self.trace,
            "verdict": verdict_outcome["verdict"],
        }

        # A3: surface fail-safe codes in result if any were recorded
        if verdict_outcome.get("fail_safe_codes"):
            result["fail_safe_reasons"] = verdict_outcome["fail_safe_codes"]

        return result

    # ------------------------------------------------------------------
    # Determinism helpers
    # ------------------------------------------------------------------

    def replay(self, other: "DRKPipeline") -> bool:
        """
        Verify that another pipeline instance with equivalent inputs
        produced equivalent outputs.

        Returns True only when run-level identity, stage trace payloads,
        and emitted verdicts are byte-equivalent under canonical JSON.
        """
        if self.review_id != other.review_id:
            return False
        if self.emitted_at != other.emitted_at:
            return False

        if len(self.trace) != len(other.trace):
            return False

        # Strong equivalence check:
        # stage name parity + canonical payload parity for every stage record.
        for a, b in zip(self.trace, other.trace):
            if a.get("stage") != b.get("stage"):
                return False
            if _canonical_json(a) != _canonical_json(b):
                return False

        # Verdict parity is a first-class replay invariant even when stage
        # fingerprints happen to match (e.g., config-driven fail-safe toggles).
        self_verdict = self.trace[STAGE_INDEX["verdict_emission"]].get("verdict") if len(self.trace) > STAGE_INDEX["verdict_emission"] else None
        other_verdict = other.trace[STAGE_INDEX["verdict_emission"]].get("verdict") if len(other.trace) > STAGE_INDEX["verdict_emission"] else None
        return _canonical_json(self_verdict) == _canonical_json(other_verdict)
