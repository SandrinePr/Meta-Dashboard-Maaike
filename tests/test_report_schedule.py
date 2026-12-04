"""Report day parsing, idempotent schedule and simulated feedback. No paid AI."""

from __future__ import annotations

import sqlite3
from datetime import date

from maaike.prompt_settings import active_prompt_text, save_prompt_override
from maaike.report_day import parse_generation_day, record_due_runs, schedules_from_prompts
from maaike.report_feedback import apply_feedback, list_chat, regenerate_report
from maaike.reports import ensure_report_tables


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return conn


def test_analysis_window_is_not_a_generation_day() -> None:
    text = (
        "Een klantrapport voor maand M analyseert de periode van de 21e t/m de 20e. "
        "Vergelijk met de 21e van maand M-2 t/m de 20e van maand M-1."
    )
    assert parse_generation_day(text) is None


def test_prompt_day_updates_the_plan() -> None:
    conn = _conn()
    save_prompt_override(conn, "client_report", body_text="Genereer het klantrapport iedere 24e van de maand.")
    save_prompt_override(conn, "trend_report", body_text="Dit trendrapport noemt alleen de analyseperiode 21e t/m 20e.")
    first = schedules_from_prompts(conn, today=date(2026, 12, 4))
    assert first["client"]["day"] == 24
    assert first["client"]["next_date"] == "2026-12-24"
    assert first["trend"]["planned"] is False
    assert "nog geen rapportagedag" in first["trend"]["message"]
    save_prompt_override(conn, "client_report", body_text="Genereer het klantrapport iedere 22e van de maand.")
    second = schedules_from_prompts(conn, today=date(2026, 12, 4))
    assert second["client"]["day"] == 22
    assert second["client"]["next_date"] == "2026-12-22"
    assert conn.execute("SELECT COUNT(*) FROM maaike_prompt_versions").fetchone()[0] == 1


def test_due_run_is_stored_once_and_does_not_call_ai() -> None:
    conn = _conn()
    save_prompt_override(conn, "client_report", body_text="Rapportagedag: 4")
    save_prompt_override(conn, "trend_report", body_text="Rapportagedag is 4")
    first = record_due_runs(conn, today=date(2026, 12, 4))
    second = record_due_runs(conn, today=date(2026, 12, 4))
    assert first["paid_ai"] is False
    assert len(first["created"]) == 2
    assert second["created"] == []
    assert len(second["already"]) == 2
    assert conn.execute("SELECT COUNT(*) FROM report_auto_runs").fetchone()[0] == 2


def _report(conn) -> int:
    ensure_report_tables(conn)
    cur = conn.execute(
        """
        INSERT INTO client_reports (
            client_id, report_type, period_year, period_month, title, status, version,
            prompt_version, provider, model, input_snapshot_json, sources_json, body_json,
            estimate_json, usage_json, error_text, is_mock, notes_json, created_at, updated_at
        ) VALUES (1, 'client', 2026, 11, 'Red Rock november', 'completed', 1, 'v', '', '',
                  '{}', '[]', '{"hoofdstuk":"omzet steeg"}', '{}', '{}', '', 0, '[]', 't', 't')
        """
    )
    return int(cur.lastrowid)


def test_feedback_saves_prompt_and_keeps_pdf_until_checked() -> None:
    conn = _conn()
    report_id = _report(conn)
    save_prompt_override(conn, "client_report", body_text="Schrijf bondig.")
    off = apply_feedback(conn, 1, report_id, message="Noem de haak vaker.", update_pdf=False)
    assert off["paid_ai"] is False
    assert off["action"] == "prompt_only"
    assert off["new_report_id"] is None
    assert "haak" in active_prompt_text(conn, "client_report")["body_text"]
    assert conn.execute("SELECT COUNT(*) FROM client_reports").fetchone()[0] == 1
    assert len(list_chat(conn, report_id)) == 2
    on = apply_feedback(conn, 1, report_id, message="Maak de conclusie korter.", update_pdf=True)
    assert on["new_report_id"]
    assert conn.execute("SELECT COUNT(*) FROM client_reports").fetchone()[0] == 2
    old = conn.execute("SELECT id FROM client_reports WHERE id = ?", (report_id,)).fetchone()
    assert old is not None


def test_regenerate_keeps_the_previous_version() -> None:
    conn = _conn()
    report_id = _report(conn)
    result = regenerate_report(conn, 1, report_id)
    assert result["paid_ai"] is False
    assert result["version"] == 2
    assert conn.execute("SELECT COUNT(*) FROM client_reports").fetchone()[0] == 2
