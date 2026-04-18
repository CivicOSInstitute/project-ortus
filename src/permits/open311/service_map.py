"""
Open311 service-code <-> ORTUS PermitType mapping.

Pilot tenants ship with a default service catalog covering the four pilot
permit types. Additional services can be registered at runtime via
:func:`register_service` for future dynamic onboarding.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from src.permits.models.permit import PermitType


@dataclass
class ServiceEntry:
    """A single Open311 service advertised by a municipality."""
    service_code: str
    service_name: str
    description: str
    permit_type: PermitType
    attributes: list[dict] = field(default_factory=list)

    def to_service_summary(self) -> dict:
        """Render as an Open311 services.json list entry."""
        return {
            "service_code": self.service_code,
            "service_name": self.service_name,
            "description": self.description,
            "metadata": bool(self.attributes),
            "type": "realtime",
            "keywords": self.permit_type.value,
            "group": "building",
        }

    def to_service_definition(self) -> dict:
        """Render as an Open311 services/{service_code}.json definition."""
        return {
            "service_code": self.service_code,
            "attributes": list(self.attributes),
        }


# ---------------------------------------------------------------------------
# Default service attribute templates — mirror the PermitDetails fields
# exposed per permit type. Used to populate the pilot service catalog.
# ---------------------------------------------------------------------------

# Site-context attributes are appended to every service so citizens can
# declare property characteristics (historic district, corner lot, zoning)
# that drive cross-cutting rules regardless of permit type.
_SITE_CONTEXT_ATTRIBUTES: list[dict] = [
    {
        "variable": True,
        "code": "is_historic_district",
        "datatype": "singlevaluelist",
        "required": False,
        "order": 90,
        "description": "Is the property in a historic district?",
        "values": [
            {"key": "true", "name": "Yes"},
            {"key": "false", "name": "No"},
        ],
    },
    {
        "variable": True,
        "code": "is_corner_lot",
        "datatype": "singlevaluelist",
        "required": False,
        "order": 91,
        "description": "Is the property a corner lot?",
        "values": [
            {"key": "true", "name": "Yes"},
            {"key": "false", "name": "No"},
        ],
    },
    {
        "variable": True,
        "code": "zoning_district",
        "datatype": "string",
        "required": False,
        "order": 92,
        "description": "Zoning district code (e.g. R-1, R-2, C-1).",
    },
]


_FENCE_ATTRIBUTES: list[dict] = [
    {
        "variable": True,
        "code": "fence_height_ft",
        "datatype": "number",
        "required": True,
        "datatype_description": "Fence height in feet (max 6.0).",
        "order": 1,
        "description": "Fence height (ft)",
    },
    {
        "variable": True,
        "code": "fence_material",
        "datatype": "singlevaluelist",
        "required": True,
        "order": 2,
        "description": "Fence material",
        "values": [
            {"key": "cedar", "name": "Cedar"},
            {"key": "vinyl", "name": "Vinyl"},
            {"key": "chain_link", "name": "Chain Link"},
            {"key": "wrought_iron", "name": "Wrought Iron"},
        ],
    },
    {
        "variable": True,
        "code": "fence_location",
        "datatype": "singlevaluelist",
        "required": True,
        "order": 3,
        "description": "Yard location",
        "values": [
            {"key": "front", "name": "Front"},
            {"key": "side", "name": "Side"},
            {"key": "rear", "name": "Rear"},
            {"key": "corner", "name": "Corner"},
        ],
    },
]

_SHED_ATTRIBUTES: list[dict] = [
    {
        "variable": True,
        "code": "shed_size_sqft",
        "datatype": "number",
        "required": True,
        "order": 1,
        "description": "Shed floor area (sqft)",
    },
    {
        "variable": True,
        "code": "shed_distance_from_property_line_ft",
        "datatype": "number",
        "required": True,
        "order": 2,
        "description": "Distance from property line (ft)",
    },
]

_WINDOW_ATTRIBUTES: list[dict] = [
    {
        "variable": True,
        "code": "window_count",
        "datatype": "number",
        "required": True,
        "order": 1,
        "description": "Number of windows to replace",
    },
    {
        "variable": True,
        "code": "window_location",
        "datatype": "singlevaluelist",
        "required": True,
        "order": 2,
        "description": "Window location",
        "values": [
            {"key": "front_facade", "name": "Front facade"},
            {"key": "side", "name": "Side"},
            {"key": "rear", "name": "Rear"},
        ],
    },
]

_GARAGE_DOOR_ATTRIBUTES: list[dict] = [
    {
        "variable": True,
        "code": "garage_door_facing_street",
        "datatype": "singlevaluelist",
        "required": True,
        "order": 1,
        "description": "Does the garage door face the street?",
        "values": [
            {"key": "true", "name": "Yes"},
            {"key": "false", "name": "No"},
        ],
    },
    {
        "variable": True,
        "code": "garage_door_material",
        "datatype": "string",
        "required": False,
        "order": 2,
        "description": "Garage door material",
    },
]


def _pilot_catalog() -> list[ServiceEntry]:
    return [
        ServiceEntry(
            service_code="fence-permit",
            service_name="Fence Permit",
            description="Apply for a fence installation or replacement permit.",
            permit_type=PermitType.FENCE,
            attributes=_FENCE_ATTRIBUTES + _SITE_CONTEXT_ATTRIBUTES,
        ),
        ServiceEntry(
            service_code="shed-permit",
            service_name="Shed Permit",
            description="Apply for an accessory-structure (shed) permit.",
            permit_type=PermitType.SHED,
            attributes=_SHED_ATTRIBUTES + _SITE_CONTEXT_ATTRIBUTES,
        ),
        ServiceEntry(
            service_code="window-replacement-permit",
            service_name="Window Replacement Permit",
            description="Apply for a window replacement permit.",
            permit_type=PermitType.WINDOW_REPLACEMENT,
            attributes=_WINDOW_ATTRIBUTES + _SITE_CONTEXT_ATTRIBUTES,
        ),
        ServiceEntry(
            service_code="garage-door-replacement-permit",
            service_name="Garage Door Replacement Permit",
            description="Apply for a garage-door replacement permit.",
            permit_type=PermitType.GARAGE_DOOR_REPLACEMENT,
            attributes=_GARAGE_DOOR_ATTRIBUTES + _SITE_CONTEXT_ATTRIBUTES,
        ),
    ]


SERVICE_REGISTRY: dict[tuple[str, str], ServiceEntry] = {}


def _bootstrap_defaults() -> None:
    for municipality_id in ("springfield-il", "jupiter-fl"):
        for entry in _pilot_catalog():
            SERVICE_REGISTRY[(municipality_id, entry.service_code)] = entry


_bootstrap_defaults()


def get_service(municipality_id: str, service_code: str) -> Optional[ServiceEntry]:
    """Resolve an Open311 service code for a municipality.

    Returns None for unknown codes so callers can translate to a 404 or
    route the request to manual review rather than guessing a permit type.
    """
    return SERVICE_REGISTRY.get((municipality_id, service_code))


def get_services_for_municipality(municipality_id: str) -> list[ServiceEntry]:
    """Return every service registered for the given municipality."""
    return [
        entry
        for (muni, _code), entry in SERVICE_REGISTRY.items()
        if muni == municipality_id
    ]


def get_service_code(
    municipality_id: str, permit_type: PermitType,
) -> Optional[str]:
    """Reverse lookup: find the Open311 service code for a permit type.

    Returns None when the municipality does not advertise a service for
    that permit type.
    """
    for (muni, code), entry in SERVICE_REGISTRY.items():
        if muni == municipality_id and entry.permit_type == permit_type:
            return code
    return None


def register_service(municipality_id: str, entry: ServiceEntry) -> None:
    """Register a new service for a municipality (or replace an existing one)."""
    SERVICE_REGISTRY[(municipality_id, entry.service_code)] = entry


def reset_registry() -> None:
    """Restore the registry to the default pilot catalog (for tests)."""
    SERVICE_REGISTRY.clear()
    _bootstrap_defaults()
