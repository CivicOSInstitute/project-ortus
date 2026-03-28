"""
api_server — ORTUS HTTP API Server.

Exposes reasoning, review, and health endpoints with auth and governance gating.

Auth layer:
    ORTUS_API_KEY header → ApiAuthGate → AuthContext
    Role scopes: operator (full) | reviewer (read + review)
    Strict mode: reasoning endpoints require passing model diagnostic gate

Endpoints
-----------
GET  /health                          — health check (no auth)
GET  /gate/status                     — diagnostic gate status (no auth, info only)
POST /reason                           — reasoning endpoint (operator, strict diagnostic gate)
POST /review                           — review endpoint (operator | reviewer)
GET  /scopes                           — return caller's auth scopes (any authenticated caller)
GET  /gate/status/auth                — diagnostic gate with auth context (authenticated)

Run with:
    PYTHONPATH=src uvicorn src.api_server:app --reload --port 8877

Run tests:
    PYTHONPATH=src pytest tests/test_api_server.py -v
"""

from __future__ import annotations

import os
import sys
from typing import Any

# ---------------------------------------------------------------------------
# Optional FastAPI import (server only runs if FastAPI is available)
# ---------------------------------------------------------------------------

try:
    from fastapi import FastAPI, HTTPException, Request, Depends
    from fastapi.responses import JSONResponse
    _FASTAPI_AVAILABLE = True
except ImportError:
    _FASTAPI_AVAILABLE = False
    FastAPI = None
    HTTPException = None

# ---------------------------------------------------------------------------
# Auth gate + models
# ---------------------------------------------------------------------------

if _FASTAPI_AVAILABLE:
    from api_auth_gate import (
        ApiAuthGate,
        AuthContext,
        ApiAuthError,
        ApiForbiddenError,
        DiagnosticGateBlockedError,
        Role,
    )

    from model_diagnostic_gate import (
        run_diagnostic_gate,
        format_gate_status_line,
        DiagnosticGateResult,
    )


# ---------------------------------------------------------------------------
# App factory (guards against missing FastAPI)
# ---------------------------------------------------------------------------

def _fail_fastapi() -> None:
    print("ERROR: FastAPI is required to run the API server.", file=sys.stderr)
    print("Install it with: pip install fastapi uvicorn", file=sys.stderr)
    sys.exit(1)


