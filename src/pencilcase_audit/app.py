"""FastAPI 应用装配入口。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from pencilcase_audit import __version__
from pencilcase_audit.config import APP_TITLE, get_db_path
from pencilcase_audit.storage.repository import AuditRepository
from pencilcase_audit.web.routes import create_router


def create_app(
    db_path: Optional[Path] = None,
    demo_db_path: Optional[Path] = None,
    start_in_demo: bool = False,
) -> FastAPI:
    """构建并返回可独立测试的 FastAPI 应用实例。"""
    app = FastAPI(
        title=APP_TITLE,
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
    )

    real_path = db_path or get_db_path(demo=False)
    d_path = demo_db_path or get_db_path(demo=True)

    app.state.repo = AuditRepository.from_path(real_path)
    app.state.demo_repo = AuditRepository.from_path(d_path)
    app.state.start_in_demo = start_in_demo

    web_dir = Path(__file__).resolve().parent / "web"
    templates = Jinja2Templates(directory=str(web_dir / "templates"))
    app.mount("/static", StaticFiles(directory=str(web_dir / "static")), name="static")
    app.include_router(create_router(templates))

    return app
