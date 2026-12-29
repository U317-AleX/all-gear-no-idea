"""SQLite 持久化、演示隔离、本机只读扫描与 Git 活跃度边缘场景测试。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from pencilcase_audit.scanner import analyze_git_repositories, run_local_scan
from pencilcase_audit.storage.models import ToolCreate, ToolUpdate
from pencilcase_audit.storage.repository import AuditRepository


def test_sqlite_persistence_across_reopen_and_import_export(tmp_path: Path) -> None:
    db_file = tmp_path / "ledger.sqlite3"
    repo = AuditRepository.from_path(db_file)

    created = repo.create_tool(
        ToolCreate(
            name="Cursor Pro",
            category="ai_coding",
            billing_cycle="monthly",
            amount="20",
            currency="USD",
            weekly_uses=3.5,
            tags=["ai_coding", "code_editor"],
            auto_renew=True,
        )
    )
    assert created.id > 0

    updated = repo.update_tool(created.id, ToolUpdate(status="idle", weekly_uses=0.0))
    assert updated is not None
    assert updated.status == "idle"

    # 重新打开数据库实例验证重启后数据完整保留
    repo2 = AuditRepository.from_path(db_file)
    all_items = repo2.list_tools()
    assert len(all_items) == 1
    assert all_items[0].name == "Cursor Pro"
    assert all_items[0].status == "idle"

    # 导出并导入至全新数据库
    exported = repo2.export_data()
    repo3 = AuditRepository.from_path(tmp_path / "restored.sqlite3")
    cnt = repo3.import_data(exported, replace=True)
    assert cnt == 1
    assert repo3.list_tools()[0].name == "Cursor Pro"

    assert repo2.delete_tool(created.id) is True
    assert repo2.list_tools() == []


def test_demo_isolation_does_not_pollute_real_db(tmp_path: Path) -> None:
    real_repo = AuditRepository.from_path(tmp_path / "real.sqlite3")
    demo_repo = AuditRepository.from_path(tmp_path / "demo.sqlite3")

    demo_repo.seed_demo_data(force=True)
    assert len(demo_repo.list_tools()) >= 10
    assert len(real_repo.list_tools()) == 0


def test_git_activity_edge_cases_and_real_repo(tmp_path: Path) -> None:
    # 1. Git 不可用场景
    no_git = analyze_git_repositories([str(tmp_path)], window_days=30, git_executable="")
    assert no_git.git_available is False
    assert no_git.total_commits == 0

    if not shutil.which("git"):
        return

    # 2. 非 Git 目录 + 不存在目录 + 空 Git 仓库 + 含真实提交的 Git 仓库
    not_git_dir = tmp_path / "plain_dir"
    not_git_dir.mkdir()

    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    subprocess.run(["git", "-C", str(empty_repo), "init"], check=True, capture_output=True)

    active_repo = tmp_path / "active_repo"
    active_repo.mkdir()
    subprocess.run(["git", "-C", str(active_repo), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(active_repo), "config", "user.name", "Tester"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(active_repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    (active_repo / "README.md").write_text("hello", encoding="utf-8")
    subprocess.run(["git", "-C", str(active_repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(active_repo), "commit", "-m", "first commit"], check=True, capture_output=True)

    snap = analyze_git_repositories(
        [str(not_git_dir), str(tmp_path / "missing_dir"), str(empty_repo), str(active_repo)],
        window_days=30,
    )
    assert snap.git_available is True
    assert snap.valid_repo_count == 2
    assert snap.total_commits == 1
    assert snap.active_days == 1
    assert snap.longest_streak_days == 1

    statuses = {r.label: r.status for r in snap.repos}
    assert statuses["plain_dir"] == "not_git"
    assert statuses["missing_dir"] == "error"
    assert statuses["empty_repo"] == "empty"
    assert statuses["active_repo"] == "ok"


def test_local_scanner_runs_readonly_and_distinguishes_statuses() -> None:
    snap = run_local_scan()
    assert snap.platform in ("Windows", "macOS", "Linux")
    assert len(snap.items) > 10
    statuses = {i.status for i in snap.items}
    # 至少能区分检出或未检出，且不应崩溃
    assert statuses.issubset({"detected", "not_detected", "unsupported", "error"})
    assert len(snap.summary_lines) >= 1
    assert snap.diagnosis_line != ""
