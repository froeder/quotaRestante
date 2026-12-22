"""FastAPI application entrypoint for OmniRoute Quota Predictor."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

from app.config import Settings, configure_logging, get_settings
from app.dashboard.routes import router as dashboard_router
from app.database.engine import create_db_engine, create_session_factory, init_db
from app.scheduler import create_scheduler, run_collection_cycle, run_forecasting_cycle

logger = logging.getLogger(__name__)
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def create_app(settings: Settings | None = None, enable_scheduler: bool = True) -> FastAPI:
    """Application factory for production and testing."""
    cfg = settings or get_settings()
    configure_logging(cfg)

    engine = create_db_engine(cfg.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.settings = cfg

        if enable_scheduler:
            try:
                await run_collection_cycle(cfg, session_factory, include_history=True)
                run_forecasting_cycle(cfg, session_factory)
            except Exception as exc:
                logger.warning("Initial collection/forecasting pass failed: %s", exc)

            scheduler = create_scheduler(cfg, session_factory)
            scheduler.start()
            app.state.scheduler = scheduler
            logger.info("Scheduler started (collection=%ss, analytics=%ss)", cfg.collection_interval_seconds, cfg.analytics_interval_seconds)
        else:
            app.state.scheduler = None

        try:
            yield
        finally:
            if getattr(app.state, "scheduler", None) is not None:
                app.state.scheduler.shutdown(wait=False)
            engine.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version="1.0.0",
        docs_url=None if cfg.app_env == "production" else "/docs",
        redoc_url=None,
        lifespan=lifespan,
    )

    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.settings = cfg

    limiter = Limiter(key_func=get_remote_address, default_limits=[f"{cfg.rate_limit_per_minute}/minute"])
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.add_middleware(SlowAPIMiddleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list(),
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    app.include_router(dashboard_router)

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index():
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
