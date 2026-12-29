"""FastAPI 端到端接口与报告导出（PNG / SVG / HTML）一致性及隐私脱敏测试。"""

from __future__ import annotations

import io
from pathlib import Path
from fastapi.testclient import TestClient
from PIL import Image

from pencilcase_audit.app import create_app


def make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        db_path=tmp_path / "real.sqlite3",
        demo_db_path=tmp_path / "demo.sqlite3",
    )
    return TestClient(app)


def test_end_to_end_api_and_demo_isolation(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    # 首页与健康检查
    assert client.get("/").status_code == 200
    assert client.get("/api/health").json()["status"] == "ok"

    # 演示模式应有数据，且不影响真实模式
    demo_rep = client.get("/api/report?demo=true").json()
    real_rep = client.get("/api/report").json()
    assert demo_rep["billing"]["active_tool_count"] >= 10
    assert real_rep["billing"]["active_tool_count"] == 0

    # 在真实台账中批量添加预设
    preset_res = client.post(
        "/api/tools/presets",
        json={"preset_ids": ["chatgpt-plus", "claude-pro", "cursor-pro", "mechanical-keyboard"]},
    )
    assert preset_res.status_code == 201
    assert preset_res.json()["created_count"] == 4

    # 新增含私人备注的工具，用于后续验证导出隐私脱敏
    secret_note = "PRIVATE_NOTE_XYZ_DO_NOT_LEAK"
    create_res = client.post(
        "/api/tools",
        json={
            "name": "Secret AI Tool",
            "category": "ai_llm",
            "billing_cycle": "monthly",
            "amount": "199",
            "currency": "CNY",
            "weekly_uses": 0,
            "status": "idle",
            "notes": secret_note,
        },
    )
    assert create_res.status_code == 201
    tool_id = create_res.json()["id"]

    # 更新个人昵称，用于验证匿名导出时被隐藏
    cur_settings = client.get("/api/settings").json()
    cur_settings["display_alias"] = "REAL_USER_ALEX_SECRET"
    assert client.put("/api/settings", json=cur_settings).status_code == 200

    # 报告与快照保存
    rep = client.get("/api/report?save_snapshot=true").json()
    assert rep["billing"]["active_tool_count"] == 5
    assert len(rep["history"]) == 1

    # 省钱模拟
    sim = client.post(
        "/api/savings/simulate",
        json={"actions": [{"tool_id": tool_id, "action": "cancel"}]},
    ).json()
    assert sim["monthly_savings_cny"] == "199.00"
    assert sim["annual_savings_cny"] == "2388.00"

    # 清空接口缺少 confirm=true 必须拒绝
    assert client.post("/api/tools/clear", json={"confirm": False}).status_code == 400
    assert client.post("/api/tools/clear", json={"confirm": True}).status_code == 200
    assert client.get("/api/tools").json()["total"] == 0


def test_report_exports_png_svg_html_consistency_and_privacy(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    # 写入自定义昵称和包含私密备注的工具
    st = client.get("/api/settings").json()
    st["display_alias"] = "PRIVATE_REAL_NAME_888"
    client.put("/api/settings", json=st)

    client.post(
        "/api/tools",
        json={
            "name": "Cursor Pro",
            "category": "ai_coding",
            "billing_cycle": "monthly",
            "amount": "145",
            "currency": "CNY",
            "weekly_uses": 0,
            "status": "idle",
            "notes": "SUPER_PRIVATE_REMARK_999",
        },
    )

    rep = client.get("/api/report").json()
    score_str = str(rep["score"]["index_score"])
    rank_title = rep["score"]["rank"]["title"]

    # 1. PNG 社死小票与完整报告验证（真实 Pillow 解析校验尺寸与图像有效）
    for variant in ("receipt", "full"):
        png_res = client.get(f"/api/export/report?format=png&variant={variant}&anonymize=true")
        assert png_res.status_code == 200
        assert png_res.headers["content-type"].startswith("image/png")
        img = Image.open(io.BytesIO(png_res.content))
        assert img.format == "PNG"
        assert img.width >= 800
        assert img.height >= 800

    # 2. SVG 矢量报告一致性与隐私脱敏校验
    svg_res = client.get(
        "/api/export/report?format=svg&variant=receipt&anonymize=true&include_tool_names=false&include_price_details=false"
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
    html_res = client.get("/api/export/report?format=html&variant=full&anonymize=true")
    assert html_res.status_code == 200
    html_txt = html_res.text
    assert "<!DOCTYPE html>" in html_txt
    assert score_str in html_txt
    assert rank_title in html_txt
    assert "PRIVATE_REAL_NAME_888" not in html_txt
    assert "SUPER_PRIVATE_REMARK_999" not in html_txt
    assert "Cursor Pro" in html_txt  # 默认 include_tool_names=true
