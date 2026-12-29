"""FastAPI REST API 与页面路由实现（所有业务计算统一委托至 Python core 引擎）。"""

from __future__ import annotations

import dataclasses
import json
import queue
import threading
from decimal import Decimal
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from pencilcase_audit import __version__
from pencilcase_audit.config import (
    APP_SUBTITLE,
    APP_TAGLINE,
    APP_TITLE,
    BILLING_CYCLE_LABELS,
    CURRENCY_SYMBOLS,
    DEFAULT_CATEGORIES,
    RANK_TIERS,
    ROAST_LEVEL_LABELS,
    STATUS_LABELS,
    get_resources_dir,
)
from pencilcase_audit.core.billing import compute_billing
from pencilcase_audit.core.diagnosis import build_audit_report, generate_renewals_ics
from pencilcase_audit.core.savings import SavingsAction, simulate_savings
from pencilcase_audit.export.report import (
    ExportOptions,
    ReportVariant,
    render_report_html,
    render_report_png,
    render_report_svg,
)
from pencilcase_audit.scanner import analyze_git_repositories, run_local_scan
from pencilcase_audit.storage.models import (
    AppSettings,
    RoastLevel,
    ToolCreate,
    ToolUpdate,
)
from pencilcase_audit.storage.repository import AuditRepository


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


def _load_presets() -> List[Dict[str, Any]]:
    path = get_resources_dir() / "presets.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("presets", [])


def _get_repo(request: Request, demo: bool = False) -> AuditRepository:
    is_demo = demo or request.headers.get("X-Demo-Mode") == "1"
    if is_demo:
        repo: AuditRepository = request.app.state.demo_repo
        repo.seed_demo_data(force=False)
        return repo
    return request.app.state.repo


class BulkPresetRequest(BaseModel):
    preset_ids: List[str] = Field(default_factory=list)


class ScanImportItem(BaseModel):
    key: str
    name: str
    category: str
    suggested_preset_id: Optional[str] = None
    tags: List[str] = Field(default_factory=list)


class ScanImportRequest(BaseModel):
    items: List[ScanImportItem] = Field(default_factory=list)


class GitAnalyzeRequest(BaseModel):
    paths: List[str] = Field(default_factory=list)
    window_days: int = Field(default=30)


class ClearRequest(BaseModel):
    confirm: bool = False


class ImportPayloadRequest(BaseModel):
    data: Dict[str, Any]
    replace: bool = False


class SimulateActionInput(BaseModel):
    tool_id: int
    action: str = "keep"
    target_monthly_cny: Optional[str] = None


