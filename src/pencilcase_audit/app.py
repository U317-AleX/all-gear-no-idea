"""FastAPI 应用装配入口。"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from pencilcase_audit import __version__
from pencilcase_audit.config import APP_TITLE
from pencilcase_audit.web.routes import create_router


def create_app(
    start_in_demo: bool = False,
) -> FastAPI:
    """构建并返回可独立测试的 FastAPI 应用实例。"""
    app = FastAPI(
        title=APP_TITLE,
        version=__version__,
        docs_url=None,
        openapi_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def privacy_headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    app.state.start_in_demo = start_in_demo

    web_dir = Path(__file__).resolve().parent / "web"
    templates = Jinja2Templates(directory=str(web_dir / "templates"))
    app.mount("/static", StaticFiles(directory=str(web_dir / "static")), name="static")
    app.include_router(create_router(templates))

    return app
