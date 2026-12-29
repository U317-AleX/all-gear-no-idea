"""省钱模拟器与趣味等价物测算测试。"""

from __future__ import annotations

from decimal import Decimal

from pencilcase_audit.core.savings import SavingsAction, simulate_savings
from pencilcase_audit.storage.models import AppSettings, ToolItem


def mk(tool_id: int, name: str, **kwargs) -> ToolItem:
    base = dict(
        id=tool_id,
        name=name,
        category="ai_llm",
        billing_cycle="monthly",
        amount="100",
        currency="CNY",
        weekly_uses=0.0,
        config_hours=2.0,
        work_hours=1.0,
        tags=["ai_chat", "general_llm"],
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


def test_cancel_downgrade_and_hardware_resell_simulation() -> None:
    tools = [
        mk(1, "Claude Pro", amount="145", weekly_uses=10.0, is_essential=True),
        mk(2, "ChatGPT Plus", amount="145", weekly_uses=0.0, status="idle"),
        mk(3, "Perplexity Pro", amount="140", weekly_uses=1.0),
        mk(4, "闲置机械键盘", category="hardware", billing_cycle="one_time", amount="999", weekly_uses=0.0, status="idle", tags=["hardware_keyboard"]),
    ]
    actions = [
        SavingsAction(tool_id=2, action="cancel"),
        SavingsAction(tool_id=3, action="downgrade", target_monthly_cny=Decimal("40.00")),
        SavingsAction(tool_id=4, action="resell"),
    ]
    settings = AppSettings(
        equivalents=[{"key": "hotpot", "label": "顿火锅", "emoji": "🍲", "unit_price": 100.0}]
    )
    res = simulate_savings(tools, actions, settings=settings)

    # 月省：145 (退订) + (140 - 40) (降档) = 245/月，年省 2940，三年省 8820
    # 机械键盘 ¥999 为沉没成本，绝不计入月度/年度退订节省！
    assert res.monthly_savings_cny == Decimal("245.00")
    assert res.annual_savings_cny == Decimal("2940.00")
    assert res.three_year_savings_cny == Decimal("8820.00")
    assert res.before_monthly_cny == Decimal("430.00")
    assert res.after_monthly_cny == Decimal("185.00")

    # 硬件原值独立汇报
    assert res.resell_hardware_count == 1
    assert res.resell_hardware_original_cny == Decimal("999.00")

    # 差生指数显著下降
    assert res.after_score < res.before_score
    assert res.score_delta < 0

    # 等价物换算：2940 // 100 = 29 顿火锅
    assert res.equivalents[0].count == 29
