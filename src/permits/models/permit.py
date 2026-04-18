"""
Permit Data Models — Canonical objects for the ORTUS Permit Module.

Maps to Architecture v1 canonical objects: Case, CaseEvent, Document, ApprovalDecision.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Optional


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class PermitType(str, Enum):
    FENCE = "fence"
    SHED = "shed"
    WINDOW_REPLACEMENT = "window_replacement"
    GARAGE_DOOR_REPLACEMENT = "garage_door_replacement"


class PermitStatus(str, Enum):
    NEW = "new"
    IN_REVIEW = "in_review"
    NEEDS_INFO = "needs_info"
    APPROVED = "approved"
    DENIED = "denied"
    CLOSED = "closed"


class DecisionReason(str, Enum):
    COMPLIANT = "compliant"
    NON_COMPLIANT = "non_compliant"
    CONDITIONALLY_COMPLIANT = "conditionally_compliant"
    INSUFFICIENT_INFO = "insufficient_info"
    WITHDRAWN = "withdrawn"


# ---------------------------------------------------------------------------
# Deterministic ID generation
# ---------------------------------------------------------------------------

def _deterministic_id(prefix: str, payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return f"{prefix}:{hashlib.sha256(canonical.encode()).hexdigest()[:16]}"


# ---------------------------------------------------------------------------
# Clock injection — default epoch keeps tests deterministic; production startup
# should call set_permit_clock(lambda: datetime.utcnow().isoformat() + "Z").
# ---------------------------------------------------------------------------

_EPOCH = "2024-01-01T00:00:00.000000Z"


def _default_permit_clock() -> str:
    return _EPOCH


_permit_clock: Callable[[], str] = _default_permit_clock


def set_permit_clock(clock: Optional[Callable[[], str]]) -> None:
    """Override the permit timestamp clock. Pass None to restore the default."""
    global _permit_clock
    _permit_clock = clock if clock is not None else _default_permit_clock


def reset_permit_clock() -> None:
    global _permit_clock
    _permit_clock = _default_permit_clock


# ---------------------------------------------------------------------------
# Core Models
# ---------------------------------------------------------------------------

@dataclass
class ApplicantInfo:
    """Citizen/resident applying for a permit."""
    applicant_id: str
    full_name: str
    address: str
    email: Optional[str] = None
    phone: Optional[str] = None
    municipality_id: str = ""

    def to_dict(self) -> dict:
        return {
            "applicant_id": self.applicant_id,
            "full_name": self.full_name,
            "address": self.address,
            "email": self.email,
            "phone": self.phone,
            "municipality_id": self.municipality_id,
        }


@dataclass
class PropertyInfo:
    """Property where work will be performed."""
    parcel_id: str
    address: str
    zoning_district: str = ""
    lot_size_sqft: Optional[float] = None
    is_corner_lot: bool = False
    is_historic_district: bool = False
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    geometry_geojson: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "parcel_id": self.parcel_id,
            "address": self.address,
            "zoning_district": self.zoning_district,
            "lot_size_sqft": self.lot_size_sqft,
            "is_corner_lot": self.is_corner_lot,
            "is_historic_district": self.is_historic_district,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "geometry_geojson": self.geometry_geojson,
        }

    @classmethod
    def from_dict(cls, d: dict) -> PropertyInfo:
        return cls(
            parcel_id=d["parcel_id"],
            address=d["address"],
            zoning_district=d.get("zoning_district", ""),
            lot_size_sqft=d.get("lot_size_sqft"),
            is_corner_lot=d.get("is_corner_lot", False),
            is_historic_district=d.get("is_historic_district", False),
            latitude=d.get("latitude"),
            longitude=d.get("longitude"),
            geometry_geojson=d.get("geometry_geojson"),
        )


@dataclass
class PermitDetails:
    """Details specific to the permit type."""
    permit_type: PermitType
    description: str
    estimated_cost: Optional[float] = None
    contractor_name: Optional[str] = None
    contractor_license: Optional[str] = None
    # Fence-specific
    fence_height_ft: Optional[float] = None
    fence_material: Optional[str] = None
    fence_location: Optional[str] = None  # "front", "side", "rear", "corner"
    # Shed-specific
    shed_size_sqft: Optional[float] = None
    shed_distance_from_property_line_ft: Optional[float] = None
    # Window-specific
    window_count: Optional[int] = None
    window_location: Optional[str] = None  # "front_facade", "side", "rear"
    is_historic_window_style: Optional[bool] = None
    # Garage door-specific
    garage_door_facing_street: Optional[bool] = None
    garage_door_material: Optional[str] = None

    def to_dict(self) -> dict:
        d = {
            "permit_type": self.permit_type.value,
            "description": self.description,
            "estimated_cost": self.estimated_cost,
            "contractor_name": self.contractor_name,
            "contractor_license": self.contractor_license,
        }
        # Include type-specific fields
        for attr in [
            "fence_height_ft", "fence_material", "fence_location",
            "shed_size_sqft", "shed_distance_from_property_line_ft",
            "window_count", "window_location", "is_historic_window_style",
            "garage_door_facing_street", "garage_door_material",
        ]:
            val = getattr(self, attr)
            if val is not None:
                d[attr] = val
        return d


def _coerce_attr_value(value: Any) -> str:
    """Normalize a Python attribute value for singlevaluelist comparison.

    Bools become lowercase ``"true"``/``"false"`` to match the service-map
    enumeration keys — Python's default ``str(True)`` yields ``"True"`` which
    would never match the ``"true"`` key.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def validate_permit_details(details: PermitDetails) -> list[str]:
    """Enum-check singlevaluelist attributes against the published service catalog.

    Returns a list of human-readable errors (empty = valid). Callers raise or
    accept — validation never mutates input nor throws. The canonical pilot
    catalog is shared across municipalities, so any registered ServiceEntry
    for the permit_type carries the authoritative attribute definitions.

    Parallel implementation of the same invariant enforced by
    :func:`src.permits.open311.adapter._validate_attributes`, which operates on
    Open311 payload dicts. Keep both in sync — lowercase-string comparison for
    bools is load-bearing for the ``garage_door_facing_street`` attribute.
    """
    # Lazy import avoids a models ↔ service_map cycle (service_map imports
    # PermitType from this module).
    from src.permits.open311.service_map import SERVICE_REGISTRY

    service_entry = None
    for entry in SERVICE_REGISTRY.values():
        if entry.permit_type == details.permit_type:
            service_entry = entry
            break
    if service_entry is None:
        return []

    errors: list[str] = []
    for attr in service_entry.attributes:
        if attr.get("datatype") != "singlevaluelist":
            continue
        code = attr.get("code", "")
        value = getattr(details, code, None)
        if value is None or value == "":
            continue
        allowed = {v["key"] for v in attr.get("values", [])}
        if allowed and _coerce_attr_value(value) not in allowed:
            errors.append(
                f"Invalid value {value!r} for attribute {code!r}. "
                f"Allowed values: {sorted(allowed)}"
            )
    return errors


