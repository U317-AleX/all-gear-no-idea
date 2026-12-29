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
    if dec < Decimal("0"):
        raise ValueError("金额不能为负数")
    try:
        return format(dec.quantize(Decimal("0.01")), "f")
    except InvalidOperation as exc:
        # Keep malformed or unrepresentably large amounts as a normal
        # validation error instead of leaking Decimal.InvalidOperation as a
        # 500 response from the API.
        raise ValueError("閲戦瓒呭嚭鏀寔鑼冨洿") from exc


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


class ToolUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    category: Optional[str] = Field(default=None, min_length=1, max_length=50)
    billing_cycle: Optional[BillingCycle] = None
    amount: Optional[str] = None
    currency: Optional[str] = Field(default=None, min_length=3, max_length=6)
    weekly_uses: Optional[float] = Field(default=None, ge=0.0, le=500.0)
    config_hours: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    work_hours: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    tags: Optional[List[str]] = None
    status: Optional[ToolStatus] = None
    notes: Optional[str] = Field(default=None, max_length=1000)
    purchase_date: Optional[str] = Field(default=None, max_length=20)
    next_renewal_date: Optional[str] = Field(default=None, max_length=20)
    auto_renew: Optional[bool] = None
    expected_lifespan_months: Optional[int] = Field(default=None, ge=1, le=240)
    is_essential: Optional[bool] = None
    is_irreplaceable: Optional[bool] = None
    bundle_group: Optional[str] = Field(default=None, max_length=80)

    @field_validator("amount", mode="before")
    @classmethod
    def validate_amount(cls, v: Any) -> Optional[str]:
        return _parse_optional_amount(v)

    @field_validator("tags", mode="before")
    @classmethod
    def validate_tags(cls, v: Any) -> Optional[List[str]]:
        if v is None:
            return None
        return _normalize_tags(v)

    @field_validator("currency", mode="before")
    @classmethod
    def clean_currency(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return str(v).strip().upper() or "CNY"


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


class DetectedToolEntry(BaseModel):
    key: str
    name: str
    category: str
    status: Literal["detected", "not_detected", "unsupported", "error"]
    method: str = ""
    evidence: str = ""
    version: Optional[str] = None
    suggested_preset_id: Optional[str] = None
    tags: List[str] = Field(default_factory=list)


class ExtensionSummary(BaseModel):
    editor: str
    status: Literal["detected", "not_detected", "unsupported", "error"]
    total_count: int = 0
    ai_extensions: List[str] = Field(default_factory=list)
    note: str = ""


class ScanSnapshot(BaseModel):
    scanned_at: str
    platform: str
    items: List[DetectedToolEntry] = Field(default_factory=list)
    extensions: List[ExtensionSummary] = Field(default_factory=list)
    counts_by_category: Dict[str, int] = Field(default_factory=dict)
    total_detected: int = 0
    total_extensions: int = 0
    summary_lines: List[str] = Field(default_factory=list)
    diagnosis_line: str = ""


class GitRepoStat(BaseModel):
    label: str
    path_hash: str = ""
    status: Literal["ok", "not_git", "empty", "error"]
    commits: int = 0
    active_days: int = 0
    last_commit_at: Optional[str] = None
    message: str = ""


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
    repos: List[GitRepoStat] = Field(default_factory=list)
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
    display_alias: str = "匿名装备爱好者"
    exchange_rates: Dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_EXCHANGE_RATES))
    equivalents: List[Dict[str, Any]] = Field(
        default_factory=lambda: [dict(item) for item in DEFAULT_EQUIVALENTS]
    )
    custom_categories: Dict[str, Dict[str, str]] = Field(default_factory=dict)
