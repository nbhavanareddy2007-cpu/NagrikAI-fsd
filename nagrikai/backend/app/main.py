from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.database import close_database, init_database
from app.routes import (
    auth,
    documents,
    notifications,
    official_sources,
    reminders,
    system,
    tts,
    users,
)
from app.services.reminder_service import (
    start_reminder_scheduler,
    stop_reminder_scheduler,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("nagrikai.main")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_database()
    start_reminder_scheduler()
    logger.info("NagrikAI FastAPI backend initialized.")
    try:
        yield
    finally:
        stop_reminder_scheduler()
        close_database()
        logger.info("NagrikAI FastAPI backend shut down cleanly.")


settings = get_settings()

app = FastAPI(
    title="NagrikAI API",
    description="Multilingual Indian Government Document Assistance API (FastAPI + PyMuPDF + MongoDB Atlas + APScheduler)",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": str(exc.detail), "detail": exc.detail},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    first = exc.errors()[0] if exc.errors() else {}
    msg = first.get("msg", "Invalid request input.")
    return JSONResponse(
        status_code=400,
        content={"error": msg, "detail": exc.errors()},
    )


app.include_router(system.router)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(documents.router)
app.include_router(notifications.router)
app.include_router(reminders.router)
app.include_router(official_sources.router)
app.include_router(tts.router)
