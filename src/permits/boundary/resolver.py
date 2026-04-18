"""Boundary resolver abstractions.

Resolvers answer a single yes/no question: does a geographic coordinate
fall within a municipality's jurisdictional boundary? The pilot ships a
no-op implementation; production deployments can register a GIS-backed
resolver at process start via :func:`set_boundary_resolver`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class BoundaryResolver(ABC):
    """Strategy interface for jurisdiction-boundary checks."""

    @abstractmethod
    def is_within_boundary(
        self,
        municipality_id: str,
        latitude: float,
        longitude: float,
    ) -> bool:
        """Return True iff (latitude, longitude) is inside the municipality."""


class NoOpBoundaryResolver(BoundaryResolver):
    """Pilot default — always returns True.

    Geographic boundary enforcement is not part of Pilot A; this resolver
    lets the Open311 surface run end-to-end without requiring GIS data.
    """

    def is_within_boundary(
        self,
        municipality_id: str,
        latitude: float,
        longitude: float,
    ) -> bool:
        return True


_resolver: BoundaryResolver = NoOpBoundaryResolver()


def get_boundary_resolver() -> BoundaryResolver:
    """Return the process-wide boundary resolver."""
    return _resolver


def set_boundary_resolver(resolver: BoundaryResolver) -> None:
    """Swap in a custom resolver (production wiring, tests)."""
    global _resolver
    if not isinstance(resolver, BoundaryResolver):
        raise TypeError("resolver must subclass BoundaryResolver")
    _resolver = resolver


def reset_boundary_resolver() -> None:
    """Restore the no-op default."""
    global _resolver
    _resolver = NoOpBoundaryResolver()
