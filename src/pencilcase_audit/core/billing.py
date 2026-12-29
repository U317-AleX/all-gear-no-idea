"""精确计费与消费统计模块（使用 Decimal 避免浮点精度误差）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Optional, Sequence

from pencilcase_audit.config import (
    DEFAULT_CATEGORIES,
    DEFAULT_EXCHANGE_RATES,
    MONTHS_PER_YEAR,
    THRESHOLDS,
    WEEKS_PER_MONTH,
)
from pencilcase_audit.storage.models import ToolItem

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_exchange_rates(raw_rates: Optional[Dict[str, str]] = None) -> Dict[str, Decimal]:
    rates: Dict[str, Decimal] = {}
    merged = dict(DEFAULT_EXCHANGE_RATES)
    if raw_rates:
        merged.update(raw_rates)
    for code, val in merged.items():
        try:
            d = Decimal(str(val))
            # Reject non-finite values such as Infinity before monetary math.
            if d.is_finite() and d > Decimal("0"):
                rates[code.upper()] = d
        except (InvalidOperation, ValueError):
            continue
    rates.setdefault("CNY", Decimal("1.00"))
    return rates


@dataclass
class ToolBillingItem:
    tool: ToolItem
    native_amount: Optional[Decimal]
    exchange_rate: Optional[Decimal]
    currency_supported: bool
    amount_cny: Optional[Decimal]
    monthly_recurring_cny: Decimal
    annual_recurring_cny: Decimal
    amortized_monthly_cny: Decimal
    purchase_sunk_cny: Decimal
    monthly_uses: Decimal
    cost_per_use_cny: Optional[Decimal]
    is_idle: bool
    is_paid: bool
    is_price_unknown: bool
    bundled_secondary: bool = False
    bundle_note: str = ""
    config_ratio: Optional[float] = None


@dataclass
class CategorySpendItem:
    category: str
    label: str
    tool_count: int
    monthly_recurring_cny: Decimal
    annual_recurring_cny: Decimal
    amortized_monthly_cny: Decimal
    purchase_sunk_cny: Decimal
    share_pct: float


@dataclass
class BillingSummary:
    items: List[ToolBillingItem] = field(default_factory=list)
    by_tool_id: Dict[int, ToolBillingItem] = field(default_factory=dict)
    total_tool_count: int = 0
    active_tool_count: int = 0
    active_paid_subscription_count: int = 0
    idle_tool_count: int = 0
    cancelled_tool_count: int = 0
    unknown_price_count: int = 0
    unconverted_currency_count: int = 0
    # 明确区分四种金额口径：
    # 1. 当前持续订阅支出（可产生未来现金流支出）
    monthly_recurring_cny: Decimal = ZERO
    annual_recurring_cny: Decimal = ZERO
    # 2. 已经发生的一次性硬件/买断沉没成本（不可直接计入退订节省）
    one_time_sunk_total_cny: Decimal = ZERO
    # 3. 折算月均成本（持续订阅 + 一次性按寿命摊销）
    hardware_amortized_monthly_cny: Decimal = ZERO
    total_amortized_monthly_cny: Decimal = ZERO
    # 4. 闲置订阅支出 & 已退订止损金额
    idle_monthly_recurring_cny: Decimal = ZERO
    idle_annual_recurring_cny: Decimal = ZERO
    cancelled_annual_saved_cny: Decimal = ZERO
    # 分类占比与原币种汇总
    category_breakdown: List[CategorySpendItem] = field(default_factory=list)
    native_currency_totals: Dict[str, Dict[str, Decimal]] = field(default_factory=dict)
    # 折腾与干活工时汇总
    total_config_hours: float = 0.0
    total_work_hours: float = 0.0
    overall_config_ratio: Optional[float] = None


def _resolve_bundle_primaries(
    tools: Sequence[ToolItem],
    rates: Dict[str, Decimal],
) -> Dict[str, int]:
    """对于同一非空 bundle_group 中的未退订项目，仅选出主付费项计入总账，避免套餐重复计算。"""
    groups: Dict[str, List[ToolItem]] = {}
    for t in tools:
        grp = t.bundle_group.strip().lower()
        if grp:
            groups.setdefault(grp, []).append(t)

    primaries: Dict[str, int] = {}
    for grp, members in groups.items():
        if len(members) <= 1:
            primaries[grp] = members[0].id
            continue

        def sort_key(item: ToolItem) -> tuple:
            amt = item.amount_decimal() or ZERO
            rate = rates.get(item.currency.upper())
            cny = amt * rate if rate is not None else ZERO
            if item.billing_cycle == "yearly":
                monthly = cny / MONTHS_PER_YEAR
            elif item.billing_cycle == "monthly":
                monthly = cny
            elif item.billing_cycle == "one_time":
                monthly = cny / Decimal(max(item.expected_lifespan_months, 1))
            else:
                monthly = ZERO
            # 金额高者优先，同金额按 ID 较小者为主项
            # Keep a known active charge as the bundle primary. Otherwise an
            # unsupported-currency entry can hide a known subscription cost.
            known_paid = rate is not None and cny > ZERO and item.billing_cycle != "free"
            return (
                0 if item.status != "cancelled" else 1,
                0 if known_paid else 1,
                0 if rate is not None else 1,
                -monthly,
                item.id,
            )

        ordered = sorted(members, key=sort_key)
        primaries[grp] = ordered[0].id
    return primaries


def compute_billing(
    tools: Sequence[ToolItem],
    exchange_rates: Optional[Dict[str, str]] = None,
    custom_categories: Optional[Dict[str, Dict[str, str]]] = None,
) -> BillingSummary:
    """计算全部工具的月均、年化、摊销、单次使用成本、多币种与分类占比。"""
    rates = parse_exchange_rates(exchange_rates)
    category_meta = dict(DEFAULT_CATEGORIES)
    if custom_categories:
        category_meta.update(custom_categories)

    bundle_primaries = _resolve_bundle_primaries(tools, rates)

    billing_items: List[ToolBillingItem] = []
    by_tool_id: Dict[int, ToolBillingItem] = {}
    native_totals: Dict[str, Dict[str, Decimal]] = {}

    monthly_recurring_total = ZERO
    annual_recurring_total = ZERO
    one_time_sunk_total = ZERO
    hardware_amortized_total = ZERO
    idle_monthly_total = ZERO
    idle_annual_total = ZERO
    cancelled_annual_saved = ZERO

    active_count = 0
    active_paid_sub_count = 0
    idle_count = 0
    cancelled_count = 0
    unknown_price_count = 0
    unconverted_count = 0
    total_config_h = 0.0
    total_work_h = 0.0

    cat_agg: Dict[str, Dict[str, object]] = {}

    for tool in tools:
        currency = tool.currency.upper()
        rate = rates.get(currency)
        currency_supported = rate is not None
        native_amt = tool.amount_decimal()

        is_price_unknown = tool.billing_cycle != "free" and native_amt is None
        if is_price_unknown and tool.status != "cancelled":
            unknown_price_count += 1
        if not currency_supported and native_amt is not None and native_amt > ZERO and tool.status != "cancelled":
            unconverted_count += 1

        # 检查是否属于某套餐组的附属工具
        grp_key = tool.bundle_group.strip().lower()
        bundled_secondary = (
            bool(grp_key)
            and bundle_primaries.get(grp_key) != tool.id
        )
        bundle_note = (
            f"与套餐组「{tool.bundle_group}」合并计费，本项不重复计入现金支出"
            if bundled_secondary
            else (f"套餐组「{tool.bundle_group}」主计费项" if grp_key and tool.status != "cancelled" else "")
        )

        # 计算换算后人民币金额（禁止将未知汇率币种直接当成 CNY 相加）
        amount_cny: Optional[Decimal] = None
        if native_amt is not None and currency_supported and rate is not None:
            amount_cny = q2(native_amt * rate)

        monthly_rec = ZERO
        annual_rec = ZERO
        amortized_m = ZERO
        sunk_cny = ZERO

        if not bundled_secondary and amount_cny is not None and amount_cny > ZERO:
            if tool.billing_cycle == "monthly":
                monthly_rec = q2(amount_cny)
                annual_rec = q2(amount_cny * MONTHS_PER_YEAR)
                amortized_m = monthly_rec
            elif tool.billing_cycle == "yearly":
                annual_rec = q2(amount_cny)
                monthly_rec = q2(amount_cny / MONTHS_PER_YEAR)
                amortized_m = monthly_rec
            elif tool.billing_cycle == "one_time":
                sunk_cny = q2(amount_cny)
                lifespan = Decimal(max(tool.expected_lifespan_months, 1))
                amortized_m = q2(amount_cny / lifespan)

        # 原币种统计（同样只对未退订且非附属套餐项汇总）
        if tool.status != "cancelled" and not bundled_secondary and native_amt is not None and native_amt > ZERO:
            bucket = native_totals.setdefault(
                currency,
                {"monthly_recurring": ZERO, "annual_recurring": ZERO, "one_time_sunk": ZERO},
            )
            if tool.billing_cycle == "monthly":
                bucket["monthly_recurring"] = q2(bucket["monthly_recurring"] + native_amt)
                bucket["annual_recurring"] = q2(bucket["annual_recurring"] + native_amt * MONTHS_PER_YEAR)
            elif tool.billing_cycle == "yearly":
                bucket["monthly_recurring"] = q2(bucket["monthly_recurring"] + native_amt / MONTHS_PER_YEAR)
                bucket["annual_recurring"] = q2(bucket["annual_recurring"] + native_amt)
            elif tool.billing_cycle == "one_time":
                bucket["one_time_sunk"] = q2(bucket["one_time_sunk"] + native_amt)

        monthly_uses = Decimal(str(max(tool.weekly_uses, 0.0))) * WEEKS_PER_MONTH
        cost_per_use: Optional[Decimal] = None
        if tool.status != "cancelled":
            if amortized_m == ZERO:
                cost_per_use = ZERO if monthly_uses > ZERO else None
            elif monthly_uses > ZERO:
                cost_per_use = q2(amortized_m / monthly_uses)
            else:
                cost_per_use = None

        is_idle = (
            tool.status == "idle"
            or (tool.status == "active" and tool.weekly_uses < THRESHOLDS["idle_weekly_uses"])
        )
        is_paid = (
            not bundled_secondary
            and tool.billing_cycle != "free"
            and (amount_cny is not None and amount_cny > ZERO)
        )

        total_hours = tool.config_hours + tool.work_hours
        cfg_ratio = round(tool.config_hours / total_hours, 4) if total_hours > 0 else None

        if tool.status == "cancelled":
            cancelled_count += 1
            if (
                not bundled_secondary
                and tool.billing_cycle in ("monthly", "yearly")
                and amount_cny is not None
                and amount_cny > ZERO
            ):
                saved = amount_cny * MONTHS_PER_YEAR if tool.billing_cycle == "monthly" else amount_cny
                cancelled_annual_saved = q2(cancelled_annual_saved + saved)
            # 已退订项目不计入当前持续支出
            monthly_rec_eff = ZERO
            annual_rec_eff = ZERO
            amortized_eff = ZERO
            sunk_eff = sunk_cny if tool.billing_cycle == "one_time" else ZERO
        else:
            active_count += 1
            total_config_h += tool.config_hours
            total_work_h += tool.work_hours
            monthly_rec_eff = monthly_rec
            annual_rec_eff = annual_rec
            amortized_eff = amortized_m
            sunk_eff = sunk_cny

            if monthly_rec_eff > ZERO:
                active_paid_sub_count += 1
                monthly_recurring_total = q2(monthly_recurring_total + monthly_rec_eff)
                annual_recurring_total = q2(annual_recurring_total + annual_rec_eff)
            if sunk_eff > ZERO:
                one_time_sunk_total = q2(one_time_sunk_total + sunk_eff)
                hardware_amortized_total = q2(hardware_amortized_total + amortized_eff)
            if is_idle:
                idle_count += 1
                if monthly_rec_eff > ZERO:
                    idle_monthly_total = q2(idle_monthly_total + monthly_rec_eff)
                    idle_annual_total = q2(idle_annual_total + annual_rec_eff)

            # 聚合分类
            cat_key = tool.category or "other"
            if cat_key not in cat_agg:
                label = category_meta.get(cat_key, {}).get("label", cat_key)
                cat_agg[cat_key] = {
                    "label": label,
                    "tool_count": 0,
                    "monthly": ZERO,
                    "annual": ZERO,
                    "amortized": ZERO,
                    "sunk": ZERO,
                }
            entry = cat_agg[cat_key]
            entry["tool_count"] = int(entry["tool_count"]) + 1
            entry["monthly"] = q2(entry["monthly"] + monthly_rec_eff)  # type: ignore[operator]
            entry["annual"] = q2(entry["annual"] + annual_rec_eff)  # type: ignore[operator]
            entry["amortized"] = q2(entry["amortized"] + amortized_eff)  # type: ignore[operator]
            entry["sunk"] = q2(entry["sunk"] + sunk_eff)  # type: ignore[operator]

        item = ToolBillingItem(
            tool=tool,
            native_amount=native_amt,
            exchange_rate=rate,
            currency_supported=currency_supported,
            amount_cny=amount_cny,
            monthly_recurring_cny=monthly_rec_eff,
            annual_recurring_cny=annual_rec_eff,
            amortized_monthly_cny=amortized_eff,
            purchase_sunk_cny=sunk_eff,
            monthly_uses=q2(monthly_uses),
            cost_per_use_cny=cost_per_use,
            is_idle=is_idle,
            is_paid=is_paid,
            is_price_unknown=is_price_unknown,
            bundled_secondary=bundled_secondary,
            bundle_note=bundle_note,
            config_ratio=cfg_ratio,
        )
        billing_items.append(item)
        by_tool_id[tool.id] = item

    total_amortized = q2(monthly_recurring_total + hardware_amortized_total)

    category_breakdown: List[CategorySpendItem] = []
    for cat_key, data in cat_agg.items():
        amort = data["amortized"]
        share = float((amort / total_amortized * Decimal("100")).quantize(Decimal("0.1"))) if total_amortized > ZERO else 0.0
        category_breakdown.append(
            CategorySpendItem(
                category=cat_key,
                label=str(data["label"]),
                tool_count=int(data["tool_count"]),
                monthly_recurring_cny=data["monthly"],  # type: ignore[arg-type]
                annual_recurring_cny=data["annual"],  # type: ignore[arg-type]
                amortized_monthly_cny=amort,  # type: ignore[arg-type]
                purchase_sunk_cny=data["sunk"],  # type: ignore[arg-type]
                share_pct=share,
            )
        )
    category_breakdown.sort(key=lambda x: (-x.amortized_monthly_cny, -x.tool_count))

    total_hours_all = total_config_h + total_work_h
    overall_cfg_ratio = round(total_config_h / total_hours_all, 4) if total_hours_all > 0 else None

    return BillingSummary(
        items=billing_items,
        by_tool_id=by_tool_id,
        total_tool_count=len(tools),
        active_tool_count=active_count,
        active_paid_subscription_count=active_paid_sub_count,
        idle_tool_count=idle_count,
        cancelled_tool_count=cancelled_count,
        unknown_price_count=unknown_price_count,
        unconverted_currency_count=unconverted_count,
        monthly_recurring_cny=monthly_recurring_total,
        annual_recurring_cny=annual_recurring_total,
        one_time_sunk_total_cny=one_time_sunk_total,
        hardware_amortized_monthly_cny=hardware_amortized_total,
        total_amortized_monthly_cny=total_amortized,
        idle_monthly_recurring_cny=idle_monthly_total,
        idle_annual_recurring_cny=idle_annual_total,
        cancelled_annual_saved_cny=cancelled_annual_saved,
        category_breakdown=category_breakdown,
        native_currency_totals=native_totals,
        total_config_hours=round(total_config_h, 2),
        total_work_hours=round(total_work_h, 2),
        overall_config_ratio=overall_cfg_ratio,
    )