def create_app(strict: bool | None = None) -> FastAPI:
    """
    Build and return the ORTUS FastAPI application.

    Parameters
    ----------
    strict : bool | None
        Override strict mode. None reads from ORTUS_STRICT_MODE env var.
    """
    if not _FASTAPI_AVAILABLE:
        _fail_fastapi()

    strict_mode = strict
    if strict_mode is None:
        strict_mode = os.environ.get("ORTUS_STRICT_MODE", "0") == "1"

    # ── Gate ──────────────────────────────────────────────────────────────
    gate = ApiAuthGate(strict=strict_mode)

    # ── App ────────────────────────────────────────────────────────────────
    app = FastAPI(
        title="ORTUS API",
        version="1.0.0",
        description="ORTUS reasoning and review API with auth governance",
    )

    # ── State ─────────────────────────────────────────────────────────────
    app.state.gate = gate
    app.state.strict = strict_mode

    # ── Exception handlers ─────────────────────────────────────────────────

    @app.exception_handler(ApiAuthError)
    async def api_auth_error_handler(request: Request, exc: ApiAuthError):
        return JSONResponse(
            status_code=401,
            content={"error": "unauthorized", "detail": str(exc)},
        )

    @app.exception_handler(ApiForbiddenError)
    async def api_forbidden_error_handler(request: Request, exc: ApiForbiddenError):
        return JSONResponse(
            status_code=403,
            content={"error": "forbidden", "detail": str(exc)},
        )

    @app.exception_handler(DiagnosticGateBlockedError)
    async def gate_blocked_handler(request: Request, exc: DiagnosticGateBlockedError):
        return JSONResponse(
            status_code=403,
            content={"error": "diagnostic_gate_blocked", "detail": str(exc)},
        )

    # ── Auth dependencies (must be top-level functions so FastAPI can inspect them) ──

    # Plain function — FastAPI resolves Request from the route signature.
    def get_ctx(required_role: str | None, require_gate: bool) -> AuthContext:
        # FastAPI injects Request here via Depends() at the route level
        def _ctx(request: Request) -> AuthContext:
            api_key = request.headers.get("ORTUS_API_KEY")
            ctx = gate.authenticate(api_key)
            if required_role is not None:
                gate.require_role(ctx, required_role)
            if require_gate:
                gate.require_diagnostic_gate(ctx)
            return ctx
        return _ctx

    def ctx_operator(request: Request) -> AuthContext:
        """Auth dependency: operator role + diagnostic gate."""
        api_key = request.headers.get("ORTUS_API_KEY")
        ctx = gate.authenticate(api_key)
        gate.require_role(ctx, "operator")
        gate.require_diagnostic_gate(ctx)
        return ctx

    def ctx_reviewer(request: Request) -> AuthContext:
        """Auth dependency: reviewer or operator role + diagnostic gate."""
        api_key = request.headers.get("ORTUS_API_KEY")
        ctx = gate.authenticate(api_key)
        gate.require_role(ctx, "reviewer")
        gate.require_diagnostic_gate(ctx)
        return ctx

    def ctx_any(request: Request) -> AuthContext:
        """Auth dependency: any valid key, no role restriction, no gate."""
        api_key = request.headers.get("ORTUS_API_KEY")
        return gate.authenticate(api_key)

    # ── Endpoints ──────────────────────────────────────────────────────────

    @app.get("/health")
    async def health():
        """Health check — no auth required."""
        return {
            "status": "ok",
            "service": "ortus-api",
            "strict": strict_mode,
        }

    @app.get("/gate/status")
    async def gate_status():
        """
        Public diagnostic gate status — no auth required.
        Does not block; returns the current gate snapshot.
        """
        result = run_diagnostic_gate(providers=["mock", "local"])
        return {
            "overall_status": result.overall_status.value,
            "allow_reasoning": result.allow_reasoning,
            "strict_blocked": result.strict_blocked,
            "summary": result.summary,
        }

    @app.get("/gate/status/auth")
    async def gate_status_auth(
        request: Request,
        ctx: AuthContext = Depends(ctx_any),
    ):
        """
        Diagnostic gate status with authenticated caller context.
        Requires valid ORTUS_API_KEY. Returns gate status from caller's
        strict-mode perspective.
        """
        result = gate._run_diagnostic_gate()

        blocked = False
        if ctx.strict and (
            not result.allow_reasoning or result.overall_status.value == "BLOCKED"
        ):
            blocked = True

        return {
            "caller_role": ctx.role.value,
            "caller_strict": ctx.strict,
            "overall_status": result.overall_status.value,
            "allow_reasoning": result.allow_reasoning,
            "strict_blocked": result.strict_blocked,
            "blocked_for_caller": blocked,
            "summary": result.summary,
        }

    @app.post("/reason")
    async def reason(
        request: Request,
        ctx: AuthContext = Depends(ctx_operator),
    ):
        """
        Reasoning endpoint — operator role + passing diagnostic gate required.

        Request body: arbitrary JSON payload forwarded to the reasoning model.
        """
        body = await request.json()
        return {
            "endpoint": "reason",
            "status": "ok",
            "authenticated_as": ctx.role.value,
            "diagnostic_gate_passed": ctx.diagnostic_gate_passed,
            "received_payload_keys": list(body.keys()) if body else [],
        }

    @app.post("/review")
    async def review(
        request: Request,
        ctx: AuthContext = Depends(ctx_reviewer),
    ):
        """
        Review endpoint — reviewer or operator role + diagnostic gate required.

        Request body: artifact dict + optional policy_context.
        """
        body = await request.json()
        artifact = body.get("artifact", {})
        policy_context = body.get("policy_context")

        return {
            "endpoint": "review",
            "status": "ok",
            "authenticated_as": ctx.role.value,
            "diagnostic_gate_passed": ctx.diagnostic_gate_passed,
            "artifact_keys": list(artifact.keys()) if artifact else [],
            "policy_context_supplied": policy_context is not None,
        }

    @app.get("/scopes")
    async def scopes(
        ctx: AuthContext = Depends(ctx_any),
    ):
        """Return caller's auth scopes — any authenticated caller."""
        return {
            "role": ctx.role.value,
            "scopes": ctx.scopes,
            "is_operator": ctx.is_operator,
            "is_reviewer": ctx.is_reviewer,
            "strict": ctx.strict,
        }

    @app.get("/")
    async def root():
        return {
            "service": "ortus-api",
            "version": "1.0.0",
            "docs": "/docs",
        }

    return app


# ---------------------------------------------------------------------------
# App instance (uvicorn src.api_server:app loads this)
# ---------------------------------------------------------------------------

if _FASTAPI_AVAILABLE:
    # Default: read strict from env
    _app: FastAPI | None = None

    def get_app() -> FastAPI:
        global _app
        if _app is None:
            _app = create_app()
        return _app

    # Create default app instance
    app = create_app()
else:
    app = None
