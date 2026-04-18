"""Tests for the pluggable permit storage layer.

Exercises both :class:`InMemoryPermitStore` and :class:`SQLAlchemyPermitStore`
(using a SQLite in-memory engine) so we're confident the abstraction works
against a real SQL backend before wiring it into routes.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.models.permit import (
    ApplicantInfo, PermitApplication, PermitDetails, PermitType, PropertyInfo,
)
from src.permits.storage import (
    InMemoryPermitStore, PermitStore, SQLAlchemyPermitStore,
)


def _make_application(
    case_suffix: str,
    municipality_id: str = "springfield-il",
    permit_type: PermitType = PermitType.FENCE,
    service_code: str = "",
) -> PermitApplication:
    applicant = ApplicantInfo(
        applicant_id=f"citizen-{case_suffix}",
        full_name="Jane Smith",
        address="123 Main St",
        municipality_id=municipality_id,
    )
    prop = PropertyInfo(
        parcel_id=f"parcel-{case_suffix}",
        address="123 Main St",
        zoning_district="R-1",
        lot_size_sqft=8000.0,
    )
    details = PermitDetails(
        permit_type=permit_type,
        description="test",
        fence_height_ft=5.0 if permit_type == PermitType.FENCE else None,
        fence_material="cedar" if permit_type == PermitType.FENCE else None,
        fence_location="rear" if permit_type == PermitType.FENCE else None,
        shed_size_sqft=80.0 if permit_type == PermitType.SHED else None,
    )
    app = PermitApplication.create_new(
        permit_type=permit_type,
        applicant=applicant,
        property=prop,
        details=details,
        municipality_id=municipality_id,
    )
    # Give each test a predictable case_id so assertions can find specific rows.
    app.case_id = f"permit:{case_suffix}"
    if service_code:
        app.metadata = {"open311_service_code": service_code}
    return app


# ---------------------------------------------------------------------------
# In-memory backend
# ---------------------------------------------------------------------------

@pytest.fixture
def memory_store() -> InMemoryPermitStore:
    return InMemoryPermitStore()


def test_memory_save_and_load(memory_store: PermitStore):
    app = _make_application("a")
    memory_store.save("springfield-il", app)
    loaded = memory_store.load("springfield-il", app.case_id)
    assert loaded is not None
    assert loaded.case_id == app.case_id
    assert loaded.permit_type == PermitType.FENCE


def test_memory_load_missing(memory_store: PermitStore):
    assert memory_store.load("springfield-il", "permit:nope") is None


def test_memory_list_applications(memory_store: PermitStore):
    for i in range(5):
        memory_store.save("springfield-il", _make_application(str(i)))
    page1, total = memory_store.list_applications("springfield-il", page=1, page_size=2)
    assert total == 5
    assert len(page1) == 2


def test_memory_list_filter_service_code(memory_store: PermitStore):
    memory_store.save("springfield-il", _make_application("a", permit_type=PermitType.FENCE))
    memory_store.save("springfield-il", _make_application("b", permit_type=PermitType.SHED))
    fences, total = memory_store.list_applications(
        "springfield-il", service_code="fence",
    )
    assert total == 1
    assert fences[0].permit_type == PermitType.FENCE


def test_memory_count(memory_store: PermitStore):
    for i in range(3):
        memory_store.save("springfield-il", _make_application(str(i)))
    assert memory_store.count("springfield-il") == 3


def test_memory_delete(memory_store: PermitStore):
    app = _make_application("a")
    memory_store.save("springfield-il", app)
    assert memory_store.delete("springfield-il", app.case_id) is True
    assert memory_store.load("springfield-il", app.case_id) is None
    assert memory_store.delete("springfield-il", app.case_id) is False


def test_memory_thread_safety(memory_store: InMemoryPermitStore):
    errors: list = []

    def worker(suffix: str) -> None:
        try:
            for i in range(20):
                memory_store.save(
                    "springfield-il", _make_application(f"{suffix}-{i}"),
                )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(s,)) for s in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert memory_store.count("springfield-il") == 40


# ---------------------------------------------------------------------------
# SQLAlchemy backend (SQLite in-memory)
# ---------------------------------------------------------------------------

@pytest.fixture
def sql_store() -> SQLAlchemyPermitStore:
    # Shared-cache in-memory URL so a single engine can see its own data
    # across connections within one process.
    return SQLAlchemyPermitStore("sqlite://")


def test_sqlite_save_and_load(sql_store: PermitStore):
    app = _make_application("a")
    sql_store.save("springfield-il", app)
    loaded = sql_store.load("springfield-il", app.case_id)
    assert loaded is not None
    assert loaded.case_id == app.case_id
    assert loaded.permit_type == PermitType.FENCE


def test_sqlite_list_pagination(sql_store: PermitStore):
    for i in range(5):
        sql_store.save("springfield-il", _make_application(str(i)))
    page1, total = sql_store.list_applications("springfield-il", page=1, page_size=2)
    assert total == 5
    assert len(page1) == 2
    page3, _ = sql_store.list_applications("springfield-il", page=3, page_size=2)
    assert len(page3) == 1


def test_sqlite_tenant_isolation(sql_store: PermitStore):
    sql_store.save("springfield-il", _make_application("a", municipality_id="springfield-il"))
    sql_store.save("jupiter-fl", _make_application("b", municipality_id="jupiter-fl"))
    sql_store.save("jupiter-fl", _make_application("c", municipality_id="jupiter-fl"))

    sf_apps, sf_total = sql_store.list_applications("springfield-il")
    jp_apps, jp_total = sql_store.list_applications("jupiter-fl")

    assert sf_total == 1
    assert jp_total == 2
    sf_ids = {a.case_id for a in sf_apps}
    jp_ids = {a.case_id for a in jp_apps}
    assert sf_ids.isdisjoint(jp_ids)

    # Cross-tenant load returns None.
    assert sql_store.load("springfield-il", "permit:b") is None


def test_sqlite_json_roundtrip(sql_store: PermitStore):
    app = _make_application("a")
    app.ir_evaluation = {
        "verdict": "pass",
        "rule_ir_id": "rule:fence-height-v1",
        "rule_ir_hash": "deadbeef",
        "verdicts": [{"rule": "fence.height", "outcome": "pass"}],
    }
    sql_store.save("springfield-il", app)

    loaded = sql_store.load("springfield-il", app.case_id)
    assert loaded is not None
    assert loaded.ir_evaluation == app.ir_evaluation
    assert loaded.applicant.applicant_id == app.applicant.applicant_id
    assert loaded.property.parcel_id == app.property.parcel_id


def test_sqlite_count_and_delete(sql_store: PermitStore):
    for i in range(3):
        sql_store.save("springfield-il", _make_application(str(i)))
    assert sql_store.count("springfield-il") == 3

    assert sql_store.delete("springfield-il", "permit:1") is True
    assert sql_store.count("springfield-il") == 2
    assert sql_store.delete("springfield-il", "permit:missing") is False


# ---------------------------------------------------------------------------
# Composite PK + cross-tenant operations — exercised against both backends
# ---------------------------------------------------------------------------

@pytest.fixture(params=["memory", "sqlite"])
def any_store(request) -> PermitStore:
    if request.param == "memory":
        return InMemoryPermitStore()
    return SQLAlchemyPermitStore("sqlite://")


def test_composite_pk_prevents_cross_tenant_clobber(any_store: PermitStore):
    # Same case_id under two different tenants must not overwrite each other
    # (P2-02): the primary key is ``(municipality_id, case_id)``.
    app_a = _make_application("shared", municipality_id="springfield-il")
    app_a.applicant = ApplicantInfo(
        applicant_id="springfield-citizen",
        full_name="SF Resident",
        address="1 A St",
        municipality_id="springfield-il",
    )
    app_b = _make_application("shared", municipality_id="jupiter-fl")
    app_b.applicant = ApplicantInfo(
        applicant_id="jupiter-citizen",
        full_name="JP Resident",
        address="2 B St",
        municipality_id="jupiter-fl",
    )

    any_store.save("springfield-il", app_a)
    any_store.save("jupiter-fl", app_b)

    loaded_a = any_store.load("springfield-il", "permit:shared")
    loaded_b = any_store.load("jupiter-fl", "permit:shared")

    assert loaded_a is not None
    assert loaded_b is not None
    assert loaded_a.applicant.applicant_id == "springfield-citizen"
    assert loaded_b.applicant.applicant_id == "jupiter-citizen"

    # Cross-tenant reads still return None even though the case_id exists.
    assert any_store.count("springfield-il") == 1
    assert any_store.count("jupiter-fl") == 1


def test_find_any_tenant(any_store: PermitStore):
    app = _make_application("findme", municipality_id="jupiter-fl")
    any_store.save("jupiter-fl", app)

    found, muni = any_store.find_any_tenant("permit:findme")
    assert found is not None
    assert muni == "jupiter-fl"
    assert found.case_id == "permit:findme"

    missing, missing_muni = any_store.find_any_tenant("permit:nope")
    assert missing is None
    assert missing_muni is None


def test_list_all(any_store: PermitStore):
    any_store.save("springfield-il", _make_application("a", municipality_id="springfield-il"))
    any_store.save("springfield-il", _make_application("b", municipality_id="springfield-il"))
    any_store.save("jupiter-fl", _make_application("c", municipality_id="jupiter-fl"))

    rows, total = any_store.list_all(page=1, page_size=100)
    assert total == 3
    assert len(rows) == 3

    by_case = {app.case_id: muni for muni, app in rows}
    assert by_case["permit:a"] == "springfield-il"
    assert by_case["permit:b"] == "springfield-il"
    assert by_case["permit:c"] == "jupiter-fl"


def test_update_atomic(any_store: PermitStore):
    from src.permits.models.permit import PermitStatus

    app = _make_application("u", municipality_id="springfield-il")
    any_store.save("springfield-il", app)

    def mark_in_review(current):
        current.status = PermitStatus.IN_REVIEW
        return current

    mutated = any_store.update("springfield-il", "permit:u", mark_in_review)
    assert mutated.status == PermitStatus.IN_REVIEW

    reloaded = any_store.load("springfield-il", "permit:u")
    assert reloaded is not None
    assert reloaded.status == PermitStatus.IN_REVIEW


def test_update_missing_raises(any_store: PermitStore):
    with pytest.raises(KeyError):
        any_store.update(
            "springfield-il", "permit:absent", lambda a: a,
        )


# ---------------------------------------------------------------------------
# P2.1-H02 — save() rejects tenant/application municipality_id mismatch
# ---------------------------------------------------------------------------

def test_save_rejects_municipality_id_mismatch(any_store: PermitStore):
    app = _make_application("a", municipality_id="jupiter-fl")
    with pytest.raises(ValueError, match="does not match store tenant"):
        any_store.save("springfield-il", app)


def test_save_accepts_matching_municipality_id(any_store: PermitStore):
    app = _make_application("a", municipality_id="springfield-il")
    any_store.save("springfield-il", app)
    loaded = any_store.load("springfield-il", app.case_id)
    assert loaded is not None
