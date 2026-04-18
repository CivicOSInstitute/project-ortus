"""
Permit API Routes — FastAPI router for the permit module.

Public endpoints (5):
  POST   /permits                    — Submit new permit application
  GET    /permits/{case_id}          — Get application status
  GET    /permits/{case_id}/timeline — Get case event timeline
  GET    /permits/{case_id}/precheck — Get rules pre-check result
  GET    /permits/{case_id}/decision — Get decision details

Admin endpoints (4):
  GET    /admin/permits              — List applications (filterable)
  POST   /admin/permits/{case_id}/review     — Move to in_review
  POST   /admin/permits/{case_id}/request-info — Request more info
  POST   /admin/permits/{case_id}/decide      — Approve or deny

All admin endpoints require API key for pilot.
"""

from __future__ import annotations

from typing import Optional

# FastAPI is optional at import time — allows testing without it
try:
    from fastapi import APIRouter, HTTPException, Header, Query, Request
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False


from src.permits.models.permit import (
    ApplicantInfo, PermitApplication, PermitDetails,
    PermitType, PropertyInfo, validate_permit_details,
    validate_property_info,
)
from src.permits.workflow.engine import (
    InvalidTransition, MissingRationale, PermitWorkflow,
)
from src.permits.rules_precheck import run_precheck
from src.permits.middleware.rate_limit import (
    _resolve_client_ip, check_read_limit, check_write_limit, reset_rate_limits,
)
from src.permits.storage.base import PermitStore
from src.permits.storage.factory import get_store as _make_store


# ---------------------------------------------------------------------------
# Pluggable storage
#
# The module owns a single :class:`PermitStore` instance. Route handlers
# and the Open311 router reach in through :func:`get_current_store` so a
# call to :func:`reset_store` (or :func:`set_store`) swaps the backend
# atomically for everyone. The default backend is chosen by the factory
# (in-memory unless ``ORTUS_STORE_BACKEND`` says otherwise).
# ---------------------------------------------------------------------------

_store: PermitStore = _make_store()


def reset_store() -> None:
    """Replace the active store with a fresh instance (for testing)."""
    global _store
    _store = _make_store()
    reset_rate_limits()


def set_store(store: PermitStore) -> None:
    """Swap in a specific store instance (for testing / DI)."""
    global _store
    _store = store


def get_current_store() -> PermitStore:
    """Return the active :class:`PermitStore` — follow reference each call."""
    return _store


# ---------------------------------------------------------------------------
# Per-municipality API key registry (pilot simplicity)
#
# Maps api_key → municipality_id. The sentinel "*" grants super-admin access.
# No prefix-based fallback — every key must be listed explicitly.
# ---------------------------------------------------------------------------

_MUNICIPALITY_KEYS: dict[str, str] = {
    "ortus-admin-springfield": "springfield-il",
    "ortus-admin-jupiter": "jupiter-fl",
    "ortus-admin-pilot": "*",
    # Test super-admin fixture used by the pilot test suite.
    "ortus-admin-test-001": "*",
}

_SUPER_ADMIN = "*"


def _known_tenants() -> set[str]:
    """Valid municipality ids — the default pilot tenants plus any explicit
    tenant ids mapped to API keys."""
    tenants = {"springfield-il", "jupiter-fl"}
    for muni in _MUNICIPALITY_KEYS.values():
        if muni != _SUPER_ADMIN:
            tenants.add(muni)
    return tenants


def _rate_limit_tenant(municipality_id: Optional[str]) -> str:
    """Normalize tenant for rate-limit keying. Unknown tenants share one bucket.

    Without this, an attacker could send 1000 different fake tenant ids and
    get 1000 fresh per-IP buckets, walking around the limiter entirely.
    """
    if municipality_id and municipality_id in _known_tenants():
        return municipality_id
    return "__unknown_tenant__"


def _validate_municipality_id(municipality_id: Optional[str]) -> str:
    """Validate and normalize a caller-supplied municipality_id.

    Rejects sentinel-shaped values (``__*``) — those namespaces belong to the
    server (e.g. ``__admin_unscoped__``) and must not be addressable by
    clients, or a POST could DoS the shared admin bucket.
    """
    if not municipality_id or not str(municipality_id).strip():
        raise HTTPException(status_code=400, detail="municipality_id is required")
    if str(municipality_id).startswith("__"):
        raise HTTPException(status_code=400, detail="Invalid municipality_id")
    return str(municipality_id).strip()


