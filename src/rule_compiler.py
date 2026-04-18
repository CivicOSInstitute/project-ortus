"""
B2 — Rule Extraction and Codification Engine.

Transforms normalized legal/policy source sections into executable rule artifacts.
Each rule carries provenance links back to the source clause(s) that produced it,
enabling full audit trails from generated rule back to the legal text.

Inputs:
  - Normalized source dicts (from legal_policy_normalizer.normalize_source)
  - Optional rule metadata / override parameters

Outputs:
  - Rule artifact dicts conforming to rule_artifact.schema.json
  - Per-rule provenance chains linking to source section IDs

Provenance model:
  Each rule carries a `provenance` block:
    source_id       → the document's source_id
    section_ids     → which sections contributed to this rule
    raw_digest      → SHA-256 of the original raw text (from normalizer)
    normalizer_version
    rule_version    → version of this compiler that produced the rule

Rule determinism:
  normalize_source output is a pure function of raw_text + metadata.
  rule_compiler output is a pure function of (normalized_source, config).
  Equivalent inputs → identical rule artifacts with identical provenance digests.

Run tests:
  pytest tests/test_rule_compiler.py -v

Verify preflight:
  python3 automation/nsf_preflight.py
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class CompilationError(ValueError):
    """Raised when a source document cannot be compiled to rules."""

    def __init__(self, msg: str, section_id: str | None = None, field: str | None = None):
        self.section_id = section_id
        self.field = field
        super().__init__(msg)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_VERSION = "1.0.0"

# Rule type taxonomy — maps tag patterns to canonical rule types.
# A section's inferred tags (from normalizer) drive which rule type is used.
_TAG_TO_RULE_TYPE: dict[str, list[str]] = {
    "data_retention":  ["retention_rule", "disposal_rule"],
    "security":        ["access_control_rule", "encryption_rule"],
    "pii":             ["pii_handling_rule", "consent_rule"],
    "reporting":       ["reporting_rule", "disclosure_rule"],
    "breach":          ["breach_response_rule", "incident_rule"],
    "consent":         ["consent_rule"],
    "jurisdiction":    ["jurisdiction_rule"],
    "definitions":     ["definition_rule"],
}

# Default rule type when no tag matches.
_DEFAULT_RULE_TYPE = "general_compliance_rule"

# Rule effect taxonomy.
RULE_EFFECTS = {"mandatory", "prohibited", "conditional", "informational"}

# Condition operators for conditional rules.
CONDITION_OPERATORS = {
    "eq", "neq", "gt", "gte", "lt", "lte",
    "in", "not_in", "contains", "matches_regex",
}

# ---------------------------------------------------------------------------
# Provenance helpers
# ---------------------------------------------------------------------------


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(data: Any) -> str:
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def _section_fingerprint(section: dict[str, Any], source_raw_digest: str) -> str:
    """Stable fingerprint of a section for provenance chaining.

    Tags are sorted before hashing so fingerprint is order-independent.
    """
    return _digest({
        "section_id": section.get("section_id", ""),
        "heading":     section.get("heading", ""),
        "text":        section.get("text", ""),
        "tags":        sorted(section.get("tags", [])),
        "raw_digest":  source_raw_digest,
    })


# ---------------------------------------------------------------------------
# ID helpers
# ---------------------------------------------------------------------------


def _sanitize_id_segment(s: str) -> str:
    """Replace characters outside [a-zA-Z0-9_.-] with underscores.

    Ensures that any segment used in a rule_id conforms to the schema
    pattern ^[a-zA-Z0-9_.-]{8,128}$.
    """
    return re.sub(r"[^a-zA-Z0-9_.\-]", "_", s)


# ---------------------------------------------------------------------------
# Rule type detection
# ---------------------------------------------------------------------------


def detect_rule_types(tags: list[str]) -> list[str]:
    """
    Map section tags to one or more canonical rule types.

    Returns a list of rule type strings. Empty tags → default rule type.
    """
    if not tags:
        return [_DEFAULT_RULE_TYPE]
    rule_types: list[str] = []
    for tag in tags:
        if tag in _TAG_TO_RULE_TYPE:
            rule_types.extend(_TAG_TO_RULE_TYPE[tag])
    return rule_types if rule_types else [_DEFAULT_RULE_TYPE]


# ---------------------------------------------------------------------------
# Condition extraction (MVP)
# ---------------------------------------------------------------------------


# Patterns for extracting conditional rule logic from natural language.
# Each entry: (regex, operator, field_extractor)
_CONDITION_PATTERNS = [
    # "shall retain for a minimum of N days" → threshold condition on retention_days
    (re.compile(r"minimum of\s+(\d+)\s+days?", re.IGNORECASE), "gte", "retention_days"),
    (re.compile(r"for\s+at\s+least\s+(\d+)\s+days?", re.IGNORECASE), "gte", "retention_days"),
    # "maximum of N days" → lte condition
    (re.compile(r"maximum of\s+(\d+)\s+days?", re.IGNORECASE), "lte", "retention_days"),
    (re.compile(r"no\s+more\s+than\s+(\d+)\s+days?", re.IGNORECASE), "lte", "retention_days"),
    # "must retain for N days" → eq condition
    (re.compile(r"retain\s+for\s+(\d+)\s+days?", re.IGNORECASE), "eq", "retention_days"),
    # "older than N days" → gt on age
    (re.compile(r"older than\s+(\d+)\s+days?", re.IGNORECASE), "gt", "artifact_age_days"),
    # "within N days" → lte on age
    (re.compile(r"within\s+(\d+)\s+days", re.IGNORECASE), "lte", "artifact_age_days"),
    # "upon expiration" → no threshold, just a trigger
    (re.compile(r"upon expiration of (?:the )?retention period", re.IGNORECASE), None, None),
    # "in the event of a breach" → conditional trigger
    (re.compile(r"in the event of (?:a |an )?breach", re.IGNORECASE), None, None),
    # "if the user is located in" → conditional jurisdiction
    (re.compile(r"if the user is located in\s+([A-Z]{2})", re.IGNORECASE), "eq", "user_region"),
    # "requires consent" → conditional consent
    (re.compile(r"requires (?:prior |explicit )?consent", re.IGNORECASE), "eq", "consent_required"),
    # "encrypted using" → mandatory encryption
    (re.compile(r"must be encrypted", re.IGNORECASE), None, None),
    (re.compile(r"shall be encrypted", re.IGNORECASE), None, None),
    # "shall not" / "must not" → prohibited
    # Word boundary on "not" prevents false matches on "shall notify", "must notify", etc.
    (re.compile(r"shall\s+not\b", re.IGNORECASE), None, None),
    (re.compile(r"must\s+not\b", re.IGNORECASE), None, None),
    # "shall" → mandatory (default obligation)
    (re.compile(r"\bshall\b", re.IGNORECASE), None, None),
    (re.compile(r"\bmust\b", re.IGNORECASE), None, None),
]


def extract_conditions(text: str) -> list[dict[str, Any]]:
    """
    Extract conditional rule logic from section text.

    Returns a list of condition dicts with keys:
      field      — the subject field (e.g., "retention_days")
      operator   — comparison operator (e.g., "gte")
      value      — the threshold value (may be int or str)
      raw_match  — the text that triggered this condition
    """
    conditions: list[dict[str, Any]] = []
    # Dedup by (field, operator) pair so that distinct operators on the same field
    # (e.g. gte+lte on retention_days) are both captured, while exact duplicates
    # (same field AND same operator) are suppressed.
    seen_keys: set[tuple] = set()

    for pat, op, field in _CONDITION_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        raw_match = m.group(0)
        if op is None:
            # Boolean/trigger condition — no operator/value
            conditions.append({
                "type":      "trigger",
                "trigger":   raw_match,
                "raw_match": raw_match,
            })
            continue
        if field is None:
            continue
        key = (field, op)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        value_str = m.group(1) if m.lastindex else m.group(0)
        try:
            value: Any = int(value_str)
        except ValueError:
            value = value_str
        conditions.append({
            "field":     field,
            "operator":  op,
            "value":    value,
            "raw_match": raw_match,
        })

    return conditions


def detect_effect(text: str) -> str:
    """Detect the effect type (mandatory/prohibited/conditional/informational).

    Priority order (highest wins):
      1. prohibited  — explicit negation ("shall not", "must not", "prohibited")
      2. mandatory   — positive obligation ("shall", "must") — checked before
                       conditional so that "upon/in the event of ... must ..." is
                       correctly classified as mandatory, not conditional.
      3. conditional — qualifying clause without a positive obligation keyword
                       ("if", "when", "upon", "in the event of" alone).
      4. informational — permissive/advisory language ("should", "may").
      5. informational — default fallback.

    Note: word boundary on "not" prevents false matches against words that start
    with "not" (e.g. "must notify", "must note", "shall notion").
    """
    text_lower = text.lower()
    if re.search(r"shall\s+not\b|must\s+not\b|prohibited", text_lower):
        return "prohibited"
    if re.search(r"\bshall\b|\bmust\b", text_lower):
        return "mandatory"
    if re.search(r"if\s+|when\s+|upon\s+|in\s+the\s+event\s+of", text_lower):
        return "conditional"
    if re.search(r"should|may|recommended|guidance", text_lower):
        return "informational"
    return "informational"


# ---------------------------------------------------------------------------
# Citation extraction from rule text
# ---------------------------------------------------------------------------


def extract_citations_from_text(text: str) -> list[str]:
    """Extract citation references from rule body text."""
    citations: list[str] = []
    seen: set[str] = set()
    patterns = [
        re.compile(r'\b(\d+\s+U\.?S\.?C\.?\s+[\w\d]+)', re.UNICODE),
        re.compile(r'(\d+\s+C\.?F\.?R\.?\s+[\w.\d]+)', re.UNICODE),
        re.compile(r'\b(GDPR\s+Art\.\s+\d+(?:\(\w+\))?)', re.IGNORECASE),
        re.compile(r'(\u00a7\s*[\d.]+)', re.UNICODE),
    ]
    for pat in patterns:
        for m in pat.finditer(text):
            ref = m.group(0).strip()
            if ref and ref not in seen:
                seen.add(ref)
                citations.append(ref)
    return citations


# ---------------------------------------------------------------------------
# Rule extraction from sections
# ---------------------------------------------------------------------------


def extract_rules_from_section(
    section: dict[str, Any],
    source_id: str,
    source_raw_digest: str,
    normalizer_version: str,
    rule_compiler_version: str = _VERSION,
    compiled_at: str | None = None,
) -> list[dict[str, Any]]:
    """
    Compile one or more rule artifacts from a single normalized section.

    A section may produce multiple rule artifacts if it has multiple tags
    that map to different rule types.

    Returns a list of rule dicts (one per detected rule type).
    """
    section_id = section.get("section_id", "")
    heading    = section.get("heading", "")
    text       = section.get("text", "")
    tags       = section.get("tags", [])
    citations  = section.get("citations", [])

    rule_types = detect_rule_types(tags)
    effect     = detect_effect(text)
    conditions = extract_conditions(text)
    text_citations = extract_citations_from_text(text)

    # Merge section citations with inline-extracted citations
    all_citations: set[str] = set()
    for c in citations:
        if isinstance(c, dict):
            all_citations.add(c.get("reference", ""))
        else:
            all_citations.add(str(c))
    for ref in text_citations:
        all_citations.add(ref)
    all_citations.discard("")

    _compiled_at = compiled_at or datetime.now(timezone.utc).isoformat()
    _fingerprint  = _section_fingerprint(section, source_raw_digest)

    rules: list[dict[str, Any]] = []
    for rule_type in rule_types:
        provenance = {
            "source_id":          source_id,
            "section_ids":        [section_id],
            "raw_digest":         source_raw_digest,
            "normalizer_version": normalizer_version,
            "rule_compiler_version": rule_compiler_version,
            "compiled_at":        _compiled_at,
            "section_fingerprint": _fingerprint,
        }

        rule = {
            "rule_id": (
                f"{_sanitize_id_segment(source_id)}"
                f".{_sanitize_id_segment(section_id)}"
                f".{rule_type}"
            ),
            "rule_type":        rule_type,
            "effect":           effect,
            "source_section":    section_id,
            "heading":          heading,
            "statement":        text[:500].strip(),  # truncate very long statements
            "conditions":        [c for c in conditions if c.get("field")],  # omit pure triggers
            "triggers":         [c for c in conditions if c.get("type") == "trigger"],
            "citations":        sorted(all_citations),
            "tags":             tags,
            "provenance":       provenance,
            "version":          "1.0.0",
            "status":           "active",
        }

        rules.append(rule)

    return rules


# ---------------------------------------------------------------------------
# Main compiler entry point
# ---------------------------------------------------------------------------


def compile_source(
    normalized_source: dict[str, Any],
    rule_compiler_version: str = _VERSION,
    skip_empty_sections: bool = True,
) -> dict[str, Any]:
    """
    Compile all rule artifacts from a normalized legal/policy source.

    Parameters
    ----------
    normalized_source : dict
        Output of normalize_source() — a legal_policy_source contract dict.
    rule_compiler_version : str
        Version string for this compiler (embedded in provenance).
    skip_empty_sections : bool
        If True, skip sections with no body text (empty or whitespace-only).

    Returns
    -------
    dict
        Rule compilation result dict:
        {
          "source_id": ...,
          "compilation_id": ...,
          "compiled_at": ...,
          "rule_compiler_version": ...,
          "rules": [rule, ...],
          "rule_count": int,
          "provenance": { source_id, raw_digest, normalizer_version, rule_compiler_version },
          "source_summary": { section_count, tag_counts },
        }

    Raises
    ------
    CompilationError
        When required fields are missing from the normalized source.
    """
    # Validate required fields from normalized source contract
    required = ["source_id", "source_title", "sections", "raw_digest", "normalizer_version"]
    for field in required:
        if field not in normalized_source:
            raise CompilationError(f"Missing required field: {field}", field=field)

    source_id   = normalized_source["source_id"]
    raw_digest  = normalized_source["raw_digest"]
    norm_ver    = normalized_source["normalizer_version"]
    sections    = normalized_source["sections"]

    # Single timestamp for the entire compilation — ensures all per-rule
    # provenance compiled_at values match the result compiled_at field.
    compiled_at = datetime.now(timezone.utc).isoformat()

    all_rules: list[dict[str, Any]] = []
    tag_counts: dict[str, int] = {}

    for sec in sections:
        text = sec.get("text", "").strip()
        if skip_empty_sections and not text:
            continue

        rules = extract_rules_from_section(
            section=sec,
            source_id=source_id,
            source_raw_digest=raw_digest,
            normalizer_version=norm_ver,
            rule_compiler_version=rule_compiler_version,
            compiled_at=compiled_at,
        )
        for rule in rules:
            for tag in rule.get("tags", []):
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        all_rules.extend(rules)

    compilation_fingerprint = {
        "source_id": source_id,
        "compiled_at": compiled_at,
        "rule_count": len(all_rules),
    }
    compilation_id = f"cmp_{_digest(compilation_fingerprint)[:16]}"

    result: dict[str, Any] = {
        "source_id":                source_id,
        "source_title":             normalized_source.get("source_title", ""),
        "compilation_id":           compilation_id,
        "compiled_at":              compiled_at,
        "rule_compiler_version":    rule_compiler_version,
        "rules":                   all_rules,
        "rule_count":              len(all_rules),
        "provenance": {
            "source_id":               source_id,
            "raw_digest":              raw_digest,
            "normalizer_version":      norm_ver,
            "rule_compiler_version":   rule_compiler_version,
        },
        "source_summary": {
            "section_count": len(sections),
            "tag_counts":    tag_counts,
            "compiled_section_count": sum(1 for s in sections if s.get("text", "").strip()),
        },
    }

    return result


def get_rule_provenance(rule: dict[str, Any]) -> dict[str, str]:
    """
    Extract a human-readable provenance summary from a rule artifact.

    Returns provenance link metadata suitable for display or audit.
    """
    prov = rule.get("provenance", {})
    return {
        "source_id":         prov.get("source_id", ""),
        "section_ids":       prov.get("section_ids", []),
        "raw_digest":        prov.get("raw_digest", ""),
        "compiled_at":       prov.get("compiled_at", ""),
        "section_fingerprint": prov.get("section_fingerprint", ""),
    }


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Compile rules from a normalized legal/policy source")
    parser.add_argument("--source", required=True, help="Path to normalized source JSON")
    parser.add_argument("--out", dest="output_path", help="Output path (default: stdout)")
    parser.add_argument("--version", default=_VERSION, help="Rule compiler version")
    args = parser.parse_args()

    with open(args.source) as f:
        normalized = json.load(f)

    result = compile_source(
        normalized_source=normalized,
        rule_compiler_version=args.version,
    )

    output = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output_path:
        Path(args.output_path).write_text(output, encoding="utf-8")
        print(f"[rule_compiler] Wrote: {args.output_path}")
    else:
        print(output)

    return 0


if __name__ == "__main__":
    sys.exit(main())


# ---------------------------------------------------------------------------
# IR compilation path (P1)
# ---------------------------------------------------------------------------

def compile_ir(
    rule_ir_document: "RuleIRDocument",
    rule_compiler_version: str = _VERSION,
) -> dict[str, Any]:
    """
    Compile a Rule IR document into the legacy compilation result format.

    This is the P1 integration path: RuleIRDocument (from the IR pipeline)
    is converted into the same dict structure that compile_source() produces,
    enabling seamless handoff to compiler_to_drk_bridge.evaluate_compiled_rules().

    The existing compile_source() API is completely unchanged.

    Parameters
    ----------
    rule_ir_document : RuleIRDocument
        A compiled Rule IR document from the IR transformation pipeline.
    rule_compiler_version : str
        Version string for provenance.

    Returns
    -------
    dict
        Compilation result in the same shape as compile_source():
        {
          "source_id": ...,
          "compilation_id": ...,
          "compiled_at": ...,
          "rule_compiler_version": ...,
          "rules": [rule_dict, ...],
          "rule_count": int,
          "provenance": {...},
          "source_summary": {...},
          "ir_source": "rule_ir",   # flag: indicates IR origin
        }

    Notes
    -----
    - Rule IR conditions are mapped to legacy condition format.
    - Verdict logic is preserved as rule metadata.
    - Element provenance is carried through to section_ids.
    - Deterministic: same RuleIRDocument always produces same output.
    """
    from src.ir.schemas.rule_ir_schema import RuleIRDocument as _RuleIRDoc

    if not isinstance(rule_ir_document, _RuleIRDoc):
        raise CompilationError("compile_ir requires a RuleIRDocument instance")

    compiled_at = rule_ir_document.compilation_source.compiled_at
    source_id = rule_ir_document.compilation_source.source_legal_ir_id

    all_rules: list[dict[str, Any]] = []
    tag_counts: dict[str, int] = {}
    section_ids: set[str] = set()

    for rule in rule_ir_document.rules:
        # Map Rule IR conditions to legacy format
        conditions = []
        for cond in rule.evaluation.conditions:
            conditions.append({
                "field": cond.field,
                "operator": cond.operator,
                "value": cond.value,
                "source_element": cond.source_element,
                "confidence": cond.confidence,
            })

        # Collect section IDs
        for sid in rule.source_provision_ids:
            section_ids.add(sid)

        # Build tags from rule type
        tags = [rule.rule_type]

        # Build provenance from Rule IR
        provenance = {
            "source_id": source_id,
            "section_ids": rule.source_provision_ids,
            "raw_digest": rule_ir_document.legal_ir_hash,
            "normalizer_version": "ir_pipeline",
            "rule_compiler_version": rule_compiler_version,
            "compiled_at": compiled_at,
            "section_fingerprint": hashlib.sha256(
                _canonical_json(rule.source_element_ids).encode("utf-8")
            ).hexdigest(),
            "ir_document_id": rule_ir_document.document_id,
            "ir_trace_id": rule_ir_document.compilation_source.transformation_pass,
        }

        # Determine effect from verdict logic
        effect = "mandatory"
        if rule.verdict_logic.on_all_met.verdict == "reject":
            effect = "prohibited"

        # Build legacy rule dict
        rule_dict = {
            "rule_id": rule.rule_id,
            "rule_type": rule.rule_type,
            "effect": effect,
            "source_section": ",".join(rule.source_provision_ids),
            "heading": rule.description,
            "statement": rule.description,
            "conditions": conditions,
            "triggers": [],
            "citations": [],
            "tags": tags,
            "provenance": provenance,
            "version": rule_ir_document.ir_version,
            "status": "active",
            # Extended fields from IR (not in legacy but additive)
            "verdict_logic": {
                "on_all_met": {
                    "verdict": rule.verdict_logic.on_all_met.verdict,
                    "reason_code": rule.verdict_logic.on_all_met.reason_code,
                },
                "on_any_failed": {
                    "verdict": rule.verdict_logic.on_any_failed.verdict,
                    "reason_code": rule.verdict_logic.on_any_failed.reason_code,
                },
                "on_ambiguous": {
                    "verdict": rule.verdict_logic.on_ambiguous.verdict,
                    "reason_code": rule.verdict_logic.on_ambiguous.reason_code,
                },
            },
            "source_element_ids": rule.source_element_ids,
            "priority": rule.priority,
        }

        # Include metadata if present
        if hasattr(rule, 'metadata') and rule.metadata:
            rule_dict["ir_metadata"] = rule.metadata

        for tag in tags:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

        all_rules.append(rule_dict)

    # Build compilation fingerprint (deterministic)
    compilation_fingerprint = {
        "source_id": source_id,
        "compiled_at": compiled_at,
        "rule_count": len(all_rules),
        "ir_document_id": rule_ir_document.document_id,
    }
    compilation_id = f"cmp_{_digest(compilation_fingerprint)[:16]}"

    result: dict[str, Any] = {
        "source_id": source_id,
        "source_title": f"IR Compilation: {rule_ir_document.document_id}",
        "compilation_id": compilation_id,
        "compiled_at": compiled_at,
        "rule_compiler_version": rule_compiler_version,
        "rules": all_rules,
        "rule_count": len(all_rules),
        "provenance": {
            "source_id": source_id,
            "raw_digest": rule_ir_document.legal_ir_hash,
            "normalizer_version": "ir_pipeline",
            "rule_compiler_version": rule_compiler_version,
        },
        "source_summary": {
            "section_count": len(section_ids),
            "tag_counts": tag_counts,
            "compiled_section_count": len(section_ids),
        },
        "ir_source": "rule_ir",
    }

    return result
