"""
Open311 GeoReport v2 FastAPI router.

Five endpoints implement the GeoReport v2 spec:

  GET    /open311/v2/services.json              list services for a jurisdiction
  GET    /open311/v2/services/{code}.json       service definition / attributes
  POST   /open311/v2/requests.json              submit a service request
  GET    /open311/v2/requests.json              list service requests
  GET    /open311/v2/requests/{id}.json         fetch a single service request

All endpoints require ``jurisdiction_id`` and validate it against the
known-tenants registry defined in :mod:`src.permits.api.routes`. Unknown
jurisdictions always produce 400 — we never expose an existence oracle for
unrecognized tenants.
"""

from __future__ import annotations

from typing import Optional

try:
    from fastapi import APIRouter, HTTPException, Query, Request
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False

from src.permits.api.routes import (
    _known_tenants, _rate_limit_tenant, get_current_store,
)
from src.permits.middleware.rate_limit import (
    _resolve_client_ip, check_read_limit, check_write_limit,
)
from src.permits.open311.adapter import (
    application_to_open311, open311_to_application,
)
from src.permits.open311.service_map import (
    get_service, get_services_for_municipality,
)
from src.permits.rules_precheck import run_precheck


def _validate_jurisdiction(jurisdiction_id: Optional[str]) -> str:
    """Return the jurisdiction id or raise 400 for missing/unknown values.

    Sentinel-shaped ids (``__*``) are rejected before the known-tenants
    lookup so a caller can't reference a server-reserved bucket (such as
    ``__admin_unscoped__``) through a spoofed jurisdiction.
    """
    if not jurisdiction_id or not str(jurisdiction_id).strip():
        raise HTTPException(
            status_code=400, detail="jurisdiction_id is required",
        )
    if str(jurisdiction_id).startswith("__"):
        raise HTTPException(
            status_code=400, detail="Invalid jurisdiction_id",
        )
    if jurisdiction_id not in _known_tenants():
        raise HTTPException(
            status_code=400,
            detail=f"Unknown jurisdiction_id: {jurisdiction_id}",
        )
    return jurisdiction_id


# Open311 GeoReport v2 requires an api_key on POST /requests. For the pilot,
# we treat this as a speed-bump, not an auth boundary: the shared public key
# below is safe to hand out to any citizen UI, and its only purpose is to
# make unauthenticated flooding trivially blockable at the edge. Real
# abuse-resistant auth (rate limits, per-user tokens, CAPTCHA) is out of
# scope for Pilot A.
_OPEN311_PUBLIC_KEYS: set[str] = {"ortus-open311-public"}


def _require_api_key(request: "Request", payload: dict) -> None:
    """Raise 401 unless the request carries a recognized Open311 api_key."""
    api_key = payload.get("api_key") or request.headers.get("x-api-key")
    if not api_key or api_key not in _OPEN311_PUBLIC_KEYS:
        raise HTTPException(status_code=401, detail="Missing or invalid api_key")


_DEFAULT_PAGE_SIZE = 100
_MAX_PAGE_SIZE = 1000


async def _read_payload(request: "Request") -> dict:
    """Accept Open311's dual-format submissions — JSON or form-encoded."""
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        return await request.json()
    form = await request.form()
    return {k: v for k, v in form.items()}


