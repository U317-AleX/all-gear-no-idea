"""Windows 平台只读工具检测器。"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Set

from pencilcase_audit.scanner.base import (
    ProgressCallback,
    ToolProbeSpec,
    build_scan_snapshot,
    check_paths_exist,
    safe_get_version,
    safe_which,
    scan_vscode_like_extensions,
)
from pencilcase_audit.storage.models import (
    DetectedToolEntry,
    ExtensionSummary,
    ScanSnapshot,
)


def _read_windows_installed_app_names() -> Set[str]:
    """只读查询 Windows 注册表 Uninstall 显示名称，无需管理员权限。"""
    names: Set[str] = set()
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return names

    roots = [
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
    ]
    for root, subkey in roots:
        try:
            with winreg.OpenKey(root, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        child_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, child_name) as child:
                            display_name, _ = winreg.QueryValueEx(child, "DisplayName")
                            if isinstance(display_name, str) and display_name.strip():
                                names.add(display_name.strip().lower())
                    except OSError:
                        continue
        except OSError:
            continue
    return names


WINDOWS_PROBES: List[ToolProbeSpec] = [
    # AI 编程工具
    ToolProbeSpec(
        key="cursor",
        name="Cursor",
        category="ai_coding",
        commands=("cursor",),
        paths=(
            r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe",
            r"%USERPROFILE%\.cursor",
        ),
        registry_keywords=("cursor",),
        suggested_preset_id="cursor-pro",
        tags=("ai_coding", "code_completion", "ai_agent", "code_editor"),
    ),
    ToolProbeSpec(
        key="claude_code",
        name="Claude Code",
        category="ai_coding",
        commands=("claude",),
        paths=(r"%USERPROFILE%\.claude",),
        suggested_preset_id="claude-code",
        tags=("ai_coding", "ai_agent", "cli_coding"),
        version_args=("--version",),
    ),
    ToolProbeSpec(
        key="codex_cli",
        name="Codex CLI",
        category="ai_coding",
        commands=("codex",),
        paths=(r"%USERPROFILE%\.codex",),
        suggested_preset_id="codex",
        tags=("ai_coding", "ai_agent", "cli_coding"),
        version_args=("--version",),
    ),
    ToolProbeSpec(
        key="gemini_cli",
        name="Gemini CLI",
        category="ai_coding",
        commands=("gemini",),
        paths=(r"%USERPROFILE%\.gemini",),
        tags=("ai_coding", "ai_agent", "cli_coding"),
    ),
    ToolProbeSpec(
        key="antigravity",
        name="Antigravity",
        category="ai_coding",
        commands=("agy", "antigravity"),
        paths=(
            r"%LOCALAPPDATA%\Programs\Antigravity\Antigravity.exe",
            r"%USERPROFILE%\.gemini\antigravity-cli",
        ),
        registry_keywords=("antigravity",),
        suggested_preset_id="antigravity",
        tags=("ai_coding", "ai_agent", "code_editor"),
    ),
    ToolProbeSpec(
        key="windsurf",
        name="Windsurf",
        category="ai_coding",
        commands=("windsurf",),
        paths=(
            r"%LOCALAPPDATA%\Programs\Windsurf\Windsurf.exe",
            r"%USERPROFILE%\.windsurf",
        ),
        registry_keywords=("windsurf",),
        suggested_preset_id="windsurf-pro",
        tags=("ai_coding", "code_completion", "ai_agent", "code_editor"),
    ),
    # 编辑器与 IDE
    ToolProbeSpec(
        key="vscode",
        name="VS Code",
        category="ide",
        commands=("code",),
        paths=(
            r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
            r"%USERPROFILE%\.vscode",
        ),
        registry_keywords=("microsoft visual studio code",),
        suggested_preset_id="vscode",
        tags=("code_editor", "ide", "extensions"),
    ),
    ToolProbeSpec(
        key="visual_studio",
        name="Visual Studio",
        category="ide",
        paths=(
            r"%ProgramFiles%\Microsoft Visual Studio",
            r"%ProgramFiles(x86)%\Microsoft Visual Studio",
        ),
        registry_keywords=("visual studio community", "visual studio professional", "visual studio enterprise"),
        tags=("ide", "code_editor", "debugger"),
    ),
    ToolProbeSpec(
        key="jetbrains",
        name="JetBrains 系列 IDE",
        category="ide",
        commands=("idea", "pycharm", "webstorm", "clion", "goland", "rider"),
        paths=(
            r"%LOCALAPPDATA%\JetBrains\Toolbox",
            r"%ProgramFiles%\JetBrains",
            r"%APPDATA%\JetBrains",
        ),
        registry_keywords=("jetbrains", "intellij idea", "pycharm", "webstorm", "clion", "goland", "rider"),
        suggested_preset_id="jetbrains-all",
        tags=("ide", "code_editor", "debugger"),
    ),
    ToolProbeSpec(
        key="neovim",
        name="Neovim",
        category="ide",
        commands=("nvim",),
        paths=(r"%LOCALAPPDATA%\nvim",),
        suggested_preset_id="neovim",
        tags=("code_editor", "cli_editor", "dotfile_sink"),
        version_args=("--version",),
    ),
    ToolProbeSpec(
        key="sublime_text",
        name="Sublime Text",
        category="ide",
        commands=("subl",),
        paths=(r"%ProgramFiles%\Sublime Text\sublime_text.exe",),
        registry_keywords=("sublime text",),
        tags=("code_editor",),
    ),
    # 知识管理工具
    ToolProbeSpec(
        key="obsidian",
        name="Obsidian",
        category="pkm",
        paths=(
            r"%LOCALAPPDATA%\Programs\obsidian\Obsidian.exe",
            r"%LOCALAPPDATA%\Obsidian\Obsidian.exe",
            r"%APPDATA%\obsidian",
        ),
        registry_keywords=("obsidian",),
        suggested_preset_id="obsidian-sync",
        tags=("pkm", "notes", "markdown", "knowledge_graph"),
    ),
    ToolProbeSpec(
        key="notion",
        name="Notion",
        category="pkm",
        paths=(
            r"%LOCALAPPDATA%\Programs\Notion\Notion.exe",
            r"%APPDATA%\Notion",
        ),
        registry_keywords=("notion",),
        suggested_preset_id="notion-plus",
        tags=("pkm", "notes", "wiki", "database_notes"),
    ),
    ToolProbeSpec(
        key="logseq",
        name="Logseq",
        category="pkm",
        paths=(
            r"%LOCALAPPDATA%\Logseq\Logseq.exe",
            r"%APPDATA%\Logseq",
        ),
        registry_keywords=("logseq",),
        tags=("pkm", "notes", "markdown", "knowledge_graph"),
    ),
    ToolProbeSpec(
        key="typora",
        name="Typora",
        category="pkm",
        paths=(
            r"%ProgramFiles%\Typora\Typora.exe",
            r"%LOCALAPPDATA%\Programs\Typora\Typora.exe",
        ),
        registry_keywords=("typora",),
        suggested_preset_id="typora",
        tags=("pkm", "notes", "markdown", "writing"),
    ),
    ToolProbeSpec(
        key="joplin",
        name="Joplin",
        category="pkm",
        paths=(
            r"%LOCALAPPDATA%\Programs\Joplin\Joplin.exe",
            r"%USERPROFILE%\.config\joplin-desktop",
        ),
        registry_keywords=("joplin",),
        tags=("pkm", "notes", "markdown"),
    ),
    # 终端与命令行
    ToolProbeSpec(
        key="windows_terminal",
        name="Windows Terminal",
        category="terminal",
        commands=("wt",),
        tags=("terminal", "cli"),
    ),
    ToolProbeSpec(
        key="wezterm",
        name="WezTerm",
        category="terminal",
        commands=("wezterm",),
        paths=(r"%ProgramFiles%\WezTerm\wezterm-gui.exe",),
        registry_keywords=("wezterm",),
        tags=("terminal", "cli", "dotfile_sink"),
    ),
    ToolProbeSpec(
        key="alacritty",
        name="Alacritty",
        category="terminal",
        commands=("alacritty",),
        paths=(r"%ProgramFiles%\Alacritty\alacritty.exe",),
        registry_keywords=("alacritty",),
        tags=("terminal", "cli", "dotfile_sink"),
    ),
    ToolProbeSpec(
        key="powershell",
        name="PowerShell",
        category="terminal",
        commands=("pwsh", "powershell"),
        tags=("terminal", "shell"),
    ),
    ToolProbeSpec(
        key="oh_my_zsh",
        name="Oh My Zsh",
        category="terminal",
        supported_platforms=("darwin", "linux"),
        unsupported_reason="Oh My Zsh 属于 Unix/macOS/Linux Zsh 框架，Windows 原生环境暂不支持直接检测（除非位于 WSL 内部）。",
        tags=("terminal", "shell", "dotfile_sink"),
    ),
    # 开发环境
    ToolProbeSpec(
        key="python",
        name="Python",
        category="dev_infra",
        commands=("python", "python3", "py"),
        tags=("runtime", "python"),
        version_args=("--version",),
    ),
    ToolProbeSpec(
        key="nodejs",
        name="Node.js",
        category="dev_infra",
        commands=("node",),
        tags=("runtime", "javascript"),
        version_args=("--version",),
    ),
    ToolProbeSpec(
        key="golang",
        name="Go",
        category="dev_infra",
        commands=("go",),
        tags=("runtime", "golang"),
        version_args=("version",),
    ),
    ToolProbeSpec(
        key="rust",
        name="Rust",
        category="dev_infra",
        commands=("rustc", "cargo"),
        tags=("runtime", "rust"),
        version_args=("--version",),
    ),
    ToolProbeSpec(
        key="docker",
        name="Docker",
        category="dev_infra",
        commands=("docker",),
        paths=(r"%ProgramFiles%\Docker\Docker\Docker Desktop.exe",),
        registry_keywords=("docker desktop",),
        tags=("container", "dev_infra"),
        version_args=("--version",),
    ),
    ToolProbeSpec(
        key="wsl",
        name="WSL (Windows Subsystem for Linux)",
        category="dev_infra",
        commands=("wsl",),
        tags=("linux", "dev_infra"),
    ),
    # 效率工具
    ToolProbeSpec(
        key="powertoys",
        name="Microsoft PowerToys",
        category="other",
        paths=(
            r"%ProgramFiles%\PowerToys\PowerToys.exe",
            r"%LOCALAPPDATA%\PowerToys\PowerToys.exe",
        ),
        registry_keywords=("powertoys",),
        tags=("productivity", "launcher"),
    ),
    ToolProbeSpec(
        key="raycast",
        name="Raycast",
        category="other",
        paths=(r"%LOCALAPPDATA%\Programs\Raycast\Raycast.exe",),
        registry_keywords=("raycast",),
        tags=("productivity", "launcher"),
    ),
    ToolProbeSpec(
        key="alfred",
        name="Alfred",
        category="other",
        supported_platforms=("darwin",),
        unsupported_reason="Alfred 仅支持 macOS 平台，Windows 暂不支持检测。",
        tags=("productivity", "launcher"),
    ),
]


def scan_windows(progress_cb: Optional[ProgressCallback] = None) -> ScanSnapshot:
    registry_names = _read_windows_installed_app_names()
    items: List[DetectedToolEntry] = []
    total_steps = len(WINDOWS_PROBES) + 3

    for idx, spec in enumerate(WINDOWS_PROBES, start=1):
        if progress_cb:
            progress_cb(f"正在检测 {spec.name}…", idx, total_steps)

        if "windows" not in spec.supported_platforms:
            items.append(
                DetectedToolEntry(
                    key=spec.key,
                    name=spec.name,
                    category=spec.category,
                    status="unsupported",
                    method="platform_check",
                    evidence=spec.unsupported_reason or "当前操作系统暂不支持检测此工具",
                    suggested_preset_id=spec.suggested_preset_id,
                    tags=list(spec.tags),
                )
            )
            continue

        try:
            detected = False
            method = ""
            evidence = ""
            version: Optional[str] = None

            # 1. 检查 PATH 命令
            for cmd in spec.commands:
                found = safe_which(cmd)
                if found:
                    detected = True
                    method = "PATH"
                    evidence = f"命令 `{cmd}` 已在 PATH 中可用"
                    if spec.version_args:
                        version = safe_get_version(found, spec.version_args)
                    break

            # 2. 检查已知安装路径
            if not detected and spec.paths:
                path_hit = check_paths_exist(spec.paths)
                if path_hit:
                    detected = True
                    method = "known_path"
                    evidence = path_hit

            # 3. 检查 Windows 注册表卸载信息
            if not detected and spec.registry_keywords and registry_names:
                for kw in spec.registry_keywords:
                    if any(kw in app_name for app_name in registry_names):
                        detected = True
                        method = "windows_registry"
                        evidence = f"系统已安装应用元数据匹配 ({kw})"
                        break

            items.append(
                DetectedToolEntry(
                    key=spec.key,
                    name=spec.name,
                    category=spec.category,
                    status="detected" if detected else "not_detected",
                    method=method,
                    evidence=evidence or "未在 PATH、常规安装目录或系统安装列表中检测到",
                    version=version,
                    suggested_preset_id=spec.suggested_preset_id,
                    tags=list(spec.tags),
                )
            )
        except Exception as exc:
            items.append(
                DetectedToolEntry(
                    key=spec.key,
                    name=spec.name,
                    category=spec.category,
                    status="error",
                    method="exception",
                    evidence=f"检测异常已降级：{type(exc).__name__}",
                    suggested_preset_id=spec.suggested_preset_id,
                    tags=list(spec.tags),
                )
            )

    # 检测编辑器扩展目录（只读计数）
    home = Path.home()
    extension_targets = [
        ("VS Code", home / ".vscode" / "extensions"),
        ("Cursor", home / ".cursor" / "extensions"),
        ("Windsurf", home / ".windsurf" / "extensions"),
    ]
    extensions: List[ExtensionSummary] = []
    for offset, (editor_label, ext_dir) in enumerate(extension_targets, start=1):
        if progress_cb:
            progress_cb(f"正在统计 {editor_label} 扩展数量…", len(WINDOWS_PROBES) + offset, total_steps)
        extensions.append(scan_vscode_like_extensions(editor_label, ext_dir))

    # 如果扩展中发现了 GitHub Copilot，补充一项检测结果
    has_copilot = any(
        any("copilot" in name.lower() for name in e.ai_extensions)
        for e in extensions
        if e.status == "detected"
    )
    items.append(
        DetectedToolEntry(
            key="github_copilot",
            name="GitHub Copilot",
            category="ai_coding",
            status="detected" if has_copilot else "not_detected",
            method="editor_extension" if has_copilot else "",
            evidence=(
                "在本地编辑器扩展目录中识别到 GitHub Copilot 插件"
                if has_copilot
                else "未在常见编辑器扩展目录中检测到 GitHub Copilot 插件"
            ),
            suggested_preset_id="github-copilot",
            tags=["ai_coding", "code_completion", "code_qa"],
        )
    )

    return build_scan_snapshot("Windows", items, extensions)
