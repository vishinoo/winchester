"""Application factory: localhost-only security checks, API, live engine and the built UI."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select

from . import agents, api, config, db, scheduler, secrets
from .agents import AgentError
from .engine import InvalidTransition, engine
from .models import Benchmark
from .policy import PolicyError
from .providers import ProviderError

HOSTS = {"127.0.0.1", "localhost"}
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = secrets.redact(record.getMessage()), ()
        return True


def setup_logging() -> None:
    handler = RotatingFileHandler(config.home() / "winchester.log", maxBytes=2_000_000, backupCount=3)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactFilter())
    root = logging.getLogger("winchester")
    root.setLevel(logging.INFO)
    root.handlers = [handler]


def create_app(run_scheduler: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        import asyncio

        setup_logging()
        db.init_db(config.db_path())
        engine.closing = False
        agents.recover_tests()
        with db.session() as s:
            for b in s.scalars(select(Benchmark).where(Benchmark.status == "running")):
                b.status, b.result = "failed", {"error": "Winchester restarted during the measurement.", "checks": []}
        engine.recover()
        ticker = asyncio.create_task(scheduler.loop()) if run_scheduler else None
        yield
        if ticker:
            ticker.cancel()
        for t in list(api.background):
            t.cancel()
        await engine.shutdown()
        db.dispose()

    app = FastAPI(title="Winchester", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Loopback is not a security boundary for browsers: stop DNS rebinding and cross-site requests."""
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        origin = request.headers.get("origin")
        if host not in HOSTS:
            return JSONResponse({"detail": "Unknown host."}, 403)
        if request.headers.get("sec-fetch-site") in ("cross-site", "same-site") and request.url.path.startswith("/api"):
            return JSONResponse({"detail": "Cross-site requests are not allowed."}, 403)
        if origin and origin not in {f"http://{h}:{p}" for h in HOSTS for p in (config.PORT, 5173)} | {f"http://{request.headers.get('host')}"}:
            return JSONResponse({"detail": "Unknown origin."}, 403)
        if request.method not in ("GET", "HEAD") and request.headers.get("x-winchester") != "1":
            return JSONResponse({"detail": "Missing request header."}, 403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    def handler(status: int):
        async def handle(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status)
        return handle

    app.add_exception_handler(InvalidTransition, handler(409))
    app.add_exception_handler(AgentError, handler(409))
    app.add_exception_handler(PolicyError, handler(403))
    app.add_exception_handler(ProviderError, handler(503))
    app.add_exception_handler(ValueError, handler(422))

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError):
        err = e.errors()[0]
        field = ".".join(str(x) for x in err["loc"][1:])
        text = err["msg"].removeprefix("Value error, ")
        return JSONResponse({"detail": f"{field}: {text}" if field else text, "field": field}, 422)

    app.include_router(api.router)

    @app.get("/{path:path}", include_in_schema=False)
    async def ui(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found."}, 404)
        root = config.ui_dir().resolve()
        file = (root / path).resolve()
        if path and root in file.parents and file.is_file():
            return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in f"/{path}" else None)
        if (root / "index.html").is_file():
            return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
        return JSONResponse({"detail": "The interface is not built yet. Run ./winch setup."}, 503)

    return app
