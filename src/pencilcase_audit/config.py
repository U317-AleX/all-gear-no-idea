"""集中管理配置、评分权重、阈值、汇率、段位与数据存储路径。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Tuple


APP_TITLE = "差生文具检测仪"
APP_SUBTITLE = "PENCILCASE AUDIT CENTER"
APP_TAGLINE = "工欲善其事，必先利其器。但你已经利器三个月了，什么时候开始干活？"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

# 评分维度权重（总和为 1.00，方便集中调整）
SCORING_WEIGHTS: Dict[str, float] = {
    "idle": 0.30,                # 工具闲置程度
    "config_imbalance": 0.25,    # 配置与实际使用时间失衡
    "overlap": 0.20,             # 功能重叠程度
    "cost_per_use": 0.15,        # 单次使用成本
    "activity_imbalance": 0.10,  # 装备投入与实际活跃度失衡
}

DIMENSION_LABELS: Dict[str, str] = {
    "idle": "工具闲置程度",
    "config_imbalance": "配置与工作时间失衡",
    "overlap": "功能重叠程度",
    "cost_per_use": "单次使用成本",
    "activity_imbalance": "装备投入与活跃度失衡",
}

# 核心计算阈值
THRESHOLDS: Dict[str, float] = {
    "idle_weekly_uses": 0.5,           # 每周使用低于 0.5 次（约两周不到一次）视为高度闲置
    "low_usage_weekly_uses": 2.0,      # 每周使用低于 2 次视为低频
    "high_usage_weekly_uses": 5.0,     # 每周使用 >= 5 次视为主力高频
    "config_heavy_ratio": 0.60,        # 配置时间占比 >= 60% 视为重度装修
    "config_extreme_ratio": 0.80,      # 配置时间占比 >= 80% 触发“配置即生产力”
    "high_cost_per_use_cny": 25.0,     # 单次使用成本 >= ¥25 视为偏高
    "extreme_cost_per_use_cny": 80.0,  # 单次使用成本 >= ¥80 视为极其奢侈
    "overlap_partial_jaccard": 0.35,   # Jaccard >= 0.35 判定部分重叠
    "overlap_high_jaccard": 0.65,      # Jaccard >= 0.65 判定高度重叠
    "essential_score_dampening": 0.45, # 工作必需品惩罚折减系数
    "free_tool_score_dampening": 0.25, # 免费工具在闲置维度的折减系数
    "rich_monthly_spend_cny": 500.0,   # “生产力首富”成就月均阈值
    "upcoming_renewal_days": 30,       # 未来 30 天内续费提醒窗口
}

# 默认支持币种与对人民币（CNY）参考汇率（用户可在设置中修改）
DEFAULT_EXCHANGE_RATES: Dict[str, str] = {
    "CNY": "1.00",
    "USD": "7.25",
    "EUR": "7.85",
    "GBP": "9.15",
    "HKD": "0.93",
    "JPY": "0.048",
}

CURRENCY_SYMBOLS: Dict[str, str] = {
    "CNY": "¥",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "HKD": "HK$",
    "JPY": "JP¥",
}

# 分类定义
DEFAULT_CATEGORIES: Dict[str, Dict[str, str]] = {
    "ai_llm": {"label": "AI 大模型订阅", "short": "AI 对话", "icon": "AI"},
    "ai_coding": {"label": "AI 编程工具", "short": "AI 编程", "icon": "CODE"},
    "ide": {"label": "编辑器与 IDE", "short": "编辑器", "icon": "IDE"},
    "pkm": {"label": "知识管理与效率", "short": "知识效率", "icon": "PKM"},
    "dev_infra": {"label": "开发基础设施", "short": "基础设施", "icon": "INFRA"},
    "terminal": {"label": "终端与命令行", "short": "终端工具", "icon": "CLI"},
    "hardware": {"label": "数码硬件与外设", "short": "硬件外设", "icon": "HW"},
    "other": {"label": "其他自定义工具", "short": "其他", "icon": "ETC"},
}

BILLING_CYCLE_LABELS: Dict[str, str] = {
    "monthly": "月付",
    "yearly": "年付",
    "one_time": "一次性买断",
    "free": "免费",
}

STATUS_LABELS: Dict[str, str] = {
    "active": "使用中",
    "idle": "闲置吃灰",
    "cancelled": "已退订",
}

ROAST_LEVEL_LABELS: Dict[str, str] = {
    "gentle": "温柔模式",
    "normal": "正常模式",
    "hell": "地狱模式",
}


@dataclass(frozen=True)
class RankTier:
    min_score: int
    max_score: int
    title: str
    code: str
    stamp_text: str
    tagline: str


RANK_TIERS: Tuple[RankTier, ...] = (
    RankTier(
        min_score=0,
        max_score=19,
        title="赛博苦行僧",
        code="TIER-01",
        stamp_text="临床健康",
        tagline="一台电脑，一个终端，已经足够改变世界。",
    ),
    RankTier(
        min_score=20,
        max_score=39,
        title="理性工具人",
        code="TIER-02",
        stamp_text="理性消费",
        tagline="您的工具基本上都在为您工作。",
    ),
    RankTier(
        min_score=40,
        max_score=59,
        title="轻度装备党",
        code="TIER-03",
        stamp_text="轻度囤积",
        tagline="偶尔会把购买生产力误认为获得生产力。",
    ),
    RankTier(
        min_score=60,
        max_score=74,
        title="赛博收藏家",
        code="TIER-04",
        stamp_text="中度过剩",
        tagline="您的工具链比项目生命周期更加完整。",
    ),
    RankTier(
        min_score=75,
        max_score=89,
        title="配置大宗师",
        code="TIER-05",
        stamp_text="重度折腾",
        tagline="您已经拥有了开发一切软件的环境，除了软件本身。",
    ),
    RankTier(
        min_score=90,
        max_score=100,
        title="差生文具大满贯",
        code="TIER-06",
        stamp_text="高危账单",
        tagline="建议立即停止购买生产力，并尝试生产一次。",
    ),
)

# 省钱趣味等价物参考单价（CNY），可在设置里自定义
DEFAULT_EQUIVALENTS: List[Dict[str, object]] = [
    {"key": "hotpot", "label": "顿火锅", "emoji": "🍲", "unit_price": 120.0},
    {"key": "milktea", "label": "杯奶茶", "emoji": "🧋", "unit_price": 18.0},
    {"key": "aaa_game", "label": "款 3A 游戏", "emoji": "🎮", "unit_price": 298.0},
    {"key": "tech_book", "label": "本技术书籍", "emoji": "📚", "unit_price": 68.0},
    {"key": "coffee", "label": "杯精品咖啡", "emoji": "☕", "unit_price": 32.0},
    {"key": "keyboard", "label": "把机械键盘", "emoji": "⌨️", "unit_price": 699.0},
]

# 每月周数精确常量 (52 / 12)
WEEKS_PER_MONTH = Decimal("52") / Decimal("12")
MONTHS_PER_YEAR = Decimal("12")


def get_rank_tier(score: int) -> RankTier:
    clamped = max(0, min(100, int(round(score))))
    for tier in RANK_TIERS:
        if tier.min_score <= clamped <= tier.max_score:
            return tier
    return RANK_TIERS[-1]


def get_data_dir() -> Path:
    """获取本地用户数据目录，默认 ~/.pencilcase-audit；若不可写则安全降级至 ./data/local。"""
    custom_dir = os.environ.get("PENCILCASE_AUDIT_DATA_DIR")
    if custom_dir:
        path = Path(custom_dir).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    preferred = Path.home() / ".pencilcase-audit"
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred
    except OSError:
        fallback = Path.cwd() / "data" / "local"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def get_db_path(demo: bool = False) -> Path:
    """获取 SQLite 数据库路径。支持通过环境变量覆盖以便测试隔离。"""
    if demo:
        demo_env = os.environ.get("PENCILCASE_AUDIT_DEMO_DB")
        if demo_env:
            p = Path(demo_env).expanduser().resolve()
            p.parent.mkdir(parents=True, exist_ok=True)
            return p
        return get_data_dir() / "demo_audit.sqlite3"

    custom_db = os.environ.get("PENCILCASE_AUDIT_DB")
    if custom_db:
        p = Path(custom_db).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return get_data_dir() / "audit.sqlite3"


def get_resources_dir() -> Path:
    return Path(__file__).resolve().parent / "resources"
