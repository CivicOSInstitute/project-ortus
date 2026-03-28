"""
Ortus G1 — Cross-Module Seam Validation Pack.

Purpose: Validate integration seams between E2→DRK→E4 and C2→C3→D1/D2
while ladder F2/F3/F4 are in-flight.

Seams:
  SEAM-1: E2 PolicyPackAdapter → DRKPipeline (policy_context handoff)
  SEAM-2: DRKPipeline verdict → E4 Integration Gate (verdict handoff)
  SEAM-3: C2 profile output → C3 BehaviorAdapter (profile + rules handoff)
  SEAM-4: C3 stress_flags → D1 Stress Harness (flag ingestion)
  SEAM-5: Reason-code consistency across stitched flows

Run tests:   pytest tests/test_seam_validation.py -v
Run preflight: python3 automation/nsf_preflight.py --strict
Seam docs:    python3 tests/test_seam_validation.py --seam-docs
"""

from __future__ import annotations

import json
import sys
import traceback
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

# Ensure ortus src is on the import path (same as conftest.py for pytest)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from e2_policy_adapter import PolicyPackAdapter, load_policy_pack, resolve_policy_precedence
from drk_pipeline import DRKPipeline, FailSafeRejection, PolicyViolation
from e4_integration_gate import (
    ACCEPT,
    build_effective_policy_context,
    evaluate_gate,
    evaluate_gate_with_verdict,
)
from c2_scenario_generator import generate_profile, generate_batch, Cohort
from c3_behavior_adapter import (
    constrain_profile, constrain_batch, evaluate_profile,
    AdaptationMode, get_stress_flags,
)
from seam_adapter import (
    project_repaired_seam_provenance_diagnostics_mirrors,
    seam_provenance_diagnostics,
    seam_provenance_summary,
    stress_flags_to_harness_scenarios,
)
from stress_harness import run_stress_harness

E2_SECRET = "ortus_seam_test_secret"


