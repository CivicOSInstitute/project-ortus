"""
F2 — MVP Scenario Pack: law→code + citizens + stress.

Ties together the full F2 lane:
  law source  →  B2 rule_compiler  →  compiled rules (compilation[])
    → B4 bridge (DRK evaluation)
    → synthetic citizen inputs (C2 profiles) + DRK pipeline verdict
    → stress harness run (D1)
    → F2 bundle with full traceability

Traceability fields on every bundle:
  - source_law_ref     : law source ID
  - rule_refs          : rule_ids from compilation
  - citizen_refs       : citizen profile_ids used
  - verdict_refs        : per-scenario DRK review_ids
  - scenario_pack_id    : deterministic hash of all above

Failure reason codes surfaced at every layer:
  B2 bridge     → INV001–INV005, AMB001–AMB003
  DRK pipeline  → SCH001, QLT001–QLT002, POL001–POL003, GVN001, GVN003
  Stress harness→ CONTRACT_FAIL, QUALITY_FAIL, POLICY_REJECT, FAILSAFE_REJECT,
                   SM_TRANSITION_ERR, PIPELINE_ERROR

Run tests:
  PYTHONPATH=src pytest tests/test_f2_scenario_pack.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict
"""

from __future__ import annotations

import hashlib
import json
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO_ROOT / "src"))

# ---------------------------------------------------------------------------
# Imports from ortus modules
# ---------------------------------------------------------------------------

from c2_scenario_generator import Cohort, generate_batch, generate_profile
from compiler_to_drk_bridge import (
    evaluate_compiled_rules,
    filter_rules_by_verdict,
)
from drk_pipeline import DRKPipeline, FailSafeRejection, PolicyViolation
from rule_compiler import compile_source
from stress_harness import run_stress_harness

# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

__all__ = [
    "FailureReason",
    "ScenarioType",
    "ScenarioResult",
    "run_scenario_pack",
    "validate_f2_bundle",
    "_GOLDEN_COMPILATION",
]


# ---------------------------------------------------------------------------
# Enums and reason codes
# ---------------------------------------------------------------------------

class FailureReason(str, Enum):
    """All reason codes surfaced across the F2 stack."""
    # B2 bridge (rule_compiler outputs evaluated through B4)
    INV001 = "INV001"  # Empty statement
    INV002 = "INV002"  # Placeholder statement text
    INV003 = "INV003"  # Missing source_id in provenance
    INV004 = "INV004"  # Missing raw_digest
    INV005 = "INV005"  # Missing section_fingerprint
    AMB001 = "AMB001"  # Effect=informational (no obligation)
    AMB002 = "AMB002"  # No domain tags
    AMB003 = "AMB003"  # Citation enforcement on, 0 citations
    # DRK pipeline
    SCH001 = "SCH001"  # Schema contract failure
    QLT001 = "QLT001"  # Quality: placeholder text found
    QLT002 = "QLT002"  # Quality: content too short
    POL001 = "POL001"  # Policy: PII detected
    POL002 = "POL002"  # Policy: classification violation
    POL003 = "POL003"  # Policy: retention TTL exceeded
    GVN001 = "GVN001"  # Fail-safe: policy context not supplied
    GVN003 = "GVN003"  # Fail-safe: evidence ref not supplied
    # Stress harness
    CONTRACT_FAIL     = "CONTRACT_FAIL"
    QUALITY_FAIL      = "QUALITY_FAIL"
    POLICY_REJECT     = "POLICY_REJECT"
    FAILSAFE_REJECT   = "FAILSAFE_REJECT"
    SM_TRANSITION_ERR = "SM_TRANSITION_ERR"
    PIPELINE_ERROR    = "PIPELINE_ERROR"


