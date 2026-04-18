"""Tests for the pluggable boundary resolver."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.boundary.resolver import (
    BoundaryResolver,
    NoOpBoundaryResolver,
    get_boundary_resolver,
    reset_boundary_resolver,
    set_boundary_resolver,
)
from src.permits.fact_vocabulary import VOCABULARY
from src.permits.open311.adapter import open311_to_application
from src.permits.open311.service_map import reset_registry


@pytest.fixture(autouse=True)
def _clean_state():
    reset_registry()
    reset_boundary_resolver()
    yield
    reset_boundary_resolver()
    reset_registry()


def _fence_payload(**overrides) -> dict:
    payload = {
        "jurisdiction_id": "springfield-il",
        "service_code": "fence-permit",
        "lat": "39.7817",
        "long": "-89.6501",
        "address_string": "123 Main St",
        "address_id": "parcel-1",
        "first_name": "Jane",
        "last_name": "Smith",
        "description": "Cedar fence",
        "fence_height_ft": "5.0",
        "fence_material": "cedar",
        "fence_location": "rear",
    }
    payload.update(overrides)
    return payload


def test_noop_resolver_returns_true():
    resolver = NoOpBoundaryResolver()
    assert resolver.is_within_boundary("springfield-il", 39.7817, -89.6501) is True
    # No-op ignores the coordinate entirely — even nonsense values pass.
    assert resolver.is_within_boundary("jupiter-fl", 0.0, 0.0) is True


def test_resolver_in_facts():
    assert "is_within_jurisdiction_boundary" in VOCABULARY
    field = VOCABULARY["is_within_jurisdiction_boundary"]
    assert field.py_type is bool
    assert field.unit is None
    assert callable(field.extractor)


def test_boundary_checked_on_submit():
    app, _ = open311_to_application(_fence_payload())
    assert app.metadata.get("is_within_boundary") is True


def test_boundary_skipped_without_coordinates():
    payload = _fence_payload()
    del payload["lat"]
    del payload["long"]
    app, _ = open311_to_application(payload)
    assert "is_within_boundary" not in app.metadata


def test_set_and_reset_resolver():
    calls: list[tuple] = []

    class FixedResolver(BoundaryResolver):
        def is_within_boundary(self, municipality_id, latitude, longitude):
            calls.append((municipality_id, latitude, longitude))
            return False

    set_boundary_resolver(FixedResolver())
    assert isinstance(get_boundary_resolver(), FixedResolver)

    app, _ = open311_to_application(_fence_payload())
    assert app.metadata["is_within_boundary"] is False
    assert calls == [("springfield-il", pytest.approx(39.7817), pytest.approx(-89.6501))]

    reset_boundary_resolver()
    assert isinstance(get_boundary_resolver(), NoOpBoundaryResolver)

    app2, _ = open311_to_application(_fence_payload())
    assert app2.metadata["is_within_boundary"] is True


def test_set_resolver_rejects_non_resolver():
    with pytest.raises(TypeError):
        set_boundary_resolver("not a resolver")  # type: ignore[arg-type]