def _verify_admin(api_key: Optional[str]) -> tuple[bool, Optional[str]]:
    """Return (authorized, municipality_id).

    municipality_id is "*" for super-admin, a specific id for tenant-scoped
    keys, or None when the key is not recognized.
    """
    if not api_key:
        return (False, None)
    if api_key in _MUNICIPALITY_KEYS:
        return (True, _MUNICIPALITY_KEYS[api_key])
    return (False, None)


def _authorized_for(authorized_muni: Optional[str], target_muni: str) -> bool:
    """True if the caller's scope covers target_muni."""
    if authorized_muni == _SUPER_ADMIN:
        return True
    return authorized_muni == target_muni


def _find_admin_case(
    case_id: str,
    authorized_muni: Optional[str],
) -> tuple[Optional[PermitApplication], Optional[str]]:
    """Look up a case within the caller's authorized scope.

    Super-admin searches every tenant bucket; a tenant-scoped caller only
    ever sees cases in their own tenant, so a case that exists elsewhere is
    indistinguishable from a case that does not exist at all — this avoids
    an existence oracle across tenants. Returns ``(app, municipality_id)``
    so callers can save under the correct tenant without re-reading.
    """
    store = get_current_store()
    if authorized_muni == _SUPER_ADMIN:
        app, muni = store.find_any_tenant(case_id)
        return (app, muni)
    if not authorized_muni:
        return (None, None)
    app = store.load(authorized_muni, case_id)
    return (app, authorized_muni if app else None)


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------

