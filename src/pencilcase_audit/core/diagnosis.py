"""毒舌诊断引擎、劝退处刑榜、隐藏成就与续费日历导出。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Set

from pencilcase_audit.config import (
    DEFAULT_EQUIVALENTS,
    ROAST_LEVEL_LABELS,
    THRESHOLDS,
    get_resources_dir,
)
from pencilcase_audit.core.billing import BillingSummary, ToolBillingItem, ZERO, compute_billing, q2
from pencilcase_audit.core.overlap import OverlapSummary, analyze_overlaps
from pencilcase_audit.core.scoring import AuditScoreResult, compute_audit_score
from pencilcase_audit.storage.models import (
    AppSettings,
    AuditHistoryItem,
    GitActivitySnapshot,
    RoastLevel,
    ScanSnapshot,
    ToolItem,
)

PRESCRIPTION_META: Dict[str, Dict[str, str]] = {
    "cancel_now": {"label": "立刻退订", "badge": "🔴 立刻退订", "color": "red", "priority": "1"},
    "merge": {"label": "合并替代", "badge": "🔵 合并替代", "color": "blue", "priority": "2"},
    "downgrade": {"label": "降档白嫖", "badge": "🟠 降档白嫖", "color": "amber", "priority": "3"},
    "resell": {"label": "考虑出二手", "badge": "⚪ 考虑出二手", "color": "slate", "priority": "4"},
    "observe": {"label": "观察一个月", "badge": "🟡 观察一个月", "color": "yellow", "priority": "5"},
    "keep": {"label": "留作主力", "badge": "🟢 留作主力", "color": "green", "priority": "6"},
}


def fmt_cny(amount: Optional[Decimal]) -> str:
    if amount is None:
        return "待补充"
    return f"¥{q2(amount):,.2f}"


class RoastEngine:
    """独立本地毒舌文案引擎：支持温柔 / 正常 / 地狱三档与报告内去重。"""

    def __init__(self, roast_level: RoastLevel = "normal") -> None:
        self.roast_level: RoastLevel = roast_level if roast_level in ROAST_LEVEL_LABELS else "normal"
        res_path = get_resources_dir() / "roasts.json"
        self._library: Dict[str, Any] = json.loads(res_path.read_text(encoding="utf-8"))
        self._usage_counts: Dict[str, int] = {}

    def _pick(self, candidates: Sequence[str], seed_text: str) -> str:
        if not candidates:
            return ""
        # 始终优先挑选本报告使用次数最少的模板，避免相邻条目撞文案
        min_count = min(self._usage_counts.get(c, 0) for c in candidates)
        pool = [c for c in candidates if self._usage_counts.get(c, 0) == min_count]
        digest = int(hashlib.md5(seed_text.encode("utf-8")).hexdigest()[:8], 16)
        chosen = pool[digest % len(pool)]
        self._usage_counts[chosen] = self._usage_counts.get(chosen, 0) + 1
        return chosen

    def rank_summary(self, tier_code: str, seed: str = "summary") -> str:
        by_rank = self._library.get("summary_by_rank", {}).get(tier_code, {})
        candidates = by_rank.get(self.roast_level) or by_rank.get("normal") or []
        return self._pick(candidates, f"{tier_code}:{seed}")

    def prescription_roast(self, action_code: str, context: Dict[str, Any]) -> str:
        group = self._library.get("prescriptions", {}).get(action_code, {})
        candidates = group.get(self.roast_level) or group.get("normal") or []
        tpl = self._pick(candidates, f"{action_code}:{context.get('name', '')}")
        try:
            return tpl.format(**context)
        except Exception:
            return tpl

    def config_ratio_roast(self, ratio: Optional[float]) -> str:
        if ratio is None:
            return "尚未记录配置与工作时间，可在台账中拖动滑块解锁“装修程度”诊断。"
        pct = round(ratio * 100)
        work_pct = 100 - pct
        if ratio >= 0.70:
            bucket = "extreme"
        elif ratio >= 0.45:
            bucket = "heavy"
        elif ratio >= 0.20:
            bucket = "balanced"
        else:
            bucket = "hardcore"
        group = self._library.get("config_ratio", {}).get(bucket, {})
        candidates = group.get(self.roast_level) or group.get("normal") or []
        tpl = self._pick(candidates, f"cfg:{bucket}:{pct}")
        return tpl.format(pct=pct, work_pct=work_pct)

    def overlap_roast(self, domain_key: str, names: Sequence[str], shared_tags: Sequence[str]) -> str:
        group = self._library.get("overlap", {}).get(domain_key) or self._library.get("overlap", {}).get("generic", {})
        tpl = group.get(self.roast_level) or group.get("normal") or ""
        return tpl.format(
            count=len(names),
            names="、".join(names),
            shared_tags="、".join(shared_tags) if shared_tags else "核心功能",
        )

    def git_activity_roast(
        self,
        git_snapshot: Optional[GitActivitySnapshot],
        dev_tool_count: int,
    ) -> str:
        group = self._library.get("git_activity", {})
        if not git_snapshot or not git_snapshot.git_available or git_snapshot.valid_repo_count <= 0:
            bucket = "no_git"
            ctx: Dict[str, Any] = {}
        else:
            commits = git_snapshot.total_commits
            window_days = git_snapshot.window_days
            norm_30 = commits * (30.0 / max(window_days, 1))
            if commits == 0:
                bucket = "no_commits"
            elif norm_30 < 10:
                bucket = "low_commits"
            elif norm_30 < 35:
                bucket = "moderate_commits"
            else:
                bucket = "high_commits"
            gear_per_commit = round(dev_tool_count / max(commits, 1), 1)
            ctx = {
                "window_days": window_days,
                "repo_count": git_snapshot.valid_repo_count,
                "commits": commits,
                "active_days": git_snapshot.active_days,
                "dev_tool_count": dev_tool_count,
                "gear_per_commit": f"{gear_per_gear:g}" if (gear_per_gear := gear_per_commit) else "1",
            }
        tpl = (group.get(bucket) or {}).get(self.roast_level) or ""
        try:
            return tpl.format(**ctx)
        except Exception:
            return tpl

    def savings_closing(self, annual_savings: Decimal, keyboard_price: Decimal = Decimal("699")) -> str:
        group = self._library.get("savings_closing", {})
        tpl = group.get(self.roast_level) or group.get("normal") or ""
        kb_cnt = int(annual_savings // keyboard_price) if keyboard_price > ZERO else 0
        return tpl.format(annual_savings=fmt_cny(annual_savings), keyboard_count=max(kb_cnt, 1))


@dataclass
class PrescriptionItem:
    tool_id: int
    name: str
    category: str
    billing_cycle: str
    status: str
    action: str  # cancel_now | downgrade | observe | merge | keep | resell
    action_label: str
    action_badge: str
    action_color: str
    monthly_cost_cny: Decimal
    annual_cost_cny: Decimal
    purchase_cost_cny: Decimal
    weekly_uses: float
    cost_per_use_cny: Optional[Decimal]
    annual_saveable_cny: Decimal
    reason: str
    roast: str
    is_hardware: bool = False


@dataclass
class AchievementItem:
    id: str
    title: str
    badge: str
    icon: str
    description: str
    roast: str
    unlocked: bool
    evidence: str = ""


@dataclass
class RenewalReminder:
    tool_id: int
    name: str
    next_renewal_date: str
    days_until: int
    monthly_cost_cny: Decimal
    annual_cost_cny: Decimal
    auto_renew: bool
    is_idle: bool
    warning_level: str  # "danger" | "warning" | "info"
    note: str


@dataclass
class EquivalentItem:
    key: str
    label: str
    emoji: str
    unit_price: float
    count: int


@dataclass
class AuditReport:
    archive_id: str
    generated_at: str
    roast_level: RoastLevel
    display_alias: str
    billing: BillingSummary
    overlap: OverlapSummary
    score: AuditScoreResult
    headline_diagnosis: str
    config_diagnosis: str
    git_diagnosis: str
    prescriptions: List[PrescriptionItem]
    annual_saveable_cny: Decimal
    monthly_saveable_cny: Decimal
    three_year_saveable_cny: Decimal
    equivalents: List[EquivalentItem]
    savings_closing_roast: str
    achievements: List[AchievementItem]
    upcoming_renewals: List[RenewalReminder]
    git_snapshot: Optional[GitActivitySnapshot]
    scan_snapshot: Optional[ScanSnapshot]


def compute_equivalents(
    annual_savings: Decimal,
    config_equivalents: Optional[List[Dict[str, Any]]] = None,
) -> List[EquivalentItem]:
    # ``[]`` is a valid user choice to hide equivalence hints.  Only a
    # missing configuration should fall back to the built-in list.
    items = DEFAULT_EQUIVALENTS if config_equivalents is None else config_equivalents
    result: List[EquivalentItem] = []
    for item in items:
        try:
            price = float(item.get("unit_price", 0))
            if price <= 0:
                continue
            count = int(float(annual_savings) // price)
            result.append(
                EquivalentItem(
                    key=str(item.get("key", "")),
                    label=str(item.get("label", "")),
                    emoji=str(item.get("emoji", "•")),
                    unit_price=price,
                    count=count,
                )
            )
        except (ValueError, TypeError):
            continue
    return result


def _diagnose_single_tool(
    bi: ToolBillingItem,
    overlap: OverlapSummary,
    roast_engine: RoastEngine,
) -> PrescriptionItem:
    t = bi.tool
    is_recurring = t.billing_cycle in ("monthly", "yearly") and not bi.bundled_secondary
    is_one_time = t.billing_cycle == "one_time"
    is_hardware = t.category == "hardware" or is_one_time
    peers = overlap.tool_overlap_peers.get(t.id, [])
    is_redundant = t.id in overlap.redundant_tool_ids

    action = "keep"
    reason = ""
    annual_saveable = ZERO

    if is_recurring and bi.monthly_recurring_cny > ZERO:
        if t.is_irreplaceable:
            action = "keep"
            reason = "已标记为不可替代核心工具，保留为主力。"
        elif (t.status == "idle" or t.weekly_uses <= 0 or (t.weekly_uses < THRESHOLDS["idle_weekly_uses"] and bi.monthly_recurring_cny >= Decimal("30"))) and not t.is_essential:
            action = "cancel_now"
            annual_saveable = bi.annual_recurring_cny
            reason = f"持续扣费（月均 {fmt_cny(bi.monthly_recurring_cny)}）但每周使用仅 {t.weekly_uses:g} 次，建议立即退订止损。"
        elif is_redundant and not t.is_essential:
            action = "merge"
            annual_saveable = bi.annual_recurring_cny
            reason = f"与 {'、'.join(peers) if peers else '现有主力工具'} 功能高度重叠，可合并替代。"
        elif (
            t.weekly_uses < THRESHOLDS["low_usage_weekly_uses"]
            or (bi.cost_per_use_cny is not None and bi.cost_per_use_cny >= Decimal(str(THRESHOLDS["high_cost_per_use_cny"])))
        ) and not t.is_essential:
            action = "downgrade"
            annual_saveable = q2(bi.annual_recurring_cny * Decimal("0.5"))
            reason = f"每周使用约 {t.weekly_uses:g} 次，单次成本 {fmt_cny(bi.cost_per_use_cny)}，可尝试降档或切回免费版。"
        elif t.weekly_uses < THRESHOLDS["high_usage_weekly_uses"] and not t.is_essential and t.auto_renew:
            action = "observe"
            reason = "当前使用频次中等且已开启自动续费，建议先关闭自动续费观察 30 天。"
        else:
            action = "keep"
            reason = f"每周高频使用 {t.weekly_uses:g} 次，单次成本 {fmt_cny(bi.cost_per_use_cny)}，投入产出健康。"
    elif is_one_time:
        # 一次性硬件/买断：绝不计入未来退订现金节省
        if (t.status == "idle" or t.weekly_uses < 1.0) and not t.is_essential and not t.is_irreplaceable and bi.purchase_sunk_cny >= Decimal("200"):
            action = "resell"
            annual_saveable = ZERO
            reason = f"一次性购入（{fmt_cny(bi.purchase_sunk_cny)}）且目前闲置低频，可考虑二手回血（沉没成本不计入退订节省）。"
        elif is_redundant and t.weekly_uses < 1.5 and not t.is_essential and bi.purchase_sunk_cny >= Decimal("200"):
            action = "resell"
            annual_saveable = ZERO
            reason = f"与 {'、'.join(peers) if peers else '现有主力硬件'} 存在物理或功能重叠，建议挂二手回血。"
        else:
            action = "keep"
            reason = "一次性买断且仍在服役，继续使用即可持续摊薄成本。"
    else:
        # 免费工具、未知金额或套餐附属项
        if bi.is_price_unknown:
            action = "observe"
            reason = "尚未填写实际支付金额，建议补充账单信息后再做退订决策。"
        elif bi.bundled_secondary:
            action = "keep"
            reason = bi.bundle_note or "属于已有套餐附带权益，无额外扣费。"
        elif bi.config_ratio is not None and bi.config_ratio >= 0.70 and (t.config_hours + t.work_hours) >= 3.0:
            action = "observe"
            reason = f"虽为免费工具，但配置耗时占比高达 {int(bi.config_ratio * 100)}%，小心隐性时间账单。"
        elif is_redundant and t.weekly_uses < 1.0:
            action = "observe"
            reason = f"免费但与 {'、'.join(peers) if peers else '同类工具'} 功能重叠，可酌情清理减少维护负担。"
        else:
            action = "keep"
            reason = "无现金账单负担且具备实用价值，安心留作主力。"

    meta = PRESCRIPTION_META[action]
    roast_ctx = {
        "name": t.name,
        "monthly_cost": fmt_cny(bi.monthly_recurring_cny),
        "annual_savings": fmt_cny(annual_saveable if annual_saveable > ZERO else bi.annual_recurring_cny),
        "weekly_uses": f"{t.weekly_uses:g}",
        "cost_per_use": fmt_cny(bi.cost_per_use_cny) if bi.cost_per_use_cny is not None else "∞（零使用）",
        "purchase_cost": fmt_cny(bi.purchase_sunk_cny),
        "overlap_peers": "、".join(peers) if peers else "其他主力工具",
    }
    roast = roast_engine.prescription_roast(action, roast_ctx)

    return PrescriptionItem(
        tool_id=t.id,
        name=t.name,
        category=t.category,
        billing_cycle=t.billing_cycle,
        status=t.status,
        action=action,
        action_label=meta["label"],
        action_badge=meta["badge"],
        action_color=meta["color"],
        monthly_cost_cny=bi.monthly_recurring_cny,
        annual_cost_cny=bi.annual_recurring_cny,
        purchase_cost_cny=bi.purchase_sunk_cny,
        weekly_uses=t.weekly_uses,
        cost_per_use_cny=bi.cost_per_use_cny,
        annual_saveable_cny=annual_saveable,
        reason=reason,
        roast=roast,
        is_hardware=is_hardware,
    )


def evaluate_achievements(
    billing: BillingSummary,
    scan_snapshot: Optional[ScanSnapshot],
    history: Optional[Sequence[AuditHistoryItem]] = None,
) -> List[AchievementItem]:
    """根据真实数据触发隐藏成就（绝不凭空触发）。"""
    res_path = get_resources_dir() / "achievements.json"
    defs = json.loads(res_path.read_text(encoding="utf-8")).get("achievements", [])
    active_items = [bi for bi in billing.items if bi.tool.status != "cancelled"]

    ai_count = sum(1 for bi in active_items if bi.tool.category in ("ai_llm", "ai_coding"))
    ledger_ide_count = sum(1 for bi in active_items if bi.tool.category == "ide")
    scanned_ide_count = scan_snapshot.counts_by_category.get("ide", 0) if scan_snapshot else 0
    ide_count = max(ledger_ide_count, scanned_ide_count)

    pkm_count = max(
        sum(1 for bi in active_items if bi.tool.category == "pkm"),
        scan_snapshot.counts_by_category.get("pkm", 0) if scan_snapshot else 0,
    )
    keyboard_count = sum(
        1
        for bi in active_items
        if "hardware_keyboard" in bi.tool.tags or "键盘" in bi.tool.name or "keyboard" in bi.tool.name.lower()
    )
    zero_use_paid = sum(
        1
        for bi in active_items
        if bi.monthly_recurring_cny > ZERO and bi.tool.weekly_uses <= 0
    )
    auto_renew_idle = sum(
        1
        for bi in active_items
        if bi.monthly_recurring_cny > ZERO and bi.tool.auto_renew and bi.is_idle
    )
    total_hours = billing.total_config_hours + billing.total_work_hours
    cfg_ratio = billing.overall_config_ratio or 0.0
    total_ext = scan_snapshot.total_extensions if scan_snapshot else 0

    history_drop = False
    if history and len(history) >= 2:
        try:
            # ``list_audit_history`` returns newest first, so the first entry
            # is the immediately preceding snapshot.  Using the oldest entry
            # can unlock the achievement because of an unrelated historical
            # spike.
            prev_m = Decimal(history[0].monthly_recurring_cny)
            if prev_m > billing.monthly_recurring_cny and (prev_m - billing.monthly_recurring_cny) >= Decimal("50"):
                history_drop = True
        except Exception:
            pass

    checks: Dict[str, tuple[bool, str]] = {
        "ai_un": (ai_count >= 4, f"当前登记 {ai_count} 款 AI 服务"),
        "ide_zoo": (ide_count >= 5, f"检测到/登记 {ide_count} 款编辑器"),
        "pkm_master": (pkm_count >= 3, f"拥有 {pkm_count} 款知识管理软件"),
        "config_is_work": (
            total_hours >= 2.0 and cfg_ratio > THRESHOLDS["config_extreme_ratio"],
            f"配置时间占比 {int(cfg_ratio * 100)}%（累计 {total_hours:g}h）",
        ),
        "keyboard_wholesaler": (keyboard_count >= 4, f"台账共 {keyboard_count} 把机械键盘"),
        "cyber_merit_box": (zero_use_paid >= 2, f"{zero_use_paid} 项持续付费订阅每周使用 0 次"),
        "auto_renew_philanthropist": (auto_renew_idle >= 3, f"{auto_renew_idle} 项闲置订阅开启自动续费"),
        "productivity_tycoon": (
            billing.monthly_recurring_cny >= Decimal(str(THRESHOLDS["rich_monthly_spend_cny"])),
            f"当前月均持续订阅 {fmt_cny(billing.monthly_recurring_cny)}",
        ),
        "reformed_minimalist": (
            billing.cancelled_annual_saved_cny >= Decimal("600") or history_drop,
            f"已退订止损年化 {fmt_cny(billing.cancelled_annual_saved_cny)}" if billing.cancelled_annual_saved_cny > ZERO else "较历史体检月费显著下降",
        ),
        "extension_hoarder": (total_ext >= 50, f"本机检测到 {total_ext} 个编辑器扩展"),
    }

    achievements: List[AchievementItem] = []
    for item in defs:
        aid = item["id"]
        unlocked, evidence = checks.get(aid, (False, ""))
        achievements.append(
            AchievementItem(
                id=aid,
                title=item["title"],
                badge=item["badge"],
                icon=item["icon"],
                description=item["description"],
                roast=item["roast"],
                unlocked=unlocked,
                evidence=evidence if unlocked else "",
            )
        )
    return achievements


def get_upcoming_renewals(
    billing: BillingSummary,
    within_days: int = 45,
    today: Optional[date] = None,
) -> List[RenewalReminder]:
    ref_day = today or date.today()
    reminders: List[RenewalReminder] = []
    for bi in billing.items:
        t = bi.tool
        if t.status == "cancelled" or not t.next_renewal_date or bi.monthly_recurring_cny <= ZERO:
            continue
        try:
            due = date.fromisoformat(t.next_renewal_date[:10])
        except ValueError:
            continue
        delta = (due - ref_day).days
        if delta < -7 or delta > within_days:
            continue
        if bi.is_idle and t.auto_renew:
            warn = "danger"
            note = "高危预警：长期闲置且开启自动续费，即将自动扣款！"
        elif delta <= 7 and t.auto_renew:
            warn = "warning"
            note = f"距离自动续费仅剩 {max(delta, 0)} 天，请确认是否继续保留。"
        else:
            warn = "info"
            note = "即将到期，建议结合使用频率决定是否续费。"

        reminders.append(
            RenewalReminder(
                tool_id=t.id,
                name=t.name,
                next_renewal_date=due.isoformat(),
                days_until=delta,
                monthly_cost_cny=bi.monthly_recurring_cny,
                annual_cost_cny=bi.annual_recurring_cny,
                auto_renew=t.auto_renew,
                is_idle=bi.is_idle,
                warning_level=warn,
                note=note,
            )
        )
    reminders.sort(key=lambda r: (r.days_until, -r.annual_cost_cny))
    return reminders


def generate_renewals_ics(reminders: Sequence[RenewalReminder]) -> str:
    """将即将续费的订阅导出为标准 iCalendar (.ics) 日历文件。"""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Pencilcase Audit//Subscription Renewal Reminders//CN",
        "CALSCALE:GREGORIAN",
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for r in reminders:
        dt_str = r.next_renewal_date.replace("-", "")
        uid = f"pa-renew-{r.tool_id}-{dt_str}@pencilcase-audit.local"
        summary = f"[文具续费提醒] {r.name} ({fmt_cny(r.monthly_cost_cny)}/月)"
        desc = f"{r.note} 年化成本 {fmt_cny(r.annual_cost_cny)}。"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{dt_str}",
                f"DTEND;VALUE=DATE:{dt_str}",
                f"SUMMARY:{summary}",
                f"DESCRIPTION:{desc}",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def make_archive_id(now: Optional[datetime] = None, seed_count: int = 1) -> str:
    dt = now or datetime.now()
    seq = (dt.timetuple().tm_yday * 1000 + dt.hour * 37 + dt.minute * 7 + seed_count) % 999999
    return f"PA-{dt.year}-{seq:06d}"


def build_audit_report(
    tools: Sequence[ToolItem],
    settings: Optional[AppSettings] = None,
    git_snapshot: Optional[GitActivitySnapshot] = None,
    scan_snapshot: Optional[ScanSnapshot] = None,
    history: Optional[Sequence[AuditHistoryItem]] = None,
    roast_level_override: Optional[RoastLevel] = None,
) -> AuditReport:
    """编排完整体检报告：计费 -> 重叠 -> 评分 -> 处刑榜 -> 毒舌文案 -> 成就 -> 续费提醒。"""
    cfg = settings or AppSettings()
    roast_level: RoastLevel = roast_level_override or cfg.roast_level
    roast_engine = RoastEngine(roast_level)

    billing = compute_billing(
        tools=tools,
        exchange_rates=cfg.exchange_rates,
        custom_categories=cfg.custom_categories,
    )
    overlap = analyze_overlaps(billing)
    for cluster in overlap.clusters:
        cluster.roast = roast_engine.overlap_roast(
            cluster.domain_key,
            [m.name for m in cluster.members],
            cluster.shared_tags,
        )

    score = compute_audit_score(
        billing=billing,
        overlap=overlap,
        git_snapshot=git_snapshot,
        scan_snapshot=scan_snapshot,
    )

    prescriptions: List[PrescriptionItem] = []
    for bi in billing.items:
        if bi.tool.status == "cancelled":
            continue
        prescriptions.append(_diagnose_single_tool(bi, overlap, roast_engine))

    # 处刑榜排序：优先显示立刻退订、合并替代、降档白嫖、出二手、观察、主力；同级按可节省/月费降序
    prescriptions.sort(
        key=lambda p: (
            int(PRESCRIPTION_META[p.action]["priority"]),
            -p.annual_saveable_cny,
            -p.monthly_cost_cny,
            -p.purchase_cost_cny,
            p.tool_id,
        )
    )

    annual_saveable = q2(sum((p.annual_saveable_cny for p in prescriptions), ZERO))
    monthly_saveable = q2(annual_saveable / Decimal("12"))
    three_year_saveable = q2(annual_saveable * Decimal("3"))

    equivalents = compute_equivalents(annual_saveable, cfg.equivalents)
    kb_price = Decimal("699")
    for eq in equivalents:
        if eq.key == "keyboard" and eq.unit_price > 0:
            kb_price = Decimal(str(eq.unit_price))
            break

    dev_tool_count = sum(
        1
        for bi in billing.items
        if bi.tool.status != "cancelled"
        and bi.tool.category in ("ai_llm", "ai_coding", "ide", "dev_infra", "terminal")
    )
    if scan_snapshot:
        dev_tool_count = max(
            dev_tool_count,
            scan_snapshot.counts_by_category.get("ide", 0)
            + scan_snapshot.counts_by_category.get("ai_coding", 0),
        )

    headline = (
        roast_engine.rank_summary(score.rank.code, f"{score.index_score}-{len(tools)}")
        if score.has_enough_data
        else "档案袋目前空空如也。请先扫描本机文具或登记几项订阅，主治医师随时准备开方。"
    )
    config_diag = roast_engine.config_ratio_roast(billing.overall_config_ratio)
    git_diag = roast_engine.git_activity_roast(git_snapshot, max(dev_tool_count, 1))
    savings_closing = roast_engine.savings_closing(annual_saveable, kb_price)

    achievements = evaluate_achievements(billing, scan_snapshot, history)
    upcoming_renewals = get_upcoming_renewals(billing)
    now = datetime.now().astimezone()

    return AuditReport(
        archive_id=make_archive_id(now, len(tools)),
        generated_at=now.isoformat(timespec="seconds"),
        roast_level=roast_level,
        display_alias=cfg.display_alias or "匿名装备爱好者",
        billing=billing,
        overlap=overlap,
        score=score,
        headline_diagnosis=headline,
        config_diagnosis=config_diag,
        git_diagnosis=git_diag,
        prescriptions=prescriptions,
        annual_saveable_cny=annual_saveable,
        monthly_saveable_cny=monthly_saveable,
        three_year_saveable_cny=three_year_saveable,
        equivalents=equivalents,
        savings_closing_roast=savings_closing,
        achievements=achievements,
        upcoming_renewals=upcoming_renewals,
        git_snapshot=git_snapshot,
        scan_snapshot=scan_snapshot,
    )
