"""FastAPI REST API 与页面路由实现（所有业务计算统一委托至 Python core 引擎）。"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pencilcase_audit import __version__
from pencilcase_audit.config import (
    APP_SUBTITLE,
    APP_TAGLINE,
    APP_TITLE,
    BILLING_CYCLE_LABELS,
    CURRENCY_SYMBOLS,
    DEFAULT_CATEGORIES,
    STATUS_LABELS,
    get_resources_dir,
)
from pencilcase_audit.core.diagnosis import build_audit_report, generate_renewals_ics
from pencilcase_audit.core.savings import SavingsAction, simulate_savings
from pencilcase_audit.export.report import (
    ExportOptions,
    ReportVariant,
    render_report_html,
    render_report_png,
    render_report_svg,
)
from pencilcase_audit.storage.models import (
    AppSettings, AuditHistoryItem, GitActivitySnapshot, ToolCreate, ToolItem,
)


def _serialize_value(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return format(obj, "f")
    if dataclasses.is_dataclass(obj):
        return {k: _serialize_value(v) for k, v in dataclasses.asdict(obj).items()}
    if hasattr(obj, "model_dump"):
        return _serialize_value(obj.model_dump())
    if isinstance(obj, dict):
        return {str(k): _serialize_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_serialize_value(v) for v in obj]
    return obj


class Activity(BaseModel):
    """Only anonymous counts cross the network. Never accept filesystem paths."""

    model_config = ConfigDict(extra="forbid", strict=True)
    window_days: Literal[7, 30, 90]
    repo_count: int = Field(ge=1, le=10000)
    total_commits: int = Field(ge=0, le=10000000)
    active_days: int = Field(ge=0, le=90)

    @model_validator(mode="after")
    def check_days(self) -> "Activity":
        if self.active_days > min(self.total_commits, self.window_days):
            raise ValueError("活跃天数不能超过提交次数或统计天数")
        if bool(self.total_commits) != bool(self.active_days):
            raise ValueError("有提交时至少需要一个活跃日")
        return self

    def snapshot(self) -> GitActivitySnapshot:
        return GitActivitySnapshot(
            **self.model_dump(),
            analyzed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            valid_repo_count=self.repo_count,
            avg_commits_per_day=round(self.total_commits / self.window_days, 2),
        )


class Ledger(BaseModel):
    """A complete request, never shared with another visitor or persisted."""

    model_config = ConfigDict(extra="forbid")
    tools: List[ToolCreate] = Field(max_length=200)
    settings: AppSettings = Field(default_factory=AppSettings)
    activity: Optional[Activity] = None
    history: List[AuditHistoryItem] = Field(default_factory=list, max_length=20)

    def items(self) -> List[ToolItem]:
        # IDs are scoped to this ordered snapshot, including simulator actions.
        return [
            ToolItem(**tool.model_dump(), id=i, created_at="", updated_at="")
            for i, tool in enumerate(self.tools, 1)
        ]

    def report(self):
        return build_audit_report(
            tools=self.items(), settings=self.settings, history=self.history,
            git_snapshot=self.activity.snapshot() if self.activity else None,
        )


class Action(BaseModel):
    tool_id: int = Field(ge=1, le=200)
    action: Literal["keep", "cancel", "downgrade", "resell"]
    target_monthly_cny: Optional[Decimal] = Field(default=None, ge=0, le=10**12)


def create_router(templates: Jinja2Templates) -> APIRouter:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    def index_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "app_title": APP_TITLE,
                "app_subtitle": APP_SUBTITLE,
                "app_tagline": APP_TAGLINE,
                "version": __version__,
                "default_demo": bool(getattr(request.app.state, "start_in_demo", False)),
            },
        )

    @router.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<rect width="64" height="64" rx="10" fill="#FCF9F2" stroke="#C62829" stroke-width="5"/>'
            '<rect x="9" y="9" width="46" height="46" rx="5" fill="none" stroke="#C62829" stroke-width="2"/>'
            '<text x="32" y="42" text-anchor="middle" font-family="Consolas,monospace" font-weight="700" font-size="26" fill="#C62829">PA</text>'
            "</svg>"
        )
        return Response(content=svg.encode("utf-8"), media_type="image/svg+xml")

    @router.get("/api/health")
    def health() -> Dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @router.get("/api/bootstrap")
    def bootstrap() -> Dict[str, Any]:
        catalog = json.loads((get_resources_dir() / "presets.json").read_text("utf-8"))
        activity = catalog["demo_git_activity"]
        return {
            "categories": DEFAULT_CATEGORIES,
            "billing_cycles": BILLING_CYCLE_LABELS,
            "statuses": STATUS_LABELS,
            "currency_symbols": CURRENCY_SYMBOLS,
            "presets": catalog["presets"],
            "demo": {
                "tools": catalog["demo_inventory"],
                "activity": {key: activity[key] for key in Activity.model_fields},
            },
        }

    @router.post("/api/report")
    def get_report(ledger: Ledger) -> Dict[str, Any]:
        report = ledger.report()
        result = _serialize_value(report)
        result["history"] = [item.model_dump() for item in ledger.history]
        return {"report": result, "settings": ledger.settings.model_dump()}

    @router.post("/api/savings/simulate")
    def simulate(ledger: Ledger, actions: List[Action]) -> Dict[str, Any]:
        ids = {a.tool_id for a in actions}
        if len(ids) != len(actions) or any(i > len(ledger.tools) for i in ids):
            raise HTTPException(422, "模拟项目重复或已不存在")
        result = simulate_savings(
            tools=ledger.items(),
            actions=[SavingsAction(**a.model_dump()) for a in actions],
            settings=ledger.settings,
            git_snapshot=ledger.activity.snapshot() if ledger.activity else None,
        )
        return _serialize_value(result)

    @router.post("/api/export/report")
    def export_report(
        ledger: Ledger,
        format: str = Query(default="png"),
        variant: ReportVariant = Query(default="receipt"),
        anonymize: bool = Query(default=True),
        include_tool_names: bool = Query(default=False),
        include_price_details: bool = Query(default=False),
    ) -> Response:
        report = ledger.report()
        opts = ExportOptions(
            variant=variant,
            anonymize=anonymize,
            include_tool_names=include_tool_names,
            include_price_details=include_price_details,
        )
        fmt = format.lower()
        base_name = f"pencilcase-audit-{variant}-{report.archive_id}"

        if fmt == "png":
            data = render_report_png(report, opts)
            return Response(
                content=data,
                media_type="image/png",
                headers={"Content-Disposition": f'attachment; filename="{base_name}.png"'},
            )
        if fmt == "svg":
            svg_text = render_report_svg(report, opts)
            return Response(
                content=svg_text.encode("utf-8"),
                media_type="image/svg+xml; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{base_name}.svg"'},
            )
        if fmt == "html":
            html_text = render_report_html(report, opts)
            return Response(
                content=html_text.encode("utf-8"),
                media_type="text/html; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{base_name}.html"'},
            )
        raise HTTPException(status_code=400, detail="不支持的导出格式，仅支持 png / svg / html")

    @router.post("/api/export/renewals.ics")
    def export_renewals_ics(ledger: Ledger) -> Response:
        report = ledger.report()
        ics = generate_renewals_ics(report.upcoming_renewals)
        filename = quote("pencilcase-audit-renewals.ics")
        return Response(
            content=ics.encode("utf-8"),
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return router
