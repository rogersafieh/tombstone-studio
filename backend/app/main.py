"""Tombstone Studio - FastAPI application."""
from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import Settings, load_settings
from .db import closing_conn, init_db
from .predictions import registry
from .predictions.ocr_vlm import QARI_MANIFEST, QWEN3VL_MANIFEST, OcrVlmProvider
from .predictions.qwen_local import QwenLocalProvider
from .routers import admin, ai, ai_bulk as ai_bulk_router, auth as auth_router, benchmark, dashboard, legacy, photos, work
from .security import AuditMiddleware, SecurityHeadersMiddleware, authenticate
from .services import auth
from .services.ai_bulk import LOCAL_MODEL, BulkTranscription
from .services.backups import AutoBackup
from .services.inference import InferenceJobs
from .services.imaging import ImageCache
from .services.warmer import CacheWarmer

log = logging.getLogger("tombstone")

__version__ = "1.3.0"
APP_NAME = "Tombstone Studio"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_dirs()
        init_db(settings.db_path)
        with closing_conn(settings.db_path) as conn:
            if auth.bootstrap_admin(conn, settings):
                log.warning("No accounts existed: created 'admin'. The one-time password is in %s",
                            settings.initial_password_file)
        app.state.image_cache = ImageCache(
            settings.cache_dir, settings.thumb_size, settings.preview_size, settings.jpeg_quality
        )
        app.state.warmer = None
        if settings.warm_cache_on_import:
            app.state.warmer = CacheWarmer(app.state.image_cache)
            with closing_conn(settings.db_path) as conn:
                items = [
                    (Path(r["original_path"]), r["sha256"])
                    for r in conn.execute("SELECT original_path, sha256 FROM photos ORDER BY sort_key")
                ]
            app.state.warmer.submit(items)
        # Local VLM: registered always; the engine process only starts on first use.
        registry.register(QwenLocalProvider(settings))
        # Benchmark arms built from official weights (scripts/build-qari.ps1); unavailable until built.
        registry.register(OcrVlmProvider(settings, QARI_MANIFEST))
        registry.register(OcrVlmProvider(settings, QWEN3VL_MANIFEST))
        app.state.inference = InferenceJobs(settings, registry)
        # Bulk AI transcription: a persistent job queue that outlives the browser; resumes after a restart.
        app.state.bulk = BulkTranscription(
            settings, local_provider=registry.get(LOCAL_MODEL), inference=app.state.inference,
            client_factory=getattr(app.state, "gemini_client_factory", None),
        )
        app.state.bulk.start_worker()
        app.state.auto_backup = AutoBackup(
            settings.db_path, settings.backup_dir, settings.backup_interval_hours, settings.backup_keep
        )
        app.state.auto_backup.start()
        log.info("%s data dir: %s", APP_NAME, settings.data_dir)
        yield
        app.state.auto_backup.shutdown()
        app.state.bulk.shutdown()
        app.state.inference.shutdown()
        if app.state.warmer:
            app.state.warmer.shutdown()

    docs = settings.api_docs
    app = FastAPI(
        title=APP_NAME,
        version=__version__,
        lifespan=lifespan,
        # Every /api route requires a signed-in user unless listed in security.PUBLIC_API.
        dependencies=[Depends(authenticate)],
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.settings = settings

    # No CORS middleware: the UI is served from the same origin (and proxied by Vite in development),
    # so no other site can make credentialed API calls.
    app.add_middleware(AuditMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    if settings.allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):  # pragma: no cover - safety net
        ref = secrets.token_hex(4)
        log.exception("Unhandled error %s on %s", ref, request.url.path)
        # Never send internals (paths, SQL, configuration) to the browser; the log has the details.
        return JSONResponse(status_code=500, content={"detail": f"Internal error (reference {ref})."})

    app.include_router(auth_router.router)
    app.include_router(admin.router)
    app.include_router(work.router)
    app.include_router(photos.router)
    app.include_router(dashboard.router)
    app.include_router(ai.router)
    app.include_router(ai_bulk_router.router)
    app.include_router(benchmark.router)
    app.include_router(legacy.router)

    dist = settings.frontend_dist
    if (dist / "index.html").is_file():
        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/") or path == "api":
                raise HTTPException(404, "Not found")
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
    else:

        @app.get("/", include_in_schema=False)
        def no_frontend():
            return HTMLResponse(
                f"<h1>{APP_NAME} API is running</h1>"
                "<p>The frontend has not been built. Run <code>scripts\\setup.ps1</code> "
                "or use <code>scripts\\dev.ps1</code>.</p>"
            )

    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()
