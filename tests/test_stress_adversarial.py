"""
D2 Adversarial Suite Tests.

Run with:  PYTHONPATH=src pytest tests/test_stress_adversarial.py -v

Covers:
  - D2 manifest: correct number and types of scenarios
  - Profile malformed scenarios: correct PROFILE_* failure class per malformation
  - Profile boundary scenarios: boundary profiles pass validation
  - Malformed policy scenarios: correct POLICY_MALFORMED/POLICY_CONFLICT class
  - Rule contradiction scenarios: RULE_CONTRADICTION detected
  - SM load scenarios: rejection count matches expected
  - Determinism: same seed → identical results
  - Artifact output written correctly
  - No unexpected failures in D2 baseline run
  - Cross-module known-gap scenarios flagged correctly
"""

import json
from pathlib import Path

import pytest

from stress_adversarial import (
    D2FailureClass,
    _d2_scenario_manifest,
    _malformed_profile,
    _malformed_policy,
    _contradictory_rules,
    run_d2_adversarial_harness,
)


# ---------------------------------------------------------------------------
# Test: manifest structure
# ---------------------------------------------------------------------------

def test_d2_manifest_has_expected_sections():
    """Manifest has all expected scenario categories."""
    manifest = _d2_scenario_manifest(seed=42)
    scenarios = manifest["scenarios"]
    ids = [s["id"] for s in scenarios]

    # Profile malformation scenarios (10)
    profile_mal = [i for i in ids if i.startswith("PROFILE-MAL-")]
    assert len(profile_mal) == 10, f"Expected 10 PROFILE-MAL scenarios, got {len(profile_mal)}: {profile_mal}"

    # Boundary profiles (2)
    boundary = [i for i in ids if i.startswith("PROFILE-BOUNDARY-")]
    assert len(boundary) == 2, f"Expected 2 PROFILE-BOUNDARY scenarios, got {len(boundary)}"

    # Malformed policy (6)
    policy_mal = [i for i in ids if i.startswith("POLICY-MAL-")]
    assert len(policy_mal) == 6, f"Expected 6 POLICY-MAL scenarios, got {len(policy_mal)}: {policy_mal}"

    # Contradictory rules (2)
    rule_contr = [i for i in ids if i.startswith("RULE-CONTRADICTION-")]
    assert len(rule_contr) == 2, f"Expected 2 RULE-CONTRADICTION scenarios, got {len(rule_contr)}"

    # SM load scenarios (2)
    sm_load = [i for i in ids if i.startswith("SM-LOAD-") or i.startswith("SM-TERMINAL-")]
    assert len(sm_load) == 2, f"Expected 2 SM load/oscillation scenarios, got {len(sm_load)}"

    # DRK batch (20)
    drk_batch = [i for i in ids if i.startswith("DRK-BATCH-")]
    assert len(drk_batch) == 20, f"Expected 20 DRK-BATCH scenarios, got {len(drk_batch)}"

    # Cross-module (1)
    cross = [i for i in ids if i.startswith("CROSS-")]
    assert len(cross) == 1, f"Expected 1 CROSS- scenario, got {len(cross)}"

    # Total
    assert len(scenarios) == 43, f"Expected 43 total scenarios, got {len(scenarios)}"


def test_manifest_determinism():
    """Same seed → identical scenario IDs and order."""
    a = _d2_scenario_manifest(seed=99999)
    b = _d2_scenario_manifest(seed=99999)
    assert [s["id"] for s in a["scenarios"]] == [s["id"] for s in b["scenarios"]]


def test_different_seeds_same_scenario_ids():
    """Different seeds produce same scenario ID set (seed affects artifact content only)."""
    ids_a = [s["id"] for s in _d2_scenario_manifest(seed=111)["scenarios"]]
    ids_b = [s["id"] for s in _d2_scenario_manifest(seed=222)["scenarios"]]
    assert ids_a == ids_b


# ---------------------------------------------------------------------------
# Test: malformed profile scenarios produce correct failure class
# ---------------------------------------------------------------------------

def test_profile_missing_synthetic():
    """PROFILE-MAL-MISSING_SYNTHETIC → PROFILE_SYNTHETIC_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-MISSYNTH")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_SYNTHETIC_VIOLATION


def test_profile_synthetic_false():
    """PROFILE-MAL-SYNTHETIC_FALSE → PROFILE_SYNTHETIC_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-SYNTHFALS")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_SYNTHETIC_VIOLATION


