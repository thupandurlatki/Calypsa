"""Minimal FastAPI health surface for the future Calypsa dashboard."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, HTTPException
from calypsa.config import _database_url
from calypsa.database import Database

log = logging.getLogger(__name__)


def create_app(
    *,
    database_url: str | None = None,
    database_factory: Any = Database,
) -> FastAPI:
    """Create an API application with an isolated database lifecycle."""
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        raw_url = (database_url if database_url is not None else os.getenv("DATABASE_URL", "")).strip()
        normalized_url = _database_url(raw_url) if raw_url else None
        db = database_factory(normalized_url) if normalized_url else None
        app.state.database = db
        try:
            yield
        finally:
            if db is not None:
                await db.dispose()

    app = FastAPI(
        title="Calypsa API",
        version="0.1.0",
        description="Health and operational API for the Calypsa Discord management platform.",
        lifespan=lifespan,
    )

    @app.get("/health/live", tags=["health"])
    async def liveness() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    async def readiness() -> dict[str, str]:
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "database": "not_configured"},
            )
        try:
            await db.check_connection()
        except Exception:
            log.exception("Dashboard API database readiness check failed.")
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "database": "unavailable"},
            ) from None
        return {"status": "ready", "database": "connected"}

    return app


def api_runtime_settings(environ: Mapping[str, str] | None = None) -> tuple[str, int]:
    """Resolve standalone API bind settings, preferring the platform-provided PORT."""
    values = os.environ if environ is None else environ
    host = (values.get("API_HOST") or "0.0.0.0").strip()
    raw_port = values.get("PORT") or values.get("API_PORT") or "8000"
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise ValueError("API port must be an integer between 1 and 65535.") from exc
    if not host or not 1 <= port <= 65535:
        raise ValueError("API host must be non-empty and port must be between 1 and 65535.")
    return host, port


def run() -> None:
    """Launch the independent dashboard API process through Uvicorn."""
    import uvicorn

    host, port = api_runtime_settings()
    uvicorn.run(
        "calypsa.api:app", host=host, port=port,
        log_level="info", access_log=True,
    )


app = create_app()
