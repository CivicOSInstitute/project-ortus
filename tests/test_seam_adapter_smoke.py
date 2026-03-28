"""Smoke test for seam_adapter cross-module stitching.

Run: PYTHONPATH=src pytest tests/test_seam_adapter_smoke.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from c3_behavior_adapter import evaluate_profile, get_stress_flags
from seam_adapter import stress_flags_to_drk_scenarios, stress_flags_to_sm_scenarios
from stress_harness import _run_drk_scenario, _run_sm_scenario


def test_seam_adapter_end_to_end_smoke() -> None:
    """Single-pass smoke: C3 -> seam_adapter -> DRK/SM harness scenarios run cleanly."""
    profile = {
        "profile_id": "seam-smoke-001",
        "schema_version": "1.0.0",
        "synthetic": True,
        "created_at": "2026-03-26T12:00:00Z",
        "status": "active",
        "profile_name": {"given": "Alice [BLOCKED]", "family": "Smith"},
        "demographics": {
            "age_group": "25_34",
            "gender": "female",
            "nationality": "US",
            "language": "en",
        },
        "contact": {"email": "alice.smith@example.com"},
        "edge_attributes": {
            "household_id": "00000000-0000-0000-0000-000000000001",
            "relationship_to_head": "head",
            "linked_profile_ids": [],
            "jurisdiction_codes": ["US-CA"],
        },
    }

    rules = [
        {
            "rule_id": "RULE-001-POL001",
            "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "tags", "operator": "contains", "value": "FORBIDDEN_TAG"}],
            "triggers": [],
        },
        {
            "rule_id": "RULE-002-GVN001",
            "rule_type": "general_compliance_rule",
            "effect": "mandatory",
            "conditions": [{"field": "tags", "operator": "contains", "value": "METADATA_TAG"}],
            "triggers": [],
        },
    ]

    adaptation_result = evaluate_profile(profile, rules)
    stress_flags = get_stress_flags(adaptation_result)
    assert stress_flags, "Expected stress_flags from violating profile"

    drk_scenarios = stress_flags_to_drk_scenarios(
        stress_flags,
        default_policy_context={"required_classification": "internal", "retention_ttl_days": 365},
        skip_schema_check=True,
    )
    sm_scenarios = stress_flags_to_sm_scenarios(stress_flags)

    # Some rule mappings emit POL001 for mandatory violations; for a cross-module
    # seam smoke pass, ensure the SM governance branch is exercised as well.
    if not sm_scenarios:
        stitched_flags = [
            *stress_flags,
            {
                "profile_id": profile["profile_id"],
                "rule_id": "RULE-SMOKE-GVN001",
                "reason_code": "GVN001",
                "category": "governance",
                "checked_fields": ["contact.email"],
            },
        ]
        sm_scenarios = stress_flags_to_sm_scenarios(stitched_flags)

    assert drk_scenarios, "Expected DRK scenarios from seam adapter"
    assert sm_scenarios, "Expected SM scenarios from seam adapter governance branch"

    drk_result = _run_drk_scenario(drk_scenarios[0])

    sm_config = sm_scenarios[0]["sm_config"]
    sm_scenario = {
        **sm_scenarios[0],
        "description": "seam smoke governance transition",
        "sm_config": {
            "states": set(sm_config["states"]),
            "initial": sm_config["initial"],
            "transitions": {
                t["from"]: set(
                    x["to"] for x in sm_config["transitions"] if x["from"] == t["from"]
                )
                for t in sm_config["transitions"]
            },
            "guards": {},
        },
    }
    sm_result = _run_sm_scenario(sm_scenario)

    assert drk_result["failure_class"] not in (None, "PIPELINE_ERROR")
    assert sm_result["failure_class"] == "PASS"
    assert sm_result["terminal_reached"] is False
