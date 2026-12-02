"""SARA AI FastAPI application."""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.v1.router import api_router
from api.v1.routes import auth, files
from core.config import settings
from core.database import engine
from core.logging import configure_logging
from services import file_service

logger = logging.getLogger("sara.main")

DEVELOPMENT_SECRET = "dev-insecure-secret-change-me"


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    if settings.is_production and settings.secret_key == DEVELOPMENT_SECRET:
        raise RuntimeError(
            "SECRET_KEY must be set to a strong, unique value in production."
        )
    if settings.is_production and settings.database_url.startswith("sqlite"):
        logger.warning("Production is running on SQLite; PostgreSQL is recommended.")
    file_service.upload_root()
    # Providers are never created, probed or populated at startup. A fresh
    # workspace starts with zero connections and works with cloud providers only;
    # Ollama is an optional connection an administrator adds manually.
    logger.info("SARA AI started environment=%s", settings.environment)
    yield
    await engine.dispose()


app = FastAPI(
    title="SARA AI",
    description="Your private AI. Your workspace.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    max_age=600,
)


@app.middleware("http")
async def request_timing(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = int((time.perf_counter() - started) * 1000)
    # Path and status only: never log bodies, headers or credentials.
    if request.url.path not in {"/healthz", "/readyz"}:
        logger.info(
            "%s %s -> %s (%sms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
    return response


@app.get("/healthz", tags=["health"])
async def healthz() -> dict:
    return {"status": "ok", "app": settings.app_name, "environment": settings.environment}


@app.get("/readyz", tags=["health"])
async def readyz() -> dict:
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "database": exc.__class__.__name__},
        )
    return {"status": "ready", "database": "ok"}


app.include_router(auth.router)
app.include_router(api_router, prefix="/api")
app.include_router(files.download_router)


class SPAStaticFiles(StaticFiles):
    """Serve the built frontend; unknown paths fall back to index.html."""

    async def get_response(self, path: str, scope):  # noqa: ANN001
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404:
                return await super().get_response("index.html", scope)
            raise


# Single-service hosting (for example Render): when FRONTEND_DIST points at the built
# frontend, this process serves it too. Unset by default, so Docker Compose, which
# serves the frontend through nginx and Caddy, is unaffected. Mounted last so every
# API route takes priority.
_frontend_dist = os.environ.get("FRONTEND_DIST", "").strip()
if _frontend_dist and Path(_frontend_dist).is_dir():
    app.mount("/", SPAStaticFiles(directory=_frontend_dist, html=True), name="frontend")
