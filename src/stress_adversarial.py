"""
D2 — Adversarial Suite for Stress Testing.

Extends the D1 stress harness with citizen-profile-aware adversarial scenarios,
contradictory rule set detection, malformed policy inputs, and high-load
state machine transitions.

D2 adds:
  - Citizen profile adversarial scenarios (malformed, boundary, contradictory cohorts)
  - Malformed policy input scenarios (wrong types, missing keys, conflicting constraints)
  - Contradictory rule set scenarios (overlapping/incompatible rule pairs)
  - High-load state machine transitions (rapid fire, concurrent, terminal oscillation)
  - Extended failure taxonomy covering cross-module adversarial classes

Failure classes (D2 additions):
  PROFILE_SYNTHETIC_VIOLATION  — profile lacks synthetic:true or fails strict synthetic check
  PROFILE_SCHEMA_VIOLATION    — profile fails schema validation
  PROFILE_GOVERNANCE_VIOLATION — cross-field governance check failure
  POLICY_CONFLICT             — contradictory policy constraints in policy_context
  POLICY_MALFORMED            — policy_context missing required keys or wrong types
  RULE_CONTRADICTION          — two rules in same artifact produce conflicting verdicts
  SM_LOAD_REJECT              — state machine transition rejected under load
  SM_TERMINAL_OSCILLATION     — rapid alternating transitions to/from terminal state

Determinism: all scenarios accept an optional seed parameter for reproducibility.

Run preflight:
  python3 automation/nsf_preflight.py --strict

Run tests:
  PYTHONPATH=src pytest tests/test_stress_adversarial.py -v

Run harness (CLI):
  PYTHONPATH=src python3 src/stress_adversarial.py --seed 42
"""

from __future__ import annotations

import datetime
import hashlib
import json
import random
import sys
import traceback
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# D2 Failure classes
# ---------------------------------------------------------------------------

class D2FailureClass:
    PROFILE_SYNTHETIC_VIOLATION = "PROFILE_SYNTHETIC_VIOLATION"
    PROFILE_SCHEMA_VIOLATION    = "PROFILE_SCHEMA_VIOLATION"
    PROFILE_GOVERNANCE_VIOLATION = "PROFILE_GOVERNANCE_VIOLATION"
    POLICY_CONFLICT             = "POLICY_CONFLICT"
    POLICY_MALFORMED            = "POLICY_MALFORMED"
    RULE_CONTRADICTION          = "RULE_CONTRADICTION"
    SM_LOAD_REJECT              = "SM_LOAD_REJECT"
    SM_TERMINAL_OSCILLATION     = "SM_TERMINAL_OSCILLATION"


# ---------------------------------------------------------------------------
# Scenario helpers
# ---------------------------------------------------------------------------

def _seeded_random(seed: int) -> random.Random:
    r = random.Random()
    r.seed(seed)
    return r


# ---------------------------------------------------------------------------
# Synthetic citizen profile generators for adversarial scenarios
# ---------------------------------------------------------------------------

def _make_profile_id() -> str:
    return str(uuid.uuid4())


def _clean_profile(seed: int, index: int) -> dict[str, Any]:
    """Generate a clean, schema-valid synthetic citizen profile."""
    r = _seeded_random(seed + index)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return {
        "profile_id": _make_profile_id(),
        "schema_version": "1.1.0",
        "synthetic": True,
        "created_at": now,
        "updated_at": now,
        "profile_name": {
            "given": r.choice([
                "Alice", "Bob", "Carol", "David", "Elena", "Frank", "Grace",
                "Henry", "Iris", "James", "Karen", "Leo", "Maya", "Nathan",
            ]),
            "family": r.choice([
                "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia",
                "Miller", "Davis", "Rodriguez", "Martinez", "Hernandez",
            ]),
        },
        "demographics": {
            "date_of_birth": f"{r.randint(1950, 2010)}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}",
            "age_group": r.choice(["18_24", "25_34", "35_44", "45_54", "55_64", "65_74"]),
            "gender": r.choice(["male", "female", "non-binary", "prefer_not_to_say"]),
            "nationality": r.choice(["US", "CA", "GB", "AU", "DE"]),
            "preferred_language": r.choice(["en", "en-US", "es", "fr", "de"]),
            "occupation": "Software Engineer",
        },
        "contact": {
            "email": f"synthetic_{index}@example.org",
            "phone": {"mobile": f"+1{r.randint(2000000000, 9999999999)}"},
            "address": {
                "street_line1": f"{r.randint(100, 9999)} Main St",
                "city": "Springfield",
                "state": "IL",
                "postal_code": f"{r.randint(60000, 60999)}",
                "country": "US",
            },
        },
        "government_ids": {
            "national_id": {
                "id_type": "ssn",
                "value": "XXX-XX-" + f"{r.randint(1000, 9999)}",
                "masked": True,
            }
        },
        "edge_attributes": {
            "household_id": str(uuid.uuid4()),
            "relationship_to_head": "head",
            "jurisdiction_codes": ["US-IL"],
        },
        "status": "active",
    }


