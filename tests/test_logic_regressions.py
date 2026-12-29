from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import ValidationError

from pencilcase_audit.app import create_app
from pencilcase_audit.core.billing import compute_billing
from pencilcase_audit.core.diagnosis import compute_equivalents, evaluate_achievements
from pencilcase_audit.storage.models import AuditHistoryItem, ToolCreate, ToolItem, ToolUpdate
from pencilcase_audit.storage.repository import AuditRepository


def make_tool(tool_id: int = 1, **kwargs) -> ToolItem:
    values = dict(
        id=tool_id,
        name=f"Tool {tool_id}",
        category="ai_llm",
        billing_cycle="monthly",
        amount="100.00",
        currency="CNY",
        weekly_uses=2.0,
        config_hours=1.0,
        work_hours=3.0,
        tags=[],
        status="active",
        notes="",
        expected_lifespan_months=36,
        is_essential=False,
        is_irreplaceable=False,
        bundle_group="",
        source="manual",
        created_at="2026-12-01T00:00:00+08:00",
        updated_at="2026-12-01T00:00:00+08:00",
    )
    values.update(kwargs)
    return ToolItem(**values)


def test_invalid_exchange_rate_does_not_crash_billing() -> None:
    summary = compute_billing([make_tool()], {"CNY": "Infinity"})
    assert summary.monthly_recurring_cny == 100


def test_unrepresentably_large_amount_is_a_validation_error() -> None:
    try:
        ToolCreate(name="Huge", amount="1e10000")
    except ValidationError:
        return
    raise AssertionError("an unrepresentably large amount must be rejected")


def test_free_to_paid_update_clears_free_amount_sentinel(tmp_path: Path) -> None:
    repo = AuditRepository.from_path(tmp_path / "ledger.sqlite3")
    created = repo.create_tool(ToolCreate(name="Free tool", billing_cycle="free"))

    updated = repo.update_tool(created.id, ToolUpdate(billing_cycle="monthly"))

    assert updated is not None
    assert updated.billing_cycle == "monthly"
    assert updated.amount is None
    assert compute_billing(repo.list_tools()).unknown_price_count == 1


def test_unknown_scan_import_is_not_marked_free(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "real.sqlite3", demo_db_path=tmp_path / "demo.sqlite3")
    client = TestClient(app)

    response = client.post(
        "/api/scan/import",
        json={
            "items": [
                {
                    "key": "logseq",
                    "name": "Logseq",
                    "category": "pkm",
                    "suggested_preset_id": None,
                    "tags": ["pkm", "notes"],
                }
            ]
        },
    )

    assert response.status_code == 201
    imported = response.json()["items"][0]
    assert imported["billing_cycle"] == "monthly"
    assert imported["amount"] is None
    report = client.get("/api/report").json()
    assert report["billing"]["unknown_price_count"] == 1


def test_bundle_primary_keeps_known_currency_cost() -> None:
    tools = [
        make_tool(1, name="Unknown package member", amount="100", currency="XYZ", bundle_group="pkg"),
        make_tool(2, name="Known package charge", amount="50", currency="CNY", bundle_group="pkg"),
    ]

    summary = compute_billing(tools)

    assert summary.monthly_recurring_cny == 50
    assert summary.by_tool_id[2].bundled_secondary is False
    assert summary.by_tool_id[1].bundled_secondary is True


def test_cancelled_bundle_secondary_is_not_counted_as_savings() -> None:
    tools = [
        make_tool(1, name="Active package charge", amount="50", bundle_group="pkg"),
        make_tool(2, name="Cancelled package member", amount="20", bundle_group="pkg", status="cancelled"),
    ]

    summary = compute_billing(tools)

    assert summary.cancelled_annual_saved_cny == 0
    assert summary.by_tool_id[2].bundled_secondary is True


def test_empty_equivalents_configuration_is_respected() -> None:
    assert compute_equivalents(1000, []) == []


def test_reformed_achievement_uses_latest_history_snapshot() -> None:
    billing = compute_billing([make_tool(1, amount="100")])
    history = [
        AuditHistoryItem(
            id=2,
            archive_id="newer",
            created_at="2026-12-29T10:00:00+08:00",
            index_score=20,
            rank_title="x",
            monthly_recurring_cny="120",
            annual_recurring_cny="1440",
            annual_saveable_cny="0",
            tool_count=1,
            active_paid_count=1,
            idle_count=0,
        ),
        AuditHistoryItem(
            id=1,
            archive_id="older",
            created_at="2026-12-28T10:00:00+08:00",
            index_score=80,
            rank_title="x",
            monthly_recurring_cny="1000",
            annual_recurring_cny="12000",
            annual_saveable_cny="0",
            tool_count=1,
            active_paid_count=1,
            idle_count=0,
        ),
    ]

    achievements = evaluate_achievements(billing, None, history)

    reformed = next(item for item in achievements if item.id == "reformed_minimalist")
    assert reformed.unlocked is False
