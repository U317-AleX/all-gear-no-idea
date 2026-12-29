"""计费与消费统计核心测试：覆盖周期、多币种、套餐去重、沉没成本与边界校验。"""

from __future__ import annotations

from decimal import Decimal
import pytest
from pydantic import ValidationError

from pencilcase_audit.core.billing import compute_billing
from pencilcase_audit.storage.models import ToolCreate, ToolItem


def make_tool(tool_id: int = 1, **kwargs) -> ToolItem:
    defaults = dict(
        id=tool_id,
        name=f"Tool {tool_id}",
        category="ai_llm",
        billing_cycle="monthly",
        amount="100.00",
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
    defaults.update(kwargs)
    return ToolItem(**defaults)


def test_monthly_yearly_onetime_free_calculations() -> None:
    tools = [
        make_tool(1, name="Monthly Sub", billing_cycle="monthly", amount="100", weekly_uses=3.0),
        make_tool(2, name="Yearly Sub", billing_cycle="yearly", amount="1200", weekly_uses=6.0),
        make_tool(3, name="Keyboard", category="hardware", billing_cycle="one_time", amount="1200", expected_lifespan_months=24, weekly_uses=10.0),
        make_tool(4, name="VS Code", category="ide", billing_cycle="free", amount="0", weekly_uses=10.0),
    ]
    summary = compute_billing(tools)

    # 月付 100 + 年付 1200/12=100 => 持续月均 200，年化 2400
    assert summary.monthly_recurring_cny == Decimal("200.00")
    assert summary.annual_recurring_cny == Decimal("2400.00")
    # 一次性买断沉没 1200，按 24 个月摊销每月 50
    assert summary.one_time_sunk_total_cny == Decimal("1200.00")
    assert summary.hardware_amortized_monthly_cny == Decimal("50.00")
    assert summary.total_amortized_monthly_cny == Decimal("250.00")

    # 精确校验单次使用成本：月均使用次数 = 3 * 52 / 12 = 13.00，100 / 13 = 7.69
    bi1 = summary.by_tool_id[1]
    assert bi1.monthly_uses == Decimal("13.00")
    assert bi1.cost_per_use_cny == Decimal("7.69")

    # 免费工具单次成本为 0.00
    assert summary.by_tool_id[4].cost_per_use_cny == Decimal("0.00")


def test_zero_usage_unknown_amount_and_cancelled() -> None:
    tools = [
        make_tool(1, name="Idle Paid", billing_cycle="monthly", amount="145", weekly_uses=0.0, status="idle"),
        make_tool(2, name="Unknown Price", billing_cycle="monthly", amount=None, weekly_uses=2.0),
        make_tool(3, name="Cancelled Sub", billing_cycle="monthly", amount="200", weekly_uses=0.0, status="cancelled"),
    ]
    summary = compute_billing(tools)

    assert summary.by_tool_id[1].cost_per_use_cny is None
    assert summary.by_tool_id[1].is_idle is True
    assert summary.by_tool_id[2].is_price_unknown is True
    assert summary.unknown_price_count == 1

    # 已退订项目不计入当前月费，但计入历史止损年化金额
    assert summary.monthly_recurring_cny == Decimal("145.00")
    assert summary.cancelled_tool_count == 1
    assert summary.cancelled_annual_saved_cny == Decimal("2400.00")


def test_multi_currency_conversion_and_unsupported_currency_isolation() -> None:
    tools = [
        make_tool(1, name="ChatGPT", amount="20", currency="USD", billing_cycle="monthly"),
        make_tool(2, name="Local Tool", amount="50", currency="CNY", billing_cycle="monthly"),
        make_tool(3, name="Unknown Cur", amount="100", currency="XYZ", billing_cycle="monthly"),
    ]
    summary = compute_billing(tools, exchange_rates={"CNY": "1.00", "USD": "7.25"})

    # 20 * 7.25 = 145 + 50 = 195；XYZ 没有汇率，严禁直接当成 CNY 相加！
    assert summary.monthly_recurring_cny == Decimal("195.00")
    assert summary.unconverted_currency_count == 1
    assert summary.native_currency_totals["USD"]["monthly_recurring"] == Decimal("20.00")
    assert summary.native_currency_totals["XYZ"]["monthly_recurring"] == Decimal("100.00")


def test_bundle_group_deduplication() -> None:
    tools = [
        make_tool(1, name="Claude Pro", amount="20", currency="USD", billing_cycle="monthly", bundle_group="Claude套餐"),
        make_tool(2, name="Claude Code", amount="20", currency="USD", billing_cycle="monthly", bundle_group="Claude套餐"),
    ]
    summary = compute_billing(tools, exchange_rates={"CNY": "1.00", "USD": "7.25"})

    # 同一套餐组只计主项一次
    assert summary.monthly_recurring_cny == Decimal("145.00")
    assert summary.by_tool_id[1].bundled_secondary is False
    assert summary.by_tool_id[2].bundled_secondary is True
    assert summary.by_tool_id[2].monthly_recurring_cny == Decimal("0.00")


def test_invalid_inputs_rejected_and_empty_ledger_safe() -> None:
    with pytest.raises(ValidationError):
        ToolCreate(name="Negative Price", amount="-50")
    with pytest.raises(ValidationError):
        ToolCreate(name="   ", amount="10")
    with pytest.raises(ValidationError):
        ToolCreate(name="Bad Uses", weekly_uses=-1)

    empty = compute_billing([])
    assert empty.total_tool_count == 0
    assert empty.monthly_recurring_cny == Decimal("0.00")
    assert empty.overall_config_ratio is None
