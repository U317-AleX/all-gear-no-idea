"""核心业务引擎：计费统计、功能重叠检测、差生指数评分、毒舌诊断与省钱模拟。"""

from .billing import BillingSummary, ToolBillingItem, compute_billing
from .diagnosis import AuditReport, PrescriptionItem, RoastEngine, build_audit_report, generate_renewals_ics
from .overlap import OverlapCluster, OverlapSummary, analyze_overlaps
from .savings import SavingsAction, SavingsSimulationResult, simulate_savings
from .scoring import AuditScoreResult, DimensionScore, compute_audit_score

__all__ = [
    "AuditReport",
    "AuditScoreResult",
    "BillingSummary",
    "DimensionScore",
    "OverlapCluster",
    "OverlapSummary",
    "PrescriptionItem",
    "RoastEngine",
    "SavingsAction",
    "SavingsSimulationResult",
    "ToolBillingItem",
    "analyze_overlaps",
    "build_audit_report",
    "compute_audit_score",
    "compute_billing",
    "generate_renewals_ics",
    "simulate_savings",
]
