"""可分享诊断报告导出模块（支持 PNG、SVG、离线单文件 HTML）。"""

from .report import (
    ExportOptions,
    render_report_html,
    render_report_png,
    render_report_svg,
)

__all__ = [
    "ExportOptions",
    "render_report_html",
    "render_report_png",
    "render_report_svg",
]
