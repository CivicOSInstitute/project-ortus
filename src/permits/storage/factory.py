"""Backend selector for :class:`PermitStore`.

``ORTUS_STORE_BACKEND`` chooses the backend. For Postgres, also set
``DATABASE_URL``. Defaults to in-memory so local tests stay zero-config.
"""

from __future__ import annotations

import os

from src.permits.storage.base import PermitStore
from src.permits.storage.memory import InMemoryPermitStore
from src.permits.storage.sqlalchemy_store import SQLAlchemyPermitStore


def get_store() -> PermitStore:
    backend = os.getenv("ORTUS_STORE_BACKEND", "memory").lower()
    if backend == "memory":
        return InMemoryPermitStore()
    if backend == "sqlite":
        return SQLAlchemyPermitStore("sqlite:///ortus_permits.db")
    if backend == "postgres":
        url = os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError("DATABASE_URL must be set when ORTUS_STORE_BACKEND=postgres")
        return SQLAlchemyPermitStore(url)
    raise ValueError(f"Unknown ORTUS_STORE_BACKEND: {backend!r}")