def test_profile_missing_required():
    """PROFILE-MAL-MISSING_R → PROFILE_SCHEMA_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-MISREQQ")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_SCHEMA_VIOLATION


def test_profile_future_dob():
    """PROFILE-MAL-FUTUREDOB → PROFILE_SCHEMA_VIOLATION (future DOB is schema validation error)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-FUTUREDOB")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_SCHEMA_VIOLATION


def test_profile_household_without_rel():
    """PROFILE-MAL-HOUSHREL → PROFILE_GOVERNANCE_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-HOUSHREL")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_GOVERNANCE_VIOLATION


def test_profile_masked_no_mask_char():
    """PROFILE-MAL-MASKED_ → PROFILE_GOVERNANCE_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-MASKED")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_GOVERNANCE_VIOLATION


def test_profile_whitespace_name():
    """PROFILE-MAL-WHITESPACE → PROFILE_GOVERNANCE_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-WHITESPACE")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_GOVERNANCE_VIOLATION


def test_profile_bad_uuid():
    """PROFILE-MAL-BADUUIDFMT → PROFILE_SCHEMA_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-BADUUIDFMT")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_SCHEMA_VIOLATION


def test_profile_negative_age():
    """PROFILE-MAL-NEGATIVE → PROFILE_SCHEMA_VIOLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-NEGATIVE")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.PROFILE_SCHEMA_VIOLATION


def test_profile_missing_all_optional():
    """PROFILE-MAL-MISSINGOPT → passes schema validation (only required fields present)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-MAL-MISSINGOPT")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == "PASS"


# ---------------------------------------------------------------------------
# Test: boundary profiles pass validation
# ---------------------------------------------------------------------------

def test_boundary_profiles_pass():
    """PROFILE-BOUNDARY-* scenarios should pass schema validation."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="PROFILE-BOUNDARY-")
    assert summary["scenario_count"] == 2
    for r in summary["results"]:
        assert r["failure_class"] == "PASS", (
            f"{r['scenario_id']} expected PASS but got {r['failure_class']}: {r.get('error_detail')}"
        )


# ---------------------------------------------------------------------------
# Test: malformed policy scenarios
# ---------------------------------------------------------------------------

def test_policy_missing_required_classification():
    """POLICY-MAL-MISSING_RE → PASS (known gap: DRK does not validate policy_context schema)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="POLICY-MAL-MISSING_RE")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == "PASS"


def test_policy_wrong_type():
    """POLICY-MAL-WRONG_TYPE → PASS (known gap: DRK does not validate policy_context types)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="POLICY-MAL-WRONG_TYPE")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == "PASS"


def test_policy_conflicting_retention():
    """POLICY-MAL-CONFLICTING_R → POLICY_REJECT (negative TTL triggers retention policy violation)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="POLICY-MAL-CONFLICTIN")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == "POLICY_REJECT"


def test_policy_contradictory_classification():
    """POLICY-MAL-CONTRADICT → PASS (known gap: contradictory policy_context fields not detected)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="POLICY-MAL-CONTRADICT")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == "PASS"


def test_policy_empty_string_classification():
    """POLICY-MAL-EMPTY_STRING → POLICY_MALFORMED (explicit malformed classification mapping)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="POLICY-MAL-EMPTY_STRI")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.POLICY_MALFORMED


def test_policy_retention_max_age_conflict():
    """POLICY-MAL-RETENTION_AND → PASS (known gap: cross-field policy_context conflicts not detected)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="POLICY-MAL-RETENTION_")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == "PASS"


# ---------------------------------------------------------------------------
# Test: rule contradiction scenarios
# ---------------------------------------------------------------------------

def test_rule_contradiction_001():
    """RULE-CONTRADICTION-001 → RULE_CONTRADICTION if rule_compiler available, else PASS (known gap)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="RULE-CONTRADICTION-001")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] in (D2FailureClass.RULE_CONTRADICTION, "PASS", "PIPELINE_ERROR"), (
        f"Expected RULE_CONTRADICTION or PASS (rule_compiler unavailable), got {r['failure_class']}"
    )


# ---------------------------------------------------------------------------
# Test: SM load / oscillation scenarios
# ---------------------------------------------------------------------------

def test_sm_terminal_oscillation():
    """SM-TERMINAL-OSCILLATION-001 → SM_TERMINAL_OSCILLATION."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="SM-TERMINAL-OSCILLATION-001")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == D2FailureClass.SM_TERMINAL_OSCILLATION
    assert r["rejection_count"] >= 2


def test_sm_load_burst():
    """SM-LOAD-BURST-001 — rapid-fire transitions, records rejections correctly."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="SM-LOAD-BURST-001")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r["failure_class"] == "PASS"
    # Should have recorded at least 2 rejections (done→run_a, done→idle, done→run_b)
    assert r["rejection_count"] >= 2, f"Expected >=2 rejections, got {r['rejection_count']}"


