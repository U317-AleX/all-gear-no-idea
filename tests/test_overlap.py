"""功能重叠度检测测试：AI、编程助手、PKM、物理并发、标签 Jaccard、不可替代与套餐豁免。"""

from __future__ import annotations

from pencilcase_audit.core.billing import compute_billing
from pencilcase_audit.core.overlap import analyze_overlaps
from pencilcase_audit.storage.models import ToolItem


def mk(tool_id: int, name: str, **kwargs) -> ToolItem:
    base = dict(
        id=tool_id,
        name=name,
        category="other",
        billing_cycle="monthly",
        amount="100",
        currency="CNY",
        weekly_uses=1.0,
        config_hours=1.0,
        work_hours=1.0,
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


def test_ai_llm_and_keyboard_physical_overlap() -> None:
    tools = [
        mk(1, "ChatGPT Plus", category="ai_llm", weekly_uses=1.0, tags=["ai_chat", "general_llm"]),
        mk(2, "Claude Pro", category="ai_llm", weekly_uses=12.0, tags=["ai_chat", "general_llm"], is_essential=True),
        mk(3, "Gemini Advanced", category="ai_llm", weekly_uses=0.0, tags=["ai_chat", "general_llm"]),
        mk(4, "红轴主力键盘", category="hardware", billing_cycle="one_time", amount="999", weekly_uses=14.0, tags=["hardware_keyboard"]),
        mk(5, "茶轴备用键盘", category="hardware", billing_cycle="one_time", amount="699", weekly_uses=0.5, tags=["hardware_keyboard"]),
        mk(6, "铝坨坨展示键盘", category="hardware", billing_cycle="one_time", amount="1299", weekly_uses=0.0, tags=["hardware_keyboard"]),
    ]
    billing = compute_billing(tools)
    ov = analyze_overlaps(billing)

    keys = {c.domain_key: c for c in ov.clusters}
    assert "ai_llm" in keys
    assert keys["ai_llm"].severity == "high"
    # Claude Pro 使用率最高且为必需品，应被优先保留
    assert 2 in keys["ai_llm"].recommended_keep_ids
    assert 1 in keys["ai_llm"].redundant_ids
    assert 3 in keys["ai_llm"].redundant_ids

    assert "hardware_keyboard" in keys
    assert keys["hardware_keyboard"].severity == "high"
    assert 4 in keys["hardware_keyboard"].recommended_keep_ids
    assert 6 in keys["hardware_keyboard"].redundant_ids


def test_irreplaceable_and_bundle_exemptions() -> None:
    tools = [
        mk(1, "Claude Pro", category="ai_llm", tags=["ai_chat", "general_llm"], bundle_group="Claude套餐"),
        mk(2, "Claude API Workbench", category="ai_llm", tags=["ai_chat", "general_llm"], bundle_group="Claude套餐"),
    ]
    ov_bundle = analyze_overlaps(compute_billing(tools))
    # 同属同一套餐组不应被判定为冗余重叠
    assert len(ov_bundle.clusters) == 0

    tools_irrep = [
        mk(1, "Custom Tool A", category="other", tags=["video_edit", "color_grade", "render"], is_irreplaceable=True),
        mk(2, "Custom Tool B", category="other", tags=["video_edit", "color_grade", "render"], is_irreplaceable=True),
    ]
    ov_irrep = analyze_overlaps(compute_billing(tools_irrep))
    assert len(ov_irrep.clusters) == 0


def test_custom_tag_jaccard_overlap() -> None:
    tools = [
        mk(1, "Todoist", category="other", tags=["todo", "gtd", "reminders", "calendar"], weekly_uses=8.0),
        mk(2, "TickTick", category="other", tags=["todo", "gtd", "reminders", "pomodoro"], weekly_uses=1.0),
    ]
    ov = analyze_overlaps(compute_billing(tools))
    assert len(ov.clusters) == 1
    assert ov.clusters[0].domain_key == "generic"
    assert 1 in ov.clusters[0].recommended_keep_ids
    assert 2 in ov.clusters[0].redundant_ids