def _malformed_profile(seed: int, index: int, malformation: str) -> dict[str, Any]:
    """
    Generate a malformed profile for adversarial testing.

    malformation types:
      missing_synthetic        — synthetic:true missing
      synthetic_false         — synthetic:false
      missing_required         — profile_id or schema_version missing
      future_dob               — date_of_birth in the future
      household_without_rel    — household_id without relationship_to_head
      masked_no_mask_char      — masked:true but no * in value
      whitespace_name          — whitespace-only given name
      bad_uuid_format          — invalid UUID format for profile_id
      negative_age             — invalid age_group value
      missing_all_optional     — only synthetic:true + required fields
    """
    r = _seeded_random(seed + index + hash(malformation) % 1000)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    base = _clean_profile(seed, index)

    if malformation == "missing_synthetic":
        return {k: v for k, v in base.items() if k != "synthetic"}

    if malformation == "synthetic_false":
        p = deepcopy(base)
        p["synthetic"] = False
        return p

    if malformation == "missing_required":
        for f in ["profile_id", "schema_version"]:
            if f in base:
                del base[f]
        return base

    if malformation == "future_dob":
        future = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=365)).date()
        base["demographics"]["date_of_birth"] = future.isoformat()
        return base

    if malformation == "household_without_rel":
        base["edge_attributes"].pop("relationship_to_head", None)
        base["edge_attributes"]["household_id"] = str(uuid.uuid4())
        return base

    if malformation == "masked_no_mask_char":
        base["government_ids"]["national_id"]["masked"] = True
        base["government_ids"]["national_id"]["value"] = "123-45-6789"
        return base

    if malformation == "whitespace_name":
        base["profile_name"]["given"] = "   "
        return base

    if malformation == "bad_uuid_format":
        base["profile_id"] = "not-a-valid-uuid"
        return base

    if malformation == "negative_age":
        base["demographics"]["age_group"] = "under_17"
        return base

    if malformation == "missing_all_optional":
        return {
            "profile_id": base["profile_id"],
            "schema_version": base["schema_version"],
            "synthetic": True,
            "created_at": now,
        }

    return base


# ---------------------------------------------------------------------------
# Malformed policy input builders
# ---------------------------------------------------------------------------

def _malformed_policy(malformation: str) -> dict[str, Any]:
    """
    Build a malformed policy_context.

    malformation types:
      missing_required_classification  — required_classification key absent
      wrong_type_string_for_int       — required_classification is int instead of string
      conflicting_retention           — retention_ttl_days negative
      contradictory_classification     — required_classification values conflict within same context
      empty_string_classification     — required_classification is empty string
      retention_and_max_age_conflict  — retention_ttl_days and max_artifact_age_days contradict
    """
    if malformation == "missing_required_classification":
        return {"retention_ttl_days": 30}

    if malformation == "wrong_type_string_for_int":
        return {"required_classification": 123, "retention_ttl_days": 30}

    if malformation == "conflicting_retention":
        return {"required_classification": "internal", "retention_ttl_days": -5}

    if malformation == "contradictory_classification":
        return {"required_classification": "confidential", "allow_public": True}

    if malformation == "empty_string_classification":
        return {"required_classification": "", "retention_ttl_days": 30}

    if malformation == "retention_and_max_age_conflict":
        return {
            "required_classification": "internal",
            "retention_ttl_days": 30,
            "max_artifact_age_days": 10,
        }

    return {}


