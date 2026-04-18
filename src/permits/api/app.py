"""
ORTUS Admin App Factory — composes permits + Open311 routers and mounts the
static admin GUI.

The canonical router layout (``create_permit_router`` + ``create_open311_router``)
is unchanged; this module is a convenience assembly used by the admin GUI and
local dev runs.

Run with:
    uvicorn src.permits.api.app:app --reload --port 8877
"""

from __future__ import annotations

from pathlib import Path

try:
    from fastapi import FastAPI
    from fastapi.responses import RedirectResponse
    from fastapi.staticfiles import StaticFiles
    _FASTAPI_AVAILABLE = True
except ImportError:
    _FASTAPI_AVAILABLE = False


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def create_app() -> "FastAPI":
    """Build the combined ORTUS admin FastAPI app."""
    if not _FASTAPI_AVAILABLE:
        raise ImportError("FastAPI is required. Install with: pip install fastapi")

    from src.permits.api.routes import create_permit_router
    from src.permits.open311.routes import create_open311_router

    app = FastAPI(title="ORTUS Admin", version="0.1.0")
    app.include_router(create_permit_router())
    app.include_router(create_open311_router())

    if STATIC_DIR.is_dir():
        app.mount("/admin", StaticFiles(directory=str(STATIC_DIR), html=True), name="admin")

        @app.get("/admin", include_in_schema=False)
        def _admin_root_redirect():
            return RedirectResponse(url="/admin/law-as-code.html", status_code=307)

    return app


app = create_app() if _FASTAPI_AVAILABLE else None
