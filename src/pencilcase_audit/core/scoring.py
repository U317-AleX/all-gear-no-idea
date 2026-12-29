"""差生文具指数（0-100）多维度透明评分引擎。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, List, Optional

from pencilcase_audit.config import (
    DIMENSION_LABELS,
    RankTier,
    SCORING_WEIGHTS,
    THRESHOLDS,
    get_rank_tier,
)
from pencilcase_audit.core.billing import BillingSummary
from pencilcase_audit.core.overlap import OverlapSummary
from pencilcase_audit.storage.models import GitActivitySnapshot, ScanSnapshot


@dataclass
class DimensionScore:
    key: str
    label: str
    base_weight: float
    effective_weight: float
    score: Optional[float]  # 0~100，数据缺失时为 None
    evaluated: bool
    detail: str


@dataclass
class AuditScoreResult:
    index_score: int
    rank: RankTier
    dimensions: List[DimensionScore] = field(default_factory=list)
    credibility_level: str = "高"  # "高" | "中" | "低" | "数据不足"
    credibility_note: str = ""
    has_enough_data: bool = True


def _clamp_100(val: float) -> float:
    return max(0.0, min(100.0, val))


def _score_idle_dimension(billing: BillingSummary) -> DimensionScore:
    active_items = [bi for bi in billing.items if bi.tool.status != "cancelled"]
    if not active_items:
        return DimensionScore(
            key="idle",
            label=DIMENSION_LABELS["idle"],
            base_weight=SCORING_WEIGHTS["idle"],
            effective_weight=0.0,
            score=None,
            evaluated=False,
            detail="台账为空，尚无在用工具可供评估闲置率。",
        )

    weighted_idle = 0.0
    total_weight = 0.0
    idle_paid = 0
    total_paid = 0

    for bi in active_items:
        t = bi.tool
        # 权重：持续付费订阅 1.0，一次性硬件 0.7，免费工具折减为 0.25（避免免费工具多就得高分）
        if bi.monthly_recurring_cny > Decimal("0"):
            w = 1.0
            total_paid += 1
        elif bi.purchase_sunk_cny > Decimal("0"):
            w = 0.7
        else:
            w = THRESHOLDS["free_tool_score_dampening"]

        if t.is_essential:
            w *= THRESHOLDS["essential_score_dampening"]

        # 单项闲置分：0 次或显式 idle -> 100；< 0.5 次 -> 80；< 2 次 -> 40；>= 5 次 -> 0
        if t.status == "idle" or t.weekly_uses <= 0:
            item_idle_score = 100.0
            if bi.monthly_recurring_cny > Decimal("0"):
                idle_paid += 1
        elif t.weekly_uses < THRESHOLDS["idle_weekly_uses"]:
            item_idle_score = 82.0
            if bi.monthly_recurring_cny > Decimal("0"):
                idle_paid += 1
        elif t.weekly_uses < THRESHOLDS["low_usage_weekly_uses"]:
            item_idle_score = 42.0
        elif t.weekly_uses < THRESHOLDS["high_usage_weekly_uses"]:
            item_idle_score = 12.0
        else:
            item_idle_score = 0.0

        weighted_idle += item_idle_score * w
        total_weight += w

    score = _clamp_100(weighted_idle / total_weight) if total_weight > 0 else 0.0
    detail = (
        f"共 {len(active_items)} 件在册工具中 {billing.idle_tool_count} 件处于闲置/极低频状态"
        + (f"（含 {idle_paid}/{total_paid} 项持续付费订阅）" if total_paid else "（目前以免费/买断工具为主，已降低惩罚权重）")
        + "。"
    )
    return DimensionScore(
        key="idle",
        label=DIMENSION_LABELS["idle"],
        base_weight=SCORING_WEIGHTS["idle"],
        effective_weight=SCORING_WEIGHTS["idle"],
        score=round(score, 1),
        evaluated=True,
        detail=detail,
    )


def _score_config_dimension(billing: BillingSummary) -> DimensionScore:
    ratio = billing.overall_config_ratio
    if ratio is None:
        return DimensionScore(
            key="config_imbalance",
            label=DIMENSION_LABELS["config_imbalance"],
            base_weight=SCORING_WEIGHTS["config_imbalance"],
            effective_weight=0.0,
            score=None,
            evaluated=False,
            detail="尚未填写配置与实际工作时间，已自动降级重分配权重。",
        )

    # 配置占比 <= 15% 基本健康（0~10分）；50% 约 55 分；>= 85% 满分 100
    if ratio <= 0.15:
        score = ratio / 0.15 * 10.0
    elif ratio <= 0.85:
        score = 10.0 + (ratio - 0.15) / 0.70 * 90.0
    else:
        score = 100.0
    score = _clamp_100(score)
    pct = round(ratio * 100, 1)
    detail = (
        f"累计配置折腾 {billing.total_config_hours:g} 小时，实际干活 {billing.total_work_hours:g} 小时，"
        f"配置时间占比 {pct}%。"
    )
    return DimensionScore(
        key="config_imbalance",
        label=DIMENSION_LABELS["config_imbalance"],
        base_weight=SCORING_WEIGHTS["config_imbalance"],
        effective_weight=SCORING_WEIGHTS["config_imbalance"],
        score=round(score, 1),
        evaluated=True,
        detail=detail,
    )


def _score_overlap_dimension(billing: BillingSummary, overlap: OverlapSummary) -> DimensionScore:
    active_items = [bi for bi in billing.items if bi.tool.status != "cancelled"]
    if len(active_items) < 2:
        return DimensionScore(
            key="overlap",
            label=DIMENSION_LABELS["overlap"],
            base_weight=SCORING_WEIGHTS["overlap"],
            effective_weight=0.0,
            score=None,
            evaluated=False,
            detail="工具数量不足 2 件，无法计算功能重叠度。",
        )

    if not overlap.clusters:
        return DimensionScore(
            key="overlap",
            label=DIMENSION_LABELS["overlap"],
            base_weight=SCORING_WEIGHTS["overlap"],
            effective_weight=SCORING_WEIGHTS["overlap"],
            score=0.0,
            evaluated=True,
            detail="未检测到明显功能重叠，工具职责划分清晰。",
        )

    # 根据冗余工具数量与付费权重计算重叠严重度
    penalty = 0.0
    for cluster in overlap.clusters:
        base_cluster_pts = 22.0 if cluster.severity == "high" else 11.0
        paid_redundant = 0
        free_redundant = 0
        for rid in cluster.redundant_ids:
            bi = billing.by_tool_id.get(rid)
            if not bi:
                continue
            if bi.monthly_recurring_cny > Decimal("0") or bi.purchase_sunk_cny > Decimal("0"):
                paid_redundant += 1
            else:
                free_redundant += 1
        penalty += base_cluster_pts + paid_redundant * 14.0 + free_redundant * 4.0

    score = _clamp_100(penalty)
    detail = (
        f"共发现 {len(overlap.clusters)} 组功能重叠"
        f"（高度重叠 {overlap.high_overlap_count} 组，部分重叠 {overlap.partial_overlap_count} 组），"
        f"涉及 {len(overlap.redundant_tool_ids)} 件可精简冗余工具。"
    )
    return DimensionScore(
        key="overlap",
        label=DIMENSION_LABELS["overlap"],
        base_weight=SCORING_WEIGHTS["overlap"],
        effective_weight=SCORING_WEIGHTS["overlap"],
        score=round(score, 1),
        evaluated=True,
        detail=detail,
    )


def _score_cost_per_use_dimension(billing: BillingSummary) -> DimensionScore:
    paid_items = [
        bi
        for bi in billing.items
        if bi.tool.status != "cancelled" and not bi.bundled_secondary and bi.amortized_monthly_cny > Decimal("0")
    ]
    if not paid_items:
        return DimensionScore(
            key="cost_per_use",
            label=DIMENSION_LABELS["cost_per_use"],
            base_weight=SCORING_WEIGHTS["cost_per_use"],
            effective_weight=0.0,
            score=None,
            evaluated=False,
            detail="暂无带金额的付费工具，单次使用成本维度暂不计分。",
        )

    weighted_sum = 0.0
    total_w = 0.0
    zero_use_paid = 0

    for bi in paid_items:
        w = float(bi.amortized_monthly_cny)
        if bi.tool.is_essential:
            w *= THRESHOLDS["essential_score_dampening"]
        w = max(w, 1.0)

        if bi.cost_per_use_cny is None:
            # 付费但月使用 0 次
            item_score = 100.0
            zero_use_paid += 1
        else:
            cpu = float(bi.cost_per_use_cny)
            if cpu <= 3.0:
                item_score = 5.0
            elif cpu <= THRESHOLDS["high_cost_per_use_cny"]:
                item_score = 5.0 + (cpu - 3.0) / (THRESHOLDS["high_cost_per_use_cny"] - 3.0) * 50.0
            elif cpu <= THRESHOLDS["extreme_cost_per_use_cny"]:
                item_score = 55.0 + (cpu - THRESHOLDS["high_cost_per_use_cny"]) / (
                    THRESHOLDS["extreme_cost_per_use_cny"] - THRESHOLDS["high_cost_per_use_cny"]
                ) * 40.0
            else:
                item_score = 100.0

        weighted_sum += item_score * w
        total_w += w

    score = _clamp_100(weighted_sum / total_w) if total_w > 0 else 0.0
    detail = (
        f"共评估 {len(paid_items)} 项付费工具（按月均成本加权），其中 {zero_use_paid} 项处于付费但零使用状态。"
    )
    return DimensionScore(
        key="cost_per_use",
        label=DIMENSION_LABELS["cost_per_use"],
        base_weight=SCORING_WEIGHTS["cost_per_use"],
        effective_weight=SCORING_WEIGHTS["cost_per_use"],
        score=round(score, 1),
        evaluated=True,
        detail=detail,
    )


def _score_activity_dimension(
    billing: BillingSummary,
    git_snapshot: Optional[GitActivitySnapshot],
    scan_snapshot: Optional[ScanSnapshot],
) -> DimensionScore:
    if not git_snapshot or not git_snapshot.git_available or git_snapshot.valid_repo_count <= 0:
        return DimensionScore(
            key="activity_imbalance",
            label=DIMENSION_LABELS["activity_imbalance"],
            base_weight=SCORING_WEIGHTS["activity_imbalance"],
            effective_weight=0.0,
            score=None,
            evaluated=False,
            detail="未提供本地 Git 仓库数据，已跳过该维度并将权重按比例分配至其余维度（绝不直接判为零产出）。",
        )

    # 折算为 30 天标准提交数
    norm_30d_commits = git_snapshot.total_commits * (30.0 / max(git_snapshot.window_days, 1))
    dev_gear_count = sum(
        1
        for bi in billing.items
        if bi.tool.status != "cancelled"
        and bi.tool.category in ("ai_llm", "ai_coding", "ide", "dev_infra", "terminal")
    )
    if scan_snapshot:
        scanned_dev = (
            scan_snapshot.counts_by_category.get("ide", 0)
            + scan_snapshot.counts_by_category.get("ai_coding", 0)
        )
        dev_gear_count = max(dev_gear_count, scanned_dev)
    dev_gear_count = max(dev_gear_count, 1)

    # 装备与活跃度失衡：高装备数 + 低提交 => 高分；高提交 => 低分
    commits_per_gear = norm_30d_commits / dev_gear_count
    if norm_30d_commits == 0:
        score = 88.0 if dev_gear_count >= 3 else 65.0
    elif commits_per_gear < 1.0:
        score = 72.0 + (1.0 - commits_per_gear) * 20.0
    elif commits_per_gear < 3.0:
        score = 40.0 + (3.0 - commits_per_gear) / 2.0 * 32.0
    elif commits_per_gear < 8.0:
        score = 12.0 + (8.0 - commits_per_gear) / 5.0 * 28.0
    else:
        score = 5.0

    score = _clamp_100(score)
    detail = (
        f"近 {git_snapshot.window_days} 天在 {git_snapshot.valid_repo_count} 个仓库共提交 "
        f"{git_snapshot.total_commits} 次（活跃 {git_snapshot.active_days} 天），"
        f"对应 {dev_gear_count} 款开发相关装备。（注：Git 提交仅作趣味活跃参考）"
    )
    return DimensionScore(
        key="activity_imbalance",
        label=DIMENSION_LABELS["activity_imbalance"],
        base_weight=SCORING_WEIGHTS["activity_imbalance"],
        effective_weight=SCORING_WEIGHTS["activity_imbalance"],
        score=round(score, 1),
        evaluated=True,
        detail=detail,
    )


def compute_audit_score(
    billing: BillingSummary,
    overlap: OverlapSummary,
    git_snapshot: Optional[GitActivitySnapshot] = None,
    scan_snapshot: Optional[ScanSnapshot] = None,
) -> AuditScoreResult:
    """汇总五个评分维度，缺失数据时按比例重分配权重并输出可信度说明。"""
    dims = [
        _score_idle_dimension(billing),
        _score_config_dimension(billing),
        _score_overlap_dimension(billing, overlap),
        _score_cost_per_use_dimension(billing),
        _score_activity_dimension(billing, git_snapshot, scan_snapshot),
    ]

    evaluated_dims = [d for d in dims if d.evaluated and d.score is not None]
    if not evaluated_dims:
        tier = get_rank_tier(0)
        return AuditScoreResult(
            index_score=0,
            rank=tier,
            dimensions=dims,
            credibility_level="数据不足",
            credibility_note="台账中还没有登记任何工具，先添加几件常用订阅或装备，再来测测你的差生指数吧。",
            has_enough_data=False,
        )

    total_base = sum(d.base_weight for d in evaluated_dims)
    weighted_total = 0.0
    for d in dims:
        if d.evaluated and d.score is not None and total_base > 0:
            eff_w = d.base_weight / total_base
            d.effective_weight = round(eff_w, 4)
            weighted_total += d.score * eff_w
        else:
            d.effective_weight = 0.0

    # 当用户几乎全是免费工具且无持续支出时，防止指数虚高
    if billing.monthly_recurring_cny == Decimal("0") and billing.one_time_sunk_total_cny == Decimal("0"):
        weighted_total = min(weighted_total, 58.0)

    final_score = int(round(_clamp_100(weighted_total)))
    rank = get_rank_tier(final_score)

    # 计算可信度
    eval_count = len(evaluated_dims)
    tool_count = billing.active_tool_count
    if tool_count >= 5 and eval_count >= 4 and billing.unknown_price_count == 0:
        cred_level = "高"
        cred_note = f"已基于 {tool_count} 件工具、{eval_count}/5 个有效维度完成完整审计。"
    elif tool_count >= 3 and eval_count >= 3:
        cred_level = "中"
        missing = [d.label for d in dims if not d.evaluated]
        extra = f"（未启用维度：{'、'.join(missing)}，权重已自动重分配）" if missing else ""
        cred_note = f"基于 {tool_count} 件工具完成评估{extra}。补充工时或 Git 数据可进一步提高诊断精度。"
    else:
        cred_level = "低"
        cred_note = f"当前仅登记 {tool_count} 件工具且部分维度数据缺失，指数仅供娱乐参考。"

    return AuditScoreResult(
        index_score=final_score,
        rank=rank,
        dimensions=dims,
        credibility_level=cred_level,
        credibility_note=cred_note,
        has_enough_data=True,
    )
