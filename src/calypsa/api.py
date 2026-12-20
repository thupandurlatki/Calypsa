"""Minimal FastAPI health surface for the future Calypsa dashboard."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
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


app = create_app()