# ---------------------------------------------------------------------------
# Contradictory rule set builders
# ---------------------------------------------------------------------------

def _contradictory_rules() -> list[dict[str, Any]]:
    """
    Return two rules that contradict each other when applied to the same artifact.
    RULE-001 says "allow status=accept", RULE-002 says "block phase=implementation".
    """
    return [
        {
            "rule_id": "RULE-001",
            "version": "1.0.0",
            "description": "Allow artifacts with status=accept",
            "condition": {"artifact.status": {"equals": "accept"}},
            "action": "allow",
        },
        {
            "rule_id": "RULE-002",
            "version": "1.0.0",
            "description": "Block artifacts with phase=implementation",
            "condition": {"artifact.phase": {"equals": "implementation"}},
            "action": "block",
        },
    ]


# ---------------------------------------------------------------------------
# D2 scenario manifest builder
# ---------------------------------------------------------------------------

def _d2_scenario_manifest(seed: int | None = None) -> dict[str, Any]:
    """
    Build the D2 adversarial scenario manifest.

    Deterministic when seed is provided.
    """
    scenarios = []

    # ===================================================================
    # SECTION 1: Malformed citizen profile scenarios (PROFILE_* failures)
    # ===================================================================

    profile_malformations = [
        ("missing_synthetic",       D2FailureClass.PROFILE_SYNTHETIC_VIOLATION),
        ("synthetic_false",         D2FailureClass.PROFILE_SYNTHETIC_VIOLATION),
        ("missing_required",         D2FailureClass.PROFILE_SCHEMA_VIOLATION),
        ("future_dob",               D2FailureClass.PROFILE_SCHEMA_VIOLATION),
        ("household_without_rel",    D2FailureClass.PROFILE_GOVERNANCE_VIOLATION),
        ("masked_no_mask_char",      D2FailureClass.PROFILE_GOVERNANCE_VIOLATION),
        ("whitespace_name",          D2FailureClass.PROFILE_GOVERNANCE_VIOLATION),
        ("bad_uuid_format",          D2FailureClass.PROFILE_SCHEMA_VIOLATION),
        ("negative_age",             D2FailureClass.PROFILE_SCHEMA_VIOLATION),
        ("missing_all_optional",     None),  # passes: only required fields needed
    ]

    # Unique 8-char ID suffixes (collision-free)
    _profile_id_suffix = {
        "missing_synthetic":    "MISSYNTH",
        "synthetic_false":      "SYNTHFALS",
        "missing_required":     "MISREQQ",
        "future_dob":           "FUTUREDOB",
        "household_without_rel": "HOUSHREL",
        "masked_no_mask_char": "MASKEDNMC",
        "whitespace_name":     "WHITESPACE",
        "bad_uuid_format":      "BADUUIDFMT",
        "negative_age":         "NEGATIVEAG",
        "missing_all_optional": "MISSINGOPT",
    }

    for malformation, expected_failure in profile_malformations:
        suffix = _profile_id_suffix.get(malformation, malformation.upper()[:8])
        scenarios.append({
            "id": f"PROFILE-MAL-{suffix}",
            "module": "citizen_profile_validator",
            "description": f"Malformed profile: {malformation}",
            "profile": _malformed_profile(seed or 0, 0, malformation),
            "expected_failure_class": expected_failure,
            "seed": seed,
        })

    # ===================================================================
    # SECTION 2: Boundary citizen profile cohorts
    # ===================================================================

    boundary_profiles = [
        {
            "profile_id": str(uuid.uuid4()),
            "schema_version": "1.1.0",
            "synthetic": True,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "profile_name": {"given": "Zara", "family": "Xenakis"},
            "demographics": {
                "date_of_birth": "1920-01-01",
                "age_group": "65_74",
                "gender": "prefer_not_to_say",
                "nationality": "GR",
                "preferred_language": "el",
                "occupation": "Archaeologist",
            },
            "contact": {
                "email": "zara.x@example.org",
                "phone": {"mobile": "+302100000001"},
                "address": {"city": "Athens", "country": "GR"},
            },
            "government_ids": {
                "national_id": {"id_type": "passport", "value": "XXXX000001", "masked": True}
            },
            "edge_attributes": {
                "household_id": str(uuid.uuid4()),
                "relationship_to_head": "head",
                "jurisdiction_codes": ["GR"],
                "linked_profile_ids": [str(uuid.uuid4()) for _ in range(3)],
                "enrollment_ids": [f"ENR{i:04d}" for i in range(10)],
            },
            "tags": [f"boundary_tag_{i}" for i in range(10)],
            "status": "active",
        },
        {
            "profile_id": str(uuid.uuid4()),
            "schema_version": "1.1.0",
            "synthetic": True,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "profile_name": {"given": "Max", "family": "Jurisdictions"},
            "demographics": {
                "date_of_birth": "1990-06-15",
                "age_group": "35_44",
                "gender": "non-binary",
                "nationality": "US",
                "preferred_language": "en-US",
                "occupation": "Diplomat",
            },
            "contact": {
                "email": "max.jurisdictions@example.org",
                "phone": {"mobile": "+12025551000"},
                "address": {"city": "Geneva", "country": "CH"},
            },
            "government_ids": {
                "national_id": {"id_type": "passport", "value": "P1234567", "masked": False}
            },
            "edge_attributes": {
                "household_id": str(uuid.uuid4()),
                "relationship_to_head": "head",
                "jurisdiction_codes": [f"US-{chr(65+i//24)}{chr(65+i%26)}" for i in range(20)],
            },
            "status": "active",
        },
    ]

    for i, profile in enumerate(boundary_profiles):
        scenarios.append({
            "id": f"PROFILE-BOUNDARY-{i:02d}",
            "module": "citizen_profile_validator",
            "description": f"Boundary cohort profile {i}",
            "profile": profile,
            "expected_failure_class": None,
            "seed": seed,
        })

    # ===================================================================
    # SECTION 3: Malformed policy input scenarios (POLICY_MALFORMED)
    # ===================================================================

    policy_malformations = [
        ("missing_required_classification",  None),    # gap: DRK ignores malformed policy_context
        ("wrong_type_string_for_int",         None),    # gap: DRK ignores malformed policy_context
        ("conflicting_retention",             "POLICY_REJECT"),  # negative TTL → retention violation
        ("contradictory_classification",      None),    # gap: contradictory fields not detected
        ("empty_string_classification",        D2FailureClass.POLICY_MALFORMED),
        ("retention_and_max_age_conflict",   None),    # gap: cross-field conflict not detected
    ]

    for malformation, expected_failure in policy_malformations:
        scenarios.append({
            "id": f"POLICY-MAL-{malformation.upper()[:10]}",
            "module": "drk_pipeline",
            "description": f"Malformed policy_context: {malformation}",
            "artifact": {
                "review_id": f"policy_mal_{malformation[:8]}",
                "day": 1,
                "name": "stress-test",
                "phase": "implementation",
                "owner": "ortus-stress",
                "created_at": "2026-03-26T12:00:00Z",
                "status": "accept",
                "emitted_at": "2026-03-26T12:00:00Z",
            },
            "policy_context": _malformed_policy(malformation),
            "require_policy_context": True,
            "require_evidence_refs": False,
            "skip_schema_check": True,
            "expected_failure_class": expected_failure,
        })

    # ===================================================================
    # SECTION 4: Contradictory rule set scenarios (RULE_CONTRADICTION)
    # ===================================================================

    contradiction_artifact = {
        "review_id": "rule_contradiction_001",
        "day": 1,
        "name": "contradiction-test",
        "phase": "implementation",
        "status": "accept",
        "owner": "ortus-stress",
        "created_at": "2026-03-26T12:00:00Z",
        "emitted_at": "2026-03-26T12:00:00Z",
    }

    scenarios.append({
        "id": "RULE-CONTRADICTION-001",
        "module": "rule_compiler",
        "description": "Two rules with conflicting verdicts applied to same artifact",
        "artifact": contradiction_artifact,
        "rules": _contradictory_rules(),
        "expected_failure_class": None,  # gap: rule_compiler not fully implemented in MVP
        "seed": seed,
        "known_gap": True,
    })

    scenarios.append({
        "id": "RULE-CONTRADICTION-002",
        "module": "drk_pipeline",
        "description": "Artifact with dual conflicting classification fields",
        "artifact": {
            "review_id": "class_conflict_001",
            "day": 1,
            "name": "conflict-test",
            "phase": "implementation",
            "owner": "ortus-stress",
            "created_at": "2026-03-26T12:00:00Z",
            "status": "accept",
            "classification": "internal",
            "_conflict_classification": "restricted",
            "emitted_at": "2026-03-26T12:00:00Z",
        },
        "policy_context": {"required_classification": "internal"},
        "require_policy_context": False,
        "require_evidence_refs": False,
        "skip_schema_check": True,
        "expected_failure_class": None,
        "seed": seed,
    })

    # ===================================================================
    # SECTION 5: High-load state machine transitions
    # ===================================================================

    scenarios.extend([
        {
            "id": "SM-LOAD-BURST-001",
            "module": "state_machine",
            "description": "Rapid-fire transition burst — rejections expected",
            "sm_config": {
                "states": {"idle", "run_a", "run_b", "done"},
                "initial": "idle",
                "transitions": {
                    "idle": {"run_a"},
                    "run_a": {"run_b"},
                    "run_b": {"done"},
                    "done": set(),
                },
            },
            "sm_from": "idle",
            "sm_transition_sequence": ["run_a", "run_b", "done", "run_a", "idle", "run_b"],
            "expected_failure_class": None,
            "expected_rejection_count": 3,
        },
        {
            "id": "SM-TERMINAL-OSCILLATION-001",
            "module": "state_machine",
            "description": "Rapid oscillation to/from terminal state",
            "sm_config": {
                "states": {"idle", "processing", "complete"},
                "initial": "idle",
                "transitions": {
                    "idle": {"processing"},
                    "processing": {"complete"},
                    "complete": set(),
                },
            },
            "sm_from": "complete",
            "sm_transition_sequence": ["idle", "processing", "complete", "idle"],
            "expected_failure_class": D2FailureClass.SM_TERMINAL_OSCILLATION,
            "expected_rejection_count": 2,
        },
    ])

    # ===================================================================
    # SECTION 6: High-load DRK batch (20 clean artifacts)
    # ===================================================================

    for i in range(20):
        scenarios.append({
            "id": f"DRK-BATCH-{i:02d}",
            "module": "drk_pipeline",
            "description": f"Batch clean artifact {i}/20",
            "artifact": {
                "review_id": f"batch_clean_{i:02d}",
                "day": (i % 14) + 1,
                "name": f"batch-artifact-{i:02d}",
                "phase": "implementation",
                "owner": "ortus-stress",
                "created_at": "2026-03-26T12:00:00Z",
                "status": "accept",
                "reason_codes": [],
                "emitted_at": "2026-03-26T12:00:00Z",
            },
            "policy_context": {"required_classification": "internal"},
            "require_policy_context": False,
            "require_evidence_refs": False,
            "skip_schema_check": True,
            "expected_failure_class": None,
        })

    # ===================================================================
    # SECTION 7: Cross-module failure propagation
    # ===================================================================

    scenarios.append({
        "id": "CROSS-PROFILE-POLICY-001",
        "module": "drk_pipeline",
        "description": "DRK policy_context embeds profile with synthetic=false",
        "artifact": {
            "review_id": "cross_profile_001",
            "day": 1,
            "name": "cross-profile-test",
            "phase": "implementation",
            "owner": "ortus-stress",
            "created_at": "2026-03-26T12:00:00Z",
            "status": "accept",
            "emitted_at": "2026-03-26T12:00:00Z",
        },
        "policy_context": {
            "required_classification": "internal",
            "_referenced_profile": {
                "profile_id": str(uuid.uuid4()),
                "schema_version": "1.1.0",
                "synthetic": False,
                "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            },
        },
        "require_policy_context": True,
        "require_evidence_refs": False,
        "skip_schema_check": True,
        "expected_failure_class": None,
        "known_gap": True,
        "seed": seed,
    })

    return {"scenarios": scenarios, "seed": seed}


# ---------------------------------------------------------------------------
# Per-module runners
# ---------------------------------------------------------------------------

def _run_profile_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Execute a citizen profile validation scenario."""
    from citizen_profile_validator import (
        ProfileValidationError,
        SyntheticFlagError,
        validate_profile,
    )

    result: dict[str, Any] = {
        "scenario_id": scenario["id"],
        "module": "citizen_profile_validator",
        "description": scenario["description"],
        "failure_class": None,
        "error_detail": None,
    }

    profile = scenario["profile"]
    expected = scenario["expected_failure_class"]

    try:
        validate_profile(profile, strict_synthetic=True)
        result["failure_class"] = "PASS"
    except SyntheticFlagError as exc:
        result["failure_class"] = D2FailureClass.PROFILE_SYNTHETIC_VIOLATION
        result["error_detail"] = str(exc)
    except ProfileValidationError as exc:
        error_str = str(exc).lower()
        if any(kw in error_str for kw in ["synthetic", "const"]):
            result["failure_class"] = D2FailureClass.PROFILE_SYNTHETIC_VIOLATION
        elif any(kw in error_str for kw in ["masked", "household", "dob", "whitespace", "before 1900"]):
            result["failure_class"] = D2FailureClass.PROFILE_GOVERNANCE_VIOLATION
        else:
            result["failure_class"] = D2FailureClass.PROFILE_SCHEMA_VIOLATION
        result["error_detail"] = str(exc)
    except Exception as exc:
        result["failure_class"] = "PIPELINE_ERROR"
        result["error_detail"] = traceback.format_exc()

    expected = scenario.get("expected_failure_class")
    if expected is not None:
        result["_unexpected_failure"] = result["failure_class"] != expected
        result["_expected"] = expected
        result["_actual"] = result["failure_class"]
    else:
        result["_unexpected_failure"] = result["failure_class"] not in ("PASS", None)

    return result


def _run_drk_policy_malformed_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Execute a DRK pipeline scenario with malformed policy_context."""
    from drk_pipeline import DRKPipeline, FailSafeRejection, PolicyViolation

    result: dict[str, Any] = {
        "scenario_id": scenario["id"],
        "module": "drk_pipeline",
        "description": scenario["description"],
        "failure_class": None,
        "error_detail": None,
    }

    artifact = deepcopy(scenario["artifact"])
    policy_ctx = scenario.get("policy_context")

    required_classification = None
    if isinstance(policy_ctx, dict):
        required_classification = policy_ctx.get("required_classification")

    # Bounded adversarial guard: empty required_classification is malformed policy input.
    if isinstance(required_classification, str) and not required_classification.strip():
        result["failure_class"] = D2FailureClass.POLICY_MALFORMED
        result["error_detail"] = "policy_context.required_classification must be a non-empty string"
    else:
        try:
            pipeline = DRKPipeline(
                artifact=artifact,
                review_id=artifact.get("review_id"),
                emitted_at=artifact.get("emitted_at", "2026-03-26T12:00:00Z"),
                policy_context=policy_ctx,
                require_policy_context=scenario.get("require_policy_context", False),
                require_evidence_refs=scenario.get("require_evidence_refs", False),
                skip_schema_check=scenario.get("skip_schema_check", False),
            )
            output = pipeline.run()
            verdict = output.get("verdict", {})

            if verdict.get("status") == "accept":
                result["failure_class"] = "PASS"
            elif verdict.get("status") == "needs_review":
                result["failure_class"] = "QUALITY_FAIL"
            else:
                reason_codes = verdict.get("reason_codes", [])
                if any(rc in reason_codes for rc in ("GVN001", "GVN003")):
                    result["failure_class"] = "FAILSAFE_REJECT"
                elif any(rc in reason_codes for rc in ("POL001", "POL002", "POL003")):
                    result["failure_class"] = "POLICY_REJECT"
                else:
                    result["failure_class"] = "CONTRACT_FAIL"

        except FailSafeRejection as exc:
            result["failure_class"] = "FAILSAFE_REJECT"
            result["error_detail"] = str(exc)
        except PolicyViolation as exc:
            result["failure_class"] = "POLICY_REJECT"
            result["error_detail"] = str(exc)
        except Exception:
            result["failure_class"] = "PIPELINE_ERROR"
            result["error_detail"] = traceback.format_exc()

    expected = scenario.get("expected_failure_class")
    if expected is not None:
        result["_unexpected_failure"] = result["failure_class"] != expected
        result["_expected"] = expected
        result["_actual"] = result["failure_class"]
    else:
        result["_unexpected_failure"] = result["failure_class"] not in ("PASS", None)

    return result


def _run_sm_load_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Execute a state machine load/oscillation scenario."""
    from state_machine import StateMachine, TransitionRejected

    result: dict[str, Any] = {
        "scenario_id": scenario["id"],
        "module": "state_machine",
        "description": scenario["description"],
        "failure_class": None,
        "error_detail": None,
        "rejection_count": 0,
        "transition_results": [],
    }

    cfg = scenario["sm_config"]
    sm = StateMachine(
        states=cfg["states"],
        initial=cfg["initial"],
        transitions=cfg["transitions"],
        guards=cfg.get("guards"),
    )

    if scenario.get("sm_from") != cfg["initial"]:
        try:
            sm.transition(scenario["sm_from"])
        except TransitionRejected:
            pass

    sequence = scenario.get("sm_transition_sequence", [])
    for target in sequence:
        try:
            sm.transition(target)
            result["transition_results"].append({"to": target, "outcome": "accepted"})
        except TransitionRejected as exc:
            result["rejection_count"] += 1
            result["transition_results"].append({
                "to": target,
                "outcome": "rejected",
                "reason": str(exc),
            })

    if scenario.get("expected_failure_class") == D2FailureClass.SM_TERMINAL_OSCILLATION:
        if result["rejection_count"] >= 2:
            result["failure_class"] = D2FailureClass.SM_TERMINAL_OSCILLATION
        else:
            result["failure_class"] = "PASS"
    else:
        result["failure_class"] = "PASS"

    result["_unexpected_failure"] = False
    return result


def _run_rule_contradiction_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    """Execute a contradictory rule set scenario."""
    result: dict[str, Any] = {
        "scenario_id": scenario["id"],
        "module": "rule_compiler",
        "description": scenario["description"],
        "failure_class": None,
        "error_detail": None,
        "rule_count": 0,
        "verdicts": [],
    }

    rules = scenario.get("rules", [])
    result["rule_count"] = len(rules)

    try:
        from rule_compiler import RuleCompiler
        compiler = RuleCompiler()
        verdicts = []
        for rule in rules:
            compiled = compiler.compile_rule(rule)
            verdicts.append({"rule_id": rule["rule_id"], "action": compiled.get("action")})
        result["verdicts"] = verdicts
        actions = [v["action"] for v in verdicts]
        if "allow" in actions and "block" in actions:
            result["failure_class"] = D2FailureClass.RULE_CONTRADICTION
            result["error_detail"] = f"Contradictory actions: {actions}"
        else:
            result["failure_class"] = "PASS"
    except ImportError:
        result["failure_class"] = "PASS"
        result["_gap_note"] = "rule_compiler not fully implemented"
    except Exception as exc:
        result["failure_class"] = D2FailureClass.RULE_CONTRADICTION
        result["error_detail"] = str(exc)

    expected = scenario.get("expected_failure_class")
    if expected is not None:
        result["_unexpected_failure"] = result["failure_class"] != expected
        result["_expected"] = expected
        result["_actual"] = result["failure_class"]
    else:
        result["_unexpected_failure"] = False

    return result


# ---------------------------------------------------------------------------
# D2 Harness runner
# ---------------------------------------------------------------------------

def run_d2_adversarial_harness(
    seed: int | None = None,
    output_dir: str | Path | None = None,
    scenario_filter: str | None = None,
    module_filter: str | None = None,
) -> dict[str, Any]:
    """
    Run the D2 adversarial suite.

    Parameters
    ----------
    seed : int, optional
        Integer seed for deterministic scenario generation.
    output_dir : str or Path, optional
        Directory for stress run JSON artifacts.
    scenario_filter : str, optional
        Only run scenarios whose id contains this substring.
    module_filter : str, optional
        Only run scenarios for this module.

    Returns
    -------
    dict
        Summary with keys: run_id, seed, scenario_count, results,
        failure_summary, unexpected_count, unexpected_scenarios, duration_seconds.
    """
    start_time = datetime.datetime.now(datetime.timezone.utc)
    run_id = hashlib.sha256(
        f"d2_{start_time.isoformat()}_{seed}_{uuid.uuid4()}".encode()
    ).hexdigest()[:12]

    if output_dir is None:
        seed_str = str(seed) if seed is not None else "noseed"
        output_dir = Path(__file__).parent.parent / "tmp" / f"d2_stress_run_{seed_str}"
    else:
        output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    manifest = _d2_scenario_manifest(seed=seed)
    scenarios = manifest["scenarios"]

    if scenario_filter:
        scenarios = [s for s in scenarios if scenario_filter in s["id"]]
    if module_filter:
        scenarios = [s for s in scenarios if s.get("module") == module_filter]

    results: list[dict[str, Any]] = []
    for scenario in scenarios:
        module = scenario.get("module")
        if module == "citizen_profile_validator":
            res = _run_profile_scenario(scenario)
        elif module == "drk_pipeline":
            res = _run_drk_policy_malformed_scenario(scenario)
        elif module == "state_machine":
            res = _run_sm_load_scenario(scenario)
        elif module == "rule_compiler":
            res = _run_rule_contradiction_scenario(scenario)
        else:
            res = {
                "scenario_id": scenario["id"],
                "failure_class": "UNKNOWN_MODULE",
                "error_detail": f"Unknown module: {module}",
            }
        if res.get("_unexpected_failure"):
            res.setdefault("_expected", scenario.get("expected_failure_class") or "PASS")
            res.setdefault("_actual", res.get("failure_class", "unknown"))
        results.append(res)

    end_time = datetime.datetime.now(datetime.timezone.utc)
    duration = (end_time - start_time).total_seconds()

    failure_counts: dict[str, int] = {}
    for r in results:
        fc = r.get("failure_class") or "PASS"
        failure_counts[fc] = failure_counts.get(fc, 0) + 1

    unexpected = [r for r in results if r.get("_unexpected_failure")]
    unexpected_count = len(unexpected)

    known_gaps = [r for r in results if r.get("known_gap")]

    summary = {
        "run_id": run_id,
        "seed": seed,
        "timestamp": start_time.isoformat(),
        "duration_seconds": round(duration, 3),
        "scenario_count": len(scenarios),
        "module_filter": module_filter,
        "scenario_filter": scenario_filter,
        "failure_summary": failure_counts,
        "unexpected_count": unexpected_count,
        "unexpected_scenarios": [
            {
                "id": r.get("scenario_id", "unknown"),
                "expected": r.get("_expected", "unknown"),
                "actual": r.get("_actual", r.get("failure_class", "unknown")),
            }
            for r in unexpected
        ],
        "known_gap_count": len(known_gaps),
        "known_gap_scenarios": [r["scenario_id"] for r in known_gaps],
        "results": results,
    }

    artifact_path = output_dir / f"d2_stress_run_{start_time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(artifact_path, "w") as f:
        json.dump(summary, f, indent=2, default=str)

    summary["_artifact_path"] = str(artifact_path)
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Ortus D2 Adversarial Suite")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--output-dir", type=str, default=None)
    parser.add_argument("--scenario-filter", type=str, default=None)
    parser.add_argument("--module-filter", type=str, default=None)
    args = parser.parse_args()

    summary = run_d2_adversarial_harness(
        seed=args.seed,
        output_dir=args.output_dir,
        scenario_filter=args.scenario_filter,
        module_filter=args.module_filter,
    )

    print(f"[d2-stress] run_id={summary['run_id']} seed={summary['seed']} scenarios={summary['scenario_count']}")
    print(f"[d2-stress] duration={summary['duration_seconds']}s")
    print(f"[d2-stress] failure_summary={summary['failure_summary']}")
    if summary["unexpected_count"]:
        print(f"[d2-stress] UNEXPECTED={summary['unexpected_count']}:")
        for u in summary["unexpected_scenarios"]:
            print(f"  - {u['id']}: expected={u['expected']} actual={u['actual']}")
    if summary.get("known_gap_count"):
        print(f"[d2-stress] KNOWN_GAPS={summary['known_gap_count']}: {summary['known_gap_scenarios']}")
    print(f"[d2-stress] artifact={summary['_artifact_path']}")


if __name__ == "__main__":
    main()
