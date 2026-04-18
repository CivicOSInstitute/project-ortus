"""
Pure translation between Open311 GeoReport v2 payloads and ORTUS canonical
permit objects.

No FastAPI or HTTP dependencies — these functions are importable from
tests, CLI tools, or background workers that never see an HTTP request.

Open311 spec reference: http://wiki.open311.org/GeoReport_v2/
"""

from __future__ import annotations

import secrets
from typing import Any, Optional

from src.permits.boundary.resolver import get_boundary_resolver
from src.permits.models.permit import (
    ApplicantInfo, PermitApplication, PermitDetails, PermitStatus,
    PermitType, PropertyInfo,
)
from src.permits.open311.service_map import (
    ServiceEntry, get_service, get_service_code,
)


# ---------------------------------------------------------------------------
# Status mapping
# ---------------------------------------------------------------------------

# Open311 exposes only two statuses — "open" and "closed". ORTUS preserves
# its finer-grained workflow internally; the mapping below flattens that
# for external visibility.
_OPEN_STATUSES = {
    PermitStatus.NEW,
    PermitStatus.IN_REVIEW,
    PermitStatus.NEEDS_INFO,
}

_CLOSED_STATUSES = {
    PermitStatus.APPROVED,
    PermitStatus.DENIED,
    PermitStatus.CLOSED,
}


def _open311_status(status: PermitStatus) -> str:
    if status in _CLOSED_STATUSES:
        return "closed"
    return "open"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _as_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _as_optional_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


_TRUTHY_STRINGS = {"true", "1", "yes"}
_FALSY_STRINGS = {"false", "0", "no"}


