"""
B4 — Compiler-to-DRK Bridge.

Feeds compiled rules (from rule_compiler.compile_source) into the DRK policy
evaluation pipeline (DRKPipeline / emit_audit_trace), applying governance
verdicts to each rule artifact.

Responsibilities:
  1. Feed each compiled rule artifact into the DRK pipeline.
  2. Force needs_review or reject for invalid/ambiguous compiler outputs.
  3. Determinism checks: identical compilation results → identical verdicts.
  4. Produce a structured bridge result with per-rule verdicts and a
     consolidated summary.

Verdict mapping:
  - DRK "reject"  → rule is invalid or blocked
  - DRK "needs_review" → rule is ambiguous; human adjudication required
  - DRK "accept"  → rule passes all DRK gates

Invalid/ambiguous compiler outputs that force needs_review or reject:
  - Empty statement (QLT001 — empty content)
  - Placeholder text in statement (QLT002)
  - Missing provenance required fields
  - Provenance with "unknown" raw_digest or empty source_id
  - Effect: "informational" (ambiguous intent — needs_review)
  - Provenance synthesis failure (section_fingerprint absent)
  - Rule with no citations in a context that requires them (if enforce_citations=True)

Determinism contract:
  Equivalent (compilation_result, policy_context, require_policy_context,
  require_evidence_refs) → identical per-rule verdicts.

Usage:
  from compiler_to_drk_bridge import evaluate_compiled_rules, bridge_audit_summary

  compilation = compile_source(normalized_source)
  bridge_result = evaluate_compiled_rules(
      compilation,
      policy_context={"required_classification": "internal"},
      require_policy_context=False,
      require_evidence_refs=True,
  )
  for item in bridge_result["rule_verdicts"]:
      print(item["rule_id"], item["verdict"]["status"])

Run tests:
  pytest tests/test_b4_bridge.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from drk_pipeline import DRKPipeline
from audit_trace import emit_audit_trace

# ---------------------------------------------------------------------------
# Bridge result structure
# ---------------------------------------------------------------------------

BRIDGE_VERSION = "1.0.0"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _stable_bridge_id(prefix: str, data: Any) -> str:
    digest = hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:12]}"


def _stable_review_ref(source_id: str, rule_id: str) -> str | None:
    if not source_id or not rule_id:
        return None
    return f"source:{source_id}/rule:{rule_id}"


def _make_bridge_trace(
    *,
    rule_id: str,
    status: str,
    reason_codes: list[str],
    emitted_at: str,
    reviewed_artifact_ref: str | None,
    detail: str,
) -> dict[str, Any]:
    trace_entries = [
        {
            "stage": "bridge_ingress",
            "status": "ok",
            "detail": detail,
        },
        {
            "stage": "bridge_verdict_override",
            "status": status,
            "detail": ",".join(reason_codes) if reason_codes else "no_override_codes",
        },
    ]
    verdict = {
        "review_id": rule_id,
        "status": status,
        "reason_codes": reason_codes or ["UNK001"],
        "emitted_at": emitted_at,
    }
    if reviewed_artifact_ref:
        verdict["reviewed_artifact_ref"] = reviewed_artifact_ref
    return {
        "review_id": rule_id,
        "digest": None,
        "trace_entries": trace_entries,
        "verdict": verdict,
        "stages": [entry["stage"] for entry in trace_entries],
        "stage_count": len(trace_entries),
        "emitted_at": emitted_at,
    }


# ---------------------------------------------------------------------------
# Per-rule artifact construction
# ---------------------------------------------------------------------------

def _build_rule_artifact(rule: dict[str, Any]) -> dict[str, Any]:
    """
    Build a DRK-compatible artifact from a compiled rule.

    The artifact is shaped to conform to drk_verdict.schema.json
    (additionalProperties: false), which only permits:
      review_id, status, reason_codes, severity, category,
      remediation_hint, evidence_refs, reviewed_artifact_ref,
      drk_version, emitted_at

    The rule's substantive fields are NOT placed in the artifact body;
    instead the bridge's own _classify_rule_ambiguity() function
    performs validity/ambiguity checks on the raw rule dict BEFORE
    calling emit_audit_trace.  The DRK pipeline is used purely for
    provenance synthesis and verdict emission.

    The artifact review_id IS set to the rule's rule_id, providing
    traceability in the audit trace.
    """
    prov = rule.get("provenance", {})
    source_id = prov.get("source_id", "")
    rule_id = rule.get("rule_id", "")

    # reviewed_artifact_ref: linkage back to the source document
    reviewed_artifact_ref = (
        f"source:{source_id}/rule:{rule_id}" if source_id and rule_id else None
    )

    artifact: dict[str, Any] = {
        "review_id": rule_id,
        "status": "accept",  # initial status; may be overridden by bridge
        "reason_codes": ["UNK001"],
        "drk_version": "1.0.0",
    }

    if reviewed_artifact_ref:
        artifact["reviewed_artifact_ref"] = reviewed_artifact_ref

    return artifact


# ---------------------------------------------------------------------------
# Ambiguity / validity classifiers
# ---------------------------------------------------------------------------

def _classify_rule_ambiguity(rule: dict[str, Any]) -> list[str]:
    """
    Return a list of ambiguity/invalidity codes for a compiled rule.

    These are compiler-output quality signals that DRK uses to determine
    whether the rule needs_review or reject.
    """
    codes: list[str] = []

    # Effect ambiguity
    effect = rule.get("effect", "")
    if effect == "informational":
        codes.append("AMB001")  # ambiguous intent — advisory, no obligation

    # Statement quality
    statement = rule.get("statement", "").strip()
    if not statement:
        codes.append("INV001")  # empty statement
    elif "[todo" in statement.lower() or "[placeholder" in statement.lower():
        codes.append("INV002")  # placeholder statement

    # Provenance completeness
    prov = rule.get("provenance", {})
    if not prov.get("source_id"):
        codes.append("INV003")  # missing source link
    if not prov.get("raw_digest") or prov.get("raw_digest") in ("", "0" * 64, "unknown"):
        codes.append("INV004")  # missing/unknown source digest
    if not prov.get("section_fingerprint"):
        codes.append("INV005")  # missing section fingerprint

    # Tag completeness — rules with no tags may be over-generalized
    if not rule.get("tags"):
        codes.append("AMB002")  # no domain tags

    return codes


def _normalize_compilation_rules(compilation: dict[str, Any]) -> list[dict[str, Any]]:
    rules = compilation.get("rules", [])
    if not isinstance(rules, list):
        return []
    return [rule for rule in rules if isinstance(rule, dict)]


# ---------------------------------------------------------------------------
# Core evaluation function
# ---------------------------------------------------------------------------

def evaluate_compiled_rules(
    compilation: dict[str, Any],
    policy_context: dict[str, Any] | None = None,
    require_policy_context: bool = False,
    require_evidence_refs: bool = False,
    enforce_citations: bool = False,
    skip_ambiguity_checks: bool = False,
) -> dict[str, Any]:
    """
    Feed a compilation result (from compile_source) through the DRK pipeline.

    Each rule in compilation["rules"] is treated as a DRK artifact and evaluated.
    Invalid/ambiguous rules are flagged accordingly in the verdict's reason_codes.

    Parameters
    ----------
    compilation : dict
        Output of compile_source().
    policy_context : dict, optional
        Governance policy context passed to each DRK evaluation.
    require_policy_context : bool, default False
        Fail-safe: require explicit policy_context per evaluation.
    require_evidence_refs : bool, default False
        Fail-safe: require reviewed_artifact_ref per evaluation.
    enforce_citations : bool, default False
        If True, rules with 0 citations are downgraded to needs_review.
    skip_ambiguity_checks : bool, default False
        Skip ambiguity/invalidity classification (for testing valid rules).

    Returns
    -------
    dict
        Bridge result:
        {
          "compilation_id": from compilation,
          "rule_count": total rules evaluated,
          "rule_verdicts": [
            {
              "rule_id": ...,
              "rule_type": ...,
              "effect": ...,
              "ambiguity_codes": [...],  # empty if none
              "audit_trace": full audit trace artifact,
              "verdict": final verdict dict,
            },
            ...
          ],
          "summary": {
            "accept_count": int,
            "reject_count": int,
            "needs_review_count": int,
            "ambiguity_breakdown": {code: count, ...},
          },
          "bridge_version": "1.0.0",
          "evaluated_at": ISO-8601,
        }
    """
    rules = _normalize_compilation_rules(compilation)
    now = _now_iso()
    compilation_id = compilation.get("compilation_id") or _stable_bridge_id(
        "cmp",
        {
            "source_id": compilation.get("source_id", ""),
            "rule_ids": [rule.get("rule_id", "") for rule in rules],
            "rule_count": len(rules),
        },
    )

    rule_verdicts: list[dict[str, Any]] = []
    accept_count = 0
    reject_count = 0
    needs_review_count = 0
    ambiguity_breakdown: dict[str, int] = {}

    for index, rule in enumerate(rules):
        rule_id = rule.get("rule_id") or _stable_bridge_id(
            "rule",
            {
                "compilation_id": compilation_id,
                "index": index,
                "rule_type": rule.get("rule_type", "unknown"),
                "source_section": rule.get("source_section", ""),
            },
        )
        rule_type = rule.get("rule_type", "unknown")
        effect = rule.get("effect", "informational")
        audit_trace = None

        # Build DRK artifact from rule
        artifact = _build_rule_artifact(rule)

        # Classify ambiguity / validity
        ambiguity_codes: list[str] = []
        if not skip_ambiguity_checks:
            ambiguity_codes = _classify_rule_ambiguity(rule)
            for code in ambiguity_codes:
                ambiguity_breakdown[code] = ambiguity_breakdown.get(code, 0) + 1

        # Enforce citations
        citation_count = len(rule.get("citations", []))
        citation_flag = (
            enforce_citations and citation_count == 0 and "INV001" not in ambiguity_codes
        )

        # Determine effective effect for verdict disposition
        # Rules with INV* codes always get reject
        # Rules with AMB* codes get needs_review (unless also rejected)
        has_invalid = any(c.startswith("INV") for c in ambiguity_codes)
        has_ambiguous = any(c.startswith("AMB") for c in ambiguity_codes)

        # Construct policy_context with rule metadata
        # This lets policy_evaluation apply rule-type-specific policies
        _ctx: dict[str, Any] = dict(policy_context) if policy_context else {}
        _ctx.setdefault("rule_type", rule_type)
        _ctx.setdefault("effect", effect)

        # reviewed_artifact_ref: use rule's source provenance as artifact ref
        source_id = rule.get("provenance", {}).get("source_id", "")
        reviewed_artifact_ref = _stable_review_ref(source_id, rule_id)

        # Run the DRK pipeline on this rule artifact.
        # Skip DRK schema check (contract_evaluation) — the artifact is built
        # to drk_verdict schema spec but we intentionally bypass quality/contract
        # evaluation since the bridge's own _classify_rule_ambiguity() handles
        # validity and ambiguity classification.  The DRK pipeline is used here
        # for provenance synthesis and verdict emission only.
        try:
            pipeline = DRKPipeline(
                artifact=artifact,
                review_id=rule_id,
                emitted_at=now,
                policy_context=_ctx,
                reviewed_artifact_ref=reviewed_artifact_ref,
                require_policy_context=require_policy_context,
                require_evidence_refs=require_evidence_refs,
                skip_schema_check=True,  # bridge handles validity via _classify_rule_ambiguity
            )
            pipeline.run()
            # Build a minimal audit trace artifact from the pipeline trace
            ingress_entry = next(
                (t for t in pipeline.trace if t.get("stage") == "ingress_canonicalization"), None
            )
            digest = ingress_entry["fingerprint"] if ingress_entry else None
            verdict_entry = next(
                (t for t in pipeline.trace if t.get("stage") == "verdict_emission"), None
            )
            verdict = verdict_entry["verdict"] if verdict_entry else {
                "review_id": rule_id,
                "status": "accept",
                "reason_codes": ["UNK001"],
                "emitted_at": now,
            }
            audit_trace = {
                "review_id": rule_id,
                "digest": digest,
                "trace_entries": pipeline.trace,
                "verdict": verdict,
                "stages": [t["stage"] for t in pipeline.trace],
                "stage_count": len(pipeline.trace),
                "emitted_at": now,
            }
            verdict = audit_trace.get("verdict", {})
            verdict_status = verdict.get("status", "unknown")

        except Exception as exc:
            # Any unexpected exception: treat as reject with UNK001
            verdict_status = "reject"
            verdict = {
                "review_id": rule_id,
                "status": "reject",
                "reason_codes": ["UNK001"],
                "severity": "major",
                "category": "unknown",
                "remediation_hint": f"Unexpected bridge error: {exc}",
                "emitted_at": now,
            }
            if reviewed_artifact_ref:
                verdict["reviewed_artifact_ref"] = reviewed_artifact_ref
            audit_trace = _make_bridge_trace(
                rule_id=rule_id,
                status="reject",
                reason_codes=["UNK001"],
                emitted_at=now,
                reviewed_artifact_ref=reviewed_artifact_ref,
                detail=f"bridge_exception:{type(exc).__name__}",
            )

        # Override verdict based on ambiguity codes
        if has_invalid:
            verdict_status = "reject"
            # Inject INV* codes into verdict reason_codes
            codes = verdict.get("reason_codes", [])
            for code in ambiguity_codes:
                if code not in codes:
                    codes.append(code)
            verdict["reason_codes"] = codes
            verdict["category"] = "compiler_output_invalid"
            verdict["severity"] = "critical"
            if audit_trace is None:
                audit_trace = _make_bridge_trace(
                    rule_id=rule_id,
                    status="reject",
                    reason_codes=codes,
                    emitted_at=now,
                    reviewed_artifact_ref=reviewed_artifact_ref,
                    detail="bridge_invalid_override",
                )
            reject_count += 1
        elif has_ambiguous or citation_flag:
            if verdict_status == "accept":
                verdict_status = "needs_review"
            # Only count as needs_review when verdict is actually needs_review.
            # If DRK already returned "reject", keep that verdict and count it as reject.
            if verdict_status == "needs_review":
                needs_review_count += 1
            else:
                reject_count += 1
            codes = verdict.get("reason_codes", [])
            for code in ambiguity_codes:
                if code not in codes:
                    codes.append(code)
            if citation_flag and "AMB003" not in codes:
                codes.append("AMB003")
                ambiguity_breakdown["AMB003"] = ambiguity_breakdown.get("AMB003", 0) + 1
            verdict["reason_codes"] = codes
            if verdict.get("category") == "unknown":
                verdict["category"] = "compiler_output_ambiguous"
            if audit_trace is None and verdict_status == "needs_review":
                audit_trace = _make_bridge_trace(
                    rule_id=rule_id,
                    status="needs_review",
                    reason_codes=codes,
                    emitted_at=now,
                    reviewed_artifact_ref=reviewed_artifact_ref,
                    detail="bridge_ambiguity_override",
                )
        else:
            accept_count += 1

        verdict["status"] = verdict_status

        rule_verdicts.append({
            "rule_id":         rule_id,
            "rule_type":       rule_type,
            "effect":          effect,
            "ambiguity_codes": ambiguity_codes,
            "audit_trace":     audit_trace,
            "verdict":         verdict,
        })

    return {
        "compilation_id": compilation_id,
        "rule_count": len(rules),
        "rule_verdicts": rule_verdicts,
        "summary": {
            "accept_count":     accept_count,
            "reject_count":     reject_count,
            "needs_review_count": needs_review_count,
            "ambiguity_breakdown": ambiguity_breakdown,
        },
        "bridge_version": BRIDGE_VERSION,
        "evaluated_at":   now,
    }


# ---------------------------------------------------------------------------
# Summary helpers
# ---------------------------------------------------------------------------

def bridge_audit_summary(bridge_result: dict[str, Any]) -> str:
    """Format a bridge result as a human-readable audit summary string."""
    s = bridge_result["summary"]
    lines = [
        f"[B4 Bridge] compilation_id={bridge_result['compilation_id']}",
        f"[B4] rules: {bridge_result['rule_count']} total",
        f"[B4] verdicts: {s['accept_count']} accept, "
        f"{s['reject_count']} reject, {s['needs_review_count']} needs_review",
    ]
    if s["ambiguity_breakdown"]:
        lines.append(f"[B4] ambiguity breakdown: {s['ambiguity_breakdown']}")
    return "\n".join(lines)


def filter_rules_by_verdict(
    bridge_result: dict[str, Any],
    verdict_status: str,
) -> list[dict[str, Any]]:
    """Return rule_verdicts items matching the given verdict status."""
    return [
        item for item in bridge_result["rule_verdicts"]
        if item["verdict"]["status"] == verdict_status
    ]


# ---------------------------------------------------------------------------
# Dual-input support (P1): RuleIRDocument + legacy dicts
# ---------------------------------------------------------------------------

def _normalize_compilation_to_legacy(compilation: Any) -> dict[str, Any]:
    """
    Accept either a legacy compilation dict or a RuleIRDocument and return
    a legacy compilation dict suitable for evaluate_compiled_rules().

    This is the single normalization point that enables dual-input:
    - If compilation is a dict with "ir_source": "rule_ir", it was produced
      by compile_ir() and is already in legacy format.
    - If compilation is a RuleIRDocument, it is compiled via compile_ir().
    - Otherwise, it is a legacy compilation dict (from compile_source()).
    """
    # Check for RuleIRDocument instance
    try:
        from src.ir.schemas.rule_ir_schema import RuleIRDocument
        if isinstance(compilation, RuleIRDocument):
            from rule_compiler import compile_ir
            return compile_ir(compilation)
    except ImportError:
        pass

    # Already a dict (legacy or compile_ir output)
    if isinstance(compilation, dict):
        return compilation

    raise TypeError(
        f"Expected dict or RuleIRDocument, got {type(compilation).__name__}"
    )


def evaluate_rules_unified(
    compilation: Any,
    policy_context: dict[str, Any] | None = None,
    require_policy_context: bool = False,
    require_evidence_refs: bool = False,
    enforce_citations: bool = False,
    skip_ambiguity_checks: bool = False,
) -> dict[str, Any]:
    """
    Unified evaluation entry point that accepts both legacy compilation dicts
    and RuleIRDocument instances.

    This is the P1 dual-input path. Internally delegates to evaluate_compiled_rules()
    after normalizing the input.

    Parameters
    ----------
    compilation : dict or RuleIRDocument
        Either a legacy compilation result (from compile_source) or a
        RuleIRDocument (from the IR pipeline).
    policy_context : dict, optional
        Governance policy context passed to each DRK evaluation.
    require_policy_context : bool, default False
        Fail-safe: require explicit policy_context per evaluation.
    require_evidence_refs : bool, default False
        Fail-safe: require reviewed_artifact_ref per evaluation.
    enforce_citations : bool, default False
        If True, rules with 0 citations are downgraded to needs_review.
    skip_ambiguity_checks : bool, default False
        Skip ambiguity/invalidity classification (for testing valid rules).

    Returns
    -------
    dict
        Same bridge result format as evaluate_compiled_rules().
    """
    normalized = _normalize_compilation_to_legacy(compilation)
    return evaluate_compiled_rules(
        compilation=normalized,
        policy_context=policy_context,
        require_policy_context=require_policy_context,
        require_evidence_refs=require_evidence_refs,
        enforce_citations=enforce_citations,
        skip_ambiguity_checks=skip_ambiguity_checks,
    )
