"""本机文具自动体检与只读 Git 活跃度分析模块。"""

from __future__ import annotations

import platform
from typing import Callable, Optional

from pencilcase_audit.scanner.git_activity import analyze_git_repositories
from pencilcase_audit.scanner.linux import scan_linux
from pencilcase_audit.scanner.macos import scan_macos
from pencilcase_audit.scanner.windows import scan_windows
from pencilcase_audit.storage.models import ScanSnapshot

ProgressCallback = Callable[[str, int, int], None]


def run_local_scan(progress_cb: Optional[ProgressCallback] = None) -> ScanSnapshot:
    """根据当前操作系统分发执行只读本机工具检测。"""
    system = platform.system().lower()
    if system == "windows":
        return scan_windows(progress_cb=progress_cb)
    if system == "darwin":
        return scan_macos(progress_cb=progress_cb)
    return scan_linux(progress_cb=progress_cb)


__all__ = ["analyze_git_repositories", "run_local_scan"]
