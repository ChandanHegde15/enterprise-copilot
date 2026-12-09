"""Liveness and readiness probes.

- ``/health``: the process is up (no dependencies; used by the platform to restart us).
- ``/ready``: dependencies are reachable (used before routing traffic and in smoke tests).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import Settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

CheckStatus = Literal["ok", "error"]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckStatus]


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    settings: Settings = request.app.state.settings
    return HealthResponse(status="ok", version=settings.app_version)


async def _check_database(request: Request) -> CheckStatus:
    settings: Settings = request.app.state.settings
    try:
        async with asyncio.timeout(settings.ready_check_timeout_s):
            async with request.app.state.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:  # any failure means "not ready"; details only in logs
        logger.warning("readiness check failed", extra={"check": "database", "error": repr(exc)})
        return "error"


async def _check_vector_store(request: Request) -> CheckStatus:
    settings: Settings = request.app.state.settings
    try:
        async with asyncio.timeout(settings.ready_check_timeout_s):
            await request.app.state.vector_store.ping()
        return "ok"
    except Exception as exc:
        logger.warning("readiness check failed", extra={"check": "qdrant", "error": repr(exc)})
        return "error"


async def _check_files(request: Request) -> CheckStatus:
    settings: Settings = request.app.state.settings
    try:
        async with asyncio.timeout(settings.ready_check_timeout_s):
            await request.app.state.storage.ping()
        return "ok"
    except Exception as exc:
        logger.warning("readiness check failed", extra={"check": "files", "error": repr(exc)})
        return "error"


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse, "description": "A dependency is unavailable"}},
)
async def ready(request: Request) -> JSONResponse:
    settings: Settings = request.app.state.settings
    database, qdrant = await asyncio.gather(_check_database(request), _check_vector_store(request))
    checks: dict[str, CheckStatus] = {"database": database, "qdrant": qdrant}
    if settings.storage_backend == "postgres":  # the separate database for uploaded files
        checks["files"] = await _check_files(request)
    ok = all(status == "ok" for status in checks.values())
    body = ReadyResponse(status="ready" if ok else "not_ready", checks=checks)
    return JSONResponse(body.model_dump(), status_code=200 if ok else 503)
