"""
Open311 integration for the ORTUS permit module.

Implements the GeoReport v2 service-request API as an adapter layer on top
of the canonical permit module. External municipalities and civic-tech
clients can submit permit applications through a widely-supported open
standard, while ORTUS continues to operate on its internal canonical
objects (PermitApplication, PermitDecision, CaseEvent).

Submodules:
  - service_map: bidirectional mapping between Open311 service codes and
    ORTUS PermitType, plus per-municipality service registration.
  - adapter: pure translation functions between Open311 payloads/responses
    and PermitApplication (no FastAPI imports).
  - routes: FastAPI router exposing the Open311 GeoReport v2 endpoints.
"""
