"""
Tests for the rule registry and built-in pilot pack.
"""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.models.permit import (
    ApplicantInfo, PermitApplication, PermitDetails, PermitType, PropertyInfo,
)
from src.permits.rule_registry import (
    clear, is_fallback, load, register, _build_pilot_pack,
)
from src.permits.rules_precheck import _DEFAULT_RULES, run_precheck


@pytest.fixture(autouse=True)
def _clear_registry():
    """Each test starts with an empty registry so registrations don't leak."""
    clear()
    yield
    clear()


def _make_app(permit_type: PermitType, municipality: str = "springfield-il", **details_kwargs) -> PermitApplication:
    applicant = ApplicantInfo(
        applicant_id="c1", full_name="Jane", address="123 Main",
        municipality_id=municipality,
    )
    prop_kwargs = {
        k: details_kwargs.pop(k)
        for k in ("is_corner_lot", "is_historic_district", "zoning_district", "lot_size_sqft")
        if k in details_kwargs
    }
    prop = PropertyInfo(parcel_id="p1", address="123 Main", **prop_kwargs)
    base = {"permit_type": permit_type, "description": "test"}
    base.update(details_kwargs)
    details = PermitDetails(**base)
    return PermitApplication.create_new(permit_type, applicant, prop, details, municipality)


# ===========================================================================
# Registry mechanics
# ===========================================================================

class TestRegistry:
    def test_register_and_load(self):
        rule_ir = _build_pilot_pack("fence")
        register("custom-town", "fence", rule_ir)

        loaded = load("custom-town", "fence")
        assert loaded is rule_ir

    def test_load_fallback(self):
        loaded = load("unknown-town", "fence")
        assert is_fallback(loaded)
        # Pilot pack carries a fallback marker in compilation_metadata warnings.
        assert "fallback_pilot_pack" in loaded.compilation_metadata.warnings
        assert loaded.document_id.startswith("pilot_pack_")

    def test_registered_is_not_fallback(self):
        # A registered custom RuleIR should not report as fallback — swap the
        # document_id prefix to simulate a non-pilot doc.
        from dataclasses import replace
        pilot = _build_pilot_pack("fence")
        custom = replace(
            pilot,
            document_id="custom-town::fence::v1",
            compilation_metadata=replace(pilot.compilation_metadata, warnings=[]),
        )
        register("custom-town", "fence", custom)

        loaded = load("custom-town", "fence")
        assert not is_fallback(loaded)


# ===========================================================================
# Pilot pack semantics (fence)
# ===========================================================================

class TestPilotPackFence:
    def test_pilot_pack_fence(self):
        """Compliant facts → every fence rule verdict is accept."""
        rule_ir = _build_pilot_pack("fence")
        facts = {
            "fence_height_ft": 6.0,
            "fence_material": "cedar",
            "fence_location": "rear",
            "is_corner_lot": False,
            "is_historic_district": False,
        }
        verdicts = rule_ir.evaluate_all(facts)
        assert all(v.verdict == "accept" for v in verdicts), [
            (v.rule_id, v.verdict) for v in verdicts
        ]

    def test_pilot_pack_fence_violation(self):
        """Non-compliant facts surface as reject verdicts on the appropriate rules."""
        rule_ir = _build_pilot_pack("fence")
        facts = {
            "fence_height_ft": 9.0,            # over height
            "fence_material": "barbed_wire",   # prohibited
            "fence_location": "front",
            "is_corner_lot": True,             # corner + front = violation
            "is_historic_district": True,      # historic = advisory reject
        }
        verdicts = {v.rule_id: v for v in rule_ir.evaluate_all(facts)}

        assert verdicts["R:fence:height_limit"].verdict == "reject"
        assert verdicts["R:fence:material_restriction"].verdict == "reject"
        assert verdicts["R:fence:corner_lot_setback"].verdict == "reject"
        assert verdicts["R:fence:historic_review"].verdict == "reject"


# ===========================================================================
# Legacy parity — pilot pack and _DEFAULT_RULES must agree on the same facts
# ===========================================================================

