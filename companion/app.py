import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import Settings
from .connection_api import router
from .features import history_filters, router as features_router
from .lab_api import router as lab_router
from .optimizer_api import router as optimizer_router
from .runtime import Runtime

STATIC = Path(__file__).parent / "static"


def create_app(settings=None, connection_factory=None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        runtime = Runtime(settings, connection_factory)
        app.state.runtime = runtime
        try:
            yield
        finally:
            runtime.stop()

    app = FastAPI(title="P1S Companion", version="0.2.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.include_router(router)
    app.include_router(features_router)
    app.include_router(lab_router)
    app.include_router(optimizer_router)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # FastAPI's default includes submitted input, including a rejected access code.
        return JSONResponse(status_code=422, content={"detail": [
            {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()
        ]})

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health():
        runtime = app.state.runtime
        with runtime.lock:
            snapshot = runtime.telemetry.snapshot()
            return {"ok": True, "mode": runtime.settings.mode, "connected": snapshot["connected"], "stale": snapshot["stale"]}

    @app.get("/api/status")
    def status():
        runtime = app.state.runtime
        with runtime.lock:
            current = runtime.settings
            return {"mode": current.mode, "printer": {"model": "Bambu Lab P1S", "host": current.host if current.mode == "live" else None},
                    **runtime.telemetry.snapshot(), "stats": runtime.store.stats()}

    @app.get("/api/jobs")
    def jobs(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
             filters=Depends(history_filters)):
        runtime = app.state.runtime
        with runtime.lock:
            return runtime.store.history(limit, offset, **filters)

    @app.get("/api/telemetry")
    def telemetry(minutes: int = Query(60, ge=1, le=120)):
        runtime = app.state.runtime
        with runtime.lock:
            return {"items": runtime.store.samples(time.time() - minutes * 60)}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
