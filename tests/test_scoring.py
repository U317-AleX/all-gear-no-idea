"""差生文具指数评分、权重重分配、边界段位与免费工具折减测试。"""

from __future__ import annotations

from pencilcase_audit.config import get_rank_tier
from pencilcase_audit.core.billing import compute_billing
from pencilcase_audit.core.overlap import analyze_overlaps
from pencilcase_audit.core.scoring import compute_audit_score
from pencilcase_audit.storage.models import GitActivitySnapshot, ToolItem


def mk(tool_id: int, name: str, **kwargs) -> ToolItem:
    base = dict(
        id=tool_id,
        name=name,
        category="ai_llm",
        billing_cycle="monthly",
        amount="145",
        currency="CNY",
        weekly_uses=0.0,
        config_hours=5.0,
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


def test_rank_tier_boundaries() -> None:
    assert get_rank_tier(0).title == "赛博苦行僧"
    assert get_rank_tier(19).title == "赛博苦行僧"
    assert get_rank_tier(20).title == "理性工具人"
    assert get_rank_tier(39).title == "理性工具人"
    assert get_rank_tier(40).title == "轻度装备党"
    assert get_rank_tier(59).title == "轻度装备党"
    assert get_rank_tier(60).title == "赛博收藏家"
    assert get_rank_tier(74).title == "赛博收藏家"
    assert get_rank_tier(75).title == "配置大宗师"
    assert get_rank_tier(89).title == "配置大宗师"
    assert get_rank_tier(90).title == "差生文具大满贯"
    assert get_rank_tier(100).title == "差生文具大满贯"
    assert get_rank_tier(-10).title == "赛博苦行僧"
    assert get_rank_tier(150).title == "差生文具大满贯"


def test_missing_git_graceful_weight_redistribution() -> None:
    tools = [
        mk(1, "Cursor Pro", category="ai_coding", weekly_uses=10.0, config_hours=1.0, work_hours=10.0, amount="145"),
        mk(2, "Claude Pro", category="ai_llm", weekly_uses=12.0, config_hours=0.5, work_hours=8.0, amount="145"),
    ]
    billing = compute_billing(tools)
    overlap = analyze_overlaps(billing)
    res_no_git = compute_audit_score(billing, overlap, git_snapshot=None)

    git_dim = next(d for d in res_no_git.dimensions if d.key == "activity_imbalance")
    assert git_dim.evaluated is False
    assert git_dim.score is None
    assert git_dim.effective_weight == 0.0
    # 其余有效维度权重总和应精确重新归一化为 ~1.0
    active_weight_sum = sum(d.effective_weight for d in res_no_git.dimensions if d.evaluated)
    assert abs(active_weight_sum - 1.0) < 0.01
    # 健康使用场景不应因缺少 Git 数据被判高分
    assert res_no_git.index_score < 25


def test_heavy_hoarder_scores_high_while_free_minimalist_stays_reasonable() -> None:
    hoarder_tools = [
        mk(1, "ChatGPT", category="ai_llm", amount="145", weekly_uses=0.0, config_hours=4.0, work_hours=0.2, status="idle", tags=["ai_chat"]),
        mk(2, "Claude", category="ai_llm", amount="145", weekly_uses=0.0, config_hours=4.0, work_hours=0.2, status="idle", tags=["ai_chat"]),
        mk(3, "Gemini", category="ai_llm", amount="145", weekly_uses=0.0, config_hours=3.0, work_hours=0.0, status="idle", tags=["ai_chat"]),
        mk(4, "Cursor", category="ai_coding", amount="145", weekly_uses=0.0, config_hours=6.0, work_hours=0.2, status="idle", tags=["ai_coding"]),
        mk(5, "Windsurf", category="ai_coding", amount="110", weekly_uses=0.0, config_hours=5.0, work_hours=0.0, status="idle", tags=["ai_coding"]),
    ]
    git_zero = GitActivitySnapshot(
        analyzed_at="2026-12-29T10:00:00+08:00",
        window_days=30,
        git_available=True,
        repo_count=2,
        valid_repo_count=2,
        total_commits=0,
        active_days=0,
    )
    h_billing = compute_billing(hoarder_tools)
    h_score = compute_audit_score(h_billing, analyze_overlaps(h_billing), git_snapshot=git_zero)
    assert 85 <= h_score.index_score <= 100

    # 大量免费工具且高频使用不应被不合理地打高分
    free_tools = [
        mk(i, f"Free CLI {i}", category="terminal", billing_cycle="free", amount="0", weekly_uses=5.0, config_hours=0.5, work_hours=5.0, is_essential=True)
        for i in range(1, 9)
    ]
    f_billing = compute_billing(free_tools)
    f_score = compute_audit_score(f_billing, analyze_overlaps(f_billing))
    assert f_score.index_score < 20


def test_empty_data_returns_insufficient_credibility() -> None:
    billing = compute_billing([])
    score = compute_audit_score(billing, analyze_overlaps(billing))
    assert score.has_enough_data is False
    assert score.credibility_level == "数据不足"
    assert score.index_score == 0