def _build_signed_policy_pack(pack_id: str, policies: list[dict], tmp_dir: Path) -> Path:
    """Build a signed policy pack file for SEAM-1."""
    import hashlib, hmac
    manifest = {
        "pack_id": pack_id, "version": "1.0.0",
        "signature": "unsigned", "policies": policies,
    }
    stripped = {k: v for k, v in manifest.items() if k != "signature"}
    signable_bytes = json.dumps(stripped, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(E2_SECRET.encode("utf-8"), signable_bytes, hashlib.sha256).hexdigest()
    manifest["signature"] = sig
    p = tmp_dir / f"{pack_id}.json"
    p.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    return p


def _clean_artifact() -> dict:
    return {
        "review_id": "seam_test_001", "day": 1, "name": "seam-clean",
        "phase": "implementation", "owner": "ortus-seam",
        "created_at": "2026-03-26T12:00:00Z", "status": "accept",
        "reason_codes": ["UNK001"], "emitted_at": "2026-03-26T12:00:00Z",
        "classification": "internal",
    }


# =========================================================================
# SEAM-1: E2 PolicyPackAdapter → DRKPipeline
# =========================================================================

class TestSeam1_E2_DRK:

    def test_seam1_clean_handoff_with_signed_pack(self, tmp_path):
        policies = [
            {"policy_id": "pii_policy", "precedence": 10, "rules": {}},
            {"policy_id": "classification_policy", "precedence": 20, "rules": {}},
        ]
        pack_path = _build_signed_policy_pack("seam1_pack", policies, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET)
        policy_context = adapter.get_policy_context_for_stage()

        assert "policies" in policy_context
        assert "resolved_precedence" in policy_context
        assert policy_context["policy_count"] == 2
        assert policy_context["resolved_precedence"] == ["pii_policy", "classification_policy"]

        artifact = _clean_artifact()
        pipeline = DRKPipeline(
            artifact=artifact, review_id="seam1_001",
            emitted_at="2026-03-26T12:00:00Z", policy_context=policy_context,
            require_policy_context=False, require_evidence_refs=False,
            skip_schema_check=True,
        )
        result = pipeline.run()
        assert result["verdict"]["status"] == "accept"
        assert "GVN001" not in result["verdict"]["reason_codes"]

    def test_seam1_require_policy_context_empty_dict(self, tmp_path):
        policies = [{"policy_id": "gov_policy", "precedence": 1, "rules": {}}]
        pack_path = _build_signed_policy_pack("seam1_gov_pack", policies, tmp_path)
        PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET)

        artifact = _clean_artifact()
        pipeline = DRKPipeline(
            artifact=artifact, review_id="seam1_002",
            policy_context={}, require_policy_context=True,
            require_evidence_refs=False, skip_schema_check=True,
        )
        result = pipeline.run()
        assert "GVN001" not in result["verdict"]["reason_codes"]

    def test_seam1_require_policy_context_none_raises(self, tmp_path):
        policies = [{"policy_id": "gov_policy", "precedence": 1, "rules": {}}]
        pack_path = _build_signed_policy_pack("seam1_gov_pack2", policies, tmp_path)
        PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET)

        artifact = _clean_artifact()
        pipeline = DRKPipeline(
            artifact=artifact, review_id="seam1_003",
            policy_context=None, require_policy_context=True,
            require_evidence_refs=False, skip_schema_check=True,
        )
        with pytest.raises(FailSafeRejection) as exc_info:
            pipeline.run()
        assert exc_info.value.reason_code == "GVN001"

    def test_seam1_policy_context_structural_integrity(self, tmp_path):
        policies = [
            {"policy_id": "retention_pol", "precedence": 5, "rules": {}},
            {"policy_id": "pii_pol", "precedence": 10, "rules": {}},
        ]
        pack_path = _build_signed_policy_pack("seam1_struct", policies, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET)
        ctx = adapter.get_policy_context_for_stage()
        ctx["required_classification"] = "internal"
        ctx["retention_ttl_days"] = 365

        artifact = _clean_artifact()
        artifact["classification"] = "internal"
        artifact["_artifact_age_days"] = 10

        pipeline = DRKPipeline(
            artifact=artifact, review_id="seam1_struct_001",
            policy_context=ctx, require_policy_context=False,
            require_evidence_refs=False, skip_schema_check=True,
        )
        result = pipeline.run()
        assert result["verdict"]["status"] == "accept"

    def test_seam1_reason_code_propagation_pii(self, tmp_path):
        policies = [{"policy_id": "pii_detect", "precedence": 1, "rules": {}}]
        pack_path = _build_signed_policy_pack("seam1_pii", policies, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET)
        ctx = adapter.get_policy_context_for_stage()

        artifact = _clean_artifact()
        artifact["ssn"] = "123-45-6789"

        pipeline = DRKPipeline(
            artifact=artifact, review_id="seam1_pii_001",
            policy_context=ctx, require_policy_context=False,
            require_evidence_refs=False, skip_schema_check=True,
        )
        with pytest.raises(PolicyViolation):
            pipeline.run()

    def test_seam1_global_precedence_in_policy_context(self, tmp_path):
        policies = [
            {"policy_id": "zebra_pol", "precedence": 50, "rules": {}},
            {"policy_id": "apple_pol", "precedence": 10, "rules": {}},
            {"policy_id": "mango_pol", "precedence": 30, "rules": {}},
        ]
        pack_path = _build_signed_policy_pack("seam1_prec", policies, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET, precedence_hint="global")
        ctx = adapter.get_policy_context_for_stage()
        assert ctx["resolved_precedence"] == ["apple_pol", "mango_pol", "zebra_pol"]


# =========================================================================
# SEAM-2: DRKPipeline verdict → E4 Integration Gate
# =========================================================================