def validate_property_info(
    property_info: PropertyInfo, permit_type: PermitType,
) -> list[str]:
    """Enum-check PropertyInfo site-context attributes against the service catalog.

    Site-context fields (``is_historic_district``, ``is_corner_lot``,
    ``zoning_district``) live on :class:`PropertyInfo`, not
    :class:`PermitDetails`, so :func:`validate_permit_details` cannot see
    them. This companion walks the same service-catalog attributes but
    against the property object.
    """
    from src.permits.open311.service_map import SERVICE_REGISTRY

    service_entry = None
    for entry in SERVICE_REGISTRY.values():
        if entry.permit_type == permit_type:
            service_entry = entry
            break
    if service_entry is None:
        return []

    errors: list[str] = []
    for attr in service_entry.attributes:
        if attr.get("datatype") != "singlevaluelist":
            continue
        code = attr.get("code", "")
        if not hasattr(property_info, code):
            continue
        value = getattr(property_info, code, None)
        if value is None or value == "":
            continue
        allowed = {v["key"] for v in attr.get("values", [])}
        if allowed and _coerce_attr_value(value) not in allowed:
            errors.append(
                f"Invalid value {value!r} for attribute {code!r}. "
                f"Allowed values: {sorted(allowed)}"
            )
    return errors


@dataclass
class CaseEvent:
    """Immutable event in the permit case timeline."""
    event_id: str
    case_id: str
    event_type: str  # "status_change", "note", "document_uploaded", "decision"
    actor: str  # applicant_id or staff_id
    timestamp: str  # ISO 8601
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "case_id": self.case_id,
            "event_type": self.event_type,
            "actor": self.actor,
            "timestamp": self.timestamp,
            "details": self.details,
        }


@dataclass
class PermitDecision:
    """Staff approval/denial decision with documented rationale."""
    decision_id: str
    case_id: str
    decision: PermitStatus  # APPROVED or DENIED
    reason: DecisionReason
    rationale: str
    conditions: list = field(default_factory=list)
    decided_by: str = ""  # staff_id
    decided_at: str = ""  # ISO 8601
    ir_precheck_result: Optional[dict] = None  # IR pipeline evaluation result
    rule_ir_id: str = ""
    rule_ir_hash: str = ""
    legal_ir_hash: str = ""
    evidence_bundle_id: str = ""
    rule_verdicts: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "decision_id": self.decision_id,
            "case_id": self.case_id,
            "decision": self.decision.value,
            "reason": self.reason.value,
            "rationale": self.rationale,
            "conditions": self.conditions,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at,
            "ir_precheck_result": self.ir_precheck_result,
            "rule_ir_id": self.rule_ir_id,
            "rule_ir_hash": self.rule_ir_hash,
            "legal_ir_hash": self.legal_ir_hash,
            "evidence_bundle_id": self.evidence_bundle_id,
            "rule_verdicts": self.rule_verdicts,
        }

    @classmethod
    def from_dict(cls, d: dict) -> PermitDecision:
        decision_val = d["decision"]
        if isinstance(decision_val, str):
            decision_val = PermitStatus(decision_val)
        reason_val = d["reason"]
        if isinstance(reason_val, str):
            reason_val = DecisionReason(reason_val)
        return cls(
            decision_id=d["decision_id"],
            case_id=d["case_id"],
            decision=decision_val,
            reason=reason_val,
            rationale=d.get("rationale", ""),
            conditions=d.get("conditions", []),
            decided_by=d.get("decided_by", ""),
            decided_at=d.get("decided_at", ""),
            ir_precheck_result=d.get("ir_precheck_result"),
            rule_ir_id=d.get("rule_ir_id", ""),
            rule_ir_hash=d.get("rule_ir_hash", ""),
            legal_ir_hash=d.get("legal_ir_hash", ""),
            evidence_bundle_id=d.get("evidence_bundle_id", ""),
            rule_verdicts=d.get("rule_verdicts", []),
        )


