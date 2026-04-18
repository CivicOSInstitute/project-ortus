"""
Tests for the Open311 service-code <-> PermitType registry.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.models.permit import PermitType
from src.permits.open311.service_map import (
    ServiceEntry, get_service, get_service_code,
    get_services_for_municipality, register_service, reset_registry,
)


@pytest.fixture(autouse=True)
def clean_registry():
    reset_registry()
    yield
    reset_registry()


def test_default_services_springfield():
    entries = get_services_for_municipality("springfield-il")
    assert len(entries) == 4
    codes = {e.service_code for e in entries}
    assert codes == {
        "fence-permit",
        "shed-permit",
        "window-replacement-permit",
        "garage-door-replacement-permit",
    }


def test_jupiter_has_services():
    entries = get_services_for_municipality("jupiter-fl")
    assert len(entries) == 4
    codes = {e.service_code for e in entries}
    assert codes == {
        "fence-permit",
        "shed-permit",
        "window-replacement-permit",
        "garage-door-replacement-permit",
    }


def test_service_code_lookup():
    entry = get_service("springfield-il", "fence-permit")
    assert entry is not None
    assert entry.service_code == "fence-permit"
    assert entry.permit_type == PermitType.FENCE
    assert entry.service_name == "Fence Permit"


def test_reverse_lookup():
    assert get_service_code("springfield-il", PermitType.FENCE) == "fence-permit"
    assert get_service_code("springfield-il", PermitType.SHED) == "shed-permit"
    assert (
        get_service_code("springfield-il", PermitType.WINDOW_REPLACEMENT)
        == "window-replacement-permit"
    )
    assert (
        get_service_code("springfield-il", PermitType.GARAGE_DOOR_REPLACEMENT)
        == "garage-door-replacement-permit"
    )


def test_unknown_service_code():
    assert get_service("springfield-il", "nonexistent") is None


def test_unknown_municipality():
    assert get_services_for_municipality("unknown-city") == []
    assert get_service("unknown-city", "fence-permit") is None
    assert get_service_code("unknown-city", PermitType.FENCE) is None


def test_service_summary_shape():
    entry = get_service("springfield-il", "fence-permit")
    summary = entry.to_service_summary()
    for key in ("service_code", "service_name", "description", "metadata",
                "type", "keywords", "group"):
        assert key in summary


def test_service_definition_includes_attributes():
    entry = get_service("springfield-il", "fence-permit")
    definition = entry.to_service_definition()
    assert definition["service_code"] == "fence-permit"
    assert isinstance(definition["attributes"], list)
    assert len(definition["attributes"]) > 0


def test_register_service_adds_to_registry():
    register_service(
        "springfield-il",
        ServiceEntry(
            service_code="roof-permit",
            service_name="Roof Permit",
            description="Roof replacement permit",
            permit_type=PermitType.FENCE,  # placeholder — no roof enum yet
        ),
    )
    assert get_service("springfield-il", "roof-permit") is not None