def create_permit_router() -> "APIRouter":
    """Create and return the FastAPI router for permit endpoints."""
    if not FASTAPI_AVAILABLE:
        raise ImportError("FastAPI is required for API routes. Install with: pip install fastapi")

    router = APIRouter(prefix="/api/v1", tags=["permits"])

    # --- Public endpoints ---

    @router.post("/convert", response_model=dict)
    def convert_document_endpoint(request: Request, payload: dict):
        municipality_id = str(payload.get("municipality_id", "springfield-il")).strip()
        check_write_limit(_rate_limit_tenant(municipality_id), _resolve_client_ip(request))
        """Convert raw ordinance text into a Legal IR document.

        Thin wrapper over :func:`convert_document` that accepts inline text
        so the admin GUI can demonstrate the conversion pipeline. The
        ``municipality_id`` is passed through as the IR's ``tenant_id``.
        """
        from src.permits.document_converter import convert_document

        text = payload.get("text") or ""
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=400, detail="text is required")
        municipality_id = payload.get("municipality_id") or "default"
        if not isinstance(municipality_id, str):
            raise HTTPException(status_code=400, detail="municipality_id must be a string")
        try:
            result = convert_document(
                text,
                tenant_id=municipality_id,
                source_title=payload.get("source_title") or "inline",
                source_jurisdiction=payload.get("source_jurisdiction") or municipality_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return result

    @router.post("/permits", response_model=dict)
    def submit_application(payload: dict, request: Request):
        """Submit a new permit application."""
        # Rate limit runs first — before any payload validation — so that a
        # client hammering the endpoint with invalid bodies is still capped.
        # The bucket key is normalized so unknown tenants collapse into a
        # single shared bucket (see _rate_limit_tenant).
        municipality_id = payload.get("municipality_id")
        check_write_limit(
            _rate_limit_tenant(municipality_id), _resolve_client_ip(request),
        )

        municipality_id = _validate_municipality_id(municipality_id)

        if municipality_id not in _known_tenants():
            raise HTTPException(status_code=400, detail=f"Unknown municipality_id: {municipality_id}")

        # If the applicant block declares a municipality, it must agree with
        # the top-level field — mismatches are rejected rather than silently
        # reconciled, so tenant scoping cannot be spoofed from the applicant.
        applicant_payload = payload.get("applicant") or {}
        applicant_muni = applicant_payload.get("municipality_id")
        if applicant_muni and applicant_muni != municipality_id:
            raise HTTPException(
                status_code=400,
                detail="applicant.municipality_id does not match municipality_id",
            )

        try:
            applicant = ApplicantInfo(**payload["applicant"])
            prop = PropertyInfo(**payload["property"])
            details_payload = payload["details"]
            details_payload["permit_type"] = PermitType(details_payload["permit_type"])
            details = PermitDetails(**details_payload)
        except (KeyError, ValueError) as e:
            raise HTTPException(status_code=400, detail=f"Invalid application data: {e}")

        application = PermitApplication.create_new(
            permit_type=details.permit_type,
            applicant=applicant,
            property=prop,
            details=details,
            municipality_id=municipality_id,
        )

        # Enum-validate attributes against the published service catalog so
        # callers can't slip values past the canonical surface that the
        # Open311 adapter would reject. Site-context attributes live on
        # PropertyInfo, so they need a separate pass.
        validation_errors = validate_permit_details(application.details)
        validation_errors.extend(
            validate_property_info(application.property, application.permit_type)
        )
        if validation_errors:
            raise HTTPException(status_code=400, detail="; ".join(validation_errors))

        # Run pre-check immediately
        precheck = run_precheck(application)
        app_with_precheck = PermitApplication(
            **{k: v for k, v in application.__dict__.items() if k != "ir_evaluation"}
        )
        app_with_precheck.ir_evaluation = precheck.to_dict()

        get_current_store().save(municipality_id, app_with_precheck)
        return {"case_id": app_with_precheck.case_id, "status": app_with_precheck.status.value, "precheck": precheck.to_dict()}

    def _require_muni(municipality_id: Optional[str]) -> str:
        if not municipality_id or not str(municipality_id).strip():
            raise HTTPException(status_code=400, detail="municipality_id is required")
        return municipality_id

    @router.get("/permits/{case_id}", response_model=dict)
    def get_application(
        case_id: str,
        request: Request,
        municipality_id: Optional[str] = Query(None),
    ):
        """Get permit application status."""
        check_read_limit(
            _rate_limit_tenant(municipality_id), _resolve_client_ip(request),
        )
        muni = _require_muni(municipality_id)
        app = get_current_store().load(muni, case_id)
        if not app:
            raise HTTPException(status_code=404, detail="Case not found")
        return app.to_dict()

    @router.get("/permits/{case_id}/timeline", response_model=dict)
    def get_timeline(
        case_id: str,
        request: Request,
        municipality_id: Optional[str] = Query(None),
    ):
        """Get case event timeline."""
        check_read_limit(
            _rate_limit_tenant(municipality_id), _resolve_client_ip(request),
        )
        muni = _require_muni(municipality_id)
        app = get_current_store().load(muni, case_id)
        if not app:
            raise HTTPException(status_code=404, detail="Case not found")
        return {"case_id": case_id, "events": [e.to_dict() for e in app.events]}

    @router.get("/permits/{case_id}/precheck", response_model=dict)
    def get_precheck(
        case_id: str,
        request: Request,
        municipality_id: Optional[str] = Query(None),
    ):
        """Get rules pre-check result."""
        check_read_limit(
            _rate_limit_tenant(municipality_id), _resolve_client_ip(request),
        )
        muni = _require_muni(municipality_id)
        app = get_current_store().load(muni, case_id)
        if not app:
            raise HTTPException(status_code=404, detail="Case not found")
        if not app.ir_evaluation:
            precheck = run_precheck(app)
            return {"case_id": case_id, "precheck": precheck.to_dict()}
        return {"case_id": case_id, "precheck": app.ir_evaluation}

    @router.get("/permits/{case_id}/decision", response_model=dict)
    def get_decision(
        case_id: str,
        request: Request,
        municipality_id: Optional[str] = Query(None),
    ):
        """Get decision details."""
        check_read_limit(
            _rate_limit_tenant(municipality_id), _resolve_client_ip(request),
        )
        muni = _require_muni(municipality_id)
        app = get_current_store().load(muni, case_id)
        if not app:
            raise HTTPException(status_code=404, detail="Case not found")
        if not app.decision:
            raise HTTPException(status_code=404, detail="No decision yet")
        return app.decision.to_dict()

    # --- Admin endpoints ---

    @router.get("/admin/permits", response_model=dict)
    def list_applications(
        request: Request,
        x_api_key: str = Header(None),
        status: Optional[str] = Query(None),
        permit_type: Optional[str] = Query(None),
        municipality_id: Optional[str] = Query(None),
        search: Optional[str] = Query(None),
        page: int = Query(1, ge=1),
        page_size: int = Query(25, ge=1, le=200),
    ):
        """List applications (admin only).

        Scoping rules:
        - Tenant-scoped keys only ever see their own tenant.
        - Super-admin keys see the requested municipality_id when provided,
          or every tenant otherwise.

        ``page`` / ``page_size`` paginate the result (1-indexed). ``search``
        matches a case_id prefix or applicant-name substring, case-insensitive.
        Filtering (status, permit_type, search) runs before pagination so
        counts reflect the filtered total, not the unfiltered bucket size.
        """
        # Rate limit before auth so a brute-force key sweep is still capped.
        # The rate bucket uses the *requested* tenant (normalized so unknown
        # values collapse to a shared bucket) or an unscoped sentinel when no
        # filter was supplied, so an attacker can't escape their per-tenant
        # ceiling by hitting admin paths with random tenant ids.
        bucket = (
            _rate_limit_tenant(municipality_id)
            if municipality_id
            else "__admin_unscoped__"
        )
        check_read_limit(bucket, _resolve_client_ip(request))

        ok, authorized_muni = _verify_admin(x_api_key)
        if not ok:
            raise HTTPException(status_code=401, detail="Invalid API key")

        store = get_current_store()
        if municipality_id:
            if not _authorized_for(authorized_muni, municipality_id):
                raise HTTPException(status_code=403, detail="Not authorized for this municipality")
            apps, _ = store.list_applications(municipality_id, page=1, page_size=10_000)
            results = list(apps)
        elif authorized_muni == _SUPER_ADMIN:
            rows, _ = store.list_all(page=1, page_size=10_000)
            results = [app for _muni, app in rows]
        else:
            # Tenant-scoped key with no explicit filter: restrict to caller's tenant.
            apps, _ = store.list_applications(authorized_muni or "", page=1, page_size=10_000)
            results = list(apps)

        if status:
            results = [a for a in results if a.status.value == status]
        if permit_type:
            results = [a for a in results if a.details.permit_type.value == permit_type]
        if search:
            needle = search.strip().lower()
            if needle:
                results = [
                    a for a in results
                    if needle in a.case_id.lower()
                    or needle in (a.applicant.full_name or "").lower()
                ]

        total = len(results)
        start = (page - 1) * page_size
        end = start + page_size
        page_items = results[start:end]

        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "applications": [a.to_dict() for a in page_items],
        }

    def _resolve_admin_case(
        case_id: str,
        x_api_key: Optional[str],
    ) -> tuple[PermitApplication, str]:
        ok, authorized_muni = _verify_admin(x_api_key)
        if not ok:
            raise HTTPException(status_code=401, detail="Invalid API key")
        # Scope lookup to the authorized tenant(s). A missing case and a case
        # in another tenant both produce 404, eliminating the cross-tenant
        # existence oracle that a 403 would expose.
        app, muni = _find_admin_case(case_id, authorized_muni)
        if not app or not muni:
            raise HTTPException(status_code=404, detail="Case not found")
        return app, muni

    @router.post("/admin/permits/{case_id}/review", response_model=dict)
    def submit_for_review(
        case_id: str,
        payload: dict,
        request: Request,
        x_api_key: str = Header(None),
    ):
        """Move application to in_review (admin)."""
        # Rate limit before auth so failed API-key attempts don't get a free
        # ride past the limiter. We don't know the tenant yet — key on the
        # (unscoped) admin bucket plus client IP so one attacker is bounded.
        check_write_limit("__admin_unscoped__", _resolve_client_ip(request))
        app, muni = _resolve_admin_case(case_id, x_api_key)
        try:
            updated = PermitWorkflow.submit_for_review(app, actor=payload.get("staff_id", "admin"))
        except InvalidTransition as e:
            raise HTTPException(status_code=409, detail=str(e))
        get_current_store().save(muni, updated)
        return updated.to_dict()

    @router.post("/admin/permits/{case_id}/request-info", response_model=dict)
    def request_info(
        case_id: str,
        payload: dict,
        request: Request,
        x_api_key: str = Header(None),
    ):
        """Request more info from applicant (admin)."""
        check_write_limit("__admin_unscoped__", _resolve_client_ip(request))
        app, muni = _resolve_admin_case(case_id, x_api_key)
        try:
            updated = PermitWorkflow.request_info(
                app, staff_id=payload.get("staff_id", "admin"),
                info_requested=payload.get("info_requested", ""),
            )
        except InvalidTransition as e:
            raise HTTPException(status_code=409, detail=str(e))
        get_current_store().save(muni, updated)
        return updated.to_dict()

    @router.post("/admin/permits/{case_id}/decide", response_model=dict)
    def decide_application(
        case_id: str,
        payload: dict,
        request: Request,
        x_api_key: str = Header(None),
    ):
        """Approve or deny application (admin)."""
        check_write_limit("__admin_unscoped__", _resolve_client_ip(request))
        app, muni = _resolve_admin_case(case_id, x_api_key)

        decision = payload.get("decision")  # "approve" or "deny"
        rationale = payload.get("rationale", "")
        staff_id = payload.get("staff_id", "admin")

        try:
            if decision == "approve":
                updated = PermitWorkflow.approve(app, staff_id=staff_id, rationale=rationale)
            elif decision == "deny":
                updated = PermitWorkflow.deny(app, staff_id=staff_id, rationale=rationale)
            else:
                raise HTTPException(status_code=400, detail="Decision must be 'approve' or 'deny'")
        except (InvalidTransition, MissingRationale) as e:
            raise HTTPException(status_code=409, detail=str(e))

        get_current_store().save(muni, updated)
        return updated.to_dict()

    return router