def _as_optional_bool(value: Any) -> Optional[bool]:
    """Coerce Open311 string/bool inputs to a tri-state bool (True/False/None).

    Open311 payloads can arrive as JSON (native booleans) or as form-encoded
    submissions (everything is a string). Only explicit truthy/falsy markers
    are recognized — anything ambiguous yields None so downstream review can
    detect the gap rather than silently defaulting.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUTHY_STRINGS:
            return True
        if lowered in _FALSY_STRINGS:
            return False
    return None


_MAX_DESCRIPTION_LENGTH = 4000


def _full_name(payload: dict) -> str:
    first = _as_str(payload.get("first_name"))
    last = _as_str(payload.get("last_name"))
    combined = " ".join(part for part in (first, last) if part).strip()
    return combined or "Anonymous"


def _resolve_applicant_id(payload: dict) -> str:
    account_id = _as_str(payload.get("account_id"))
    if account_id:
        return account_id
    return f"anon:{secrets.token_urlsafe(8)}"


def _details_from_payload(
    service_entry: ServiceEntry, payload: dict,
) -> PermitDetails:
    """Build PermitDetails from the Open311 payload.

    The Open311 spec carries permit-type-specific fields as free-form
    attributes at the top level of the submission; we pull out the
    known ones and leave the rest for downstream review.
    """
    description = _as_str(payload.get("description"))
    if len(description) > _MAX_DESCRIPTION_LENGTH:
        description = description[:_MAX_DESCRIPTION_LENGTH] + "..."
    return PermitDetails(
        permit_type=service_entry.permit_type,
        description=description,
        estimated_cost=_as_optional_float(payload.get("estimated_cost")),
        contractor_name=payload.get("contractor_name") or None,
        contractor_license=payload.get("contractor_license") or None,
        fence_height_ft=_as_optional_float(payload.get("fence_height_ft")),
        fence_material=payload.get("fence_material") or None,
        fence_location=payload.get("fence_location") or None,
        shed_size_sqft=_as_optional_float(payload.get("shed_size_sqft")),
        shed_distance_from_property_line_ft=_as_optional_float(
            payload.get("shed_distance_from_property_line_ft"),
        ),
        window_count=(
            int(payload["window_count"])
            if payload.get("window_count") not in (None, "")
            else None
        ),
        window_location=payload.get("window_location") or None,
        is_historic_window_style=_as_optional_bool(
            payload.get("is_historic_window_style"),
        ),
        garage_door_facing_street=_as_optional_bool(
            payload.get("garage_door_facing_street"),
        ),
        garage_door_material=payload.get("garage_door_material") or None,
    )




def _validate_attributes(service_entry: ServiceEntry, payload: dict) -> None:
    """Validate singlevaluelist attribute values against service definition.

    Raises ValueError listing the invalid attribute and its allowed values.

    Parallel implementation of the same invariant enforced by
    :func:`src.permits.models.permit.validate_permit_details`, which operates
    on canonical :class:`PermitDetails` dataclasses. The two surfaces take
    different input shapes (payload dict vs. dataclass attributes) so full
    unification is impractical, but the comparison logic — including
    lowercase-string coercion for Python bools — must stay aligned or a value
    accepted by one surface could be rejected by the other.
    """
    for attr in service_entry.attributes:
        if attr.get("datatype") != "singlevaluelist":
            continue
        code = attr.get("code", "")
        raw = payload.get(code)
        if raw is None or raw == "":
            continue  # missing optional attrs are fine
        allowed = {v["key"] for v in attr.get("values", [])}
        if isinstance(raw, bool):
            candidate = "true" if raw else "false"
        else:
            candidate = str(raw)
        if allowed and candidate not in allowed:
            raise ValueError(
                f"Invalid value {raw!r} for attribute {code!r}. "
                f"Allowed values: {sorted(allowed)}"
            )

# ---------------------------------------------------------------------------
# Inbound: Open311 -> ORTUS
# ---------------------------------------------------------------------------

def open311_to_application(payload: dict) -> tuple[PermitApplication, str]:
    """Translate an Open311 POST /requests payload into a PermitApplication.

    Returns the application (with its canonical opaque case_id) plus the
    resolved municipality_id. The caller is responsible for storing the
    application in the tenant-scoped permit store and running the rules
    pre-check.

    Raises:
        ValueError: when required fields (``jurisdiction_id``,
            ``service_code``) are absent or when the service code is not
            registered for the requested municipality.
    """
    jurisdiction_id = _as_str(payload.get("jurisdiction_id"))
    if not jurisdiction_id:
        raise ValueError("jurisdiction_id is required")

    service_code = _as_str(payload.get("service_code"))
    if not service_code:
        raise ValueError("service_code is required")

    service_entry = get_service(jurisdiction_id, service_code)
    if service_entry is None:
        raise ValueError(
            f"Unknown service_code {service_code!r} for jurisdiction "
            f"{jurisdiction_id!r}",
        )

    _validate_attributes(service_entry, payload)

    applicant = ApplicantInfo(
        applicant_id=_resolve_applicant_id(payload),
        full_name=_full_name(payload),
        address=_as_str(payload.get("address_string")),
        email=payload.get("email") or None,
        phone=payload.get("phone") or None,
        municipality_id=jurisdiction_id,
    )

    latitude = _as_optional_float(payload.get("lat"))
    longitude = _as_optional_float(payload.get("long"))
    if latitude is not None and not -90.0 <= latitude <= 90.0:
        raise ValueError(
            f"latitude {latitude} is out of bounds (expected -90..90)",
        )
    if longitude is not None and not -180.0 <= longitude <= 180.0:
        raise ValueError(
            f"longitude {longitude} is out of bounds (expected -180..180)",
        )

    historic = _as_optional_bool(payload.get("is_historic_district"))
    corner = _as_optional_bool(payload.get("is_corner_lot"))
    prop = PropertyInfo(
        parcel_id=_as_str(payload.get("address_id")),
        address=_as_str(payload.get("address_string")),
        zoning_district=_as_str(payload.get("zoning_district")),
        is_corner_lot=bool(corner) if corner is not None else False,
        is_historic_district=bool(historic) if historic is not None else False,
        latitude=latitude,
        longitude=longitude,
    )

    details = _details_from_payload(service_entry, payload)

    application = PermitApplication.create_new(
        permit_type=service_entry.permit_type,
        applicant=applicant,
        property=prop,
        details=details,
        municipality_id=jurisdiction_id,
    )

    media_url = _as_str(payload.get("media_url"))
    if media_url:
        application.metadata["media_url"] = media_url
    application.metadata["open311_service_code"] = service_code

    if latitude is not None and longitude is not None:
        application.metadata["is_within_boundary"] = (
            get_boundary_resolver().is_within_boundary(
                jurisdiction_id, latitude, longitude,
            )
        )

    return application, jurisdiction_id


# ---------------------------------------------------------------------------
# Outbound: ORTUS -> Open311
# ---------------------------------------------------------------------------

def _extensions_block(app: PermitApplication) -> dict:
    """Collect IR-pipeline provenance into a non-standard extensions block.

    Open311 explicitly permits vendor extensions on response payloads.
    Exposing the Rule/Legal IR hashes and evidence bundle id lets external
    consumers verify the decision chain without peeking inside the canonical
    case representation.
    """
    ext: dict[str, Any] = {}

    precheck = app.ir_evaluation or {}
    if precheck.get("rule_ir_id"):
        ext["rule_ir_id"] = precheck["rule_ir_id"]
    if precheck.get("rule_ir_hash"):
        ext["rule_ir_hash"] = precheck["rule_ir_hash"]
    if precheck.get("legal_ir_hash"):
        ext["legal_ir_hash"] = precheck["legal_ir_hash"]

    decision = app.decision
    if decision is not None:
        if decision.rule_ir_id:
            ext["rule_ir_id"] = decision.rule_ir_id
        if decision.rule_ir_hash:
            ext["rule_ir_hash"] = decision.rule_ir_hash
        if decision.legal_ir_hash:
            ext["legal_ir_hash"] = decision.legal_ir_hash
        if decision.evidence_bundle_id:
            ext["evidence_bundle_id"] = decision.evidence_bundle_id

    return ext


def application_to_open311(app: PermitApplication) -> dict:
    """Render an ORTUS permit case as an Open311 service request response."""
    service_code = get_service_code(app.municipality_id, app.permit_type)
    service_entry = (
        get_service(app.municipality_id, service_code)
        if service_code else None
    )
    service_name = service_entry.service_name if service_entry else ""

    # Open311 status_notes is public. Never leak staff rationale through it —
    # canonical decision text can be deliberative and may cite non-public
    # internal context. Consumers that need the full record can subscribe to
    # the signed decision bundle exposed via the canonical admin API.
    status_notes = ""
    if app.decision is not None:
        if app.decision.decision == PermitStatus.APPROVED:
            status_notes = "approved"
        elif app.decision.decision == PermitStatus.DENIED:
            status_notes = "denied"

    response: dict[str, Any] = {
        "service_request_id": app.case_id,
        "status": _open311_status(app.status),
        "status_notes": status_notes,
        "service_code": service_code or "",
        "service_name": service_name,
        "description": app.details.description,
        "agency_responsible": "Building Department",
        "requested_datetime": app.created_at,
        "updated_datetime": app.updated_at,
        "address": app.property.address,
        "address_id": app.property.parcel_id,
        "lat": app.property.latitude,
        "long": app.property.longitude,
        "jurisdiction_id": app.municipality_id,
        "extensions": _extensions_block(app),
    }
    return response
