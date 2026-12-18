"""SARA AI FastAPI application."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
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
SLOW_REQUEST_MS = 5000
READYZ_TIMEOUT_SECONDS = 5.0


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
    logger.info(
        "event=startup environment=%s port=%s workers=%s",
        settings.environment,
        os.environ.get("PORT", "10000"),
        os.environ.get("WEB_CONCURRENCY", "1"),
    )
    yield
    await engine.dispose()


app = FastAPI(
    title="SARA",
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
    request_id = (request.headers.get("x-request-id") or uuid.uuid4().hex)[:64]
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        request.state.exception_logged = True
        logger.exception(
            "event=request_failed request_id=%s method=%s path=%s duration_ms=%d error=%s",
            request_id,
            request.method,
            request.url.path,
            duration_ms,
            exc.__class__.__name__,
        )
        raise

    duration_ms = int((time.perf_counter() - started) * 1000)
    response.headers["X-Request-ID"] = request_id
    path = request.url.path
    # Path and status only: never log bodies, headers or credentials.
    if path not in {"/healthz", "/readyz"}:
        if response.status_code >= 500:
            logger.error(
                "event=request_error request_id=%s method=%s path=%s status=%s duration_ms=%d",
                request_id,
                request.method,
                path,
                response.status_code,
                duration_ms,
            )
        elif duration_ms >= SLOW_REQUEST_MS:
            logger.warning(
                "event=slow_request request_id=%s method=%s path=%s status=%s duration_ms=%d",
                request_id,
                request.method,
                path,
                response.status_code,
                duration_ms,
            )
        else:
            logger.info(
                "event=request_complete request_id=%s method=%s path=%s status=%s duration_ms=%d",
                request_id,
                request.method,
                path,
                response.status_code,
                duration_ms,
            )
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    if not getattr(request.state, "exception_logged", False):
        logger.error(
            "event=unhandled_exception request_id=%s method=%s path=%s error=%s",
            request_id,
            request.method,
            request.url.path,
            exc.__class__.__name__,
            exc_info=exc,
        )
    return JSONResponse(
        status_code=500,
        content={
            "detail": {
                "error": "internal_error",
                "message": "The server could not complete the request.",
            }
        },
    )


@app.get("/healthz", tags=["health"])
async def healthz() -> dict:
    return {"status": "ok", "app": settings.app_name, "environment": settings.environment}


@app.get("/readyz", tags=["health"])
async def readyz() -> dict:
    async def _check_database() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(_check_database(), timeout=READYZ_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("event=readyz_timeout timeout_s=%s", READYZ_TIMEOUT_SECONDS)
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "database": "timeout"},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("event=readyz_failed error=%s", exc.__class__.__name__)
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "database": exc.__class__.__name__},
        )
    return {"status": "ready", "database": "ok"}


app.include_router(auth.router)
app.include_router(api_router, prefix="/api")
app.include_router(files.download_router)


def _is_backend_path(path: str) -> bool:
    normalized = path.lstrip("/")
    return any(
        normalized == prefix or normalized.startswith(prefix + "/")
        for prefix in ("api", "auth", "uploads", "healthz", "readyz")
    )


class SPAStaticFiles(StaticFiles):
    """Serve the built frontend; unknown paths fall back to index.html."""

    async def get_response(self, path: str, scope):  # noqa: ANN001
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404:
                if _is_backend_path(path):
                    raise
                return await super().get_response("index.html", scope)
            raise


# Single-service hosting (for example Render): when FRONTEND_DIST points at the built
# frontend, this process serves it too. Unset by default, so Docker Compose, which
# serves the frontend through nginx and Caddy, is unaffected. Mounted last so every
# API route takes priority.
_frontend_dist = os.environ.get("FRONTEND_DIST", "").strip()
if _frontend_dist and Path(_frontend_dist).is_dir():
    app.mount("/", SPAStaticFiles(directory=_frontend_dist, html=True), name="frontend")