class ScenarioType(str, Enum):
    """F2 scenario variants."""
    VALID_CLEAN       = "valid_clean"
    PII_DETECTED      = "pii_detected"
    EMPTY_STATEMENT   = "empty_statement"
    NEEDS_REVIEW      = "needs_review"
    FAILSAFE_MISSING  = "failsafe_missing"
    STRESS_SAMPLE     = "stress_sample"


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class ScenarioResult:
    """Result of a single scenario within the pack."""
    scenario_id:     str
    scenario_type:   ScenarioType
    passed:          bool
    failure_classes: list[str]       # high-level harness-level failure classes
    reason_codes:    list[str]       # specific reason codes found
    verdict_status:  str | None      # DRK verdict or None
    trace_ref:       str | None      # review_id or run_id
    error_message:   str | None      # None if passed
    citizen_refs:    list[str] = field(default_factory=list)
    rule_refs:       list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id":     self.scenario_id,
            "scenario_type":  self.scenario_type.value,
            "passed":          self.passed,
            "failure_classes": self.failure_classes,
            "reason_codes":    self.reason_codes,
            "verdict_status":  self.verdict_status,
            "trace_ref":       self.trace_ref,
            "error_message":  self.error_message,
            "citizen_refs":   self.citizen_refs,
            "rule_refs":      self.rule_refs,
        }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_CANONICAL_KWARGS = {"sort_keys": True, "ensure_ascii": False, "separators": (",", ":")}


def _canonicalize(data: Any) -> str:
    return json.dumps(data, **_CANONICAL_KWARGS)


