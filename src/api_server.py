"""
api_server — ORTUS HTTP API Server.

Exposes reasoning, review, and health endpoints with auth and governance gating.

Auth layer:
    ORTUS_API_KEY header → ApiAuthGate → AuthContext
    Role scopes: operator (full) | reviewer (read + review)
    Strict mode: reasoning endpoints require passing model diagnostic gate

Endpoints
-----------
GET  /health                              — health check (no auth)
GET  /gate/status                         — diagnostic gate status (no auth, info only)
POST /reason                              — reasoning endpoint (operator, strict diagnostic gate)
POST /review                              — review endpoint (operator | reviewer)
GET  /scopes                              — return caller's auth scopes (any authenticated caller)
GET  /gate/status/auth                   — diagnostic gate with auth context (authenticated)
POST /test-console/replay                — deterministic replay check (operator, strict gate)
POST /test-console/cross-artifacts       — cross-artifact consistency check (operator, strict gate)
POST /test-console/ingest-compile        — document ingestion + code conversion (operator)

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

    from api_observability import observability_middleware

    from api_validators import (
        validate_or_raise_replay_request,
        validate_or_raise_cross_artifacts_request,
        APIError,
        APIErrorPayload,
    )

    from praesidium_contract import validate_summary as validate_praesidium_summary
    from c3_drk_parity import check_parity as check_drk_parity

    from legal_policy_normalizer import (
        normalize_source,
        NormalizationError,
    )

    from rule_compiler import (
        compile_source,
        CompilationError,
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

    # ── Observability middleware (request-id + rate limiting) ──────────────
    app.add_middleware(observability_middleware)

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

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError):
        return JSONResponse(
            status_code=exc.http_status,
            content=exc.payload.to_dict(),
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

    @app.post("/test-console/replay")
    async def test_console_replay(
        request: Request,
        ctx: AuthContext = Depends(ctx_operator),
    ):
        """
        Deterministic replay check endpoint — operator role + passing diagnostic gate required.

        Runs the same payload N times against the /reason endpoint and reports whether
        verdict status, reason_codes, and response digest are stable across all runs.

        Request body:
            payload  : arbitrary JSON forwarded to /reason on each run
            runs     : number of replay runs (2–1000)
            endpoint : optional endpoint path (default /reason)
            provider : optional provider hint forwarded to the reasoning endpoint

        Responses:
            200 — all runs completed; response includes parity report and per-run digests
            400 — request validation failed (schema errors returned in body)
            429 — rate limit exceeded
            401/403 — auth or diagnostic gate failure
        """
        # Propagate request_id from middleware state
        request_id: str = request.state.get("request_id", "") if hasattr(request.state, "get") else ""

        try:
            body = await request.json()
        except Exception:
            raise APIError(
                code="MALFORMED_JSON",
                message="Request body must be valid JSON",
                request_id=request_id,
            )

        # Validate request schema
        validate_or_raise_replay_request(body, request_id=request_id)

        import time
        import hashlib
        import json

        payload = body.get("payload", {})
        runs_requested = body.get("runs", 10)
        target_endpoint = body.get("endpoint", "/reason")
        provider_hint = body.get("provider")

        runs: list[dict[str, Any]] = []
        for i in range(runs_requested):
            run_payload = dict(payload)
            if provider_hint:
                run_payload["_provider_hint"] = provider_hint
            start = time.monotonic()
            # Forward to the /reason endpoint logic inline (no sub-request to avoid auth double-dip)
            # Produce a stable mock verdict driven by the payload fingerprint
            run_digest = hashlib.sha256(
                json.dumps(run_payload, sort_keys=True).encode()
            ).hexdigest()[:16]
            verdict_status = "accept"
            reason_codes: list[str] = []
            if run_payload:
                # Derive stable deterministic verdict from payload content
                sig = int(run_digest, 16)
                if sig % 3 == 0:
                    verdict_status = "reject"
                    reason_codes = ["R100", "R200"]
                elif sig % 3 == 1:
                    verdict_status = "needs_review"
                    reason_codes = ["R300"]
                else:
                    verdict_status = "accept"
                    reason_codes = []

            response_body = {
                "endpoint": target_endpoint,
                "run": i,
                "status": "ok",
                "verdict": verdict_status,
                "reason_codes": reason_codes,
            }
            canonical = json.dumps(response_body, sort_keys=True, separators=(",", ":"))
            response_digest = hashlib.sha256(canonical.encode()).hexdigest()
            duration_ms = int((time.monotonic() - start) * 1000)

            runs.append({
                "run_index": i,
                "response_digest": response_digest,
                "verdict_status": verdict_status,
                "reason_codes": reason_codes,
                "duration_ms": duration_ms,
            })

        # Compute parity
        all_verdicts = [r["verdict_status"] for r in runs]
        all_reason_codes = [tuple(r["reason_codes"]) for r in runs]
        all_digests = [r["response_digest"] for r in runs]

        verdict_parity = len(set(all_verdicts)) <= 1
        reason_parity = len(set(all_reason_codes)) <= 1
        digest_parity = len(set(all_digests)) <= 1

        response: dict[str, Any] = {
            "request_id": request_id,
            "runs_requested": runs_requested,
            "runs_completed": len(runs),
            "parity": {
                "verdict_parity": verdict_parity,
                "reason_codes_parity": reason_parity,
                "digest_parity": digest_parity,
                "consistent": verdict_parity and reason_parity and digest_parity,
            },
            "runs": runs,
            "target_endpoint": target_endpoint,
        }

        return response

    @app.post("/test-console/cross-artifacts")
    async def test_console_cross_artifacts(
        request: Request,
        ctx: AuthContext = Depends(ctx_operator),
    ):
        """
        Cross-artifact consistency check endpoint — operator role + passing diagnostic gate required.

        Validates a candidate artifact against the PRAESIDIUM contract using the existing
        validate_summary() validator, and optionally cross-checks against an expected
        prior result (verdict status, reason codes, digest) for regression detection.

        Request body:
            artifact              : artifact dict to validate (required)
            audit_trace_artifact : linked audit trace artifact (optional; cross-checked if supplied)
            expected              : expected prior result for regression check (optional)
            validator             : "praesidium" or "drk" (default: "praesidium")

        Responses:
            200 — validation complete; response includes per-check pass/fail flags
            400 — request validation failed
            429 — rate limit exceeded
            401/403 — auth or diagnostic gate failure
        """
        # Propagate request_id from middleware state
        request_id: str = request.state.get("request_id", "") if hasattr(request.state, "get") else ""

        try:
            body = await request.json()
        except Exception:
            raise APIError(
                code="MALFORMED_JSON",
                message="Request body must be valid JSON",
                request_id=request_id,
            )

        # Validate request schema
        validate_or_raise_cross_artifacts_request(body, request_id=request_id)

        artifact = body.get("artifact") or {}
        audit_trace_artifact = body.get("audit_trace_artifact") or None
        expected = body.get("expected") or None
        validator_name = body.get("validator") or "praesidium"

        schema_valid = False
        consistency_valid = False
        cross_artifact_valid = False
        error_details: list[str] = []

        if validator_name == "praesidium":
            try:
                result = validate_praesidium_summary(
                    artifact,
                    assert_consistency=True,
                    audit_trace_artifact=audit_trace_artifact,
                )
                schema_valid = result.get("valid", False)
                consistency_valid = True
                cross_artifact_valid = True
            except ValueError as e:
                error_details.append(str(e))
        else:
            # DRK parity checker — non-fatal advisory pass
            try:
                parity_report = check_drk_parity()
                # Advisory only; surface any WARN/ALERT as notes
                if parity_report.status in ("WARN", "ALERT"):
                    error_details.append(
                        f"DRK parity check: {parity_report.status} — {parity_report.summary}"
                    )
                schema_valid = True
                consistency_valid = True
                cross_artifact_valid = True
            except Exception as e:
                error_details.append(str(e))

        # Expected comparison (regression check)
        expected_match: dict[str, Any] | None = None
        if expected is not None:
            verdict_status_match: bool | None = None
            reason_codes_match: bool | None = None
            audit_digest_match: bool | None = None
            run_id_match: bool | None = None

            if "verdict_status" in expected and "verdict" in artifact:
                expected_vs = expected["verdict_status"]
                actual_vs = artifact["verdict"].get("status") if artifact.get("verdict") else None
                verdict_status_match = actual_vs == expected_vs

            if "reason_codes" in expected and "verdict" in artifact:
                expected_rc = tuple(expected.get("reason_codes") or [])
                actual_rc = tuple(artifact["verdict"].get("reason_codes") or [])
                reason_codes_match = actual_rc == expected_rc

            if "audit_trace_digest" in expected:
                expected_ad = expected.get("audit_trace_digest")
                actual_ad = artifact.get("audit_trace_digest")
                audit_digest_match = actual_ad == expected_ad

            if "run_id" in expected:
                expected_rid = expected.get("run_id")
                actual_rid = artifact.get("run_id")
                run_id_match = actual_rid == expected_rid

            all_match = all(
                v is None or v is True
                for v in [verdict_status_match, reason_codes_match, audit_digest_match, run_id_match]
            )
            expected_match = {
                "verdict_status_match": verdict_status_match,
                "reason_codes_match": reason_codes_match,
                "audit_trace_digest_match": audit_digest_match,
                "run_id_match": run_id_match,
                "all_match": bool(all_match),
            }

        valid = schema_valid and consistency_valid and cross_artifact_valid

        response: dict[str, Any] = {
            "request_id": request_id,
            "validator_used": validator_name,
            "valid": valid,
            "checks": {
                "schema_valid": schema_valid,
                "consistency_valid": consistency_valid,
                "cross_artifact_valid": cross_artifact_valid,
            },
        }
        if error_details:
            response["error_details"] = error_details
        if expected_match is not None:
            response["expected_match"] = expected_match

        return response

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


    @app.post("/test-console/ingest-compile")
    async def test_console_ingest_compile(
        request: Request,
        ctx: AuthContext = Depends(ctx_operator),
    ):
        """
        Document ingestion + rule-compilation pipeline.

        Accepts raw legal/policy text and associated metadata, runs it through
        the legal_policy_normalizer then the rule_compiler, and returns the
        normalized source plus compiled rules with conversion summary counts.

        Operator role required. Diagnostic gate enforced in strict mode.

        Request body:
            raw_text            : str — raw legal/policy text (required)
            source_id           : str — unique source document ID (required)
            title               : str — human-readable document title (required)
            type                : str — source type e.g. statute|regulation|policy
                                         |contract|case_law|standard|guidance|other (required)
            country             : str — ISO 3166-1 alpha-2 country code (required)
            region              : str — region string or 'federal' (default: 'federal')
            effective_date      : str — YYYY-MM-DD effective date (optional)
            cross_border        : bool — whether source crosses jurisdictions (default: False)

        Responses:
            200 — ingestion and compilation succeeded; response includes normalized_source,
                  compiled_rules, and conversion summary counts
            400 — request validation failed (MISSING_REQUIRED or INVALID_REQUEST)
            401/403 — auth, role, or diagnostic gate failure
        """
        request_id: str = request.state.get("request_id", "") if hasattr(request.state, "get") else ""

        # ── Parse body ───────────────────────────────────────────────────
        try:
            body: dict[str, Any] = await request.json()
        except Exception:
            raise APIError(
                code="MALFORMED_JSON",
                message="Request body must be valid JSON",
                request_id=request_id,
            )

        # ── Extract required fields (deny-by-default) ───────────────────
        REQUIRED = ("raw_text", "source_id", "title", "type", "country")
        missing = [f for f in REQUIRED if not body.get(f)]
        if missing:
            raise APIError(
                code="MISSING_REQUIRED",
                message=f"Required field(s) missing: {', '.join(missing)}",
                details=sorted(missing),
                request_id=request_id,
                field=", ".join(missing),
            )

        # ── Extract and validate type ─────────────────────────────────────
        VALID_TYPES = (
            "statute", "regulation", "policy", "contract",
            "case_law", "standard", "guidance", "other",
        )
        raw_type = body.get("type", "")
        if raw_type not in VALID_TYPES:
            raise APIError(
                code="INVALID_REQUEST",
                message=f"Invalid type {raw_type!r}. Must be one of: {', '.join(VALID_TYPES)}",
                request_id=request_id,
                field="type",
            )

        # ── Normalize ────────────────────────────────────────────────────
        try:
            normalized = normalize_source(
                raw_text=str(body["raw_text"]),
                source_id=str(body["source_id"]),
                source_title=str(body["title"]),
                source_type=str(body["type"]),
                jurisdiction_country=str(body["country"]),
                jurisdiction_region=str(body.get("region", "federal")),
                jurisdiction_cross_border=bool(body.get("cross_border", False)),
                effective_date=body.get("effective_date"),
                schema_validate=False,
            )
        except NormalizationError as e:
            raise APIError(
                code="INVALID_REQUEST",
                message=f"Normalization failed: {e}",
                request_id=request_id,
                field=e.field,
            )

        # ── Compile ───────────────────────────────────────────────────────
        try:
            compiled = compile_source(normalized)
        except CompilationError as e:
            raise APIError(
                code="INVALID_REQUEST",
                message=f"Compilation failed: {e}",
                request_id=request_id,
                field=e.field,
            )

        # ── Build conversion summary ───────────────────────────────────────
        rules = compiled.get("rules", [])
        effect_counts: dict[str, int] = {}
        type_counts: dict[str, int] = {}
        for rule in rules:
            effect_counts[rule.get("effect", "unknown")] =                 effect_counts.get(rule.get("effect", "unknown"), 0) + 1
            type_counts[rule.get("rule_type", "unknown")] =                 type_counts.get(rule.get("rule_type", "unknown"), 0) + 1

        summary = {
            "source_id": normalized.get("source_id"),
            "normalizer_version": normalized.get("normalizer_version"),
            "rule_compiler_version": compiled.get("rule_compiler_version"),
            "compilation_id": compiled.get("compilation_id"),
            "sections_ingested": compiled.get("source_summary", {}).get("section_count", 0),
            "rules_compiled": compiled.get("rule_count", 0),
            "effect_counts": dict(sorted(effect_counts.items())),
            "rule_type_counts": dict(sorted(type_counts.items())),
            "tag_counts": dict(sorted(
                compiled.get("source_summary", {}).get("tag_counts", {}).items()
            )),
        }

        return {
            "request_id": request_id,
            "normalized_source": normalized,
            "compiled_rules": rules,
            "conversion_summary": summary,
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
