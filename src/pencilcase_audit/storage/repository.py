"""台账、扫描结果、Git 活跃度、历史体检与设置的数据仓储层。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pencilcase_audit.config import get_resources_dir
from pencilcase_audit.storage.database import Database
from pencilcase_audit.storage.models import (
    AppSettings,
    AuditHistoryItem,
    GitActivitySnapshot,
    ScanSnapshot,
    ToolCreate,
    ToolItem,
    ToolUpdate,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class AuditRepository:
    """封装所有 SQLite 读写操作，确保前后端与演示模式清晰隔离。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    @classmethod
    def from_path(cls, db_path: Path) -> "AuditRepository":
        return cls(Database(db_path))

    # ------------------------------------------------------------------
    # Tools CRUD
    # ------------------------------------------------------------------
    def _row_to_tool(self, row: Any) -> ToolItem:
        return ToolItem(
            id=int(row["id"]),
            name=row["name"],
            category=row["category"],
            billing_cycle=row["billing_cycle"],
            amount=row["amount"],
            currency=row["currency"],
            weekly_uses=float(row["weekly_uses"]),
            config_hours=float(row["config_hours"]),
            work_hours=float(row["work_hours"]),
            tags=json.loads(row["tags_json"] or "[]"),
            status=row["status"],
            notes=row["notes"] or "",
            purchase_date=row["purchase_date"],
            next_renewal_date=row["next_renewal_date"],
            auto_renew=bool(row["auto_renew"]),
            expected_lifespan_months=int(row["expected_lifespan_months"] or 36),
            is_essential=bool(row["is_essential"]),
            is_irreplaceable=bool(row["is_irreplaceable"]),
            bundle_group=row["bundle_group"] or "",
            source=row["source"] or "manual",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_tools(
        self,
        category: Optional[str] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[ToolItem]:
        clauses: List[str] = []
        params: List[Any] = []
        if category and category != "all":
            clauses.append("category = ?")
            params.append(category)
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if search and search.strip():
            kw = f"%{search.strip()}%"
            clauses.append("(name LIKE ? OR notes LIKE ? OR tags_json LIKE ? OR bundle_group LIKE ?)")
            params.extend([kw, kw, kw, kw])

        sql = "SELECT * FROM tools"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC"

        with self.db.transaction() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_tool(r) for r in rows]

    def get_tool(self, tool_id: int) -> Optional[ToolItem]:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM tools WHERE id = ?", (tool_id,)).fetchone()
        return self._row_to_tool(row) if row else None

    def create_tool(self, data: ToolCreate) -> ToolItem:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO tools (
                    name, category, billing_cycle, amount, currency,
                    weekly_uses, config_hours, work_hours, tags_json,
                    status, notes, purchase_date, next_renewal_date,
                    auto_renew, expected_lifespan_months, is_essential,
                    is_irreplaceable, bundle_group, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data.name,
                    data.category,
                    data.billing_cycle,
                    data.amount,
                    data.currency,
                    data.weekly_uses,
                    data.config_hours,
                    data.work_hours,
                    json.dumps(data.tags, ensure_ascii=False),
                    data.status,
                    data.notes,
                    data.purchase_date,
                    data.next_renewal_date,
                    1 if data.auto_renew else 0,
                    data.expected_lifespan_months,
                    1 if data.is_essential else 0,
                    1 if data.is_irreplaceable else 0,
                    data.bundle_group,
                    data.source,
                    now,
                    now,
                ),
            )
            new_id = int(cursor.lastrowid)
            row = conn.execute("SELECT * FROM tools WHERE id = ?", (new_id,)).fetchone()
        return self._row_to_tool(row)

    def create_tools_bulk(self, items: List[ToolCreate]) -> List[ToolItem]:
        created: List[ToolItem] = []
        now = utc_now_iso()
        with self.db.transaction() as conn:
            for data in items:
                cursor = conn.execute(
                    """
                    INSERT INTO tools (
                        name, category, billing_cycle, amount, currency,
                        weekly_uses, config_hours, work_hours, tags_json,
                        status, notes, purchase_date, next_renewal_date,
                        auto_renew, expected_lifespan_months, is_essential,
                        is_irreplaceable, bundle_group, source, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        data.name,
                        data.category,
                        data.billing_cycle,
                        data.amount,
                        data.currency,
                        data.weekly_uses,
                        data.config_hours,
                        data.work_hours,
                        json.dumps(data.tags, ensure_ascii=False),
                        data.status,
                        data.notes,
                        data.purchase_date,
                        data.next_renewal_date,
                        1 if data.auto_renew else 0,
                        data.expected_lifespan_months,
                        1 if data.is_essential else 0,
                        1 if data.is_irreplaceable else 0,
                        data.bundle_group,
                        data.source,
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM tools WHERE id = ?", (cursor.lastrowid,)).fetchone()
                created.append(self._row_to_tool(row))
        return created

    def update_tool(self, tool_id: int, patch: ToolUpdate) -> Optional[ToolItem]:
        existing = self.get_tool(tool_id)
        if not existing:
            return None
        merged = existing.model_dump(exclude={"id", "created_at", "updated_at"})
        patch_data = patch.model_dump(exclude_unset=True)
        merged.update(patch_data)
        # A free item is normalized to amount ``0.00`` on creation.  When it
        # is switched to a paid cycle without a new amount, that sentinel must
        # become unknown rather than silently turning into a zero-cost paid
        # subscription.
        if (
            existing.billing_cycle == "free"
            and patch_data.get("billing_cycle") in {"monthly", "yearly", "one_time"}
            and "amount" not in patch_data
        ):
            merged["amount"] = None
        validated = ToolCreate(**merged)
        now = utc_now_iso()

        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE tools SET
                    name = ?, category = ?, billing_cycle = ?, amount = ?, currency = ?,
                    weekly_uses = ?, config_hours = ?, work_hours = ?, tags_json = ?,
                    status = ?, notes = ?, purchase_date = ?, next_renewal_date = ?,
                    auto_renew = ?, expected_lifespan_months = ?, is_essential = ?,
                    is_irreplaceable = ?, bundle_group = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    validated.name,
                    validated.category,
                    validated.billing_cycle,
                    validated.amount,
                    validated.currency,
                    validated.weekly_uses,
                    validated.config_hours,
                    validated.work_hours,
                    json.dumps(validated.tags, ensure_ascii=False),
                    validated.status,
                    validated.notes,
                    validated.purchase_date,
                    validated.next_renewal_date,
                    1 if validated.auto_renew else 0,
                    validated.expected_lifespan_months,
                    1 if validated.is_essential else 0,
                    1 if validated.is_irreplaceable else 0,
                    validated.bundle_group,
                    now,
                    tool_id,
                ),
            )
            row = conn.execute("SELECT * FROM tools WHERE id = ?", (tool_id,)).fetchone()
        return self._row_to_tool(row)

    def delete_tool(self, tool_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM tools WHERE id = ?", (tool_id,))
        return cur.rowcount > 0

    def clear_all_tools(self) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM tools")
        return cur.rowcount

    def export_data(self) -> Dict[str, Any]:
        tools = [t.model_dump(exclude={"id", "created_at", "updated_at"}) for t in self.list_tools()]
        settings = self.get_settings().model_dump()
        return {
            "schema_version": 1,
            "exported_at": utc_now_iso(),
            "settings": settings,
            "tools": tools,
        }

    def import_data(self, payload: Dict[str, Any], replace: bool = False) -> int:
        raw_tools = payload.get("tools")
        if not isinstance(raw_tools, list):
            raise ValueError("导入数据缺少有效的 tools 列表")
        validated = [ToolCreate(**item) for item in raw_tools]
        if replace:
            self.clear_all_tools()
        created = self.create_tools_bulk(validated)
        raw_settings = payload.get("settings")
        if isinstance(raw_settings, dict):
            try:
                self.save_settings(AppSettings(**raw_settings))
            except Exception:
                pass
        return len(created)

    # ------------------------------------------------------------------
    # Scan & Git Snapshots
    # ------------------------------------------------------------------
    def save_scan_snapshot(self, snapshot: ScanSnapshot) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO scan_snapshots (scanned_at, payload_json) VALUES (?, ?)",
                (snapshot.scanned_at, snapshot.model_dump_json()),
            )

    def get_latest_scan(self) -> Optional[ScanSnapshot]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM scan_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return ScanSnapshot.model_validate_json(row["payload_json"])

    def save_git_snapshot(self, snapshot: GitActivitySnapshot) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO git_snapshots (analyzed_at, window_days, payload_json) VALUES (?, ?, ?)",
                (snapshot.analyzed_at, snapshot.window_days, snapshot.model_dump_json()),
            )

    def get_latest_git_snapshot(self) -> Optional[GitActivitySnapshot]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM git_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return GitActivitySnapshot.model_validate_json(row["payload_json"])

    def clear_git_snapshots(self) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM git_snapshots")

    # ------------------------------------------------------------------
    # Audit History
    # ------------------------------------------------------------------
    def save_audit_history(
        self,
        archive_id: str,
        index_score: int,
        rank_title: str,
        monthly_recurring_cny: str,
        annual_recurring_cny: str,
        annual_saveable_cny: str,
        tool_count: int,
        active_paid_count: int,
        idle_count: int,
        roast_level: str,
        summary: Optional[Dict[str, Any]] = None,
    ) -> AuditHistoryItem:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_history (
                    archive_id, created_at, index_score, rank_title,
                    monthly_recurring_cny, annual_recurring_cny, annual_saveable_cny,
                    tool_count, active_paid_count, idle_count, roast_level, summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    archive_id,
                    now,
                    index_score,
                    rank_title,
                    monthly_recurring_cny,
                    annual_recurring_cny,
                    annual_saveable_cny,
                    tool_count,
                    active_paid_count,
                    idle_count,
                    roast_level,
                    json.dumps(summary or {}, ensure_ascii=False),
                ),
            )
            new_id = int(cur.lastrowid)
        return AuditHistoryItem(
            id=new_id,
            archive_id=archive_id,
            created_at=now,
            index_score=index_score,
            rank_title=rank_title,
            monthly_recurring_cny=monthly_recurring_cny,
            annual_recurring_cny=annual_recurring_cny,
            annual_saveable_cny=annual_saveable_cny,
            tool_count=tool_count,
            active_paid_count=active_paid_count,
            idle_count=idle_count,
            roast_level=roast_level,  # type: ignore[arg-type]
        )

    def list_audit_history(self, limit: int = 20) -> List[AuditHistoryItem]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            AuditHistoryItem(
                id=int(r["id"]),
                archive_id=r["archive_id"],
                created_at=r["created_at"],
                index_score=int(r["index_score"]),
                rank_title=r["rank_title"],
                monthly_recurring_cny=r["monthly_recurring_cny"],
                annual_recurring_cny=r["annual_recurring_cny"],
                annual_saveable_cny=r["annual_saveable_cny"],
                tool_count=int(r["tool_count"]),
                active_paid_count=int(r["active_paid_count"]),
                idle_count=int(r["idle_count"]),
                roast_level=r["roast_level"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def get_settings(self) -> AppSettings:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT value_json FROM settings WHERE key = 'app_settings'").fetchone()
        if not row:
            return AppSettings()
        try:
            return AppSettings.model_validate_json(row["value_json"])
        except Exception:
            return AppSettings()

    def save_settings(self, settings: AppSettings) -> AppSettings:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value_json) VALUES ('app_settings', ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (settings.model_dump_json(),),
            )
        return settings

    # ------------------------------------------------------------------
    # Demo Mode Seeding (isolated DB)
    # ------------------------------------------------------------------
    def seed_demo_data(self, force: bool = False) -> None:
        if not force and self.list_tools():
            return
        presets_path = get_resources_dir() / "presets.json"
        data = json.loads(presets_path.read_text(encoding="utf-8"))
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM tools")
            conn.execute("DELETE FROM git_snapshots")
            conn.execute("DELETE FROM scan_snapshots")
            conn.execute("DELETE FROM audit_history")

        demo_tools = [ToolCreate(**item, source="demo") for item in data.get("demo_inventory", [])]
        self.create_tools_bulk(demo_tools)

        demo_git = data.get("demo_git_activity")
        if demo_git:
            git_snap = GitActivitySnapshot(
                analyzed_at=utc_now_iso(),
                window_days=demo_git["window_days"],
                git_available=True,
                repo_count=demo_git["repo_count"],
                valid_repo_count=demo_git["repo_count"],
                total_commits=demo_git["total_commits"],
                active_days=demo_git["active_days"],
                avg_commits_per_day=demo_git["avg_commits_per_day"],
                longest_streak_days=demo_git["longest_streak_days"],
                last_commit_at=demo_git["last_commit_at"],
                repos=demo_git["repos"],
            )
            self.save_git_snapshot(git_snap)

        # 插入两条演示历史记录，展示趋势曲线效果
        self.save_audit_history(
            archive_id="PA-2026-DEMO01",
            index_score=86,
            rank_title="配置大宗师",
            monthly_recurring_cny="1082.50",
            annual_recurring_cny="12990.00",
            annual_saveable_cny="9420.00",
            tool_count=21,
            active_paid_count=13,
            idle_count=11,
            roast_level="normal",
        )
        self.save_audit_history(
            archive_id="PA-2026-DEMO02",
            index_score=81,
            rank_title="配置大宗师",
            monthly_recurring_cny="968.25",
            annual_recurring_cny="11619.00",
            annual_saveable_cny="7860.00",
            tool_count=19,
            active_paid_count=11,
            idle_count=10,
            roast_level="normal",
        )