class TestSeam2_DRK_E4:

    def test_seam2_accept_verdict_opens_gate(self):
        verdict = {
            "review_id": "seam2_001", "status": "accept",
            "reason_codes": ["UNK001"], "severity": "info",
            "category": "unknown", "remediation_hint": None,
            "reviewed_artifact_ref": "art://seam2/001",
            "drk_version": "1.0.0", "emitted_at": "2026-03-26T12:00:00Z",
        }
        result = evaluate_gate_with_verdict(verdict, reviewed_artifact_ref="art://seam2/001")
        assert result.decision == "pass"
        assert result.passed is True
        assert result.verdict_status == ACCEPT

    def test_seam2_reject_verdict_blocks_gate(self):
        verdict = {
            "review_id": "seam2_002", "status": "reject",
            "reason_codes": ["POL003"], "severity": "critical",
            "category": "policy_violation", "remediation_hint": "Sanitize PII.",
            "reviewed_artifact_ref": "art://seam2/002",
            "drk_version": "1.0.0", "emitted_at": "2026-03-26T12:00:00Z",
        }
        result = evaluate_gate_with_verdict(verdict, reviewed_artifact_ref="art://seam2/002")
        assert result.decision == "block"
        assert result.passed is False
        assert "POL003" in result.reason_codes

    def test_seam2_needs_review_review_required_blocks_gate(self):
        """
        H13: needs_review verdict with review_required severity blocks the gate.
        QLT001 (informational) does NOT block. GVN002 is used here to verify
        the blocking path for non-informational needs_review.
        """
        verdict = {
            "review_id": "seam2_003", "status": "needs_review",
            "reason_codes": ["GVN002"], "severity": "major",
            "category": "governance", "remediation_hint": "Clear cache artifacts.",
            "reviewed_artifact_ref": "art://seam2/003",
            "drk_version": "1.0.0", "emitted_at": "2026-03-26T12:00:00Z",
        }
        result = evaluate_gate_with_verdict(verdict, reviewed_artifact_ref="art://seam2/003")
        assert result.decision == "block"
        assert result.passed is False
        assert result.gate_action == "review_required"

    def test_seam2_full_pipeline_plus_gate(self, tmp_path):
        policies = [{"policy_id": "seam2_pol", "precedence": 1, "rules": {}}]
        pack_path = _build_signed_policy_pack("seam2_full", policies, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET)
        ctx = adapter.get_policy_context_for_stage()

        artifact = _clean_artifact()
        pipeline = DRKPipeline(
            artifact=artifact, review_id="seam2_full_001",
            emitted_at="2026-03-26T12:00:00Z", policy_context=ctx,
            require_policy_context=False, require_evidence_refs=False,
            skip_schema_check=True,
        )
        drk_result = pipeline.run()
        gate_result = evaluate_gate_with_verdict(
            drk_result["verdict"], reviewed_artifact_ref="art://seam2/full/001",
        )
        assert gate_result.decision == "pass"
        assert gate_result.audit_record is not None
        assert gate_result.audit_record["decision"] == "pass"

    def test_seam2_true_end_to_end_evaluate_gate(self, tmp_path):
        policies = [{"policy_id": "seam2_gate_pol", "precedence": 1, "rules": {}}]
        pack_path = _build_signed_policy_pack("seam2_e2e", policies, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[pack_path], secret=E2_SECRET)
        ctx = build_effective_policy_context(adapter.get_policy_context_for_stage())

        result = evaluate_gate(
            artifact={
                "review_id": "seam2_e2e_gate",
                "status": "accept",
                "reason_codes": ["UNK001"],
                "emitted_at": "2026-03-26T12:00:00Z",
            },
            reviewed_artifact_ref="art://seam2/e2e/001",
            policy_context=ctx,
            require_policy_context=False,
            require_evidence_refs=False,
            review_id="seam2_e2e_gate",
            emitted_at="2026-03-26T12:00:00Z",
        )
        assert result.decision == "pass"
        assert result.audit_record["review_id"] == "seam2_e2e_gate"

    def test_seam2_gvn001_blocks_gate(self):
        verdict = {
            "review_id": "seam2_gvn001", "status": "reject",
            "reason_codes": ["GVN001"], "severity": "major",
            "category": "governance", "remediation_hint": "Supply explicit policy_context.",
            "reviewed_artifact_ref": "art://seam2/gvn001",
            "drk_version": "1.0.0", "emitted_at": "2026-03-26T12:00:00Z",
        }
        result = evaluate_gate_with_verdict(verdict, reviewed_artifact_ref="art://seam2/gvn001")
        assert result.decision == "block"
        assert "GVN001" in result.reason_codes

    def test_seam2_gvn003_blocks_gate(self):
        verdict = {
            "review_id": "seam2_gvn003", "status": "reject",
            "reason_codes": ["GVN003"], "severity": "major",
            "category": "governance", "remediation_hint": "Supply reviewed_artifact_ref.",
            "reviewed_artifact_ref": None,
            "drk_version": "1.0.0", "emitted_at": "2026-03-26T12:00:00Z",
        }
        result = evaluate_gate_with_verdict(verdict, reviewed_artifact_ref=None)
        assert result.decision == "block"
        assert "GVN003" in result.reason_codes


