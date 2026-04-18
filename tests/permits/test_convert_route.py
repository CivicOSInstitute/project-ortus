"""
Tests for the /api/v1/convert endpoint — a thin HTTP wrapper over
:func:`src.permits.document_converter.convert_document` that exists so the
admin GUI can drive the Legal IR pipeline from pasted ordinance text.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False

if not _HAS_FASTAPI:
    pytestmark = pytest.mark.skip(reason="FastAPI not installed")
else:
    from src.permits.api.routes import create_permit_router, reset_store


@pytest.fixture
def client():
    reset_store()
    app = FastAPI()
    app.include_router(create_permit_router())
    return TestClient(app)


_SAMPLE_ORDINANCE = """
Section 152.04 Fence Height Restrictions.

(a) No fence in a residential district shall exceed 6 feet in height
in rear or side yards.
(b) Front-yard fences shall not exceed 4 feet.
"""


def test_convert_returns_legal_ir(client):
    """A valid text body produces a Legal IR document with provisions."""
    resp = client.post(
        "/api/v1/convert",
        json={"text": _SAMPLE_ORDINANCE, "municipality_id": "springfield-il"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ir_type"] == "legal_ir"
    assert body["tenant_id"] == "springfield-il"
    assert isinstance(body.get("provisions"), list)
    assert body["compilation_metadata"]["total_provisions"] >= 1


def test_convert_rejects_empty_text(client):
    """Empty text payloads are rejected with 400 before hitting the converter."""
    resp = client.post(
        "/api/v1/convert",
        json={"text": "   ", "municipality_id": "springfield-il"},
    )
    assert resp.status_code == 400
    assert "text is required" in resp.json()["detail"]


def test_convert_defaults_municipality(client):
    """A missing municipality_id is accepted and falls back to 'default'."""
    resp = client.post("/api/v1/convert", json={"text": _SAMPLE_ORDINANCE})
    assert resp.status_code == 200
    assert resp.json()["tenant_id"] == "default"
