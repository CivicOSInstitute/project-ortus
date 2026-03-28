"""
ORTUS Core HTTP API Server

Lightweight, production-clean HTTP API using Python's built-in http.server.
No heavy framework dependency.

Endpoints
─────────
GET  /health              → service liveness
POST /v1/diagnostics/run  → run diagnostic suite
POST /v1/drk/review       → safe-path DRK artifact review
POST /v1/praesidium/run   → safe-path Praesidium run wrapper

JSON request/response contracts, deterministic error codes,
deny-by-default for missing required fields.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# ── Error codes (stable, deterministic) ────────────────────────────────────
class Err:
    OK                    = 0
    INVALID_REQUEST       = 10
    MISSING_FIELD         = 11
    UNKNOWN_ENDPOINT      = 20
    INTERNAL_ERROR        = 50

# ── Response helpers ────────────────────────────────────────────────────────

def json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict) -> None:
    body = json.dumps(payload, indent=2).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def error_resp(handler: BaseHTTPRequestHandler, code: int, message: str, status: int = 400) -> None:
    json_response(handler, status, {"error": {"code": code, "message": message}})


def ok_resp(handler: BaseHTTPRequestHandler, data: dict, status: int = 200) -> None:
    json_response(handler, status, {"code": Err.OK, "data": data})


# ── Request parsing ─────────────────────────────────────────────────────────

def parse_json_body(handler: BaseHTTPRequestHandler) -> dict | None:
    clen = handler.headers.get("Content-Length")
    if clen is None:
        return None
    try:
        length = int(clen)
        body = handler.rfile.read(length)
        return json.loads(body.decode())
    except (ValueError, json.JSONDecodeError):
        return None


def require_fields(data: dict, fields: list[str]) -> tuple[bool, str | None]:
    """Deny-by-default: return (False, field_name) for first missing field."""
    for f in fields:
        if f not in data:
            return False, f
    return True, None


# ── Endpoint handlers ───────────────────────────────────────────────────────

def handle_health(handler: BaseHTTPRequestHandler) -> None:
    ok_resp(handler, {
        "status": "ok",
        "service": "ortus-api",
        "timestamp": time.time(),
    })


def handle_diagnostics_run(handler: BaseHTTPRequestHandler, body: dict | None) -> None:
    if body is None:
        return error_resp(handler, Err.INVALID_REQUEST, "JSON body required")
    ok, missing = require_fields(body, ["suite"])
    if not ok:
        return error_resp(handler, Err.MISSING_FIELD, f"required field missing: {missing}")
    suite = body["suite"]
    # stubs — wire to real diagnostic subsystem here
    ok_resp(handler, {
        "run_id": str(uuid.uuid4()),
        "suite": suite,
        "status": "complete",
        "timestamp": time.time(),
    })


def handle_drk_review(handler: BaseHTTPRequestHandler, body: dict | None) -> None:
    """Safe-path DRK artifact review."""
    if body is None:
        return error_resp(handler, Err.INVALID_REQUEST, "JSON body required")
    ok, missing = require_fields(body, ["artifact"])
    if not ok:
        return error_resp(handler, Err.MISSING_FIELD, f"required field missing: {missing}")
    artifact = body["artifact"]
    # stub — wire to real drk_pipeline / reviewer here
    ok_resp(handler, {
        "review_id": str(uuid.uuid4()),
        "verdict": "accept",
        "artifact": artifact,
        "timestamp": time.time(),
    })


def handle_praesidium_run(handler: BaseHTTPRequestHandler, body: dict | None) -> None:
    """Safe-path wrapper for Praesidium runs."""
    if body is None:
        return error_resp(handler, Err.INVALID_REQUEST, "JSON body required")
    ok, missing = require_fields(body, ["scenario"])
    if not ok:
        return error_resp(handler, Err.MISSING_FIELD, f"required field missing: {missing}")
    scenario = body["scenario"]
    # stub — wire to real praesidium_cli / stress_harness here
    ok_resp(handler, {
        "run_id": str(uuid.uuid4()),
        "scenario": scenario,
        "status": "complete",
        "timestamp": time.time(),
    })


# ── Router ──────────────────────────────────────────────────────────────────

ROUTES = {
    ("GET",  "/health"):            handle_health,
    ("POST", "/v1/diagnostics/run"): handle_diagnostics_run,
    ("POST", "/v1/drk/review"):       handle_drk_review,
    ("POST", "/v1/praesidium/run"):   handle_praesidium_run,
}


class OrtusApiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("%s %s %s", self.command, self.path, args[0] if args else "")

    def do_GET(self) -> None:
        if (self.command, self.path) in ROUTES:
            ROUTES[(self.command, self.path)](self)
        else:
            error_resp(self, Err.UNKNOWN_ENDPOINT, f"no endpoint: {self.path}", 404)

    def do_POST(self) -> None:
        body = None
        clen = self.headers.get("Content-Length")
        if clen is not None:
            try:
                body = parse_json_body(self)
            except Exception:
                return error_resp(self, Err.INVALID_REQUEST, "malformed JSON body")
        if (self.command, self.path) in ROUTES:
            try:
                ROUTES[(self.command, self.path)](self, body)
            except Exception as exc:
                log.exception("handler error")
                error_resp(self, Err.INTERNAL_ERROR, str(exc), 500)
        else:
            error_resp(self, Err.UNKNOWN_ENDPOINT, f"no endpoint: {self.path}", 404)


# ── Server bootstrap ────────────────────────────────────────────────────────

def make_server(host: str = "0.0.0.0", port: int = 8080) -> HTTPServer:
    return HTTPServer((host, port), OrtusApiHandler)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    srv = make_server()
    log.info("ORTUS API server listening on %s:%s", *srv.server_address)
    srv.serve_forever()