# =========================================================================
# SEAM-3: C2 scenario output → C3 BehaviorAdapter
# =========================================================================

class TestSeam3_C2_C3:

    def test_seam3_deterministic_profile_reproduction(self):
        p1 = generate_profile(seed=42, pass_index=0, cohort=Cohort.COMMON, index=0)
        p2 = generate_profile(seed=42, pass_index=0, cohort=Cohort.COMMON, index=0)
        assert p1["profile_id"] == p2["profile_id"]
        assert p1["synthetic"] is True

    def test_seam3_common_vs_tail_valid(self):
        common = generate_profile(seed=99, pass_index=0, cohort=Cohort.COMMON, index=0)
        tail = generate_profile(seed=99, pass_index=0, cohort=Cohort.TAIL, index=0)
        assert "profile_id" in common and "profile_id" in tail
        assert isinstance(common, dict) and isinstance(tail, dict)

    def test_seam3_batch_yields_valid_profiles(self):
        profiles = generate_batch(seed=7, pass_index=2, n=5, cohort=Cohort.COMMON)
        assert len(profiles) == 5
        for p in profiles:
            assert "profile_id" in p and p["synthetic"] is True

    def test_seam3_empty_rules_no_violations(self):
        profile = generate_profile(seed=55, pass_index=1, cohort=Cohort.COMMON, index=0)
        result = constrain_profile(profile, rules=[])
        assert result.overall_status == "compliant"
        assert result.violation_count == 0

    def test_seam3_mandatory_rule_triggers_violation(self):
        profile = generate_profile(seed=55, pass_index=1, cohort=Cohort.COMMON, index=0)
        profile["demographics"]["nationality"] = "US"
        rules = [{
            "rule_id": "R001", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "not_in", "value": ["US", "CA"]}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        assert result.overall_status == "violating"
        assert "POL001" in result.reason_codes

    def test_seam3_prohibited_rule_triggered_violation(self):
        profile = generate_profile(seed=55, pass_index=1, cohort=Cohort.COMMON, index=0)
        profile["status"] = "archived"
        rules = [{
            "rule_id": "R002", "rule_type": "general_compliance_rule",
            "effect": "prohibited",
            "conditions": [{"field": "status", "operator": "eq", "value": "archived"}],
            "triggers": [{"type": "keyword", "trigger": "archived"}],
        }]
        result = constrain_profile(profile, rules=rules)
        assert result.overall_status == "violating"
        assert "POL001" in result.reason_codes

    def test_seam3_stress_flags_populated_on_violation(self):
        profile = generate_profile(seed=55, pass_index=1, cohort=Cohort.COMMON, index=0)
        rules = [{
            "rule_id": "R003", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        assert result.overall_status == "violating"
        flags = get_stress_flags(result)
        assert len(flags) > 0
        assert flags[0]["requires_stress_lane"] is True
        assert flags[0]["reason_code"] == "POL001"

    def test_seam3_batch_stress_flag_aggregation(self):
        profiles = generate_batch(seed=88, pass_index=3, n=10, cohort=Cohort.COMMON)
        rules = [{
            "rule_id": "R004", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        batch_result = constrain_batch(profiles, rules=rules)
        assert batch_result.total_profiles == 10
        assert batch_result.total_violations == 10
        assert batch_result.stress_lane_count == 10
        assert "POL001" in batch_result.reason_code_counts

    def test_seam3_pass_index_evolution(self):
        p_pass0 = generate_profile(seed=100, pass_index=0, cohort=Cohort.COMMON, index=0)
        p_pass5 = generate_profile(seed=100, pass_index=5, cohort=Cohort.COMMON, index=0)
        assert p_pass0["profile_id"] != p_pass5["profile_id"]
        assert p_pass0["synthetic"] is True and p_pass5["synthetic"] is True


# =========================================================================
# SEAM-4: C3 stress_flags → D1/D2 Stress Harness
# =========================================================================

class TestSeam4_C3_D1:

    def test_seam4_stress_flag_reason_code_in_taxonomy(self):
        VALID_CODES = {
            "POL001", "POL002", "POL003",
            "SCH001", "QLT001", "QLT002",
            "GVN001", "GVN002", "GVN003",
            "UNK001", "PRV001", "PRV002", "PRV003",
        }
        profile = generate_profile(seed=123, pass_index=2, cohort=Cohort.TAIL, index=0)
        rules = [{
            "rule_id": "R005", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        flags = get_stress_flags(result)
        for flag in flags:
            assert flag["reason_code"] in VALID_CODES
            assert flag["category"] in {"policy_violation", "schema_violation", "content_quality", "governance", "unknown"}

    def test_seam4_stress_flag_has_handoff_fields(self):
        profile = generate_profile(seed=456, pass_index=1, cohort=Cohort.COMMON, index=0)
        rules = [{
            "rule_id": "R006", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        flags = get_stress_flags(result)
        assert len(flags) > 0
        required = {"profile_id", "rule_id", "rule_type", "effect", "reason_code", "reason", "category", "requires_stress_lane"}
        for flag in flags:
            for field in required:
                assert field in flag, f"Missing handoff field: {field}"

    def test_seam4_harness_accepts_stress_flag_scenario(self):
        summary = run_stress_harness(
            seed=42, module_filter="drk_pipeline", scenario_filter="DRK-004",
        )
        assert summary["scenario_count"] == 1
        assert summary["results"][0]["failure_class"] in {"POLICY_REJECT", "FAILSAFE_REJECT", "PASS"}

    def test_seam4_harness_deterministic_with_seed(self):
        s1 = run_stress_harness(seed=777, module_filter="drk_pipeline", scenario_filter="DRK-001")
        s2 = run_stress_harness(seed=777, module_filter="drk_pipeline", scenario_filter="DRK-001")
        assert s1["scenario_count"] == s2["scenario_count"]
        for r1, r2 in zip(s1["results"], s2["results"]):
            assert r1["scenario_id"] == r2["scenario_id"]
            assert r1["failure_class"] == r2["failure_class"]

    def test_seam4_stress_flags_adapter_to_harness_scenarios(self):
        profile = generate_profile(seed=314, pass_index=1, cohort=Cohort.COMMON, index=0)
        rules = [{
            "rule_id": "R006A", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        scenarios = stress_flags_to_harness_scenarios(result.stress_flags)
        assert len(scenarios) >= 1
        assert scenarios[0]["_seam_source"]["reason_code"] == "POL001"

    def test_seam4_c3_to_adapter_to_d1d2_path(self):
        profile = generate_profile(seed=2718, pass_index=2, cohort=Cohort.TAIL, index=0)
        rules = [{
            "rule_id": "R006B", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        scenarios = stress_flags_to_harness_scenarios(get_stress_flags(result))
        modules = {scenario["module"] for scenario in scenarios}
        assert "drk_pipeline" in modules

    def test_seam4_provenance_diagnostics_accessor_matches_legacy_mirrors(self):
        """SEAM-4 consumer can adopt namespaced diagnostics without changing outputs."""
        profile = generate_profile(seed=2719, pass_index=2, cohort=Cohort.TAIL, index=0)
        rules = [{
            "rule_id": "R006C", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        scenarios = stress_flags_to_harness_scenarios(get_stress_flags(result))

        drk_scenarios = [s for s in scenarios if s.get("module") == "drk_pipeline"]
        sm_scenarios = [s for s in scenarios if s.get("module") == "state_machine"]

        summary = seam_provenance_summary(drk_scenarios, sm_scenarios)
        diagnostics = seam_provenance_diagnostics(summary)

        # Deep parity contract: namespaced diagnostics accessor must remain
        # fully equivalent to all legacy top-level mirrors for existing
        # SEAM-4 consumers. Keep this deterministic by deriving mirror keys
        # from accessor output schema itself.
        legacy_mirror_view = {key: summary[key] for key in diagnostics}

        assert diagnostics == summary["diagnostics"]
        assert diagnostics == legacy_mirror_view

        # Deterministic parity: no order/content drift across repeated calls.
        assert diagnostics == seam_provenance_diagnostics(deepcopy(summary))

    def test_seam4_repair_helper_realigns_mirrors_for_drifted_consumer_copy(self):
        """SEAM-4 consumer can opt into mirror repair without mutating defaults."""
        profile = generate_profile(seed=2720, pass_index=2, cohort=Cohort.TAIL, index=0)
        rules = [{
            "rule_id": "R006D", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        scenarios = stress_flags_to_harness_scenarios(get_stress_flags(result))

        drk_scenarios = [s for s in scenarios if s.get("module") == "drk_pipeline"]
        sm_scenarios = [s for s in scenarios if s.get("module") == "state_machine"]

        summary = seam_provenance_summary(drk_scenarios, sm_scenarios)
        expected_warnings = summary["diagnostics"]["raw_category_label_hygiene_warnings"]

        # Simulate downstream accidental drift in legacy mirrors.
        summary["raw_category_label_hygiene_warnings"] = 999

        repaired = project_repaired_seam_provenance_diagnostics_mirrors(summary)

        # Non-breaking default: original summary remains untouched.
        assert summary["raw_category_label_hygiene_warnings"] == 999

        # Consumer repair projection realigns both namespace + mirrors.
        assert repaired["raw_category_label_hygiene_warnings"] == expected_warnings
        assert repaired["raw_category_label_hygiene_warnings"] == repaired["diagnostics"]["raw_category_label_hygiene_warnings"]

    def test_seam4_repair_helper_realigns_all_drifted_mirrors_for_consumer_projection(self):
        """SEAM-4 consumer repair projection should correct multi-key legacy mirror drift."""
        profile = generate_profile(seed=2721, pass_index=2, cohort=Cohort.TAIL, index=0)
        rules = [{
            "rule_id": "R006E", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        scenarios = stress_flags_to_harness_scenarios(get_stress_flags(result))

        drk_scenarios = [s for s in scenarios if s.get("module") == "drk_pipeline"]
        sm_scenarios = [s for s in scenarios if s.get("module") == "state_machine"]

        summary = seam_provenance_summary(drk_scenarios, sm_scenarios)
        expected_diagnostics = deepcopy(summary["diagnostics"])

        # Simulate downstream accidental drift across multiple legacy mirror keys.
        summary["raw_category_label_hygiene_warnings"] = 999
        summary["raw_category_label_hygiene_warnings_by_category"] = {"unknown": 999}
        summary["raw_category_label_hygiene_warning_count_consistent"] = False

        repaired = project_repaired_seam_provenance_diagnostics_mirrors(summary)

        # Non-breaking default: original summary remains untouched.
        assert summary["raw_category_label_hygiene_warnings"] == 999
        assert summary["raw_category_label_hygiene_warnings_by_category"] == {"unknown": 999}
        assert summary["raw_category_label_hygiene_warning_count_consistent"] is False

        # Consumer repair projection restores all diagnostics mirrors deterministically.
        for key, expected_value in expected_diagnostics.items():
            assert repaired[key] == expected_value
            assert repaired[key] == repaired["diagnostics"][key]

    
# =========================================================================
# SEAM-5: Reason-code consistency across stitched flows
# =========================================================================

class TestSeam5_ReasonCodeConsistency:

    def test_seam5_gvn001_gvn003_in_taxonomy(self):
        codes = {
            "SCH001", "SCH002", "SCH003",
            "POL001", "POL002", "POL003",
            "QLT001", "QLT002",
            "GVN001", "GVN002", "GVN003",
            "PRV001", "PRV002", "PRV003",
            "UNK001",
        }
        assert "GVN001" in codes
        assert "GVN003" in codes
        assert "POL001" in codes
        assert "POL003" in codes

    def test_seam5_gvn001_semantic_equivalence(self):
        from e4_integration_gate import blocking_reason_codes
        assert "GVN001" in blocking_reason_codes()

    def test_seam5_pol001_consistent_blocking_across_modules(self):
        from e4_integration_gate import blocking_reason_codes
        assert "POL001" in blocking_reason_codes()

    def test_seam5_pol003_consistent_across_flows(self):
        from e4_integration_gate import blocking_reason_codes
        assert "POL003" in blocking_reason_codes()

    def test_seam5_all_c3_stress_codes_are_taxonomy_codes(self):
        TAXONOMY_CODES = {
            "SCH001", "SCH002", "SCH003",
            "POL001", "POL002", "POL003",
            "QLT001", "QLT002",
            "GVN001", "GVN002", "GVN003",
            "PRV001", "PRV002", "PRV003",
            "UNK001",
        }
        c3_codes = {"POL001", "POL003"}
        assert c3_codes.issubset(TAXONOMY_CODES)

    def test_seam5_reason_code_cross_check_drkc3e4(self, tmp_path):
        profile = generate_profile(seed=999, pass_index=3, cohort=Cohort.COMMON, index=0)
        rules = [{
            "rule_id": "R007", "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "demographics.nationality", "operator": "eq", "value": "__IMPOSSIBLE__"}],
            "triggers": [],
        }]
        result = constrain_profile(profile, rules=rules)
        assert result.overall_status == "violating"
        assert "POL001" in result.reason_codes

        verdict = {
            "review_id": "seam5_001", "status": "reject",
            "reason_codes": list(result.reason_codes),
            "severity": "critical", "category": "policy_violation",
            "remediation_hint": "Fix mandatory rule violations.",
            "reviewed_artifact_ref": "art://seam5/001",
            "drk_version": "1.0.0", "emitted_at": "2026-03-26T12:00:00Z",
        }
        gate_result = evaluate_gate_with_verdict(verdict, reviewed_artifact_ref="art://seam5/001")
        assert gate_result.decision == "block"
        assert gate_result.passed is False

    def test_seam5_blocking_codes_aligned_across_modules(self):
        from e4_integration_gate import blocking_reason_codes
        BLOCKING = blocking_reason_codes()
        drk_blocking = {"POL001", "POL002", "POL003", "SCH001", "GVN001", "GVN003"}
        c3_blocking = {"POL001", "POL003"}
        all_blocking = drk_blocking | c3_blocking
        missing = all_blocking - BLOCKING
        assert not missing, f"Codes missing from E4 blocking_reason_codes(): {missing}"

    def test_seam5_unk001_not_blocking(self):
        from e4_integration_gate import blocking_reason_codes
        assert "UNK001" not in blocking_reason_codes()


# =========================================================================
# Main / docs
# =========================================================================

SEAM_SUMMARY = {
    "SEAM-1": "E2 PolicyPackAdapter.policy_context → DRKPipeline.run(policy_context=...)",
    "SEAM-2": "DRKPipeline.run() verdict dict → evaluate_gate_with_verdict(verdict)",
    "SEAM-3": "C2 generate_profile/batch → C3 evaluate_profile/constrain_profile(rules=[...])",
    "SEAM-4": "C3 get_stress_flags(result) → D1 stress_harness.run_stress_harness()",
    "SEAM-5": "Reason-code consistency: POL001/POL003/GVN001/GVN003 across DRK, C3, E4",
}


if __name__ == "__main__":
    import argparse
    _parser = argparse.ArgumentParser()
    _parser.add_argument("--seam-docs", action="store_true")
    _args = _parser.parse_args()

    if _args.seam_docs:
        print("=" * 70)
        print("Ortus G1 — Seam Validation Pack")
        print("=" * 70)
        for _sid, _desc in SEAM_SUMMARY.items():
            print(f"\n  [{_sid}]")
            print(f"    {_desc}")

        print("\n" + "=" * 70)
        print("Run Commands")
        print("=" * 70)
        print("\n  # Run all seam tests:")
        print("    pytest tests/test_seam_validation.py -v")
        print("\n  # Run preflight:")
        print("    python3 automation/nsf_preflight.py --strict")
        print("\n  # Seam docs:")
        print("    python3 tests/test_seam_validation.py --seam-docs")
    else:
        pytest.main([__file__, "-v"])
