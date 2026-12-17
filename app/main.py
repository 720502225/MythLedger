"""FastAPI application factory for MythLedger."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.config import Settings, get_settings
from app.harness.pipeline import PipelineError

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = PROJECT_ROOT / "web"


@asynccontextmanager
async def _lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    from app.harness.pipeline import TurnPipeline
    from app.memory.cache import create_cache
    from app.memory.db import Database
    from app.memory.repository import Repository

    db = Database(settings.effective_database_url)
    await db.init()
    repository = Repository(db)

    # Warm the unified Referee RAG index with persisted custom rulebooks.
    # Clearing first prevents cross-test / cross-run global leakage.
    try:
        from app.memory.repository import rulebook_chunk_to_dict
        from app.rules import srd_data as srd_index

        clear_fn = getattr(srd_index, "clear_custom_chunks", None)
        register_fn = getattr(srd_index, "register_custom_chunks", None)
        if callable(clear_fn):
            clear_fn()
        if callable(register_fn):
            chunk_rows = await repository.list_rulebook_chunks()
            register_fn([rulebook_chunk_to_dict(row) for row in chunk_rows])
    except Exception:
        logger.warning("Rulebook custom chunk index warm-up failed", exc_info=True)

    cache = create_cache(getattr(settings, "redis_url", "") or "")
    try:
        await cache.init()
    except Exception:
        logger.warning("Cache init failed; using in-memory fallback", exc_info=True)
    pipeline = TurnPipeline(repository, cache, settings)
    app.state.db = db
    app.state.repository = repository
    app.state.repo = repository
    app.state.cache = cache
    app.state.pipeline = pipeline
    app.state.llm = None

    try:
        from app.modules.builtin import get_builtin_modules
        from app.verifier.module_audit import audit_blueprint

        for blueprint in get_builtin_modules():
            try:
                payload = blueprint.model_dump(mode="json")
                payload["audit_report_json"] = audit_blueprint(blueprint).model_dump(
                    mode="json"
                )
                await repository.seed_module(payload, is_builtin=True)
            except Exception:
                logger.warning("Failed to seed built-in module", exc_info=True)
    except Exception:
        logger.warning("Built-in module seeding unavailable", exc_info=True)

    try:
        yield
    finally:
        try:
            await cache.close()
        except Exception:
            logger.debug("Cache close failed", exc_info=True)
        try:
            await db.dispose()
        except Exception:
            logger.debug("Database dispose failed", exc_info=True)


def _serve_web_file(filename: str) -> Any:
    path = WEB_DIR / filename
    if path.is_file():
        return FileResponse(path)
    return JSONResponse(
        status_code=404,
        content={"code": "web_asset_missing", "message": f"{filename} is not installed yet"},
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    app = FastAPI(
        title="MythLedger",
        version=getattr(cfg, "version", "1.0.0"),
        description="AI solo TRPG harness with deterministic verifier and event-sourced memory.",
        lifespan=_lifespan,
    )
    app.state.settings = cfg
    app.state.db = None
    app.state.repository = None
    app.state.cache = None
    app.state.pipeline = None

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, Any]:
        current_settings: Settings = app.state.settings
        db = getattr(app.state, "db", None)
        cache = getattr(app.state, "cache", None)
        storage_backend = str(
            getattr(db, "backend", None) or getattr(current_settings, "storage_backend", "sqlite")
        )
        redis_mode = str(getattr(cache, "backend", None) or "memory")
        return {
            "status": "ok",
            "storage_backend": storage_backend,
            "redis_mode": redis_mode,
            "mock_available": True,
            "version": str(getattr(current_settings, "version", "1.0.0")),
        }

    @app.exception_handler(PipelineError)
    async def pipeline_error_handler(request: Request, exc: PipelineError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Never echo the request body: it can contain an API key during LLM tests.
        return JSONResponse(
            status_code=422,
            content={"code": "validation_error", "message": "Request payload failed validation."},
        )

    app.include_router(api_router)

    @app.get("/", include_in_schema=False)
    async def index() -> Any:
        return _serve_web_file("index.html")

    @app.get("/styles.css", include_in_schema=False)
    async def styles_css() -> Any:
        return _serve_web_file("styles.css")

    @app.get("/api.js", include_in_schema=False)
    async def api_js() -> Any:
        return _serve_web_file("api.js")

    @app.get("/components.js", include_in_schema=False)
    async def components_js() -> Any:
        return _serve_web_file("components.js")

    @app.get("/app.js", include_in_schema=False)
    async def app_js() -> Any:
        return _serve_web_file("app.js")

    try:
        app.mount(
            "/web",
            StaticFiles(directory=str(WEB_DIR), html=True, check_dir=False),
            name="web",
        )
    except Exception:
        logger.warning("Static /web mount unavailable", exc_info=True)

    return app


app = create_app()


__all__ = ["app", "create_app"]