@dataclass
class PermitApplication:
    """
    Canonical permit case — maps to Architecture v1 Case object.

    Immutable dataclass; state transitions produce new instances via workflow engine.
    """
    case_id: str
    permit_type: PermitType
    status: PermitStatus
    applicant: ApplicantInfo
    property: PropertyInfo
    details: PermitDetails
    municipality_id: str
    created_at: str  # ISO 8601, deterministic epoch
    updated_at: str  # ISO 8601
    events: list = field(default_factory=list)  # List[CaseEvent]
    documents: list = field(default_factory=list)  # List[dict] — document references
    decision: Optional[PermitDecision] = None
    ir_evaluation: Optional[dict] = None  # IR pipeline pre-check result
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "case_id": self.case_id,
            "permit_type": self.permit_type.value,
            "status": self.status.value,
            "applicant": self.applicant.to_dict(),
            "property": self.property.to_dict(),
            "details": self.details.to_dict(),
            "municipality_id": self.municipality_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "events": [e.to_dict() for e in self.events],
            "documents": self.documents,
            "decision": self.decision.to_dict() if self.decision else None,
            "ir_evaluation": self.ir_evaluation,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: dict) -> PermitApplication:
        return cls(
            case_id=d["case_id"],
            permit_type=PermitType(d["permit_type"]),
            status=PermitStatus(d["status"]),
            applicant=ApplicantInfo(**d["applicant"]),
            property=PropertyInfo.from_dict(d["property"]),
            details=PermitDetails(
                permit_type=PermitType(d["details"]["permit_type"]),
                description=d["details"]["description"],
                estimated_cost=d["details"].get("estimated_cost"),
                contractor_name=d["details"].get("contractor_name"),
                contractor_license=d["details"].get("contractor_license"),
                fence_height_ft=d["details"].get("fence_height_ft"),
                fence_material=d["details"].get("fence_material"),
                fence_location=d["details"].get("fence_location"),
                shed_size_sqft=d["details"].get("shed_size_sqft"),
                shed_distance_from_property_line_ft=d["details"].get("shed_distance_from_property_line_ft"),
                window_count=d["details"].get("window_count"),
                window_location=d["details"].get("window_location"),
                is_historic_window_style=d["details"].get("is_historic_window_style"),
                garage_door_facing_street=d["details"].get("garage_door_facing_street"),
                garage_door_material=d["details"].get("garage_door_material"),
            ),
            municipality_id=d["municipality_id"],
            created_at=d["created_at"],
            updated_at=d["updated_at"],
            events=[CaseEvent(**e) for e in d.get("events", [])],
            documents=d.get("documents", []),
            decision=PermitDecision.from_dict(d["decision"]) if d.get("decision") else None,
            ir_evaluation=d.get("ir_evaluation"),
            metadata=d.get("metadata", {}),
        )

    @classmethod
    def create_new(
        cls,
        permit_type: PermitType,
        applicant: ApplicantInfo,
        property: PropertyInfo,
        details: PermitDetails,
        municipality_id: str,
    ) -> PermitApplication:
        """Factory: create a new permit application with an opaque, unguessable
        case_id backed by a CSPRNG so identifiers cannot be enumerated or
        predicted from submission content.
        """
        timestamp = _permit_clock()
        case_id = f"permit:{secrets.token_urlsafe(16)}"

        event = CaseEvent(
            event_id=_deterministic_id("evt", {"case": case_id, "seq": 0}),
            case_id=case_id,
            event_type="status_change",
            actor=applicant.applicant_id,
            timestamp=timestamp,
            details={"from": None, "to": "new"},
        )

        return cls(
            case_id=case_id,
            permit_type=permit_type,
            status=PermitStatus.NEW,
            applicant=applicant,
            property=property,
            details=details,
            municipality_id=municipality_id,
            created_at=timestamp,
            updated_at=timestamp,
            events=[event],
            documents=[],
            decision=None,
            ir_evaluation=None,
            metadata={},
        )
