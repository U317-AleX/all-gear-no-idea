"""数据模型与输入校验（Pydantic v2）。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator

from pencilcase_audit.config import (
    DEFAULT_EQUIVALENTS,
    DEFAULT_EXCHANGE_RATES,
)

BillingCycle = Literal["monthly", "yearly", "one_time", "free"]
ToolStatus = Literal["active", "idle", "cancelled"]
RoastLevel = Literal["gentle", "normal", "hell"]


def _parse_optional_amount(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        value = stripped
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("金额必须是有效数字或留空") from exc
    if not dec.is_finite():
        raise ValueError("金额不能为无穷大或 NaN")
    if dec > Decimal("999999999.99"):
        raise ValueError("单笔金额过大")
    if dec < Decimal("0"):
        raise ValueError("金额不能为负数")
    try:
        return format(dec.quantize(Decimal("0.01")), "f")
    except InvalidOperation as exc:
        # Keep malformed or unrepresentably large amounts as a normal
        # validation error instead of leaking Decimal.InvalidOperation as a
        # 500 response from the API.
        raise ValueError("金额超出支持范围") from exc


def _normalize_tags(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [part.strip() for part in value.replace("，", ",").split(",")]
    elif isinstance(value, list):
        raw = [str(part).strip() for part in value]
    else:
        raise ValueError("功能标签格式无效")
    seen = set()
    cleaned: List[str] = []
    for item in raw:
        norm = item.lower()
        if len(norm) > 60 or len(cleaned) >= 32:
            raise ValueError("最多 32 个标签，每个最多 60 字")
        if norm and norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    return cleaned


class ToolBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    category: str = Field(default="other", min_length=1, max_length=50)
    billing_cycle: BillingCycle = Field(default="monthly")
    amount: Optional[str] = Field(default=None, description="实际支付金额，未知可留空")
    currency: str = Field(default="CNY", min_length=3, max_length=6)
    weekly_uses: float = Field(default=0.0, ge=0.0, le=500.0)
    config_hours: float = Field(default=0.0, ge=0.0, le=10000.0)
    work_hours: float = Field(default=0.0, ge=0.0, le=10000.0)
    tags: List[str] = Field(default_factory=list)
    status: ToolStatus = Field(default="active")
    notes: str = Field(default="", max_length=1000)
    purchase_date: Optional[str] = Field(default=None, max_length=20)
    next_renewal_date: Optional[str] = Field(default=None, max_length=20)
    auto_renew: bool = Field(default=False)
    expected_lifespan_months: int = Field(default=36, ge=1, le=240)
    is_essential: bool = Field(default=False)
    is_irreplaceable: bool = Field(default=False)
    bundle_group: str = Field(default="", max_length=80)
    source: str = Field(default="manual", max_length=30)

    @field_validator("name", mode="before")
    @classmethod
    def clean_name(cls, v: Any) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("工具名称不能为空")
        return s

    @field_validator("category", mode="before")
    @classmethod
    def clean_category(cls, v: Any) -> str:
        s = str(v or "other").strip()
        return s or "other"

    @field_validator("currency", mode="before")
    @classmethod
    def clean_currency(cls, v: Any) -> str:
        s = str(v or "CNY").strip().upper()
        return s or "CNY"

    @field_validator("amount", mode="before")
    @classmethod
    def validate_amount(cls, v: Any) -> Optional[str]:
        return _parse_optional_amount(v)

    @field_validator("tags", mode="before")
    @classmethod
    def validate_tags(cls, v: Any) -> List[str]:
        return _normalize_tags(v)

    @field_validator("purchase_date", "next_renewal_date", mode="before")
    @classmethod
    def clean_optional_date(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip()
        return s or None

    @field_validator("bundle_group", "notes", mode="before")
    @classmethod
    def clean_text_field(cls, v: Any) -> str:
        return str(v or "").strip()

    @model_validator(mode="after")
    def normalize_free_cycle(self) -> "ToolBase":
        if self.billing_cycle == "free":
            self.amount = "0.00"
            self.auto_renew = False
        return self


class ToolCreate(ToolBase):
    pass


class ToolItem(ToolBase):
    id: int
    created_at: str
    updated_at: str

    def amount_decimal(self) -> Optional[Decimal]:
        if self.billing_cycle == "free":
            return Decimal("0.00")
        if self.amount is None or self.amount == "":
            return None
        return Decimal(self.amount)


class GitActivitySnapshot(BaseModel):
    analyzed_at: str
    window_days: int = 30
    git_available: bool = True
    repo_count: int = 0
    valid_repo_count: int = 0
    total_commits: int = 0
    active_days: int = 0
    avg_commits_per_day: float = 0.0
    longest_streak_days: int = 0
    last_commit_at: Optional[str] = None
    note: str = "Git 提交次数仅作为趣味性活跃指标，无法全面衡量真实工作产出。"


class AuditHistoryItem(BaseModel):
    id: int
    archive_id: str
    created_at: str
    index_score: int
    rank_title: str
    monthly_recurring_cny: str
    annual_recurring_cny: str
    annual_saveable_cny: str
    tool_count: int
    active_paid_count: int
    idle_count: int
    roast_level: RoastLevel = "normal"


class AppSettings(BaseModel):
    roast_level: RoastLevel = "normal"
    display_alias: str = Field(default="匿名装备爱好者", max_length=40)
    exchange_rates: Dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_EXCHANGE_RATES))
    equivalents: List[Dict[str, Any]] = Field(
        default_factory=lambda: [dict(item) for item in DEFAULT_EQUIVALENTS]
    )
    custom_categories: Dict[str, Dict[str, str]] = Field(default_factory=dict)

    @field_validator("exchange_rates")
    @classmethod
    def validate_rates(cls, rates: Dict[str, str]) -> Dict[str, str]:
        for code, raw in rates.items():
            try:
                rate = Decimal(raw)
            except InvalidOperation as exc:
                raise ValueError("请填写有效汇率") from exc
            if not rate.is_finite() or not Decimal("0.000001") <= rate <= Decimal("100000"):
                raise ValueError("汇率超出范围")
        return {**DEFAULT_EXCHANGE_RATES, **rates, "CNY": "1.00"}

    @field_validator("equivalents")
    @classmethod
    def validate_equivalents(cls, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for item in items:
            price = item.get("unit_price")
            if not isinstance(price, (int, float)) or not 1 <= price <= 10**9:
                raise ValueError("等价物单价需在 1 到 10 亿之间")
        return items
