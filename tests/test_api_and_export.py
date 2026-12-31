"""FastAPI 端到端接口与报告导出（PNG / SVG / HTML）一致性及隐私脱敏测试。"""

from __future__ import annotations

import io
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pencilcase_audit.app import create_app


client = TestClient(create_app())
ledger = {
    "tools": [{
        "name": "Cursor Pro", "amount": "145", "category": "ai_coding",
        "weekly_uses": 0, "status": "idle", "notes": "SUPER_PRIVATE_REMARK_999",
    }],
    "settings": {"display_alias": "PRIVATE_REAL_NAME_888"},
}


def report(data):
    response = client.post("/api/report", json=data)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["report"]


def test_stateless_web_and_demo_isolation():
    assert client.get("/").status_code == 200
    assert client.get("/api/health").json()["status"] == "ok"
    boot = client.get("/api/bootstrap").json()
    assert report(boot["demo"])["billing"]["active_tool_count"] >= 10
    assert report(ledger)["billing"]["annual_recurring_cny"] == "1740.00"
    assert report({"tools": []})["billing"]["total_tool_count"] == 0
    assert client.get("/api/report").status_code == 405
    assert client.get("/api/data/export").status_code == 404
    assert client.post("/api/export/renewals.ics", json=ledger).text.startswith("BEGIN:VCALENDAR")


@pytest.mark.parametrize("method,path", [
    ("get", "scan/stream"), ("post", "scan/run"), ("get", "scan/latest"),
    ("post", "scan/import"), ("post", "git/analyze"), ("get", "git/latest"),
])
def test_no_host_inspection(method, path):
    assert client.request(method, "/api/" + path).status_code == 404


def test_manual_activity_optional_and_validated():
    activity = dict(window_days=7, repo_count=1, total_commits=3, active_days=2)
    assert report(ledger)["git_snapshot"] is None
    assert report({**ledger, "activity": activity})["git_snapshot"]["total_commits"] == 3
    for patch in ({"active_days": 4}, {"paths": ["/tmp"]}, {"total_commits": -1}, {"window_days": 5}):
        invalid = {**ledger, "activity": {**activity, **patch}}
        assert client.post("/api/report", json=invalid).status_code == 422


def test_savings_has_no_side_effects():
    request = {"ledger": ledger, "actions": [{"tool_id": 1, "action": "cancel"}]}
    simulated = client.post("/api/savings/simulate", json=request).json()
    assert simulated["annual_savings_cny"] == "1740.00"
    assert report(ledger)["billing"]["monthly_recurring_cny"] == "145.00"
    request["actions"] *= 2
    assert client.post("/api/savings/simulate", json=request).status_code == 422


def test_report_exports_png_svg_html_consistency_and_privacy():
    rep = report(ledger)
    score_str = str(rep["score"]["index_score"])
    rank_title = rep["score"]["rank"]["title"]

    # 1. PNG 社死小票与完整报告验证（真实 Pillow 解析校验尺寸与图像有效）
    for variant in ("receipt", "full"):
        png_res = client.post(f"/api/export/report?format=png&variant={variant}", json=ledger)
        assert png_res.status_code == 200
        assert png_res.headers["content-type"].startswith("image/png")
        img = Image.open(io.BytesIO(png_res.content))
        assert img.format == "PNG"
        assert img.width >= 800
        assert img.height >= 800

    # 2. SVG 矢量报告一致性与隐私脱敏校验
    svg_res = client.post(
        "/api/export/report?format=svg&variant=receipt", json=ledger
    )
    assert svg_res.status_code == 200
    svg_txt = svg_res.text
    assert "<svg" in svg_txt
    assert score_str in svg_txt
    assert rank_title in svg_txt
    assert "匿名装备爱好者" in svg_txt
    assert "PRIVATE_REAL_NAME_888" not in svg_txt
    assert "SUPER_PRIVATE_REMARK_999" not in svg_txt
    assert "Cursor Pro" not in svg_txt  # include_tool_names=false 已脱敏
    assert "¥***" in svg_txt            # include_price_details=false 已脱敏

    # 3. 离线独立 HTML 报告一致性与隐私脱敏校验
    html_res = client.post("/api/export/report?format=html&variant=full&include_tool_names=true", json=ledger)
    assert html_res.status_code == 200
    html_txt = html_res.text
    assert "<!DOCTYPE html>" in html_txt
    assert score_str in html_txt
    assert rank_title in html_txt
    assert "PRIVATE_REAL_NAME_888" not in html_txt
    assert "SUPER_PRIVATE_REMARK_999" not in html_txt
    assert "Cursor Pro" in html_txt  # 主动选择展示名称


@pytest.mark.parametrize("format", ["html", "svg"])
def test_default_full_export_masks_names_across_overlapping_tools(format):
    tools = [
        {"name": name, "category": "ai_llm", "tags": ["ai_chat"], "amount": "28"}
        for name in ["PrivateFirst", "PrivateSecond"]
    ]
    response = client.post(f"/api/export/report?format={format}&variant=full", json={"tools": tools})
    assert response.is_success
    assert "Private" not in response.text
    assert "¥***" in response.text
    assert "¥56.00" in response.text


def test_downgrade_uses_same_monthly_cents_as_simulator():
    ledger = {"tools": [{"name": "Annual", "billing_cycle": "yearly", "amount": "999.96", "weekly_uses": 1}]}
    rx = report(ledger)["prescriptions"][0]
    assert rx["action"] == "downgrade"
    assert rx["suggested_monthly_cny"] == "41.67"
    action = {"tool_id": 1, "action": "downgrade", "target_monthly_cny": rx["suggested_monthly_cny"]}
    result = client.post("/api/savings/simulate", json={"ledger": ledger, "actions": [action]})
    assert result.json()["annual_savings_cny"] == rx["annual_saveable_cny"]


def test_request_limits():
    assert client.post("/api/report", json={"tools": [{"name": "A"}] * 201}).status_code == 422
    assert client.post("/api/report", content=b" " * (2 * 1024 * 1024 + 1)).status_code == 413