def create_open311_router() -> "APIRouter":
    """Build the Open311 GeoReport v2 FastAPI router.

    The router shares the tenant-scoped permit store with the canonical
    permit router by reaching through :func:`get_current_store` on every
    call. This keeps both surfaces strictly consistent — a case submitted
    through Open311 is immediately visible through the canonical endpoints,
    and vice versa — and tracks store swaps (e.g. ``reset_store`` in tests).
    """
    if not FASTAPI_AVAILABLE:
        raise ImportError(
            "FastAPI is required for Open311 routes. "
            "Install with: pip install fastapi",
        )

    router = APIRouter(prefix="/open311/v2", tags=["open311"])

    @router.get("/discovery.json")
    def service_discovery():
        """Open311 GeoReport v2 service discovery document.

        Per spec, discovery is per-deployment — it describes where the
        endpoints live, not which tenants they serve, so no jurisdiction_id
        is required. Every endpoint carries the ``specification``, ``type``,
        ``formats``, and ``changeset`` fields the spec requires so client
        libraries can auto-configure from this response alone.
        """
        changeset = "2026-04-18"
        spec_url = "https://wiki.open311.org/GeoReport_v2"
        return {
            "version": "v2",
            "changeset": changeset,
            "contact": "ortus-pilot@civicos-institute.org",
            "key_service": "fence-permit",
            "endpoints": [
                {
                    "specification": spec_url,
                    "url": "https://{jurisdiction}.ortus.civicos.ai/open311/v2/services.json",
                    "type": "production",
                    "formats": ["json"],
                    "changeset": changeset,
                },
                {
                    "specification": spec_url,
                    "url": "https://{jurisdiction}.ortus.civicos.ai/open311/v2/services/{service_code}.json",
                    "type": "production",
                    "formats": ["json"],
                    "changeset": changeset,
                },
                {
                    "specification": spec_url,
                    "url": "https://{jurisdiction}.ortus.civicos.ai/open311/v2/requests.json",
                    "type": "production",
                    "formats": ["json"],
                    "changeset": changeset,
                },
                {
                    "specification": spec_url,
                    "url": "https://{jurisdiction}.ortus.civicos.ai/open311/v2/requests/{service_request_id}.json",
                    "type": "production",
                    "formats": ["json"],
                    "changeset": changeset,
                },
            ],
        }

    @router.get("/services.json")
    def list_services(
        request: Request,
        jurisdiction_id: Optional[str] = Query(None),
    ):
        check_read_limit(
            _rate_limit_tenant(jurisdiction_id), _resolve_client_ip(request),
        )
        muni = _validate_jurisdiction(jurisdiction_id)
        entries = get_services_for_municipality(muni)
        return [e.to_service_summary() for e in entries]

    @router.get("/services/{service_code}.json")
    def get_service_definition(
        service_code: str,
        request: Request,
        jurisdiction_id: Optional[str] = Query(None),
    ):
        check_read_limit(
            _rate_limit_tenant(jurisdiction_id), _resolve_client_ip(request),
        )
        muni = _validate_jurisdiction(jurisdiction_id)
        entry = get_service(muni, service_code)
        if entry is None:
            raise HTTPException(status_code=404, detail="Unknown service_code")
        return entry.to_service_definition()

    @router.post("/requests.json")
    async def submit_request(request: Request):
        payload = await _read_payload(request)
        jurisdiction_id = payload.get("jurisdiction_id")
        # Rate limit runs first — before jurisdiction validation and api_key
        # verification — so a caller hammering with bad keys is still capped.
        # Normalized tenant prevents unknown-id spamming from escaping the
        # limiter via fresh buckets.
        check_write_limit(
            _rate_limit_tenant(jurisdiction_id), _resolve_client_ip(request),
        )
        _validate_jurisdiction(jurisdiction_id)
        _require_api_key(request, payload)

        try:
            application, muni = open311_to_application(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        # Run the rules pre-check immediately — the canonical route does the
        # same on submission, so the two surfaces stay behaviorally aligned.
        precheck = run_precheck(application)
        application.ir_evaluation = precheck.to_dict()
        get_current_store().save(muni, application)

        return {
            "service_requests": [
                {
                    "service_request_id": application.case_id,
                    "service_notice": "",
                    "account_id": application.applicant.applicant_id,
                },
            ],
        }

    @router.get("/requests.json")
    def list_requests(
        request: Request,
        jurisdiction_id: Optional[str] = Query(None),
        service_request_id: Optional[str] = Query(None),
        service_code: Optional[str] = Query(None),
        page: int = Query(1, ge=1),
        page_size: int = Query(_DEFAULT_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE),
    ):
        check_read_limit(
            _rate_limit_tenant(jurisdiction_id), _resolve_client_ip(request),
        )
        muni = _validate_jurisdiction(jurisdiction_id)
        store = get_current_store()
        if service_request_id:
            # Single-case fetch: the service_code filter still applies, and
            # a mismatch (or missing case) yields an empty page rather than
            # disclosing details about cases in other jurisdictions.
            app = store.load(muni, service_request_id)
            apps = [app] if app is not None else []
            if service_code and apps:
                apps = [
                    a for a in apps
                    if a.metadata.get("open311_service_code") == service_code
                ]
            total_count = len(apps)
            start = (page - 1) * page_size
            end = start + page_size
            page_apps = apps[start:end]
        else:
            page_apps, total_count = store.list_applications(
                muni,
                page=page,
                page_size=page_size,
                service_code=service_code,
            )
        return {
            "service_requests": [application_to_open311(a) for a in page_apps],
            "total_count": total_count,
            "page": page,
            "page_size": page_size,
        }

    @router.get("/requests/{service_request_id}.json")
    def get_request(
        service_request_id: str,
        request: Request,
        jurisdiction_id: Optional[str] = Query(None),
    ):
        check_read_limit(
            _rate_limit_tenant(jurisdiction_id), _resolve_client_ip(request),
        )
        muni = _validate_jurisdiction(jurisdiction_id)
        app = get_current_store().load(muni, service_request_id)
        if app is None:
            raise HTTPException(
                status_code=404, detail="Service request not found",
            )
        # Open311 GeoReport v2 spec returns service request fetches as a
        # one-element array, not a bare object — wrap accordingly.
        return [application_to_open311(app)]

    return router