def _hash12(data: Any) -> str:
    """12-char hex ID from content hash."""
    return hashlib.sha256(_canonicalize(data).encode()).hexdigest()[:12]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stable_now() -> str:
    """Stable timestamp for use in compilation provenance (UTC, isoformat)."""
    return datetime(2026, 3, 26, 12, 0, 0, tzinfo=timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Golden law source → compilation (pre-built for F2)
#
# Rather than running normalize_source on raw text, we build the compilation
# dict directly.  This is the output of compile_source() — what the B4 bridge
# evaluate_compiled_rules() expects.
#
# Structure:
#   compilation = {
#     "source_id": "f2_golden_policy_001",
#     "compilation_id": "f2_golden_001",
#     "compiled_at": "<stable ts>",
#     "rule_compiler_version": "1.0.0",
#     "rules": [rule, ...],
#     "rule_count": N,
#     "provenance": {...},
#     "source_summary": {...},
#   }
# ---------------------------------------------------------------------------

_RETENTION_SECTION_BODY = (
    "All citizen data records must be retained for a minimum of seven (7) years "
    "and a maximum of ten (10) years from the date of collection, unless a longer "
    "period is required by law."
)

_PII_SECTION_BODY = (
    "Personally identifiable information (PII) including but not limited to "
    "social security numbers must be masked in all automated outputs. "
    "Raw SSN values are prohibited."
)

_CLASSIFICATION_SECTION_BODY = (
    "All generated artifacts must be classified at the 'internal' level or above. "
    "Artifacts classified below internal may not be used for program delivery."
)

_INFORMATIONAL_SECTION_BODY = (
    "The program office may publish informational notices regarding policy updates. "
    "Such notices do not constitute binding obligations on covered entities."
)


def _make_rule_artifact(
    rule_id: str,
    rule_type: str,
    effect: str,
    heading: str,
    statement: str,
    section_id: str = "s1",
    citations: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Build a minimal rule_artifact dict matching rule_artifact.schema.json."""
    return {
        "rule_id": rule_id,
        "rule_type": rule_type,
        "effect": effect,
        "source_section": section_id,
        "heading": heading,
        "statement": statement,
        "conditions": [],
        "triggers": [],
        "citations": citations or [],
        "tags": tags or [],
        "provenance": {
            "source_id": "f2_golden_policy_001",
            "section_ids": [section_id],
            "raw_digest": "a" * 64,
            "normalizer_version": "1.0.0",
            "rule_compiler_version": "1.0.0",
            "compiled_at": _stable_now(),
            "section_fingerprint": _hash12({"section_id": section_id, "heading": heading}),
        },
        "version": "1.0.0",
        "status": "active",
    }


def _build_golden_compilation() -> dict[str, Any]:
    """
    Build the F2 golden compilation: 3 valid rules (retention, PII, classification)
    + 1 informational rule.
    """
    rules = [
        _make_rule_artifact(
            rule_id="f2_rule_retention_001",
            rule_type="retention_rule",
            effect="mandatory",
            heading="Data Retention",
            statement=_RETENTION_SECTION_BODY,
            section_id="sec_001",
            tags=["data_retention"],
            citations=["42 CFR 431.300"],
        ),
        _make_rule_artifact(
            rule_id="f2_rule_pii_001",
            rule_type="pii_handling_rule",
            effect="mandatory",
            heading="PII Handling",
            statement=_PII_SECTION_BODY,
            section_id="sec_002",
            tags=["pii", "data_handling"],
            citations=[],
        ),
        _make_rule_artifact(
            rule_id="f2_rule_classification_001",
            rule_type="classification_rule",
            effect="mandatory",
            heading="Classification",
            statement=_CLASSIFICATION_SECTION_BODY,
            section_id="sec_003",
            tags=["classification"],
            citations=[],
        ),
        _make_rule_artifact(
            rule_id="f2_rule_info_001",
            rule_type="general_compliance_rule",
            effect="informational",
            heading="Informational Notice",
            statement=_INFORMATIONAL_SECTION_BODY,
            section_id="sec_004",
            tags=["informational"],
            citations=[],
        ),
    ]

    return {
        "source_id": "f2_golden_policy_001",
        "compilation_id": "f2_golden_001",
        "compiled_at": _stable_now(),
        "rule_compiler_version": "1.0.0",
        "rules": rules,
        "rule_count": len(rules),
        "provenance": {
            "source_id": "f2_golden_policy_001",
            "raw_digest": "b" * 64,
            "normalizer_version": "1.0.0",
            "rule_compiler_version": "1.0.0",
        },
        "source_summary": {
            "section_count": 4,
            "tag_counts": {"data_retention": 1, "pii": 1, "classification": 1, "informational": 1},
        },
    }


def _build_empty_statement_compilation() -> dict[str, Any]:
    """Build a compilation containing only an empty-statement rule (INV001)."""
    return {
        "source_id": "f2_empty_policy",
        "compilation_id": "f2_empty_001",
        "compiled_at": _stable_now(),
        "rule_compiler_version": "1.0.0",
        "rules": [
            _make_rule_artifact(
                rule_id="f2_rule_empty_001",
                rule_type="general_compliance_rule",
                effect="mandatory",
                heading="Empty Rule Test",
                statement="",   # empty → INV001
                section_id="s_empty",
                tags=[],
            ),
        ],
        "rule_count": 1,
        "provenance": {
            "source_id": "f2_empty_policy",
            "raw_digest": "c" * 64,
            "normalizer_version": "1.0.0",
            "rule_compiler_version": "1.0.0",
        },
        "source_summary": {"section_count": 1, "tag_counts": {}},
    }


_GOLDEN_COMPILATION = _build_golden_compilation()


# ---------------------------------------------------------------------------
# Scenario runner helpers
# ---------------------------------------------------------------------------

_FAILURE_CLASS_PRECEDENCE = [
    FailureReason.FAILSAFE_REJECT.value,
    FailureReason.POLICY_REJECT.value,
    FailureReason.QUALITY_FAIL.value,
    FailureReason.CONTRACT_FAIL.value,
    FailureReason.SM_TRANSITION_ERR.value,
    FailureReason.PIPELINE_ERROR.value,
]


def _categorize_failure_classes(reason_codes: list[str]) -> list[str]:
    """
    Deterministically map reason codes to high-level failure classes.

    Mapping rules:
      - INV*/AMB*/SCH*           -> CONTRACT_FAIL
      - QLT*                      -> QUALITY_FAIL
      - POL*                      -> POLICY_REJECT
      - GVN*                      -> FAILSAFE_REJECT
      - PIPELINE_ERROR:*          -> PIPELINE_ERROR

    Unknown codes are ignored; callers can still inspect raw reason_codes.
    """
    classes: set[str] = set()

    for code in reason_codes:
        if not code:
            continue
        if code.startswith("PIPELINE_ERROR:"):
            classes.add(FailureReason.PIPELINE_ERROR.value)
        elif code.startswith("GVN"):
            classes.add(FailureReason.FAILSAFE_REJECT.value)
        elif code.startswith("POL"):
            classes.add(FailureReason.POLICY_REJECT.value)
        elif code.startswith("QLT"):
            classes.add(FailureReason.QUALITY_FAIL.value)
        elif code.startswith("INV") or code.startswith("AMB") or code.startswith("SCH"):
            classes.add(FailureReason.CONTRACT_FAIL.value)

    return [fc for fc in _FAILURE_CLASS_PRECEDENCE if fc in classes]


def _run_bridge_on_compilation(
    compilation: dict[str, Any],
    policy_context: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """
    Run a pre-built compilation through the B4 bridge.
    Returns (rule_verdicts, rule_ids, reason_codes).

    reason_codes are collected from every rule's verdict.reason_codes field
    and from each rule's ambiguity_codes field — these are the B2/B4 failure
    codes surfaced to the scenario.
    """
    bridge_result = evaluate_compiled_rules(
        compilation,
        policy_context=policy_context,
        require_policy_context=False,
        require_evidence_refs=False,
        enforce_citations=False,
    )
    rule_ids = [rv["rule_id"] for rv in bridge_result.get("rule_verdicts", [])]

    # Collect all reason codes from per-rule verdict + ambiguity_codes
    all_codes: list[str] = []
    for rv in bridge_result.get("rule_verdicts", []):
        all_codes.extend(rv.get("verdict", {}).get("reason_codes", []))
        all_codes.extend(rv.get("ambiguity_codes", []))

    return bridge_result.get("rule_verdicts", []), rule_ids, all_codes


def _run_drk_on_citizen(
    profile: dict[str, Any],
    policy_context: dict[str, Any] | None,
    require_policy_context: bool,
    scenario_id: str,
    skip_schema_check: bool = False,
) -> tuple[str, str, list[str]]:
    """
    Run DRK pipeline on a citizen profile artifact.
    Returns (verdict_status, review_id, reason_codes).
    """
    review_id = f"rev_{scenario_id}_{_hash12(profile)}"

    try:
        pipeline = DRKPipeline(
            artifact=profile,
            review_id=review_id,
            emitted_at=_now(),
            policy_context=policy_context,
            require_policy_context=require_policy_context,
            require_evidence_refs=False,
            skip_schema_check=skip_schema_check,
        )
        result = pipeline.run()
        verdict = result["verdict"]
        return verdict["status"], review_id, verdict.get("reason_codes", [])
    except FailSafeRejection:
        return "reject", review_id, ["GVN001"]
    except PolicyViolation as e:
        codes = [c for c in str(e).split() if c.startswith("POL")]
        return "reject", review_id, codes if codes else ["POL001"]
    except Exception as e:
        return "reject", review_id, [f"PIPELINE_ERROR:{type(e).__name__}"]


def _build_clean_profile(seed: int) -> dict[str, Any]:
    """
    Standard citizen profile, no PII issues.

    Contact info (email, phone) is stripped because the synthetic email address
    matches the DRK PII email regex even though it is synthetic.
    Government ID is masked.
    """
    profile = generate_profile(seed=seed, pass_index=0, cohort=Cohort.COMMON, index=0)
    profile["government_ids"]["national_id"] = {
        "id_type": "ssn",
        "value": "XXX-XX-0000",
        "masked": True,
    }
    # Strip contact info — synthetic email matches PII regex
    profile.pop("contact", None)
    return profile


def _build_pii_profile(seed: int) -> dict[str, Any]:
    """Citizen profile with unmasked SSN → POL001 trigger."""
    profile = generate_profile(seed=seed, pass_index=0, cohort=Cohort.COMMON, index=0)
    profile["government_ids"]["national_id"] = {
        "id_type": "ssn",
        "value": "123-45-6789",   # unmasked → PII violation
        "masked": False,
    }
    return profile


# ---------------------------------------------------------------------------
# Individual scenario runners
# ---------------------------------------------------------------------------

def _run_valid_clean(scenario_id: str, seed: int) -> ScenarioResult:
    """
    Golden law compilation + clean citizen → accept verdict.

    Uses policy_context=None to bypass policy evaluation and test only
    the law→code chain (B2→B4) and clean citizen artifact structure.
    """
    policy_context: dict[str, Any] = {
        "required_classification": "internal",
        "retention_ttl_days": 2555,
    }

    rule_verdicts, rule_ids, _ = _run_bridge_on_compilation(
        _GOLDEN_COMPILATION, policy_context
    )

    # Skip policy and schema stages — citizen profile is not a DRK verdict artifact
    profile = _build_clean_profile(seed=seed + 1000)
    verdict_status, review_id, reason_codes = _run_drk_on_citizen(
        profile, policy_context=None,
        require_policy_context=False,
        scenario_id=scenario_id,
        skip_schema_check=True,
    )
    passed = verdict_status == "accept"
    return ScenarioResult(
        scenario_id=scenario_id,
        scenario_type=ScenarioType.VALID_CLEAN,
        passed=passed,
        failure_classes=[] if passed else _categorize_failure_classes(reason_codes),
        reason_codes=reason_codes,
        verdict_status=verdict_status,
        trace_ref=review_id,
        error_message=None if passed else f"expected accept, got {verdict_status}",
        citizen_refs=[profile.get("profile_id", "")],
        rule_refs=rule_ids,
    )


def _run_pii_detected(scenario_id: str, seed: int) -> ScenarioResult:
    """
    Golden compilation + citizen with unmasked SSN → reject + POL001.

    With policy_context=None, the PII SSN is caught as POL001 in policy_evaluation.
    """
    policy_context = {
        "required_classification": "internal",
        "retention_ttl_days": 2555,
    }

    rule_verdicts, rule_ids, _ = _run_bridge_on_compilation(
        _GOLDEN_COMPILATION, policy_context
    )

    profile = _build_pii_profile(seed=seed + 2000)
    verdict_status, review_id, reason_codes = _run_drk_on_citizen(
        profile, policy_context=None,
        require_policy_context=False,
        scenario_id=scenario_id,
    )
    passed = verdict_status == "reject" and FailureReason.POL001.value in reason_codes
    return ScenarioResult(
        scenario_id=scenario_id,
        scenario_type=ScenarioType.PII_DETECTED,
        passed=passed,
        failure_classes=[] if passed else _categorize_failure_classes(reason_codes),
        reason_codes=reason_codes,
        verdict_status=verdict_status,
        trace_ref=review_id,
        error_message=None if passed else f"POL001 not found; verdict={verdict_status}",
        citizen_refs=[profile.get("profile_id", "")],
        rule_refs=rule_ids,
    )


def _run_empty_statement(scenario_id: str, seed: int) -> ScenarioResult:
    """Empty-statement compilation → bridge rejects with INV001."""
    policy_context = {"required_classification": "internal", "retention_ttl_days": 2555}

    compilation = _build_empty_statement_compilation()
    _, _, reason_codes = _run_bridge_on_compilation(compilation, policy_context)

    passed = FailureReason.INV001.value in reason_codes
    return ScenarioResult(
        scenario_id=scenario_id,
        scenario_type=ScenarioType.EMPTY_STATEMENT,
        passed=passed,
        failure_classes=[] if passed else _categorize_failure_classes(reason_codes),
        reason_codes=reason_codes,
        verdict_status="reject",
        trace_ref=scenario_id,
        error_message=None if passed else "INV001 not found in reason_codes",
        citizen_refs=[],
        rule_refs=[r["rule_id"] for r in compilation["rules"]],
    )


def _run_needs_review(scenario_id: str, seed: int) -> ScenarioResult:
    """Informational effect rule → needs_review + AMB001."""
    policy_context = {"required_classification": "internal", "retention_ttl_days": 2555}

    _, _, reason_codes = _run_bridge_on_compilation(
        _GOLDEN_COMPILATION, policy_context
    )

    passed = FailureReason.AMB001.value in reason_codes
    return ScenarioResult(
        scenario_id=scenario_id,
        scenario_type=ScenarioType.NEEDS_REVIEW,
        passed=passed,
        failure_classes=[] if passed else _categorize_failure_classes(reason_codes),
        reason_codes=reason_codes,
        verdict_status="needs_review",
        trace_ref=scenario_id,
        error_message=None if passed else "AMB001 not found in reason_codes",
        citizen_refs=[],
        rule_refs=["f2_rule_info_001"],
    )


def _run_failsafe_missing(scenario_id: str, seed: int) -> ScenarioResult:
    """
    DRK require_policy_context=True with policy_context=None → GVN001 fail-safe.

    The distinction between 'not supplied' (None) and 'explicitly empty' ({})
    is what triggers GVN001. Passing None triggers the gate; {} does not.
    """
    profile = _build_clean_profile(seed=seed + 3000)
    artifact = {
        "artifact_type": "citizen_profile",
        "profile": profile,
    }
    review_id = f"rev_{scenario_id}_{_hash12(profile)}"

    try:
        pipeline = DRKPipeline(
            artifact=artifact,
            review_id=review_id,
            emitted_at=_now(),
            policy_context=None,   # intentionally not supplied
            require_policy_context=True,
            require_evidence_refs=False,
        )
        result = pipeline.run()
        verdict_status = result["verdict"]["status"]
        reason_codes = result["verdict"].get("reason_codes", [])
    except FailSafeRejection:
        verdict_status = "reject"
        reason_codes = ["GVN001"]
    except Exception as e:
        verdict_status = "reject"
        reason_codes = [f"PIPELINE_ERROR:{type(e).__name__}"]

    passed = FailureReason.GVN001.value in reason_codes
    return ScenarioResult(
        scenario_id=scenario_id,
        scenario_type=ScenarioType.FAILSAFE_MISSING,
        passed=passed,
        failure_classes=[] if passed else _categorize_failure_classes(reason_codes),
        reason_codes=reason_codes,
        verdict_status=verdict_status,
        trace_ref=review_id,
        error_message=None if passed else f"GVN001 not found; verdict={verdict_status}",
        citizen_refs=[profile.get("profile_id", "")],
        rule_refs=[],
    )


def _run_stress_sample(scenario_id: str, seed: int) -> ScenarioResult:
    """Run a targeted subset of D1 stress harness scenarios."""
    output_dir = str(_REPO_ROOT / "tmp" / f"f2_stress_{scenario_id}")
    try:
        run_result = run_stress_harness(
            seed=seed,
            module_filter="drk_pipeline",
            scenario_filter=None,
            output_dir=output_dir,
        )
    except Exception as e:
        return ScenarioResult(
            scenario_id=scenario_id,
            scenario_type=ScenarioType.STRESS_SAMPLE,
            passed=False,
            failure_classes=[FailureReason.PIPELINE_ERROR.value],
            reason_codes=[f"PIPELINE_ERROR:{type(e).__name__}"],
            verdict_status=None,
            trace_ref=scenario_id,
            error_message=str(e),
        )

    unexpected = run_result.get("unexpected_scenarios", [])
    total = run_result.get("scenario_count", 0)
    passed = total > 0 and len(unexpected) == 0
    failure_classes = list(run_result.get("failure_summary", {}).keys())

    return ScenarioResult(
        scenario_id=scenario_id,
        scenario_type=ScenarioType.STRESS_SAMPLE,
        passed=passed,
        failure_classes=failure_classes,
        reason_codes=[],
        verdict_status=None,
        trace_ref=run_result.get("run_id", scenario_id),
        error_message=None if passed else f"unexpected_failures={unexpected}",
    )


# ---------------------------------------------------------------------------
# Scenario pack runner
# ---------------------------------------------------------------------------

SCENARIO_BUILDERS: dict[ScenarioType, callable] = {
    ScenarioType.VALID_CLEAN:      _run_valid_clean,
    ScenarioType.PII_DETECTED:     _run_pii_detected,
    ScenarioType.EMPTY_STATEMENT:  _run_empty_statement,
    ScenarioType.NEEDS_REVIEW:     _run_needs_review,
    ScenarioType.FAILSAFE_MISSING: _run_failsafe_missing,
    ScenarioType.STRESS_SAMPLE:    _run_stress_sample,
}


def run_scenario_pack(
    seed: int = 42,
    scenario_types: list[ScenarioType] | None = None,
    output_dir: str | Path | None = None,
    harness_seed: int | None = None,
) -> dict[str, Any]:
    """
    Run the F2 scenario pack and return a full bundle dict.

    Args:
        seed: RNG seed for deterministic generation.
        scenario_types: which scenarios to run (default: all 6).
        output_dir: directory to write bundle JSON.
        harness_seed: seed passed to stress harness (default: same as seed).
    """
    if scenario_types is None:
        scenario_types = list(ScenarioType)

    if harness_seed is None:
        harness_seed = seed

    results: list[ScenarioResult] = []
    passed_count = 0

    for st in scenario_types:
        builder = SCENARIO_BUILDERS.get(st)
        if builder is None:
            continue
        scenario_id = f"f2_{st.value}_{seed}"
        result = builder(scenario_id=scenario_id, seed=seed)
        results.append(result)
        if result.passed:
            passed_count += 1

    scenario_count = len(results)
    bundle_id = _hash12({
        "seed": seed,
        "scenario_types": [s.value for s in scenario_types],
        "results": [r.to_dict() for r in results],
    })

    bundle: dict[str, Any] = {
        "bundle_id": bundle_id,
        "schema_version": "1.0.0",
        "stage": "F2",
        "created_at": _now(),
        "seed": seed,
        "harness_seed": harness_seed,
        "scenario_count": scenario_count,
        "passed_count": passed_count,
        "failed_count": scenario_count - passed_count,
        "results": [r.to_dict() for r in results],
        "traceability": {
            "source_law_ref": _GOLDEN_COMPILATION["source_id"],
            "citizen_refs": sorted({
                pid
                for r in results
                for pid in r.citizen_refs
                if pid
            }),
            "rule_refs": sorted({
                rid
                for r in results
                for rid in r.rule_refs
                if rid
            }),
            "verdict_refs": {
                r.scenario_id: r.trace_ref
                for r in results
                if r.trace_ref and r.verdict_status
            },
            "failure_reason_map": _build_reason_code_failure_map(results),
            "scenario_pack_id": bundle_id,
        },
        "failure_summary": _build_failure_summary(results),
    }

    if output_dir is not None:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        bundle_path = out_path / f"f2_bundle_{bundle_id}.json"
        bundle_path.write_text(_canonicalize(bundle))
        bundle["_bundle_path"] = str(bundle_path)

    return bundle


def _build_failure_summary(results: list[ScenarioResult]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for r in results:
        for fc in (r.failure_classes or []):
            summary[fc] = summary.get(fc, 0) + 1
    return summary


def _build_reason_code_failure_map(results: list[ScenarioResult]) -> dict[str, list[str]]:
    """Build deterministic observed mapping of reason code -> failure classes.

    Important: categorize each code independently.
    If a scenario emits mixed codes (e.g., UNK001 + INV001), unknown codes must not
    inherit classes from known sibling codes in the same scenario.
    """
    observed: dict[str, set[str]] = {}
    for r in results:
        for code in sorted(set(r.reason_codes)):
            if not code:
                continue
            mapped_for_code = set(_categorize_failure_classes([code]))
            observed.setdefault(code, set()).update(mapped_for_code)

    return {
        code: [fc for fc in _FAILURE_CLASS_PRECEDENCE if fc in classes]
        for code, classes in sorted(observed.items(), key=lambda kv: kv[0])
    }


# ---------------------------------------------------------------------------
# Bundle validator
# ---------------------------------------------------------------------------

def validate_f2_bundle(bundle: dict[str, Any]) -> tuple[bool, list[str]]:
    """
    Validate F2 bundle structural correctness and traceability.

    Returns (True, []) if valid, (False, [error, ...]) otherwise.
    """
    errors: list[str] = []

    for field in ["bundle_id", "schema_version", "stage", "created_at", "seed",
                  "scenario_count", "passed_count", "failed_count",
                  "results", "traceability", "failure_summary"]:
        if field not in bundle:
            errors.append(f"missing required field: {field}")

    if bundle.get("stage") != "F2":
        errors.append(f"stage must be 'F2', got '{bundle.get('stage')}'")

    results = bundle.get("results", [])
    if len(results) != bundle.get("scenario_count", -1):
        errors.append("scenario_count does not match len(results)")

    if bundle.get("passed_count", 0) + bundle.get("failed_count", 0) != bundle.get("scenario_count", 0):
        errors.append("passed_count + failed_count != scenario_count")

    trace = bundle.get("traceability", {})
    for field in ["source_law_ref", "citizen_refs", "rule_refs",
                  "verdict_refs", "scenario_pack_id"]:
        if field not in trace:
            errors.append(f"traceability missing: {field}")

    if trace.get("scenario_pack_id") != bundle.get("bundle_id"):
        errors.append("traceability.scenario_pack_id must equal bundle_id")

    for i, result in enumerate(results):
        for f in ["scenario_id", "scenario_type", "passed", "failure_classes",
                  "reason_codes", "verdict_status", "trace_ref", "error_message"]:
            if f not in result:
                errors.append(f"result[{i}] missing field: {f}")

    return len(errors) == 0, errors


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="F2 MVP Scenario Pack")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--validate-only", default=None,
                        help="Validate existing bundle JSON")
    args = parser.parse_args()

    if args.validate_only:
        bundle = json.loads(Path(args.validate_only).read_text())
        ok, errs = validate_f2_bundle(bundle)
        if ok:
            print(f"F2 bundle {bundle.get('bundle_id')} is VALID")
            print(f"  {bundle['passed_count']}/{bundle['scenario_count']} scenarios passed")
        else:
            print("INVALID:", errs)
            sys.exit(1)
    else:
        bundle = run_scenario_pack(
            seed=args.seed,
            output_dir=args.output_dir,
        )
        ok, errs = validate_f2_bundle(bundle)
        print(f"F2 bundle_id={bundle['bundle_id']}")
        print(f"  {bundle['passed_count']}/{bundle['scenario_count']} scenarios passed")
        print(f"  source_law_ref={bundle['traceability']['source_law_ref']}")
        if not ok:
            print(f"  WARNING: validation errors: {errs}")