def _facts_for(permit_type: PermitType, **overrides) -> dict:
    """Fully populated fact dict for parity testing. Ensures keys exist for
    both the legacy (dict.get with fallback) and Rule IR (missing-field-fail)
    evaluation paths."""
    facts: dict = {
        "applicant_id": "c1",
        "municipality_id": "m1",
        "permit_type": permit_type.value,
        "parcel_id": "p1",
        "zoning_district": "R-1",
        "is_corner_lot": False,
        "is_historic_district": False,
        "estimated_cost": 1000.0,
    }
    if permit_type == PermitType.FENCE:
        facts.update({
            "fence_height_ft": 6.0,
            "fence_material": "cedar",
            "fence_location": "rear",
        })
    elif permit_type == PermitType.SHED:
        facts.update({
            "shed_size_sqft": 150.0,
            "shed_distance_from_property_line_ft": 6.0,
        })
    elif permit_type == PermitType.WINDOW_REPLACEMENT:
        facts.update({
            "window_count": 3,
            "window_location": "rear",
            "is_historic_window_style": False,
        })
    elif permit_type == PermitType.GARAGE_DOOR_REPLACEMENT:
        facts.update({
            "garage_door_facing_street": False,
            "garage_door_material": "steel",
        })
    facts.update(overrides)
    return facts


_PARITY_SCENARIOS = {
    PermitType.FENCE: [
        {},  # all compliant
        {"fence_height_ft": 8.0},  # over-height violation
        {"fence_material": "barbed_wire"},
        {"is_corner_lot": True, "fence_location": "front"},
        {"is_historic_district": True},
    ],
    PermitType.SHED: [
        {},
        {"shed_size_sqft": 250.0},
        {"shed_distance_from_property_line_ft": 3.0},
        {"is_historic_district": True},
    ],
    PermitType.WINDOW_REPLACEMENT: [
        {},
        {"is_historic_district": True, "is_historic_window_style": False},
        {"is_historic_district": True, "is_historic_window_style": True},
    ],
    PermitType.GARAGE_DOOR_REPLACEMENT: [
        {},
        {"is_historic_district": True},
        {"garage_door_facing_street": True},
        {"garage_door_facing_street": True, "is_historic_district": True},
    ],
}


class TestLegacyParity:
    @pytest.mark.parametrize("permit_type", list(_PARITY_SCENARIOS.keys()))
    def test_pilot_pack_matches_legacy(self, permit_type):
        """For each permit type, every scenario must yield the same pass/fail
        pattern under both the Rule IR pilot pack and the legacy _DEFAULT_RULES
        lambda checks."""
        rule_ir = _build_pilot_pack(permit_type.value)
        legacy_rules = _DEFAULT_RULES[permit_type]

        for overrides in _PARITY_SCENARIOS[permit_type]:
            facts = _facts_for(permit_type, **overrides)

            ir_verdicts = {v.rule_id: v.verdict for v in rule_ir.evaluate_all(facts)}
            legacy_outcomes = {}
            for rule in legacy_rules:
                try:
                    passed = rule["check"](facts)
                except Exception:
                    passed = False
                legacy_outcomes[rule["rule_id"]] = "accept" if passed else "reject"

            assert set(ir_verdicts.keys()) == set(legacy_outcomes.keys()), (
                f"rule set mismatch for {permit_type.value} with {overrides}: "
                f"ir={ir_verdicts.keys()} legacy={legacy_outcomes.keys()}"
            )
            for rule_id, expected in legacy_outcomes.items():
                assert ir_verdicts[rule_id] == expected, (
                    f"mismatch on {permit_type.value} / {rule_id} with {overrides}: "
                    f"ir={ir_verdicts[rule_id]} legacy={expected}"
                )


# ===========================================================================
# End-to-end: run_precheck through the registry path marks fallback
# ===========================================================================

class TestRunPrecheckRegistryIntegration:
    def test_default_path_populates_rule_ir_metadata(self):
        app = _make_app(
            PermitType.FENCE,
            fence_height_ft=5.0, fence_material="cedar", fence_location="rear",
        )
        result = run_precheck(app)

        assert result.rule_ir_id.startswith("pilot_pack_")
        assert result.rule_ir_hash != ""
        assert result.fallback is True

    def test_registered_municipality_is_not_fallback(self):
        from dataclasses import replace
        from src.permits.rule_registry import _build_pilot_pack

        pilot = _build_pilot_pack("fence")
        custom = replace(
            pilot,
            document_id="springfield-il::fence::v1",
            compilation_metadata=replace(pilot.compilation_metadata, warnings=[]),
        )
        register("springfield-il", "fence", custom)

        app = _make_app(
            PermitType.FENCE,
            fence_height_ft=5.0, fence_material="cedar", fence_location="rear",
        )
        result = run_precheck(app)

        assert result.rule_ir_id == "springfield-il::fence::v1"
        assert result.fallback is False
