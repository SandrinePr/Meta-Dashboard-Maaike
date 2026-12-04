"""Read the report generation day from a saved prompt.

The analysis window (21e t/m 20e) is not a generation day. If the prompt
does not name a generation day, planning stays empty.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any

_WINDOW = re.compile(
    r"\d{1,2}e\s*(?:t/m|tot en met)\s*(?:de\s+)?\d{1,2}e",
    re.IGNORECASE,
)
_RULES = (
    re.compile(r"rapportagedag\s*(?:is\s*|:\s*)?(\d{1,2})", re.IGNORECASE),
    re.compile(r"(?:iedere|elke)\s+(\d{1,2})e", re.IGNORECASE),
    re.compile(
        r"(?:genereer(?:t|en)?|gegenereerd|gemaakt|opgesteld)\s+op\s+de\s+(\d{1,2})e?",
        re.IGNORECASE,
    ),
    re.compile(r"op\s+de\s+(\d{1,2})e\s+van\s+de\s+maand", re.IGNORECASE),
)


def _day(raw: str) -> int | None:
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return None
    if 1 <= number <= 31:
        return number
    return None


def parse_generation_day(text: str) -> int | None:
    """Return one explicit generation day, or None when it is absent or unclear."""
    cleaned = _WINDOW.sub(" ", str(text or ""))
    found: list[tuple[int, int]] = []
    for rule_index, rule in enumerate(_RULES):
        for match in rule.finditer(cleaned):
            number = _day(match.group(1))
            if number is not None:
                found.append((rule_index, number))
    if not found:
        return None
    preferred = [number for rule_index, number in found if rule_index == 0]
    chosen = preferred or [number for _rule, number in found]
    unique = set(chosen)
    if len(unique) != 1:
        return None
    return chosen[-1]


def next_generation_date(day: int | None, today: date) -> date | None:
    if day is None:
        return None
    year, month = today.year, today.month
    for _ in range(14):
        last = calendar.monthrange(year, month)[1]
        candidate_day = min(day, last)
        candidate = date(year, month, candidate_day)
        if candidate >= today:
            return candidate
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return None


def describe_schedule(text: str, *, today: date, label: str) -> dict[str, Any]:
    day = parse_generation_day(text)
    nxt = next_generation_date(day, today)
    if day is None:
        return {
            "label": label,
            "planned": False,
            "day": None,
            "next_date": None,
            "message": f"Voor {label} is nog geen rapportagedag ingesteld.",
        }
    return {
        "label": label,
        "planned": True,
        "day": day,
        "next_date": nxt.isoformat() if nxt else None,
        "message": f"Het volgende {label} wordt automatisch gegenereerd op {nxt.strftime('%d-%m-%Y')}.",
    }


def schedules_from_prompts(conn, *, today: date | None = None) -> dict[str, Any]:
    from maaike.prompt_settings import active_prompt_text

    moment = today or date.today()
    client = active_prompt_text(conn, "client_report")
    trend = active_prompt_text(conn, "trend_report")
    return {
        "client": describe_schedule(client.get("body_text") or "", today=moment, label="klantrapport"),
        "trend": describe_schedule(trend.get("body_text") or "", today=moment, label="algemeen trendrapport"),
        "paid_ai": False,
    }


def record_due_runs(conn, *, today: date) -> dict[str, Any]:
    """Remember that this month's run is due. Does not call paid AI and does not duplicate."""
    info = schedules_from_prompts(conn, today=today)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS report_auto_runs (
            run_key TEXT PRIMARY KEY,
            report_kind TEXT NOT NULL,
            planned_date TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    created: list[str] = []
    skipped: list[str] = []
    for kind, item in (("client", info["client"]), ("trend", info["trend"])):
        if not item["planned"] or item["next_date"] != today.isoformat():
            continue
        key = f"auto:{kind}:{today.year}-{today.month:02d}"
        existing = conn.execute(
            "SELECT run_key FROM report_auto_runs WHERE run_key = ?",
            (key,),
        ).fetchone()
        if existing:
            skipped.append(key)
            continue
        conn.execute(
            """
            INSERT INTO report_auto_runs (run_key, report_kind, planned_date, status, created_at)
            VALUES (?, ?, ?, 'wacht_op_betaalde_ai', ?)
            """,
            (key, kind, today.isoformat(), today.isoformat()),
        )
        created.append(key)
    return {"created": created, "already": skipped, "paid_ai": False}
