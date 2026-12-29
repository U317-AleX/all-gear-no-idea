"""毒舌诊断、处刑榜分类、沉没成本隔离、成就触发与续费日历测试。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from pencilcase_audit.core.diagnosis import (
    RoastEngine,
    build_audit_report,
    generate_renewals_ics,
)
from pencilcase_audit.storage.models import AppSettings, ToolItem


def mk(tool_id: int, name: str, **kwargs) -> ToolItem:
    base = dict(
        id=tool_id,
        name=name,
        category="ai_llm",
        billing_cycle="monthly",
        amount="100",
        currency="CNY",
        weekly_uses=2.0,
        config_hours=1.0,
        work_hours=3.0,
        tags=[],
        status="active",
        notes="",
        expected_lifespan_months=36,
        is_essential=False,
        is_irreplaceable=False,
        bundle_group="",
        source="manual",
        created_at="2026-12-01T00:00:00+08:00",
        updated_at="2026-12-01T00:00:00+08:00",
    )
    base.update(kwargs)
    return ToolItem(**base)


def test_prescriptions_and_sunk_cost_never_counted_as_savings() -> None:
    soon = (date.today() + timedelta(days=5)).isoformat()
    tools = [
        mk(1, "Idle Sub", category="ai_coding", billing_cycle="monthly", amount="145", weekly_uses=0.0, status="idle", auto_renew=True, next_renewal_date=soon),
        mk(2, "Main AI", category="ai_llm", billing_cycle="monthly", amount="145", weekly_uses=14.0, is_essential=True, tags=["ai_chat"]),
        mk(3, "Redundant AI", category="ai_llm", billing_cycle="monthly", amount="140", weekly_uses=1.5, tags=["ai_chat"]),
        mk(4, "Low Use Infra", category="dev_infra", billing_cycle="monthly", amount="120", weekly_uses=1.0),
        mk(5, "Idle Keyboard", category="hardware", billing_cycle="one_time", amount="1599", weekly_uses=0.0, status="idle", tags=["hardware_keyboard"]),
        mk(6, "Unknown Sub", category="pkm", billing_cycle="monthly", amount=None, weekly_uses=1.0),
    ]
    report = build_audit_report(tools, settings=AppSettings(roast_level="hell"))
    by_id = {p.tool_id: p for p in report.prescriptions}

    assert by_id[1].action == "cancel_now"
    assert by_id[2].action == "keep"
    assert by_id[3].action == "merge"
    assert by_id[4].action == "downgrade"
    assert by_id[5].action == "resell"
    assert by_id[6].action == "observe"

    # 一次性硬件 ¥1599 绝对不能计入年度可节省现金！
    assert by_id[5].annual_saveable_cny == Decimal("0.00")
    expected_save = (
        by_id[1].annual_saveable_cny
        + by_id[3].annual_saveable_cny
        + by_id[4].annual_saveable_cny
    )
    assert report.annual_saveable_cny == expected_save
    assert report.annual_saveable_cny < Decimal("5000.00")

    # 续费提醒与 ICS 日历导出
    assert len(report.upcoming_renewals) == 1
    assert report.upcoming_renewals[0].warning_level == "danger"
    ics = generate_renewals_ics(report.upcoming_renewals)
    assert "BEGIN:VCALENDAR" in ics
    assert "Idle Sub" in ics


def test_roast_engine_tones_and_deduplication() -> None:
    gentle = RoastEngine("gentle").rank_summary("TIER-05", "s1")
    hell = RoastEngine("hell").rank_summary("TIER-05", "s1")
    assert gentle != hell

    engine = RoastEngine("normal")
    r1 = engine.prescription_roast("cancel_now", {"name": "Tool A", "monthly_cost": "¥100", "annual_savings": "¥1200"})
    r2 = engine.prescription_roast("cancel_now", {"name": "Tool B", "monthly_cost": "¥100", "annual_savings": "¥1200"})
    # 同报告内去重，两条不同工具的同类型处方不应直接撞模板
    assert r1.replace("Tool A", "X") != r2.replace("Tool B", "X")


def test_achievements_only_unlock_with_sufficient_data() -> None:
    # 少量正常数据不应触发“键盘批发商”和“AI 联合国”
    small_report = build_audit_report([mk(1, "VS Code", category="ide", billing_cycle="free", amount="0", weekly_uses=10.0)])
    unlocked_small = {a.id for a in small_report.achievements if a.unlocked}
    assert "keyboard_wholesaler" not in unlocked_small
    assert "ai_un" not in unlocked_small

    # 4 把键盘 + 4 个 AI 服务应精准触发对应成就
    rich_tools = [
        mk(1, "ChatGPT", category="ai_llm", amount="145", weekly_uses=0.0, status="idle", auto_renew=True),
        mk(2, "Claude", category="ai_llm", amount="145", weekly_uses=0.0, status="idle", auto_renew=True),
        mk(3, "Gemini", category="ai_llm", amount="145", weekly_uses=0.0, status="idle", auto_renew=True),
        mk(4, "Cursor", category="ai_coding", amount="145", weekly_uses=1.0),
        mk(5, "键盘 1", category="hardware", billing_cycle="one_time", amount="500", tags=["hardware_keyboard"]),
        mk(6, "键盘 2", category="hardware", billing_cycle="one_time", amount="600", tags=["hardware_keyboard"]),
        mk(7, "键盘 3", category="hardware", billing_cycle="one_time", amount="700", tags=["hardware_keyboard"]),
        mk(8, "键盘 4", category="hardware", billing_cycle="one_time", amount="800", tags=["hardware_keyboard"]),
    ]
    rich_report = build_audit_report(rich_tools)
    unlocked_rich = {a.id for a in rich_report.achievements if a.unlocked}
    assert "ai_un" in unlocked_rich
    assert "keyboard_wholesaler" in unlocked_rich
    assert "cyber_merit_box" in unlocked_rich
    assert "auto_renew_philanthropist" in unlocked_rich
    assert "productivity_tycoon" in unlocked_rich
