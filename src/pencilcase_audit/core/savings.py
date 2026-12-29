"""省钱模拟器：实时测算退订/降档后的现金节省、指数变化与重叠变化。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Literal, Optional, Sequence

from pencilcase_audit.core.billing import ZERO, compute_billing, q2
from pencilcase_audit.core.diagnosis import EquivalentItem, RoastEngine, compute_equivalents
from pencilcase_audit.core.overlap import analyze_overlaps
from pencilcase_audit.core.scoring import compute_audit_score
from pencilcase_audit.storage.models import (
    AppSettings,
    GitActivitySnapshot,
    ScanSnapshot,
    ToolItem,
)

ActionType = Literal["keep", "cancel", "downgrade", "resell"]


@dataclass
class SavingsAction:
    tool_id: int
    action: ActionType = "keep"
    # 降档后的月费（CNY），仅在 action == "downgrade" 时使用
    target_monthly_cny: Optional[Decimal] = None


@dataclass
class SavingsSimulationResult:
    monthly_savings_cny: Decimal
    annual_savings_cny: Decimal
    three_year_savings_cny: Decimal
    # 之前 / 之后月均持续订阅支出
    before_monthly_cny: Decimal
    after_monthly_cny: Decimal
    # 之前 / 之后差生指数与段位
    before_score: int
    after_score: int
    score_delta: int
    before_rank: str
    after_rank: str
    # 之前 / 之后重叠组与冗余项
    before_overlap_clusters: int
    after_overlap_clusters: int
    before_redundant_count: int
    after_redundant_count: int
    # 已标记出二手的硬件原值（严格与持续退订现金节省分离）
    resell_hardware_count: int
    resell_hardware_original_cny: Decimal
    # 趣味等价物与文案
    equivalents: List[EquivalentItem] = field(default_factory=list)
    closing_roast: str = ""
    selected_count: int = 0


def _parse_target_monthly(val: object) -> Decimal:
    if val is None or val == "":
        return ZERO
    try:
        dec = Decimal(str(val))
        return q2(max(dec, ZERO))
    except (InvalidOperation, ValueError):
        return ZERO


def simulate_savings(
    tools: Sequence[ToolItem],
    actions: Sequence[SavingsAction],
    settings: Optional[AppSettings] = None,
    git_snapshot: Optional[GitActivitySnapshot] = None,
    scan_snapshot: Optional[ScanSnapshot] = None,
) -> SavingsSimulationResult:
    """使用与主诊断完全一致的后端算法重算调整前后指标，保证单一事实来源。"""
    cfg = settings or AppSettings()
    action_map: Dict[int, SavingsAction] = {a.tool_id: a for a in actions}

    before_billing = compute_billing(tools, cfg.exchange_rates, cfg.custom_categories)
    before_overlap = analyze_overlaps(before_billing)
    before_score_res = compute_audit_score(before_billing, before_overlap, git_snapshot, scan_snapshot)

    simulated_tools: List[ToolItem] = []
    resell_hw_count = 0
    resell_hw_original = ZERO
    selected_count = 0

    for tool in tools:
        act = action_map.get(tool.id)
        bi = before_billing.by_tool_id.get(tool.id)
        if not act or act.action == "keep" or tool.status == "cancelled":
            simulated_tools.append(tool)
            continue

        selected_count += 1
        cloned = tool.model_copy(deep=True)

        if act.action == "cancel":
            if tool.billing_cycle in ("monthly", "yearly"):
                cloned.status = "cancelled"
                cloned.auto_renew = False
            else:
                # 一次性硬件若误选 cancel，不计入退订现金节省，仅按闲置/出二手标记
                cloned.status = "cancelled"
                if bi and bi.purchase_sunk_cny > ZERO:
                    resell_hw_count += 1
                    resell_hw_original = q2(resell_hw_original + bi.purchase_sunk_cny)
            simulated_tools.append(cloned)
        elif act.action == "downgrade":
            if tool.billing_cycle in ("monthly", "yearly") and bi:
                target = _parse_target_monthly(act.target_monthly_cny)
                # 降档后费用不会超过当前月费
                capped = min(target, bi.monthly_recurring_cny)
                if capped <= ZERO:
                    cloned.billing_cycle = "free"
                    cloned.amount = "0.00"
                    cloned.currency = "CNY"
                    cloned.auto_renew = False
                else:
                    cloned.billing_cycle = "monthly"
                    cloned.amount = format(q2(capped), "f")
                    cloned.currency = "CNY"
            simulated_tools.append(cloned)
        elif act.action == "resell":
            # 硬件出二手：移除当前冗余与闲置惩罚，但不将原价算入年度退订现金节省！
            cloned.status = "cancelled"
            if bi and bi.purchase_sunk_cny > ZERO:
                resell_hw_count += 1
                resell_hw_original = q2(resell_hw_original + bi.purchase_sunk_cny)
            simulated_tools.append(cloned)

    after_billing = compute_billing(simulated_tools, cfg.exchange_rates, cfg.custom_categories)
    after_overlap = analyze_overlaps(after_billing)
    after_score_res = compute_audit_score(after_billing, after_overlap, git_snapshot, scan_snapshot)

    monthly_savings = q2(max(before_billing.monthly_recurring_cny - after_billing.monthly_recurring_cny, ZERO))
    annual_savings = q2(max(before_billing.annual_recurring_cny - after_billing.annual_recurring_cny, ZERO))
    three_year_savings = q2(annual_savings * Decimal("3"))

    equivalents = compute_equivalents(annual_savings, cfg.equivalents)
    kb_price = Decimal("699")
    for eq in equivalents:
        if eq.key == "keyboard" and eq.unit_price > 0:
            kb_price = Decimal(str(eq.unit_price))
            break

    roast_engine = RoastEngine(cfg.roast_level)
    closing = roast_engine.savings_closing(annual_savings, kb_price)

    return SavingsSimulationResult(
        monthly_savings_cny=monthly_savings,
        annual_savings_cny=annual_savings,
        three_year_savings_cny=three_year_savings,
        before_monthly_cny=before_billing.monthly_recurring_cny,
        after_monthly_cny=after_billing.monthly_recurring_cny,
        before_score=before_score_res.index_score,
        after_score=after_score_res.index_score,
        score_delta=after_score_res.index_score - before_score_res.index_score,
        before_rank=before_score_res.rank.title,
        after_rank=after_score_res.rank.title,
        before_overlap_clusters=len(before_overlap.clusters),
        after_overlap_clusters=len(after_overlap.clusters),
        before_redundant_count=len(before_overlap.redundant_tool_ids),
        after_redundant_count=len(after_overlap.redundant_tool_ids),
        resell_hardware_count=resell_hw_count,
        resell_hardware_original_cny=resell_hw_original,
        equivalents=equivalents,
        closing_roast=closing,
        selected_count=selected_count,
    )
