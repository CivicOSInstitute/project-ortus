"""Pluggable jurisdiction boundary resolver.

The pilot default (:class:`NoOpBoundaryResolver`) never rejects a coordinate
— geo-enforcement is out of scope for Pilot A. Production deployments can
swap in a GIS-backed resolver via :func:`set_boundary_resolver`.
"""

from src.permits.boundary.resolver import (
    BoundaryResolver,
    NoOpBoundaryResolver,
    get_boundary_resolver,
    reset_boundary_resolver,
    set_boundary_resolver,
)

__all__ = [
    "BoundaryResolver",
    "NoOpBoundaryResolver",
    "get_boundary_resolver",
    "reset_boundary_resolver",
    "set_boundary_resolver",
]