class SimulateRequest(BaseModel):
    actions: List[SimulateActionInput] = Field(default_factory=list)
    roast_level: Optional[RoastLevel] = None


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
    def bootstrap(request: Request, demo: bool = Query(default=False)) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        settings = repo.get_settings()
        categories = dict(DEFAULT_CATEGORIES)
        categories.update(settings.custom_categories)
        return {
            "app": {
                "title": APP_TITLE,
                "subtitle": APP_SUBTITLE,
                "tagline": APP_TAGLINE,
                "version": __version__,
                "demo": demo or request.headers.get("X-Demo-Mode") == "1",
            },
            "categories": categories,
            "billing_cycles": BILLING_CYCLE_LABELS,
            "statuses": STATUS_LABELS,
            "roast_levels": ROAST_LEVEL_LABELS,
            "currency_symbols": CURRENCY_SYMBOLS,
            "rank_tiers": [_serialize_value(t) for t in RANK_TIERS],
            "presets": _load_presets(),
            "settings": settings.model_dump(),
        }

    # ------------------------------------------------------------------
    # 台账 CRUD
    # ------------------------------------------------------------------
    @router.get("/api/tools")
    def list_tools(
        request: Request,
        demo: bool = Query(default=False),
        category: Optional[str] = Query(default=None),
        status: Optional[str] = Query(default=None),
        search: Optional[str] = Query(default=None),
        sort_by: str = Query(default="recent"),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        settings = repo.get_settings()
        all_tools = repo.list_tools()
        billing = compute_billing(all_tools, settings.exchange_rates, settings.custom_categories)
        filtered = repo.list_tools(category=category, status=status, search=search)

        enriched: List[Dict[str, Any]] = []
        for t in filtered:
            bi = billing.by_tool_id.get(t.id)
            row = t.model_dump()
            if bi:
                row["computed"] = {
                    "amount_cny": _serialize_value(bi.amount_cny),
                    "monthly_recurring_cny": _serialize_value(bi.monthly_recurring_cny),
                    "annual_recurring_cny": _serialize_value(bi.annual_recurring_cny),
                    "amortized_monthly_cny": _serialize_value(bi.amortized_monthly_cny),
                    "purchase_sunk_cny": _serialize_value(bi.purchase_sunk_cny),
                    "monthly_uses": _serialize_value(bi.monthly_uses),
                    "cost_per_use_cny": _serialize_value(bi.cost_per_use_cny),
                    "is_idle": bi.is_idle,
                    "is_price_unknown": bi.is_price_unknown,
                    "bundled_secondary": bi.bundled_secondary,
                    "bundle_note": bi.bundle_note,
                    "config_ratio": bi.config_ratio,
                }
            enriched.append(row)

        if sort_by == "cost_desc":
            enriched.sort(
                key=lambda x: (
                    -float(x["computed"]["monthly_recurring_cny"]),
                    -float(x["computed"]["amortized_monthly_cny"]),
                )
            )
        elif sort_by == "cost_asc":
            enriched.sort(key=lambda x: float(x["computed"]["amortized_monthly_cny"]))
        elif sort_by == "cpu_desc":
            enriched.sort(
                key=lambda x: (
                    -(
                        999999.0
                        if (x["computed"]["cost_per_use_cny"] is None and float(x["computed"]["amortized_monthly_cny"]) > 0)
                        else float(x["computed"]["cost_per_use_cny"] or 0)
                    )
                )
            )
        elif sort_by == "uses_asc":
            enriched.sort(key=lambda x: float(x["weekly_uses"]))
        elif sort_by == "renewal_asc":
            enriched.sort(key=lambda x: x["next_renewal_date"] or "9999-12-31")

        return {
            "items": enriched,
            "total": len(enriched),
            "summary": {
                "monthly_recurring_cny": _serialize_value(billing.monthly_recurring_cny),
                "annual_recurring_cny": _serialize_value(billing.annual_recurring_cny),
                "one_time_sunk_total_cny": _serialize_value(billing.one_time_sunk_total_cny),
                "total_amortized_monthly_cny": _serialize_value(billing.total_amortized_monthly_cny),
                "active_tool_count": billing.active_tool_count,
                "idle_tool_count": billing.idle_tool_count,
                "cancelled_tool_count": billing.cancelled_tool_count,
                "overall_config_ratio": billing.overall_config_ratio,
            },
        }

    @router.post("/api/tools", status_code=201)
    def create_tool(
        payload: ToolCreate,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        created = repo.create_tool(payload)
        return created.model_dump()

    @router.post("/api/tools/presets", status_code=201)
    def add_presets(
        payload: BulkPresetRequest,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        preset_map = {p["id"]: p for p in _load_presets()}
        to_create: List[ToolCreate] = []
        for pid in payload.preset_ids:
            p = preset_map.get(pid)
            if not p:
                continue
            to_create.append(
                ToolCreate(
                    name=p["name"],
                    category=p["category"],
                    billing_cycle=p["billing_cycle"],
                    amount=p.get("amount"),
                    currency=p.get("currency", "CNY"),
                    weekly_uses=float(p.get("weekly_uses", 2.0)),
                    config_hours=float(p.get("config_hours", 0.5)),
                    work_hours=float(p.get("work_hours", 2.0)),
                    tags=list(p.get("tags", [])),
                    status="active",
                    notes=p.get("notes", ""),
                    expected_lifespan_months=int(p.get("expected_lifespan_months", 36)),
                    source="preset",
                )
            )
        if not to_create:
            raise HTTPException(status_code=400, detail="未选择有效的预设工具")
        created = repo.create_tools_bulk(to_create)
        return {"created_count": len(created), "items": [c.model_dump() for c in created]}

    @router.put("/api/tools/{tool_id}")
    def update_tool(
        tool_id: int,
        payload: ToolUpdate,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        updated = repo.update_tool(tool_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="未找到指定工具记录")
        return updated.model_dump()

    @router.delete("/api/tools/{tool_id}")
    def delete_tool(
        tool_id: int,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        if not repo.delete_tool(tool_id):
            raise HTTPException(status_code=404, detail="未找到指定工具记录")
        return {"deleted": True, "id": tool_id}

    @router.post("/api/tools/clear")
    def clear_tools(
        payload: ClearRequest,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        if not payload.confirm:
            raise HTTPException(status_code=400, detail="清空台账必须二次确认 (confirm=true)")
        repo = _get_repo(request, demo)
        removed = repo.clear_all_tools()
        return {"cleared": True, "removed_count": removed}

    @router.get("/api/data/export")
    def export_json_data(request: Request, demo: bool = Query(default=False)) -> Response:
        repo = _get_repo(request, demo)
        payload = json.dumps(repo.export_data(), ensure_ascii=False, indent=2)
        return Response(
            content=payload.encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="pencilcase-audit-backup.json"'},
        )

    @router.post("/api/data/import")
    def import_json_data(
        payload: ImportPayloadRequest,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        try:
            count = repo.import_data(payload.data, replace=payload.replace)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"导入失败：{exc}") from exc
        return {"imported_count": count}

    # ------------------------------------------------------------------
    # 本机扫描 & Git 活跃度
    # ------------------------------------------------------------------
    @router.get("/api/scan/latest")
    def latest_scan(request: Request, demo: bool = Query(default=False)) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        snap = repo.get_latest_scan()
        return {"snapshot": snap.model_dump() if snap else None}

    @router.post("/api/scan/run")
    def execute_scan(request: Request, demo: bool = Query(default=False)) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        snap = run_local_scan()
        repo.save_scan_snapshot(snap)
        return {"snapshot": snap.model_dump()}

    @router.get("/api/scan/stream")
    def stream_scan(request: Request, demo: bool = Query(default=False)) -> StreamingResponse:
        """实时增量流式推送真实本机检测进度（SSE），绝不人为拖延等待。"""
        repo = _get_repo(request, demo)
        q: queue.Queue[Optional[Dict[str, Any]]] = queue.Queue()

        def worker() -> None:
            try:
                def on_progress(msg: str, current: int, total: int) -> None:
                    q.put({"type": "progress", "message": msg, "current": current, "total": total})

                snap = run_local_scan(progress_cb=on_progress)
                repo.save_scan_snapshot(snap)
                q.put({"type": "complete", "snapshot": snap.model_dump()})
            except Exception as exc:
                q.put({"type": "error", "message": str(exc)})
            finally:
                q.put(None)

        threading.Thread(target=worker, daemon=True).start()

        def event_stream():
            while True:
                item = q.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @router.post("/api/scan/import", status_code=201)
    def import_scanned_tools(
        payload: ScanImportRequest,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        preset_map = {p["id"]: p for p in _load_presets()}
        existing_names = {t.name.strip().lower() for t in repo.list_tools()}
        to_create: List[ToolCreate] = []
        skipped: List[str] = []

        for item in payload.items:
            preset = preset_map.get(item.suggested_preset_id or "")
            target_name = preset["name"] if preset else item.name
            if target_name.strip().lower() in existing_names:
                skipped.append(target_name)
                continue
            existing_names.add(target_name.strip().lower())
            if preset:
                # 本机检测到安装痕迹不代表用户已购买订阅，因此金额默认留空等待用户确认真实账单
                is_free = preset.get("billing_cycle") == "free"
                to_create.append(
                    ToolCreate(
                        name=preset["name"],
                        category=preset["category"],
                        billing_cycle="free" if is_free else preset["billing_cycle"],
                        amount="0.00" if is_free else None,
                        currency=preset.get("currency", "CNY"),
                        weekly_uses=2.0,
                        config_hours=0.5,
                        work_hours=1.5,
                        tags=list(preset.get("tags", item.tags)),
                        status="active",
                        notes="来自本机只读扫描导入（请核对是否为付费订阅并补充真实金额）",
                        source="scanner",
                    )
                )
            else:
                to_create.append(
                    ToolCreate(
                        name=item.name,
                        category=item.category,
                        # A detected installation does not prove that the
                        # product is free. Keep the price unknown until the
                        # user confirms the actual plan.
                        billing_cycle="monthly",
                        amount=None,
                        currency="CNY",
                        weekly_uses=2.0,
                        config_hours=0.5,
                        work_hours=1.5,
                        tags=list(item.tags),
                        status="active",
                        notes="来自本机只读扫描导入",
                        source="scanner",
                    )
                )

        created = repo.create_tools_bulk(to_create) if to_create else []
        return {
            "created_count": len(created),
            "skipped_duplicates": skipped,
            "items": [c.model_dump() for c in created],
        }

    @router.get("/api/git/latest")
    def latest_git(request: Request, demo: bool = Query(default=False)) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        snap = repo.get_latest_git_snapshot()
        return {"snapshot": snap.model_dump() if snap else None}

    @router.post("/api/git/analyze")
    def run_git_analysis(
        payload: GitAnalyzeRequest,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        snap = analyze_git_repositories(payload.paths, window_days=payload.window_days)
        repo.save_git_snapshot(snap)
        return {"snapshot": snap.model_dump()}

    @router.delete("/api/git")
    def clear_git_analysis(request: Request, demo: bool = Query(default=False)) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        repo.clear_git_snapshots()
        return {"cleared": True}

    # ------------------------------------------------------------------
    # 诊断报告、历史记录、省钱模拟器、导出
    # ------------------------------------------------------------------
    @router.get("/api/report")
    def get_report(
        request: Request,
        demo: bool = Query(default=False),
        roast_level: Optional[RoastLevel] = Query(default=None),
        save_snapshot: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        settings = repo.get_settings()
        tools = repo.list_tools()
        git_snap = repo.get_latest_git_snapshot()
        scan_snap = repo.get_latest_scan()
        history = repo.list_audit_history()

        report = build_audit_report(
            tools=tools,
            settings=settings,
            git_snapshot=git_snap,
            scan_snapshot=scan_snap,
            history=history,
            roast_level_override=roast_level,
        )

        if save_snapshot and report.score.has_enough_data:
            repo.save_audit_history(
                archive_id=report.archive_id,
                index_score=report.score.index_score,
                rank_title=report.score.rank.title,
                monthly_recurring_cny=format(report.billing.monthly_recurring_cny, "f"),
                annual_recurring_cny=format(report.billing.annual_recurring_cny, "f"),
                annual_saveable_cny=format(report.annual_saveable_cny, "f"),
                tool_count=report.billing.active_tool_count,
                active_paid_count=report.billing.active_paid_subscription_count,
                idle_count=report.billing.idle_tool_count,
                roast_level=report.roast_level,
            )
            history = repo.list_audit_history()

        payload = _serialize_value(report)
        payload["history"] = [h.model_dump() for h in history]
        return payload

    @router.get("/api/history")
    def list_history(request: Request, demo: bool = Query(default=False)) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        return {"items": [h.model_dump() for h in repo.list_audit_history()]}

    @router.post("/api/savings/simulate")
    def run_savings_simulation(
        payload: SimulateRequest,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        settings = repo.get_settings()
        if payload.roast_level:
            settings = settings.model_copy(update={"roast_level": payload.roast_level})
        tools = repo.list_tools()
        git_snap = repo.get_latest_git_snapshot()
        scan_snap = repo.get_latest_scan()

        actions: List[SavingsAction] = []
        for a in payload.actions:
            target_dec: Optional[Decimal] = None
            if a.target_monthly_cny is not None and str(a.target_monthly_cny).strip() != "":
                try:
                    target_dec = Decimal(str(a.target_monthly_cny))
                except Exception:
                    target_dec = Decimal("0.00")
            act_val = a.action if a.action in ("keep", "cancel", "downgrade", "resell") else "keep"
            actions.append(
                SavingsAction(
                    tool_id=a.tool_id,
                    action=act_val,  # type: ignore[arg-type]
                    target_monthly_cny=target_dec,
                )
            )

        res = simulate_savings(
            tools=tools,
            actions=actions,
            settings=settings,
            git_snapshot=git_snap,
            scan_snapshot=scan_snap,
        )
        return _serialize_value(res)

    @router.get("/api/export/report")
    def export_report(
        request: Request,
        demo: bool = Query(default=False),
        format: str = Query(default="png"),
        variant: ReportVariant = Query(default="receipt"),
        anonymize: bool = Query(default=True),
        include_tool_names: bool = Query(default=True),
        include_price_details: bool = Query(default=True),
        roast_level: Optional[RoastLevel] = Query(default=None),
    ) -> Response:
        repo = _get_repo(request, demo)
        settings = repo.get_settings()
        report = build_audit_report(
            tools=repo.list_tools(),
            settings=settings,
            git_snapshot=repo.get_latest_git_snapshot(),
            scan_snapshot=repo.get_latest_scan(),
            history=repo.list_audit_history(),
            roast_level_override=roast_level,
        )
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

    @router.get("/api/export/renewals.ics")
    def export_renewals_ics(request: Request, demo: bool = Query(default=False)) -> Response:
        repo = _get_repo(request, demo)
        report = build_audit_report(tools=repo.list_tools(), settings=repo.get_settings())
        ics = generate_renewals_ics(report.upcoming_renewals)
        filename = quote("pencilcase-audit-renewals.ics")
        return Response(
            content=ics.encode("utf-8"),
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # ------------------------------------------------------------------
    # 设置与演示模式管理
    # ------------------------------------------------------------------
    @router.get("/api/settings")
    def get_settings(request: Request, demo: bool = Query(default=False)) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        return repo.get_settings().model_dump()

    @router.put("/api/settings")
    def update_settings(
        payload: AppSettings,
        request: Request,
        demo: bool = Query(default=False),
    ) -> Dict[str, Any]:
        repo = _get_repo(request, demo)
        saved = repo.save_settings(payload)
        return saved.model_dump()

    @router.post("/api/demo/reset")
    def reset_demo(request: Request) -> Dict[str, Any]:
        demo_repo: AuditRepository = request.app.state.demo_repo
        demo_repo.seed_demo_data(force=True)
        return {"reset": True}

    return router
