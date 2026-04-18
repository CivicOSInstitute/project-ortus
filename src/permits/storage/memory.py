"""Thread-safe in-memory implementation of :class:`PermitStore`.

This is the pilot backend — everything lives in a nested dict
``{municipality_id: {case_id: PermitApplication}}`` behind a single lock.
The lock is coarse on purpose: permit writes are rare relative to reads,
and contention is per-process, so this is simpler than per-tenant locking
and still correct.
"""

from __future__ import annotations

import threading
from typing import Callable, Optional

from src.permits.models.permit import PermitApplication
from src.permits.storage.base import PermitStore


class InMemoryPermitStore(PermitStore):
    def __init__(self) -> None:
        self._data: dict[str, dict[str, PermitApplication]] = {}
        self._lock = threading.RLock()

    def _bucket(self, municipality_id: str) -> dict[str, PermitApplication]:
        bucket = self._data.get(municipality_id)
        if bucket is None:
            bucket = {}
            self._data[municipality_id] = bucket
        return bucket

    def save(self, municipality_id: str, application: PermitApplication) -> None:
        if application.municipality_id != municipality_id:
            raise ValueError(
                f"Application municipality_id "
                f"{application.municipality_id!r} does not match store "
                f"tenant {municipality_id!r}"
            )
        with self._lock:
            self._bucket(municipality_id)[application.case_id] = application

    def load(
        self, municipality_id: str, case_id: str,
    ) -> Optional[PermitApplication]:
        with self._lock:
            return self._data.get(municipality_id, {}).get(case_id)

    def list_applications(
        self,
        municipality_id: str,
        page: int = 1,
        page_size: int = 100,
        service_code: Optional[str] = None,
    ) -> tuple:
        with self._lock:
            apps = list(self._data.get(municipality_id, {}).values())

        if service_code:
            apps = [
                a for a in apps
                if a.metadata.get("open311_service_code") == service_code
                or a.details.permit_type.value == service_code
            ]

        total = len(apps)
        start = max(0, (page - 1) * page_size)
        end = start + page_size
        return apps[start:end], total

    def delete(self, municipality_id: str, case_id: str) -> bool:
        with self._lock:
            bucket = self._data.get(municipality_id)
            if bucket and case_id in bucket:
                del bucket[case_id]
                return True
        return False

    def count(self, municipality_id: str) -> int:
        with self._lock:
            return len(self._data.get(municipality_id, {}))

    def find_any_tenant(
        self, case_id: str,
    ) -> tuple[Optional[PermitApplication], Optional[str]]:
        with self._lock:
            for muni_id, bucket in self._data.items():
                app = bucket.get(case_id)
                if app is not None:
                    return (app, muni_id)
        return (None, None)

    def list_all(
        self, page: int = 1, page_size: int = 100,
    ) -> tuple[list[tuple[str, PermitApplication]], int]:
        with self._lock:
            rows: list[tuple[str, PermitApplication]] = []
            for muni_id, bucket in self._data.items():
                for app in bucket.values():
                    rows.append((muni_id, app))

        total = len(rows)
        start = max(0, (page - 1) * page_size)
        end = start + page_size
        return rows[start:end], total

    def update(
        self,
        municipality_id: str,
        case_id: str,
        mutator: Callable[[PermitApplication], PermitApplication],
    ) -> PermitApplication:
        with self._lock:
            bucket = self._data.get(municipality_id) or {}
            current = bucket.get(case_id)
            if current is None:
                raise KeyError(case_id)
            mutated = mutator(current)
            self._bucket(municipality_id)[case_id] = mutated
            return mutated

    def reset(self) -> None:
        with self._lock:
            self._data.clear()
