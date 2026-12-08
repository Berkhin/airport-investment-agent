"""FastAPI entrypoint.

Wires up CORS, the API router and a startup lifecycle hook that ensures the
SQLite database exists and is seeded before the first request is served.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.chat import router as chat_router
from .config import get_settings
from .data.db import init_db, list_airports
from .data.seed_data import seed


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialise storage and seed data on startup."""
    init_db()
    if not list_airports():
        seed()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Airport Investment Agent",
        version="0.1.0",
        description=(
            "Tool-calling agent for US airport investment analysis. "
            "All quantitative results come from a deterministic analytics layer."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(chat_router)

    @app.get("/", tags=["meta"])
    def root() -> dict[str, str]:
        return {"service": "airport-investment-agent", "docs": "/docs"}

    return app


app = create_app()
