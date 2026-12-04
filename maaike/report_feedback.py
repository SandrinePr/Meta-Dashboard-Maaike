"""Report chat feedback. Local runs simulate Claude and never call a paid API."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from maaike.prompt_settings import active_prompt_text, save_prompt_override
from maaike.reports import _next_version, _now, _safe_json, ensure_report_tables


def _stamp() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")


def ensure_chat_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS report_chat_messages (
            id INTEGER PRIMARY KEY,
            report_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )


def list_chat(conn, report_id: int) -> list[dict[str, Any]]:
    ensure_chat_table(conn)
    rows = conn.execute(
        """
        SELECT role, body, created_at FROM report_chat_messages
        WHERE report_id = ? ORDER BY id
        """,
        (report_id,),
    ).fetchall()
    return [{"role": row["role"], "text": row["body"], "created_at": row["created_at"]} for row in rows]


def _add_message(conn, report_id: int, role: str, text: str) -> None:
    ensure_chat_table(conn)
    conn.execute(
        """
        INSERT INTO report_chat_messages (report_id, role, body, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (report_id, role, text, _now()),
    )


def simulated_prompt(current: str, feedback: str) -> str:
    note = f"Aanscherping ({_stamp()}): {feedback.strip()}"
    body = str(current or "").rstrip()
    if note in body:
        return body
    return f"{body}\n\n{note}".strip()


def _clone_report(conn, client_id: int, report_id: int, *, note: str) -> dict[str, Any]:
    ensure_report_tables(conn)
    row = conn.execute(
        "SELECT * FROM client_reports WHERE id = ? AND (client_id = ? OR report_type = 'trend')",
        (report_id, client_id),
    ).fetchone()
    if row is None:
        raise ValueError("Rapport niet gevonden.")
    version, _prev = _next_version(
        conn,
        int(row["client_id"]),
        str(row["report_type"]),
        int(row["period_year"]),
        int(row["period_month"]),
    )
    body = _safe_json(row["body_json"], {})
    if not isinstance(body, dict):
        body = {}
    notes = _safe_json(row["notes_json"], [])
    if not isinstance(notes, list):
        notes = []
    notes.append({"at": _now(), "note": note})
    body = {**body, "regenerated_without_paid_ai": True, "regenerate_note": note}
    now = _now()
    cur = conn.execute(
        """
        INSERT INTO client_reports (
            client_id, report_type, period_year, period_month, planning_year, planning_month,
            title, status, version, supersedes_id, prompt_version, provider, model,
            prepared_at, executed_at, input_snapshot_json, sources_json, body_json,
            estimate_json, usage_json, linked_trend_report_id, error_text, is_mock,
            notes_json, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 1, ?, ?, ?)
        """,
        (
            row["client_id"],
            row["report_type"],
            row["period_year"],
            row["period_month"],
            row["planning_year"],
            row["planning_month"],
            row["title"],
            row["status"] or "completed",
            version,
            int(row["id"]),
            row["prompt_version"],
            "simulate",
            "local",
            now,
            now,
            row["input_snapshot_json"] or "{}",
            row["sources_json"] or "[]",
            json.dumps(body, ensure_ascii=False),
            row["estimate_json"] or "{}",
            row["usage_json"] or "{}",
            row["linked_trend_report_id"],
            json.dumps(notes, ensure_ascii=False),
            now,
            now,
        ),
    )
    return {"id": int(cur.lastrowid), "version": version}


def apply_feedback(
    conn,
    client_id: int,
    report_id: int,
    *,
    message: str,
    update_pdf: bool = False,
) -> dict[str, Any]:
    """Sharpen the saved prompt. A new PDF version is only made when update_pdf is set.

    Paid AI stays off. The refinement is a stored note from the feedback text.
    """
    if os.getenv("MAAIKE_REPORT_CHAT_AI", "").strip() == "1":
        raise RuntimeError("Betaalde rapportchat is niet geactiveerd.")
    text = str(message or "").strip()
    if not text:
        raise ValueError("Typ eerst een vraag.")
    ensure_report_tables(conn)
    row = conn.execute(
        "SELECT report_type FROM client_reports WHERE id = ? AND (client_id = ? OR report_type = 'trend')",
        (report_id, client_id),
    ).fetchone()
    if row is None:
        raise ValueError("Rapport niet gevonden.")
    kind = "trend_report" if row["report_type"] == "trend" else "client_report"
    current = active_prompt_text(conn, kind)
    history = list_chat(conn, report_id)
    _add_message(conn, report_id, "user", text)
    refined = simulated_prompt(str(current.get("body_text") or ""), text)
    save_prompt_override(conn, kind, body_text=refined, version_tag=str(current.get("version_tag") or ""))
    action = "De rapportageprompt is aangescherpt en opgeslagen. De PDF is niet aangepast."
    new_report_id = None
    if update_pdf:
        cloned = _clone_report(
            conn,
            client_id,
            report_id,
            note=f"Nieuwe versie na feedback, zonder betaalde AI: {text[:240]}",
        )
        new_report_id = cloned["id"]
        action = (
            "De rapportageprompt is aangescherpt en opgeslagen. "
            f"Er is een nieuwe rapportversie gemaakt (#{new_report_id}). "
            "Er is geen betaalde AI-aanroep gedaan."
        )
    _add_message(conn, report_id, "assistant", action)
    return {
        "reply": action,
        "action": "prompt_and_pdf" if update_pdf else "prompt_only",
        "paid_ai": False,
        "history_count": len(history) + 2,
        "new_report_id": new_report_id,
        "messages": list_chat(conn, report_id),
    }


def regenerate_report(conn, client_id: int, report_id: int) -> dict[str, Any]:
    """New report version from the current one. No paid AI call."""
    cloned = _clone_report(
        conn,
        client_id,
        report_id,
        note="Opnieuw gegenereerd zonder betaalde AI. De vorige versie blijft staan.",
    )
    return {
        "report_id": cloned["id"],
        "version": cloned["version"],
        "paid_ai": False,
        "message": "Nieuwe versie opgeslagen. De vorige versie blijft staan. Er is geen betaalde AI-aanroep gedaan.",
    }
