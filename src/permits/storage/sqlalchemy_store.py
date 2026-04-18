"""SQLAlchemy-backed :class:`PermitStore`.

Uses SQLAlchemy Core (not ORM) so the store stays thin and easy to reason
about. Each row stores ``PermitApplication.to_dict()`` in a JSON column;
we deserialize via ``PermitApplication.from_dict`` on load. The schema
targets SQLite for local/test use but works against Postgres by swapping
the connection URL (the ``JSON`` type is portable).

The primary key is composite ``(municipality_id, case_id)`` — a case_id
scoped to one tenant can coexist with the same case_id under another
tenant without clobbering. Every mutation and query is scoped by
municipality_id.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import (
    JSON, Column, DateTime, Index, MetaData, String, Table,
    create_engine, delete, func, select, update as sa_update,
)
from sqlalchemy.engine import Engine

from src.permits.models.permit import PermitApplication
from src.permits.storage.base import PermitStore


_metadata = MetaData()

permits_table = Table(
    "permits",
    _metadata,
    Column("municipality_id", String, primary_key=True),
    Column("case_id", String, primary_key=True),
    Column("service_code", String, nullable=True, index=True),
    Column("data", JSON, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    Index("ix_permits_municipality_id", "municipality_id"),
)


class SQLAlchemyPermitStore(PermitStore):
    def __init__(self, database_url: str = "sqlite:///ortus_permits.db") -> None:
        connect_args: dict = {}
        if database_url.startswith("sqlite"):
            # SQLite is single-threaded by default — the flag lets the
            # engine be used safely from tests that touch it from
            # multiple threads.
            connect_args["check_same_thread"] = False
        self.engine: Engine = create_engine(database_url, connect_args=connect_args, future=True)
        self.create_tables()

    def create_tables(self) -> None:
        _metadata.create_all(self.engine)

    @staticmethod
    def _service_code(application: PermitApplication) -> Optional[str]:
        return (
            application.metadata.get("open311_service_code")
            if application.metadata else None
        )

    def save(self, municipality_id: str, application: PermitApplication) -> None:
        # Tenant coherence (P2.1-H02): never let an application whose own
        # municipality_id disagrees with the store tenant sneak into the
        # row — the primary key masks the drift but future reads under the
        # "right" tenant would start silently returning the wrong data.
        if application.municipality_id != municipality_id:
            raise ValueError(
                f"Application municipality_id "
                f"{application.municipality_id!r} does not match store "
                f"tenant {municipality_id!r}"
            )
        payload = application.to_dict()
        service_code = self._service_code(application)
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        with self.engine.begin() as conn:
            conn.execute(
                delete(permits_table).where(
                    permits_table.c.municipality_id == municipality_id,
                    permits_table.c.case_id == application.case_id,
                )
            )
            conn.execute(
                permits_table.insert().values(
                    case_id=application.case_id,
                    municipality_id=municipality_id,
                    service_code=service_code,
                    data=payload,
                    updated_at=now,
                )
            )

    def load(
        self, municipality_id: str, case_id: str,
    ) -> Optional[PermitApplication]:
        stmt = select(permits_table.c.data).where(
            permits_table.c.municipality_id == municipality_id,
            permits_table.c.case_id == case_id,
        )
        with self.engine.connect() as conn:
            row = conn.execute(stmt).first()
        if row is None:
            return None
        loaded = PermitApplication.from_dict(row[0])
        # Defense in depth (P2-18): if the row's stored tenant somehow
        # differs from the requested tenant, refuse the read rather than
        # leaking data.
        if loaded.municipality_id != municipality_id:
            return None
        return loaded

    def list_applications(
        self,
        municipality_id: str,
        page: int = 1,
        page_size: int = 100,
        service_code: Optional[str] = None,
    ) -> tuple:
        where = [permits_table.c.municipality_id == municipality_id]
        if service_code:
            where.append(permits_table.c.service_code == service_code)

        count_stmt = select(func.count()).select_from(permits_table).where(*where)
        rows_stmt = (
            select(permits_table.c.data)
            .where(*where)
            .order_by(permits_table.c.updated_at.desc())
            .offset(max(0, (page - 1) * page_size))
            .limit(page_size)
        )
        with self.engine.connect() as conn:
            total = conn.execute(count_stmt).scalar_one()
            rows = conn.execute(rows_stmt).all()

        apps = [PermitApplication.from_dict(r[0]) for r in rows]
        return apps, int(total)

    def delete(self, municipality_id: str, case_id: str) -> bool:
        stmt = delete(permits_table).where(
            permits_table.c.municipality_id == municipality_id,
            permits_table.c.case_id == case_id,
        )
        with self.engine.begin() as conn:
            result = conn.execute(stmt)
        return (result.rowcount or 0) > 0

    def count(self, municipality_id: str) -> int:
        stmt = select(func.count()).select_from(permits_table).where(
            permits_table.c.municipality_id == municipality_id,
        )
        with self.engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def find_any_tenant(
        self, case_id: str,
    ) -> tuple[Optional[PermitApplication], Optional[str]]:
        stmt = select(
            permits_table.c.data, permits_table.c.municipality_id,
        ).where(permits_table.c.case_id == case_id).limit(1)
        with self.engine.connect() as conn:
            row = conn.execute(stmt).first()
        if row is None:
            return (None, None)
        return (PermitApplication.from_dict(row[0]), row[1])

    def list_all(
        self, page: int = 1, page_size: int = 100,
    ) -> tuple[list[tuple[str, PermitApplication]], int]:
        count_stmt = select(func.count()).select_from(permits_table)
        rows_stmt = (
            select(permits_table.c.municipality_id, permits_table.c.data)
            .order_by(permits_table.c.updated_at.desc())
            .offset(max(0, (page - 1) * page_size))
            .limit(page_size)
        )
        with self.engine.connect() as conn:
            total = conn.execute(count_stmt).scalar_one()
            rows = conn.execute(rows_stmt).all()

        results = [(r[0], PermitApplication.from_dict(r[1])) for r in rows]
        return results, int(total)

    def update(
        self,
        municipality_id: str,
        case_id: str,
        mutator: Callable[[PermitApplication], PermitApplication],
    ) -> PermitApplication:
        # P2.1-H01: acquire a row-level lock via SELECT ... FOR UPDATE so
        # two concurrent mutators on Postgres serialize around the row
        # instead of racing on the read-modify-write. SQLite accepts (and
        # ignores) the clause, so the code stays portable.
        with self.engine.begin() as conn:
            row = conn.execute(
                select(permits_table.c.data).where(
                    permits_table.c.municipality_id == municipality_id,
                    permits_table.c.case_id == case_id,
                ).with_for_update()
            ).first()
            if row is None:
                raise KeyError(case_id)
            current = PermitApplication.from_dict(row[0])
            if current.municipality_id != municipality_id:
                raise KeyError(case_id)
            mutated = mutator(current)
            service_code = self._service_code(mutated)
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            conn.execute(
                sa_update(permits_table)
                .where(
                    permits_table.c.municipality_id == municipality_id,
                    permits_table.c.case_id == case_id,
                )
                .values(
                    data=mutated.to_dict(),
                    service_code=service_code,
                    updated_at=now,
                )
            )
        return mutated
