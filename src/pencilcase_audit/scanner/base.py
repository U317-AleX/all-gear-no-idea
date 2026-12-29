"""跨平台只读工具检测基类与共享辅助函数。

安全与隐私红线：
1. 严格只读：仅检查已知可执行文件 PATH、已知安装目录与扩展目录名。
2. 绝不读取密钥、Token、配置文件内容、浏览器凭据、笔记正文或聊天记录。
3. 绝不进行全盘递归扫描，绝不要求管理员权限。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from pencilcase_audit.storage.models import (
    DetectedToolEntry,
    ExtensionSummary,
    ScanSnapshot,
)

ProgressCallback = Callable[[str, int, int], None]

# 仅用于匹配扩展目录名前缀，绝不读取扩展内部配置或密钥
KNOWN_AI_EXTENSION_PREFIXES: Dict[str, str] = {
    "github.copilot": "GitHub Copilot",
    "github.copilot-chat": "GitHub Copilot Chat",
    "anthropic.claude-code": "Claude Code",
    "saoudrizwan.claude-dev": "Cline (Claude Dev)",
    "rooveterinaryinc.roo-cline": "Roo Code",
    "continue.continue": "Continue",
    "codeium.codeium": "Codeium / Windsurf",
    "sourcegraph.cody-ai": "Sourcegraph Cody",
    "supermaven.supermaven": "Supermaven",
    "tabnine.tabnine-vscode": "Tabnine",
    "google.geminicodeassist": "Gemini Code Assist",
    "googlecloudtools.cloudcode": "Google Cloud Code",
    "amazonwebservices.amazon-q-vscode": "Amazon Q",
    "marsCode.": "MarsCode",
    "alibaba-cloud.tongyi-lingma": "通义灵码",
    "tencent.coding-copilot": "腾讯云 AI 代码助手",
    "baiducomate.": "文心快码 Comate",
}


@dataclass(frozen=True)
class ToolProbeSpec:
    key: str
    name: str
    category: str
    commands: Tuple[str, ...] = ()
    paths: Tuple[str, ...] = ()
    registry_keywords: Tuple[str, ...] = ()
    suggested_preset_id: Optional[str] = None
    tags: Tuple[str, ...] = ()
    supported_platforms: Tuple[str, ...] = ("windows", "darwin", "linux")
    unsupported_reason: str = ""
    version_args: Tuple[str, ...] = ()


def safe_which(command: str) -> Optional[str]:
    try:
        return shutil.which(command)
    except Exception:
        return None


def safe_get_version(executable: str, args: Sequence[str] = ("--version",)) -> Optional[str]:
    """安全获取命令行工具简短版本号，超时保护 1.5s，失败静默降级。"""
    if not args:
        return None
    try:
        proc = subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = (proc.stdout or proc.stderr or "").strip()
        if not raw:
            return None
        first_line = raw.splitlines()[0].strip()
        return first_line[:60] if first_line else None
    except Exception:
        return None


def expand_candidate_path(template: str) -> Optional[Path]:
    try:
        expanded = os.path.expandvars(template)
        # 若环境变量未展开（仍包含 %VAR%），跳过
        if "%" in expanded:
            return None
        return Path(expanded).expanduser()
    except Exception:
        return None


def check_paths_exist(templates: Iterable[str]) -> Optional[str]:
    for tpl in templates:
        # 支持简单末级通配符（例如 JetBrains*），仅限已知父目录，不做全盘遍历
        if "*" in tpl:
            expanded = os.path.expandvars(tpl)
            if "%" in expanded:
                continue
            p = Path(expanded).expanduser()
            parent = p.parent
            pattern = p.name
            try:
                if parent.exists() and parent.is_dir():
                    for match in parent.glob(pattern):
                        return f"已知安装目录存在 ({match.name})"
            except OSError:
                continue
        else:
            p = expand_candidate_path(tpl)
            if p is None:
                continue
            try:
                if p.exists():
                    return f"已知安装路径存在 ({p.name})"
            except OSError:
                continue
    return None


def scan_vscode_like_extensions(editor_name: str, ext_dir: Path) -> ExtensionSummary:
    """只读统计 VS Code / Cursor / Windsurf 扩展目录数量及可识别的 AI 插件。"""
    try:
        if not ext_dir.exists() or not ext_dir.is_dir():
            return ExtensionSummary(
                editor=editor_name,
                status="not_detected",
                total_count=0,
                ai_extensions=[],
                note="未检测到默认扩展目录",
            )
        entries = [p for p in ext_dir.iterdir() if p.is_dir() and not p.name.startswith(".")]
        ai_found: List[str] = []
        seen_ai = set()
        for entry in entries:
            lower_name = entry.name.lower()
            for prefix, label in KNOWN_AI_EXTENSION_PREFIXES.items():
                if lower_name.startswith(prefix.lower()) and label not in seen_ai:
                    seen_ai.add(label)
                    ai_found.append(label)
        return ExtensionSummary(
            editor=editor_name,
            status="detected",
            total_count=len(entries),
            ai_extensions=sorted(ai_found),
            note=f"只读目录计数（共 {len(entries)} 个扩展目录）",
        )
    except PermissionError:
        return ExtensionSummary(
            editor=editor_name,
            status="error",
            total_count=0,
            ai_extensions=[],
            note="目录访问受限，已安全跳过",
        )
    except OSError as exc:
        return ExtensionSummary(
            editor=editor_name,
            status="error",
            total_count=0,
            ai_extensions=[],
            note=f"读取扩展目录失败：{type(exc).__name__}",
        )


def build_scan_snapshot(
    platform_name: str,
    items: List[DetectedToolEntry],
    extensions: List[ExtensionSummary],
) -> ScanSnapshot:
    counts_by_category: Dict[str, int] = {}
    detected_items = [i for i in items if i.status == "detected"]
    for item in detected_items:
        counts_by_category[item.category] = counts_by_category.get(item.category, 0) + 1

    total_ext = sum(e.total_count for e in extensions if e.status == "detected")
    ai_ext_names = sorted(
        {name for e in extensions if e.status == "detected" for name in e.ai_extensions}
    )

    summary_lines: List[str] = []
    ide_count = counts_by_category.get("ide", 0)
    ai_count = counts_by_category.get("ai_coding", 0)
    pkm_count = counts_by_category.get("pkm", 0)
    terminal_count = counts_by_category.get("terminal", 0)
    infra_count = counts_by_category.get("dev_infra", 0)
    other_count = counts_by_category.get("other", 0)

    if ide_count:
        summary_lines.append(f"检测到 {ide_count} 款代码编辑器 / IDE")
    if ai_count:
        summary_lines.append(f"检测到 {ai_count} 款 AI 编程工具")
    if pkm_count:
        summary_lines.append(f"检测到 {pkm_count} 款知识管理软件")
    if terminal_count:
        summary_lines.append(f"检测到 {terminal_count} 款终端与命令行工具")
    if infra_count:
        summary_lines.append(f"检测到 {infra_count} 项本地开发环境 / 运行时")
    if other_count:
        summary_lines.append(f"检测到 {other_count} 款效率增强工具")
    if total_ext:
        extra = f"（含 {len(ai_ext_names)} 款可识别 AI 插件）" if ai_ext_names else ""
        summary_lines.append(f"检测到 {total_ext} 个编辑器扩展{extra}")

    if not summary_lines:
        summary_lines.append("暂未在常规路径中发现常见开发工具安装痕迹")

    # 根据真实检测结果生成初步诊断语
    if ide_count >= 4 or ai_count >= 3 or total_ext >= 60:
        diagnosis_line = "您的开发环境已经具备独立运营一家软件公司的条件，目前唯一缺失的可能是产品。"
    elif len(detected_items) >= 10:
        diagnosis_line = "军火库颇具规模，建议对照实际使用频率排查是否存在“装完即毕业”的工具。"
    elif len(detected_items) >= 5:
        diagnosis_line = "本地工具链结构完整且相对务实，可继续结合订阅台账审计隐性持续支出。"
    else:
        diagnosis_line = "您的本机环境非常清爽克制，堪称赛博极简主义潜力股。"

    return ScanSnapshot(
        scanned_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        platform=platform_name,
        items=items,
        extensions=extensions,
        counts_by_category=counts_by_category,
        total_detected=len(detected_items),
        total_extensions=total_ext,
        summary_lines=summary_lines,
        diagnosis_line=diagnosis_line,
    )
