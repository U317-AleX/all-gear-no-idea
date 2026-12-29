"""Linux 平台只读工具检测器。"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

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

LINUX_PROBES: List[ToolProbeSpec] = [
    ToolProbeSpec("cursor", "Cursor", "ai_coding", ("cursor",), ("~/.cursor", "~/.local/share/applications/cursor*.desktop"), suggested_preset_id="cursor-pro", tags=("ai_coding", "code_completion", "ai_agent", "code_editor")),
    ToolProbeSpec("claude_code", "Claude Code", "ai_coding", ("claude",), ("~/.claude",), suggested_preset_id="claude-code", tags=("ai_coding", "ai_agent", "cli_coding"), version_args=("--version",)),
    ToolProbeSpec("codex_cli", "Codex CLI", "ai_coding", ("codex",), ("~/.codex",), suggested_preset_id="codex", tags=("ai_coding", "ai_agent", "cli_coding"), version_args=("--version",)),
    ToolProbeSpec("gemini_cli", "Gemini CLI", "ai_coding", ("gemini",), ("~/.gemini",), tags=("ai_coding", "ai_agent", "cli_coding")),
    ToolProbeSpec("antigravity", "Antigravity", "ai_coding", ("agy", "antigravity"), ("~/.gemini/antigravity-cli",), suggested_preset_id="antigravity", tags=("ai_coding", "ai_agent", "code_editor")),
    ToolProbeSpec("windsurf", "Windsurf", "ai_coding", ("windsurf",), ("~/.windsurf",), suggested_preset_id="windsurf-pro", tags=("ai_coding", "code_completion", "ai_agent", "code_editor")),
    ToolProbeSpec("vscode", "VS Code", "ide", ("code",), ("~/.vscode", "/usr/share/code"), suggested_preset_id="vscode", tags=("code_editor", "ide", "extensions")),
    ToolProbeSpec("jetbrains", "JetBrains 系列 IDE", "ide", ("idea", "pycharm", "webstorm", "clion", "goland"), ("~/.local/share/JetBrains/Toolbox", "~/.config/JetBrains"), suggested_preset_id="jetbrains-all", tags=("ide", "code_editor", "debugger")),
    ToolProbeSpec("neovim", "Neovim", "ide", ("nvim",), ("~/.config/nvim",), suggested_preset_id="neovim", tags=("code_editor", "cli_editor", "dotfile_sink"), version_args=("--version",)),
    ToolProbeSpec("sublime_text", "Sublime Text", "ide", ("subl",), ("/opt/sublime_text",), tags=("code_editor",)),
    ToolProbeSpec("obsidian", "Obsidian", "pkm", ("obsidian",), ("~/.config/obsidian",), suggested_preset_id="obsidian-sync", tags=("pkm", "notes", "markdown", "knowledge_graph")),
    ToolProbeSpec("logseq", "Logseq", "pkm", ("logseq",), ("~/.config/Logseq",), tags=("pkm", "notes", "markdown", "knowledge_graph")),
    ToolProbeSpec("typora", "Typora", "pkm", ("typora",), ("/usr/share/typora",), suggested_preset_id="typora", tags=("pkm", "notes", "markdown", "writing")),
    ToolProbeSpec("joplin", "Joplin", "pkm", ("joplin",), ("~/.config/joplin-desktop",), tags=("pkm", "notes", "markdown")),
    ToolProbeSpec("wezterm", "WezTerm", "terminal", ("wezterm",), ("~/.config/wezterm",), tags=("terminal", "cli", "dotfile_sink")),
    ToolProbeSpec("alacritty", "Alacritty", "terminal", ("alacritty",), ("~/.config/alacritty",), tags=("terminal", "cli", "dotfile_sink")),
    ToolProbeSpec("oh_my_zsh", "Oh My Zsh", "terminal", (), ("~/.oh-my-zsh",), tags=("terminal", "shell", "dotfile_sink")),
    ToolProbeSpec("python", "Python", "dev_infra", ("python3", "python"), (), tags=("runtime", "python"), version_args=("--version",)),
    ToolProbeSpec("nodejs", "Node.js", "dev_infra", ("node",), (), tags=("runtime", "javascript"), version_args=("--version",)),
    ToolProbeSpec("golang", "Go", "dev_infra", ("go",), (), tags=("runtime", "golang"), version_args=("version",)),
    ToolProbeSpec("rust", "Rust", "dev_infra", ("rustc", "cargo"), (), tags=("runtime", "rust"), version_args=("--version",)),
    ToolProbeSpec("docker", "Docker", "dev_infra", ("docker",), (), tags=("container", "dev_infra"), version_args=("--version",)),
    ToolProbeSpec("powertoys", "Microsoft PowerToys", "other", supported_platforms=("windows",), unsupported_reason="PowerToys 仅支持 Windows 平台。", tags=("productivity",)),
    ToolProbeSpec("alfred", "Alfred", "other", supported_platforms=("darwin",), unsupported_reason="Alfred 仅支持 macOS 平台。", tags=("productivity",)),
]


def scan_linux(progress_cb: Optional[ProgressCallback] = None) -> ScanSnapshot:
    items: List[DetectedToolEntry] = []
    total_steps = len(LINUX_PROBES) + 3
    for idx, spec in enumerate(LINUX_PROBES, start=1):
        if progress_cb:
            progress_cb(f"正在检测 {spec.name}…", idx, total_steps)
        if "linux" not in spec.supported_platforms:
            items.append(
                DetectedToolEntry(
                    key=spec.key,
                    name=spec.name,
                    category=spec.category,
                    status="unsupported",
                    method="platform_check",
                    evidence=spec.unsupported_reason or "Linux 暂不支持检测",
                    suggested_preset_id=spec.suggested_preset_id,
                    tags=list(spec.tags),
                )
            )
            continue
        detected = False
        method = ""
        evidence = ""
        version: Optional[str] = None
        for cmd in spec.commands:
            found = safe_which(cmd)
            if found:
                detected = True
                method = "PATH"
                evidence = f"命令 `{cmd}` 已在 PATH 中可用"
                if spec.version_args:
                    version = safe_get_version(found, spec.version_args)
                break
        if not detected and spec.paths:
            path_hit = check_paths_exist(spec.paths)
            if path_hit:
                detected = True
                method = "known_path"
                evidence = path_hit
        items.append(
            DetectedToolEntry(
                key=spec.key,
                name=spec.name,
                category=spec.category,
                status="detected" if detected else "not_detected",
                method=method,
                evidence=evidence or "未在 PATH 或常规配置路径中检测到",
                version=version,
                suggested_preset_id=spec.suggested_preset_id,
                tags=list(spec.tags),
            )
        )

    home = Path.home()
    extensions = [
        scan_vscode_like_extensions("VS Code", home / ".vscode" / "extensions"),
        scan_vscode_like_extensions("Cursor", home / ".cursor" / "extensions"),
        scan_vscode_like_extensions("Windsurf", home / ".windsurf" / "extensions"),
    ]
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
            evidence="在本地编辑器扩展目录中识别到 GitHub Copilot" if has_copilot else "未检测到 GitHub Copilot 插件",
            suggested_preset_id="github-copilot",
            tags=["ai_coding", "code_completion", "code_qa"],
        )
    )
    return build_scan_snapshot("Linux", items, extensions)
