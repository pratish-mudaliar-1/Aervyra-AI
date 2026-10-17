"""
aervyra/api/app.py
------------------
Main FastAPI application factory, middleware, and startup route inspection.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from aervyra.api.config import ApiConfig, load_api_config
from aervyra.api.db import init_db
from aervyra.api.routes_audit import router as audit_router
from aervyra.api.routes_auth import router as auth_router
from aervyra.api.routes_data import router as data_router
from aervyra.api.routes_experiments import router as experiments_router
from aervyra.api.routes_heatmap import router as heatmap_router
from aervyra.api.routes_imports import router as imports_router
from aervyra.api.routes_model import router as model_router
from aervyra.api.routes_spatial import router as spatial_router
from aervyra.api.routes_system import router as system_router
from aervyra.api.routes_users import router as users_router


logger = logging.getLogger(__name__)





def create_app(
    db_path: str = "data/aervyra.db",
    config: Optional[ApiConfig] = None,
) -> FastAPI:
    """Create and configure FastAPI application instance."""
    cfg = config or load_api_config()

    # Ensure database schema and triggers exist
    init_db(db_path)

    app = FastAPI(
        title="Aervyra API",
        version="1.0.0",
        docs_url="/docs",
        redoc_url=None,
    )

    # Store state
    app.state.db_path = db_path
    app.state.config = cfg
    app.state.start_time = time.time()

    # -----------------------------------------------------------------------
    # CORS Middleware
    # -----------------------------------------------------------------------

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    # -----------------------------------------------------------------------
    # Security Headers & Guest Badge Middleware
    # -----------------------------------------------------------------------

    @app.middleware("http")
    async def security_and_guest_headers(request: Request, call_next):
        response: Response = await call_next(request)

        # Standard HTTP security headers
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"

        # Check if request was treated as guest viewer
        # If guest header flag is active, attach header
        user = getattr(request.state, "user", None)
        if user and user.get("is_guest", False):
            response.headers["X-Aervyra-Guest"] = "read-only"

        return response

    # -----------------------------------------------------------------------
    # Global Exception Handlers (Never expose stack traces)
    # -----------------------------------------------------------------------

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled server exception on %s: %s", request.url.path, exc, exc_info=True)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An internal server error occurred. Please contact the administrator."},
        )

    # -----------------------------------------------------------------------
    # Register Routers
    # -----------------------------------------------------------------------

    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(system_router)
    app.include_router(audit_router)
    app.include_router(data_router)
    app.include_router(experiments_router)
    app.include_router(model_router)
    app.include_router(imports_router)
    app.include_router(heatmap_router)
    app.include_router(spatial_router)





    # -----------------------------------------------------------------------
    # Route Introspection (Verify every route has explicit _required_role)
    # -----------------------------------------------------------------------

    def verify_all_routes_protected() -> None:
        exempt_paths = {"/docs", "/openapi.json", "/docs/oauth2-redirect"}
        unprotected: list[str] = []

        def check_route(route: Any) -> None:
            if hasattr(route, "original_router") and hasattr(route.original_router, "routes"):
                for sub_r in route.original_router.routes:
                    check_route(sub_r)
                return
            if isinstance(route, APIRoute):
                if route.path in exempt_paths:
                    return
                endpoint = route.endpoint
                if not hasattr(endpoint, "_required_role"):
                    unprotected.append(f"{list(route.methods)} {route.path}")

        for route in app.routes:
            check_route(route)

        if unprotected:
            raise RuntimeError(
                f"Startup security violation: {len(unprotected)} route(s) lack an explicit "
                f"role declaration:\n  " + "\n  ".join(unprotected)
            )

    # Run check at initialization
    verify_all_routes_protected()

    return app


app = create_app()