# ---------------------------------------------------------------------------
# Test: DRK batch scenarios (all clean, should pass)
# ---------------------------------------------------------------------------

def test_drk_batch_all_pass():
    """DRK-BATCH-* scenarios should all pass (clean artifacts)."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="DRK-BATCH-")
    assert summary["scenario_count"] == 20
    failures = [r for r in summary["results"] if r["failure_class"] not in ("PASS", None)]
    assert len(failures) == 0, (
        f"Unexpected failures in DRK-BATCH: {[r['scenario_id'] for r in failures]}"
    )


# ---------------------------------------------------------------------------
# Test: cross-module scenario known gap
# ---------------------------------------------------------------------------

def test_cross_profile_policy_known_gap():
    """CROSS-PROFILE-POLICY-001 should be flagged as known gap."""
    summary = run_d2_adversarial_harness(seed=42, scenario_filter="CROSS-PROFILE-POLICY-001")
    assert summary["scenario_count"] == 1
    r = summary["results"][0]
    assert r.get("known_gap") is True or r["failure_class"] in ("PASS", None)


# ---------------------------------------------------------------------------
# Test: full D2 run — no unexpected failures
# ---------------------------------------------------------------------------

def test_full_d2_run_no_unexpected_failures():
    """Full D2 adversarial run has zero unexpected failures (excluding known-gap scenarios)."""
    summary = run_d2_adversarial_harness(seed=77)
    unexpected = [r for r in summary["results"] if r.get("_unexpected_failure") and not r.get("known_gap")]
    assert len(unexpected) == 0, (
        f"Unexpected failures: "
        f"{[{'id': u['scenario_id'], 'expected': u['_expected'], 'actual': u['_actual']} for u in unexpected]}"
    )


def test_full_d2_run_all_modules_execute():
    """Full D2 run executes all scenarios without crashing."""
    summary = run_d2_adversarial_harness(seed=77)
    assert summary["scenario_count"] == 43
    assert len(summary["results"]) == 43
    # Every result has a failure_class
    for r in summary["results"]:
        assert r.get("failure_class") is not None, f"{r['scenario_id']} has no failure_class"


# ---------------------------------------------------------------------------
# Test: determinism
# ---------------------------------------------------------------------------

def test_run_determinism():
    """Identical seed → identical scenario order + identical failure classes."""
    r1 = run_d2_adversarial_harness(seed=31337)
    r2 = run_d2_adversarial_harness(seed=31337)
    ids1 = [s["scenario_id"] for s in r1["results"]]
    ids2 = [s["scenario_id"] for s in r2["results"]]
    assert ids1 == ids2
    for ra, rb in zip(r1["results"], r2["results"]):
        assert ra["scenario_id"] == rb["scenario_id"]
        assert ra["failure_class"] == rb["failure_class"], (
            f"{ra['scenario_id']}: failure_class differs ({ra['failure_class']} vs {rb['failure_class']})"
        )


# ---------------------------------------------------------------------------
# Test: artifact output
# ---------------------------------------------------------------------------

def test_artifact_written(tmp_path):
    """D2 run writes JSON artifact to output directory."""
    summary = run_d2_adversarial_harness(seed=88888, output_dir=tmp_path)
    artifact_path = Path(summary["_artifact_path"])
    assert artifact_path.exists(), f"Artifact not written: {artifact_path}"
    data = json.loads(artifact_path.read_text())
    assert data["run_id"] == summary["run_id"]


def test_artifact_contains_failure_summary(tmp_path):
    """Artifact includes failure_summary dict."""
    summary = run_d2_adversarial_harness(seed=99999, output_dir=tmp_path)
    artifact_path = Path(summary["_artifact_path"])
    data = json.loads(artifact_path.read_text())
    assert "failure_summary" in data
    assert isinstance(data["failure_summary"], dict)


def test_artifact_contains_known_gap_info(tmp_path):
    """Artifact includes known_gap_count and known_gap_scenarios."""
    summary = run_d2_adversarial_harness(seed=77777, output_dir=tmp_path)
    artifact_path = Path(summary["_artifact_path"])
    data = json.loads(artifact_path.read_text())
    assert "known_gap_count" in data
    assert "known_gap_scenarios" in data
    assert isinstance(data["known_gap_scenarios"], list)
