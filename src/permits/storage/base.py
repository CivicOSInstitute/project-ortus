"""Abstract interface for a tenant-scoped permit application store.

Implementations MUST enforce tenant isolation — operations always take
``municipality_id`` first and queries never leak across tenants. A
SQLAlchemy-backed store is expected to index on ``(municipality_id,
case_id)`` to make tenant-scoped lookups cheap.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Optional

from src.permits.models.permit import PermitApplication


class PermitStore(ABC):
    """Tenant-scoped storage for :class:`PermitApplication` instances."""

    @abstractmethod
    def save(self, municipality_id: str, application: PermitApplication) -> None:
        """Insert or update an application under a tenant."""

    @abstractmethod
    def load(
        self, municipality_id: str, case_id: str,
    ) -> Optional[PermitApplication]:
        """Return the application, or None if it does not exist in the tenant."""

    @abstractmethod
    def list_applications(
        self,
        municipality_id: str,
        page: int = 1,
        page_size: int = 100,
        service_code: Optional[str] = None,
    ) -> tuple:
        """Return ``(apps, total_count)`` for the tenant, optionally filtered.

        ``service_code`` matches the Open311 service code stored in
        ``application.metadata["open311_service_code"]``.
        """

    @abstractmethod
    def delete(self, municipality_id: str, case_id: str) -> bool:
        """Delete an application. Return True iff something was removed."""

    @abstractmethod
    def count(self, municipality_id: str) -> int:
        """Count applications for a tenant."""

    # ------------------------------------------------------------------
    # Super-admin / cross-tenant operations
    #
    # These intentionally sit alongside the tenant-scoped API so the rest
    # of the codebase can never reach around the store to read another
    # tenant's bucket by hand. They are the only legitimate entry points
    # for cross-tenant access and are expected to be callable only from
    # super-admin code paths.
    # ------------------------------------------------------------------

    @abstractmethod
    def find_any_tenant(
        self, case_id: str,
    ) -> tuple[Optional[PermitApplication], Optional[str]]:
        """Locate a case across every tenant.

        Returns ``(application, municipality_id)`` or ``(None, None)`` if
        no tenant holds ``case_id``. Intended for super-admin lookups.
        """

    @abstractmethod
    def list_all(
        self, page: int = 1, page_size: int = 100,
    ) -> tuple[list[tuple[str, PermitApplication]], int]:
        """Paginated super-admin listing across every tenant.

        Returns ``(rows, total_count)`` where ``rows`` is a list of
        ``(municipality_id, application)`` tuples.
        """

    @abstractmethod
    def update(
        self,
        municipality_id: str,
        case_id: str,
        mutator: Callable[[PermitApplication], PermitApplication],
    ) -> PermitApplication:
        """Atomic read-modify-write for a single application.

        Loads the application, applies ``mutator`` to it, saves the
        result, and returns the mutated application. The whole operation
        runs under the store's consistency primitive (a lock for the
        in-memory backend, a transaction for SQL backends). Raises
        :class:`KeyError` if the case does not exist in the tenant.
        """
