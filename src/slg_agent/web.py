"""Local FastAPI workbench entry point and HTTP security shell."""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .errors import AgentError, TaskError
from .platform import Platform
from .routes import (
    build_adapter_router,
    build_agent_router,
    build_device_router,
    build_session_router,
    decode_agent_screenshot,
)

__all__ = ["create_app", "decode_agent_screenshot", "main"]


def create_app(root: Path | None = None, runtime: Path | None = None, android_plugin=None) -> FastAPI:
    root = root or Path.cwd()
    runtime = runtime or root / "runtime" / "workbench"
    platform = Platform(root, runtime, android_plugin=android_plugin)
    token = secrets.token_urlsafe(32)
    allowed_hosts = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}
    if host := os.getenv("PLAYOPS_WEB_HOST"):
        allowed_hosts.add(host)
    static = Path(__file__).parent / "static"

    @asynccontextmanager
    async def lifespan(app):
        if 'demo' in platform.sessions:
            platform.session("demo")
        platform.adb_runtime.start()
        yield
        await asyncio.to_thread(platform.close)

    app = FastAPI(title="PLAYOPS Workbench", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.platform = platform

    @app.middleware("http")
    async def local_request(request: Request, call_next):
        if request.url.hostname not in allowed_hosts:
            return JSONResponse({"error": "仅允许本地工作台访问"}, status_code=403)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return JSONResponse({"error": "请求来源无效"}, status_code=403)
            if not secrets.compare_digest(request.headers.get("x-playops-token", ""), token):
                return JSONResponse({"error": "工作台连接已更新，请重试", "code": "token_expired"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/assets/"):
            # Revalidate on every load: a stale script in an already-open tab otherwise
            # keeps the old behaviour after the workbench is restarted.
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(AgentError)
    async def handle_error(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=409 if isinstance(exc, TaskError) else 400)

    asset_reference = re.compile(r'(src|href)="(/assets/[^"?#]+)"')

    @app.get("/")
    def index():
        # Stamp each asset with its mtime: an edited script gets a new URL, so a
        # browser that cached the previous version cannot keep running it.
        html = (static / "index.html").read_text(encoding="utf-8")

        def versioned(match):
            attribute, path = match.groups()
            try:
                stamp = int((static / path[len("/assets/"):]).stat().st_mtime)
            except OSError:
                stamp = 0
            return f'{attribute}="{path}?v={stamp}"'

        return Response(asset_reference.sub(versioned, html), media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-cache"})

    @app.get("/api/health")
    def health():
        return {"app": "playops", "status": "ready", "version": "0.2.0"}

    @app.get("/api/bootstrap")
    def bootstrap():
        return {"token": token, "sessions": [s.public() for s in platform.sessions.values()],
                "adapters": platform.catalog(), "model": platform.model_public(), "agent_model": platform.agent_model_public(),
                "adb_runtime": platform.adb_runtime.status()}

    app.include_router(build_device_router(platform))
    app.include_router(build_session_router(platform, allowed_hosts, token))
    app.include_router(build_agent_router(platform))
    app.include_router(build_adapter_router(platform))

    app.mount("/assets", StaticFiles(directory=static), name="assets")
    return app


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description="PLAYOPS local SLG workbench")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    uvicorn.run(create_app(args.root, args.runtime), host=os.getenv("PLAYOPS_BIND", "127.0.0.1"),
                port=args.port, access_log=False,
                timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
