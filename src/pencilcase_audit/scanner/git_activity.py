"""只读本地 Git 仓库活跃度分析模块。

隐私与安全约定：
- 仅执行只读命令 `git rev-parse` 与 `git log --format=%aI`。
- 绝不执行 pull / fetch / checkout / reset 等任何改变仓库状态的操作。
- 绝不读取源码正文、diff 或提交说明文本。
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Set

from pencilcase_audit.storage.models import GitActivitySnapshot, GitRepoStat

ALLOWED_WINDOWS = (7, 30, 90)


def _compute_longest_streak(active_dates: Set[date]) -> int:
    if not active_dates:
        return 0
    ordered = sorted(active_dates)
    longest = 1
    current = 1
    for i in range(1, len(ordered)):
        if (ordered[i] - ordered[i - 1]).days == 1:
            current += 1
            longest = max(longest, current)
        else:
            current = 1
    return longest


def _run_git_readonly(repo_path: Path, args: Sequence[str], git_bin: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [git_bin, "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def analyze_git_repositories(
    repo_paths: Sequence[str],
    window_days: int = 30,
    git_executable: Optional[str] = None,
) -> GitActivitySnapshot:
    """分析用户主动选择的一个或多个本地 Git 仓库的近期提交活跃度。"""
    days = window_days if window_days in ALLOWED_WINDOWS else 30
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    git_bin = git_executable if git_executable is not None else shutil.which("git")

    cleaned_paths: List[str] = []
    seen = set()
    for raw in repo_paths:
        s = str(raw or "").strip().strip('"').strip("'")
        if s and s not in seen:
            seen.add(s)
            cleaned_paths.append(s)

    if not git_bin:
        return GitActivitySnapshot(
            analyzed_at=now_iso,
            window_days=days,
            git_available=False,
            repo_count=len(cleaned_paths),
            valid_repo_count=0,
            repos=[],
            note="当前环境未检测到 git 命令，已优雅跳过活跃度统计。Git 提交次数仅作为趣味性活跃指标，无法全面衡量真实工作产出。",
        )

    if not cleaned_paths:
        return GitActivitySnapshot(
            analyzed_at=now_iso,
            window_days=days,
            git_available=True,
            repo_count=0,
            valid_repo_count=0,
            repos=[],
        )

    all_active_dates: Set[date] = set()
    total_commits = 0
    valid_repos = 0
    latest_commit_dt: Optional[datetime] = None
    latest_commit_iso: Optional[str] = None
    repo_stats: List[GitRepoStat] = []

    since_date = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    for idx, raw_path in enumerate(cleaned_paths, start=1):
        p = Path(raw_path).expanduser()
        path_hash = hashlib.sha256(str(p).encode("utf-8", errors="ignore")).hexdigest()[:10]
        safe_label = p.name or f"repo-{idx}"

        if not p.exists() or not p.is_dir():
            repo_stats.append(
                GitRepoStat(
                    label=safe_label,
                    path_hash=path_hash,
                    status="error",
                    message="目录不存在或无法访问",
                )
            )
            continue

        try:
            check = _run_git_readonly(p, ("rev-parse", "--is-inside-work-tree"), git_bin)
            if check.returncode != 0 or check.stdout.strip().lower() != "true":
                repo_stats.append(
                    GitRepoStat(
                        label=safe_label,
                        path_hash=path_hash,
                        status="not_git",
                        message="该目录不是有效的 Git 仓库",
                    )
                )
                continue

            # 检查是否为空仓库（尚无任何提交）
            head_check = _run_git_readonly(p, ("rev-parse", "--verify", "HEAD"), git_bin)
            if head_check.returncode != 0:
                valid_repos += 1
                repo_stats.append(
                    GitRepoStat(
                        label=safe_label,
                        path_hash=path_hash,
                        status="empty",
                        commits=0,
                        active_days=0,
                        message="空仓库（尚未产生任何提交）",
                    )
                )
                continue

            # 获取近 N 天提交时间戳（仅时间戳，不读取任何代码或提交说明）
            log_proc = _run_git_readonly(
                p,
                ("log", f"--since={since_date}", "--format=%aI"),
                git_bin,
            )
            if log_proc.returncode != 0:
                repo_stats.append(
                    GitRepoStat(
                        label=safe_label,
                        path_hash=path_hash,
                        status="error",
                        message="读取只读提交时间失败",
                    )
                )
                continue

            lines = [ln.strip() for ln in log_proc.stdout.splitlines() if ln.strip()]
            repo_dates: Set[date] = set()
            repo_latest_dt: Optional[datetime] = None
            repo_latest_iso: Optional[str] = None

            for ts in lines:
                try:
                    dt = datetime.fromisoformat(ts)
                    repo_dates.add(dt.date())
                    all_active_dates.add(dt.date())
                    if repo_latest_dt is None or dt > repo_latest_dt:
                        repo_latest_dt = dt
                        repo_latest_iso = ts
                    if latest_commit_dt is None or dt > latest_commit_dt:
                        latest_commit_dt = dt
                        latest_commit_iso = ts
                except ValueError:
                    continue

            # 如果近 N 天没有提交，尝试查最近一次历史提交时间（仍只读时间戳）
            if repo_latest_iso is None:
                last_proc = _run_git_readonly(p, ("log", "-n", "1", "--format=%aI"), git_bin)
                if last_proc.returncode == 0 and last_proc.stdout.strip():
                    ts = last_proc.stdout.strip().splitlines()[0]
                    repo_latest_iso = ts
                    try:
                        dt = datetime.fromisoformat(ts)
                        if latest_commit_dt is None or dt > latest_commit_dt:
                            latest_commit_dt = dt
                            latest_commit_iso = ts
                    except ValueError:
                        pass

            valid_repos += 1
            total_commits += len(lines)
            repo_stats.append(
                GitRepoStat(
                    label=safe_label,
                    path_hash=path_hash,
                    status="ok",
                    commits=len(lines),
                    active_days=len(repo_dates),
                    last_commit_at=repo_latest_iso,
                    message=f"近 {days} 天 {len(lines)} 次提交",
                )
            )
        except subprocess.TimeoutExpired:
            repo_stats.append(
                GitRepoStat(
                    label=safe_label,
                    path_hash=path_hash,
                    status="error",
                    message="读取超时，已跳过",
                )
            )
        except Exception as exc:
            repo_stats.append(
                GitRepoStat(
                    label=safe_label,
                    path_hash=path_hash,
                    status="error",
                    message=f"读取失败 ({type(exc).__name__})",
                )
            )

    avg_per_day = round(total_commits / days, 2) if valid_repos > 0 else 0.0
    streak = _compute_longest_streak(all_active_dates)

    return GitActivitySnapshot(
        analyzed_at=now_iso,
        window_days=days,
        git_available=True,
        repo_count=len(cleaned_paths),
        valid_repo_count=valid_repos,
        total_commits=total_commits,
        active_days=len(all_active_dates),
        avg_commits_per_day=avg_per_day,
        longest_streak_days=streak,
        last_commit_at=latest_commit_iso,
        repos=repo_stats,
    )
