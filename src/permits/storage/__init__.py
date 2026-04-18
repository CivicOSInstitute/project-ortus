"""Storage abstraction layer for permit applications.

Routes should depend on :class:`PermitStore` rather than any concrete
backend. The default pilot deployment uses :class:`InMemoryPermitStore`;
production swaps in :class:`SQLAlchemyPermitStore` without touching route
code. Pick a backend via :func:`factory.get_store`.
"""

from src.permits.storage.base import PermitStore
from src.permits.storage.memory import InMemoryPermitStore
from src.permits.storage.sqlalchemy_store import SQLAlchemyPermitStore
from src.permits.storage.factory import get_store

__all__ = [
    "PermitStore",
    "InMemoryPermitStore",
    "SQLAlchemyPermitStore",
    "get_store",
]
