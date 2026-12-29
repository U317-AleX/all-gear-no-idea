"""功能重叠度检测模块（规则 + 标签 Jaccard + 物理并发检测 + 套餐去重）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Set, Tuple

from pencilcase_audit.config import THRESHOLDS
from pencilcase_audit.core.billing import BillingSummary, ToolBillingItem
from pencilcase_audit.storage.models import ToolItem


@dataclass
class OverlapMember:
    tool_id: int
    name: str
    weekly_uses: float
    monthly_cost_cny: Decimal
    is_essential: bool
    is_irreplaceable: bool
    keep_rank: int
    keep_reason: str


@dataclass
class OverlapCluster:
    cluster_id: str
    domain_key: str
    title: str
    severity: str  # "high" | "partial"
    similarity: float
    shared_tags: List[str]
    members: List[OverlapMember]
    recommended_keep_ids: List[int]
    redundant_ids: List[int]
    summary: str
    roast: str = ""


@dataclass
class OverlapSummary:
    clusters: List[OverlapCluster] = field(default_factory=list)
    redundant_tool_ids: Set[int] = field(default_factory=set)
    tool_overlap_peers: Dict[int, List[str]] = field(default_factory=dict)
    high_overlap_count: int = 0
    partial_overlap_count: int = 0


# 预定义领域聚类规则（覆盖 AI 大模型、AI 编程、IDE、PKM、键盘与鼠标物理并发）
DOMAIN_RULES: List[Dict[str, object]] = [
    {
        "key": "ai_llm",
        "title": "通用 AI 对话与大模型订阅",
        "categories": {"ai_llm"},
        "tags": {"ai_chat", "general_llm"},
        "name_keywords": ("chatgpt", "claude pro", "claude max", "gemini", "perplexity", "grok"),
        "high_threshold": 3,
        "keep_limit": 1,
    },
    {
        "key": "ai_coding",
        "title": "AI 编程与代码补全助手",
        "categories": {"ai_coding"},
        "tags": {"ai_coding", "code_completion", "ai_agent"},
        "name_keywords": ("cursor", "copilot", "windsurf", "claude code", "codex", "antigravity"),
        "high_threshold": 3,
        "keep_limit": 1,
    },
    {
        "key": "ide",
        "title": "代码编辑器与 IDE",
        "categories": {"ide"},
        "tags": {"code_editor", "ide"},
        "name_keywords": ("vs code", "vscode", "jetbrains", "pycharm", "intellij", "neovim", "sublime", "visual studio"),
        "high_threshold": 3,
        "keep_limit": 2,
    },
    {
        "key": "pkm",
        "title": "知识管理与笔记系统",
        "categories": {"pkm"},
        "tags": {"pkm", "notes", "wiki", "knowledge_graph"},
        "name_keywords": ("notion", "obsidian", "logseq", "typora", "joplin"),
        "high_threshold": 3,
        "keep_limit": 1,
    },
    {
        "key": "hardware_keyboard",
        "title": "机械键盘（物理并发瓶颈）",
        "categories": set(),
        "tags": {"hardware_keyboard"},
        "name_keywords": ("键盘", "keyboard", "hhkb", "静电容"),
        "high_threshold": 3,
        "keep_limit": 1,
    },
    {
        "key": "hardware_mouse",
        "title": "鼠标外设（右手并发瓶颈）",
        "categories": set(),
        "tags": {"hardware_mouse"},
        "name_keywords": ("鼠标", "mouse", "trackpad"),
        "high_threshold": 3,
        "keep_limit": 1,
    },
]


def _jaccard(tags_a: Set[str], tags_b: Set[str]) -> float:
    if not tags_a or not tags_b:
        return 0.0
    union = tags_a | tags_b
    if not union:
        return 0.0
    return len(tags_a & tags_b) / len(union)


def _same_bundle(a: ToolItem, b: ToolItem) -> bool:
    ga = a.bundle_group.strip().lower()
    gb = b.bundle_group.strip().lower()
    return bool(ga) and ga == gb


def _matches_domain(tool: ToolItem, rule: Dict[str, object]) -> bool:
    if tool.category in rule["categories"]:  # type: ignore[operator]
        return True
    tag_set = set(tool.tags)
    if tag_set & rule["tags"]:  # type: ignore[operator]
        # 防止 AI 编辑器（同时有 code_editor 标签）仅被误归入纯 IDE 且导致无意义重复，仍允许它留在 ai_coding
        if rule["key"] == "ide" and tool.category == "ai_coding":
            return False
        if rule["key"] == "pkm" and tool.category == "hardware":
            return False
        return True
    lower_name = tool.name.lower()
    for kw in rule["name_keywords"]:  # type: ignore[attr-defined]
        if kw in lower_name:
            if rule["key"] == "ide" and tool.category == "ai_coding":
                return False
            return True
    return False


def _rank_cluster_members(
    items: Sequence[ToolBillingItem],
    keep_limit: int,
) -> Tuple[List[OverlapMember], List[int], List[int]]:
    """对同组重叠工具按保留优先级排序，并给出明确原因。"""

    def priority_key(bi: ToolBillingItem) -> tuple:
        t = bi.tool
        # 不可替代 > 工作必需 > 活跃高频 > 低月费 > 免费/性价比高
        cpu = float(bi.cost_per_use_cny) if bi.cost_per_use_cny is not None else 99999.0
        return (
            0 if t.is_irreplaceable else 1,
            0 if t.is_essential else 1,
            0 if t.status == "active" else 1,
            -t.weekly_uses,
            cpu,
            float(bi.monthly_recurring_cny),
            t.id,
        )

    ordered = sorted(items, key=priority_key)
    members: List[OverlapMember] = []
    keep_ids: List[int] = []
    redundant_ids: List[int] = []

    for idx, bi in enumerate(ordered, start=1):
        t = bi.tool
        must_keep = t.is_irreplaceable or t.is_essential or idx <= keep_limit
        if must_keep:
            keep_ids.append(t.id)
            reasons: List[str] = []
            if t.is_irreplaceable:
                reasons.append("已标记为不可替代")
            if t.is_essential:
                reasons.append("属于工作必需品")
            if t.weekly_uses >= THRESHOLDS["high_usage_weekly_uses"]:
                reasons.append(f"高频主力（每周 {t.weekly_uses:g} 次）")
            elif idx == 1:
                reasons.append(f"同组使用率最高（每周 {t.weekly_uses:g} 次）")
            else:
                reasons.append("综合性价比与使用频次优先")
            reason_text = "；".join(reasons)
        else:
            redundant_ids.append(t.id)
            if t.weekly_uses <= 0:
                reason_text = "同组功能重叠且当前每周使用 0 次，建议优先精简"
            elif bi.monthly_recurring_cny > Decimal("0"):
                reason_text = f"与主力功能重叠且使用偏低（每周 {t.weekly_uses:g} 次），持续付费性价比低"
            else:
                reason_text = f"与主力存在同类重叠（每周 {t.weekly_uses:g} 次），可按需收拢"

        members.append(
            OverlapMember(
                tool_id=t.id,
                name=t.name,
                weekly_uses=t.weekly_uses,
                monthly_cost_cny=bi.monthly_recurring_cny,
                is_essential=t.is_essential,
                is_irreplaceable=t.is_irreplaceable,
                keep_rank=idx,
                keep_reason=reason_text,
            )
        )
    return members, keep_ids, redundant_ids


def analyze_overlaps(billing: BillingSummary) -> OverlapSummary:
    """分析非退订工具的功能重叠，返回重叠组与冗余集合。"""
    active_items = [bi for bi in billing.items if bi.tool.status != "cancelled"]
    clusters: List[OverlapCluster] = []
    redundant_ids: Set[int] = set()
    tool_peers: Dict[int, List[str]] = {}
    covered_pairs: Set[Tuple[int, int]] = set()

    # 1. 领域与物理并发规则聚类
    for rule in DOMAIN_RULES:
        matched = [bi for bi in active_items if _matches_domain(bi.tool, rule)]
        # 剔除仅因同一套餐组导致的内部成对（保留每个套餐组内最多一个代表用于判断是否真有外部重叠）
        if len(matched) < 2:
            continue

        # 检查是否所有匹配项都来自同一个 bundle_group
        non_empty_bundles = {bi.tool.bundle_group.strip().lower() for bi in matched if bi.tool.bundle_group.strip()}
        if len(non_empty_bundles) == 1 and all(bi.tool.bundle_group.strip() for bi in matched):
            continue

        # 若全部工具都被用户标记为不可替代，仍可降级忽略惩罚
        effective_candidates = [bi for bi in matched if not bi.tool.is_irreplaceable]
        if len(effective_candidates) < 2 and all(bi.tool.is_irreplaceable for bi in matched):
            continue

        members, keep_ids, red_ids = _rank_cluster_members(matched, int(rule["keep_limit"]))

        # 判断严重程度：数量达到阈值或存在多个持续付费重叠项 -> high
        paid_members = [bi for bi in matched if bi.monthly_recurring_cny > Decimal("0")]
        idle_or_low = [bi for bi in matched if bi.tool.weekly_uses < THRESHOLDS["low_usage_weekly_uses"]]
        if (
            len(matched) >= int(rule["high_threshold"])
            or len(paid_members) >= 2
            or (rule["key"] == "hardware_keyboard" and len(matched) >= 2)
        ):
            severity = "high"
            sim = 0.85 if len(matched) >= 3 else 0.72
        else:
            severity = "partial"
            sim = 0.55

        # 收集共享标签
        tag_counts: Dict[str, int] = {}
        for bi in matched:
            for tag in bi.tool.tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        shared_tags = [tag for tag, cnt in sorted(tag_counts.items(), key=lambda kv: -kv[1]) if cnt >= 2][:5]

        # 标记已覆盖工具对
        for i in range(len(matched)):
            for j in range(i + 1, len(matched)):
                a, b = sorted((matched[i].tool.id, matched[j].tool.id))
                covered_pairs.add((a, b))

        keep_names = [m.name for m in members if m.tool_id in keep_ids]
        for rid in red_ids:
            redundant_ids.add(rid)
            tool_peers.setdefault(rid, [])
            for kn in keep_names:
                if kn not in tool_peers[rid]:
                    tool_peers[rid].append(kn)

        summary = (
            f"检测到 {len(matched)} 项「{rule['title']}」功能重叠"
            + (f"（含 {len(paid_members)} 项持续付费，{len(idle_or_low)} 项低频/闲置）" if paid_members else "")
            + f"，建议优先保留：{'、'.join(keep_names)}。"
        )
        clusters.append(
            OverlapCluster(
                cluster_id=f"domain-{rule['key']}",
                domain_key=str(rule["key"]),
                title=str(rule["title"]),
                severity=severity,
                similarity=sim,
                shared_tags=shared_tags,
                members=members,
                recommended_keep_ids=keep_ids,
                redundant_ids=red_ids,
                summary=summary,
            )
        )

    # 2. 基于用户自定义/通用标签的 Jaccard 相似度兜底检测（捕捉自定义工具重叠）
    n = len(active_items)
    pair_idx = 0
    for i in range(n):
        for j in range(i + 1, n):
            bi_a, bi_b = active_items[i], active_items[j]
            pair_key = tuple(sorted((bi_a.tool.id, bi_b.tool.id)))
            if pair_key in covered_pairs:
                continue
            if _same_bundle(bi_a.tool, bi_b.tool):
                continue
            if bi_a.tool.is_irreplaceable and bi_b.tool.is_irreplaceable:
                continue

            tags_a, tags_b = set(bi_a.tool.tags), set(bi_b.tool.tags)
            sim = _jaccard(tags_a, tags_b)
            if sim < THRESHOLDS["overlap_partial_jaccard"]:
                continue

            pair_idx += 1
            severity = "high" if sim >= THRESHOLDS["overlap_high_jaccard"] else "partial"
            shared = sorted(tags_a & tags_b)
            members, keep_ids, red_ids = _rank_cluster_members([bi_a, bi_b], keep_limit=1)
            keep_names = [m.name for m in members if m.tool_id in keep_ids]

            for rid in red_ids:
                redundant_ids.add(rid)
                tool_peers.setdefault(rid, [])
                for kn in keep_names:
                    if kn not in tool_peers[rid]:
                        tool_peers[rid].append(kn)

            clusters.append(
                OverlapCluster(
                    cluster_id=f"tag-pair-{pair_idx}",
                    domain_key="generic",
                    title=f"标签重叠：{bi_a.tool.name} × {bi_b.tool.name}",
                    severity=severity,
                    similarity=round(sim, 2),
                    shared_tags=shared,
                    members=members,
                    recommended_keep_ids=keep_ids,
                    redundant_ids=red_ids,
                    summary=(
                        f"功能标签相似度 {int(sim * 100)}%（共同标签：{'、'.join(shared)}），"
                        f"建议优先保留：{'、'.join(keep_names)}。"
                    ),
                )
            )

    high_cnt = sum(1 for c in clusters if c.severity == "high")
    partial_cnt = sum(1 for c in clusters if c.severity == "partial")
    return OverlapSummary(
        clusters=clusters,
        redundant_tool_ids=redundant_ids,
        tool_overlap_peers=tool_peers,
        high_overlap_count=high_cnt,
        partial_overlap_count=partial_cnt,
    )
