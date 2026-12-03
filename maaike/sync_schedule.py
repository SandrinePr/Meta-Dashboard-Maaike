"""Wake-safe sync plan for client posts and competitors.

The web process on Render Free sleeps, so a cron tick inside the process is not
enough. GitHub Actions wakes the service and calls the secured trigger.
This module decides what is actually due in Europe/Amsterdam, including
summer and winter time, missed runs, and retries. It never calls Meta itself:
callers pass fetch and crawl functions. Tests pass fakes.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
WORK_START_HOUR = 8
WORK_END_HOUR = 18
RETRY_GAP = timedelta(hours=6)
MAX_ATTEMPTS = 4
COMPETITOR_INTERVAL = timedelta(days=7)
LOCK_MINUTES = 50

FetchClient = Callable[[int], dict]
CrawlCompetitor = Callable[[int, str], dict]


def scheduler_enabled() -> bool:
    """True only when ENABLE_SCHEDULER is explicitly on. Default is off."""
    return os.getenv("ENABLE_SCHEDULER", "0").strip().lower() in {"1", "true", "yes"}


def ensure_tables(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_item_state (
            item_key TEXT PRIMARY KEY,
            last_attempt_at TEXT,
            last_success_at TEXT,
            last_status TEXT NOT NULL DEFAULT '',
            attempt_count INTEGER NOT NULL DEFAULT 0,
            detail TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_lock (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            held_until TEXT,
            owner TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_run_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            status TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            detail_json TEXT NOT NULL DEFAULT '{}'
        )
        """
    )


def _moment(now: datetime | None) -> datetime:
    moment = now or datetime.now(AMSTERDAM)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=AMSTERDAM)
    return moment.astimezone(AMSTERDAM)


def _parse(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=AMSTERDAM)
    return parsed.astimezone(AMSTERDAM)


def is_off_hours(moment: datetime) -> bool:
    if moment.weekday() >= 5:
        return True
    return moment.hour < WORK_START_HOUR or moment.hour >= WORK_END_HOUR


def latest_occurrence(moment: datetime, weekday: int, time_local: str) -> datetime:
    hour, minute = (int(part) for part in time_local.split(":"))
    days_back = (moment.weekday() - int(weekday)) % 7
    target = (moment - timedelta(days=days_back)).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if target > moment:
        target -= timedelta(days=7)
    return target


def _slots(conn) -> list[tuple[int, str, bool]]:
    from maaike.sunday_fetch import ensure_tables as ensure_sunday

    ensure_sunday(conn)
    row = conn.execute("SELECT time_local, paused FROM sunday_fetch_schedule WHERE id = 1").fetchone()
    slots = [(6, str(row["time_local"] or "09:00"), not bool(row["paused"]))]
    for extra in conn.execute(
        "SELECT weekday, time_local, paused FROM sunday_fetch_extra ORDER BY id"
    ):
        slots.append((int(extra["weekday"]) % 7, str(extra["time_local"]), not bool(extra["paused"])))
    return slots


def _active_slot_start(conn, moment: datetime) -> datetime | None:
    starts = [
        latest_occurrence(moment, weekday, time_local)
        for weekday, time_local, active in _slots(conn)
        if active
    ]
    if not starts:
        return None
    return max(starts)


def _next_slot(conn, moment: datetime) -> datetime | None:
    candidates: list[datetime] = []
    for weekday, time_local, active in _slots(conn):
        if not active:
            continue
        latest = latest_occurrence(moment, weekday, time_local)
        upcoming = latest if latest > moment else latest + timedelta(days=7)
        candidates.append(upcoming)
    if not candidates:
        return None
    return min(candidates)


def _clients(conn) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, name, meta_status, meta_connected_at, meta_page_name, last_fetch_at
        FROM clients
        ORDER BY id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _verified(client: dict) -> bool:
    return bool(
        str(client.get("meta_status") or "") == "connected"
        and str(client.get("meta_connected_at") or "").strip()
        and str(client.get("meta_page_name") or "").strip()
    )


def _competitors(conn) -> list[tuple[int, str]]:
    try:
        rows = conn.execute(
            "SELECT client_id, competitors_json FROM client_comparison_preferences"
        ).fetchall()
    except Exception:
        return []
    found: list[tuple[int, str]] = []
    for row in rows:
        try:
            names = json.loads(row["competitors_json"] or "[]")
        except json.JSONDecodeError:
            names = []
        for name in names:
            clean = str(name or "").strip().lstrip("@").lower()
            if clean:
                found.append((int(row["client_id"]), clean))
    return found


def _state(conn, key: str) -> dict | None:
    row = conn.execute("SELECT * FROM sync_item_state WHERE item_key = ?", (key,)).fetchone()
    return dict(row) if row else None


def _due_client(conn, client: dict, moment: datetime, slot_start: datetime | None) -> str | None:
    if not _verified(client):
        return None
    state = _state(conn, f"client:{int(client['id'])}")
    last_success = _parse(state.get("last_success_at") if state else None) or _parse(client.get("last_fetch_at"))
    last_attempt = _parse(state.get("last_attempt_at") if state else None)
    attempts = int(state.get("attempt_count") or 0) if state else 0
    if last_attempt and state and state.get("last_status") == "failed":
        if moment - last_attempt < RETRY_GAP:
            return None
        if attempts >= MAX_ATTEMPTS and slot_start and last_attempt >= slot_start:
            return None
    never = last_success is None
    if never:
        return "initial"
    if slot_start and (last_success is None or last_success < slot_start):
        return "weekly"
    return None


def _due_competitor(conn, client_id: int, username: str, moment: datetime) -> bool:
    state = _state(conn, f"competitor:{client_id}:{username}")
    last_success = _parse(state.get("last_success_at") if state else None)
    last_attempt = _parse(state.get("last_attempt_at") if state else None)
    attempts = int(state.get("attempt_count") or 0) if state else 0
    overdue = last_success is None or moment - last_success >= COMPETITOR_INTERVAL
    if not overdue:
        return False
    missed_week = last_success is not None and moment - last_success >= COMPETITOR_INTERVAL + timedelta(days=1)
    if not is_off_hours(moment) and not missed_week:
        return False
    if last_attempt and state and state.get("last_status") == "failed":
        if moment - last_attempt < RETRY_GAP:
            return False
        if attempts >= MAX_ATTEMPTS and last_attempt > (last_success or datetime.min.replace(tzinfo=AMSTERDAM)):
            if moment - last_attempt < timedelta(days=7):
                return False
    return True


def describe_plan(conn, now: datetime | None = None) -> dict[str, Any]:
    ensure_tables(conn)
    moment = _moment(now)
    slot = _active_slot_start(conn, moment)
    nxt = _next_slot(conn, moment)
    clients = []
    for client in _clients(conn):
        reason = None if not _verified(client) else _due_client(conn, client, moment, slot)
        clients.append(
            {
                "id": int(client["id"]),
                "name": client["name"],
                "verified": _verified(client),
                "due": reason,
                "skipped": None if _verified(client) else "geen geldige koppeling",
            }
        )
    competitors = []
    for client_id, username in _competitors(conn):
        competitors.append(
            {
                "client_id": client_id,
                "username": username,
                "due": _due_competitor(conn, client_id, username, moment),
            }
        )
    last = conn.execute("SELECT at, status, message FROM sync_run_log ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "enabled": scheduler_enabled(),
        "timezone": "Europe/Amsterdam",
        "now": moment.isoformat(timespec="minutes"),
        "off_hours": is_off_hours(moment),
        "weekly_slot_started": slot.isoformat(timespec="minutes") if slot else None,
        "next_slot": nxt.isoformat(timespec="minutes") if nxt else None,
        "clients": clients,
        "competitors": competitors,
        "last_run": dict(last) if last else None,
        "meta_calls": 0,
    }


def _save_state(conn, key: str, moment: datetime, status: str, detail: str, success: bool) -> None:
    current = _state(conn, key)
    attempts = int(current.get("attempt_count") or 0) + 1 if current else 1
    if success:
        attempts = 0
    last_success = moment.isoformat(timespec="seconds") if success else (current.get("last_success_at") if current else None)
    conn.execute(
        """
        INSERT INTO sync_item_state (item_key, last_attempt_at, last_success_at, last_status, attempt_count, detail)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(item_key) DO UPDATE SET
            last_attempt_at = excluded.last_attempt_at,
            last_success_at = excluded.last_success_at,
            last_status = excluded.last_status,
            attempt_count = excluded.attempt_count,
            detail = excluded.detail
        """,
        (key, moment.isoformat(timespec="seconds"), last_success, status, attempts, detail[:400]),
    )


def _acquire(conn, moment: datetime, owner: str) -> bool:
    ensure_tables(conn)
    row = conn.execute("SELECT held_until FROM sync_lock WHERE id = 1").fetchone()
    held = _parse(row["held_until"]) if row else None
    if held and held > moment:
        return False
    until = (moment + timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds")
    if row is None:
        conn.execute("INSERT INTO sync_lock (id, held_until, owner) VALUES (1, ?, ?)", (until, owner))
    else:
        conn.execute("UPDATE sync_lock SET held_until = ?, owner = ? WHERE id = 1", (until, owner))
    return True


def _release(conn) -> None:
    conn.execute("UPDATE sync_lock SET held_until = NULL WHERE id = 1")


def run_due_sync(
    conn,
    now: datetime | None = None,
    *,
    fetch_client: FetchClient,
    crawl_competitor: CrawlCompetitor,
    owner: str = "schedule",
    ignore_enabled: bool = False,
) -> dict[str, Any]:
    """Run what is due. Returns without Meta calls when the scheduler is off."""
    ensure_tables(conn)
    moment = _moment(now)
    plan = describe_plan(conn, moment)
    if not ignore_enabled and not scheduler_enabled():
        plan["accepted"] = False
        plan["reason"] = "scheduler_disabled"
        plan["message"] = "ENABLE_SCHEDULER staat uit. Er is niets bij Meta opgehaald."
        return plan
    if not _acquire(conn, moment, owner):
        plan["accepted"] = False
        plan["reason"] = "already_running"
        plan["message"] = "Er loopt al een synchronisatie."
        return plan
    notes: list[str] = []
    fetched = 0
    crawled = 0
    try:
        slot = _active_slot_start(conn, moment)
        for client in _clients(conn):
            if not _verified(client):
                notes.append(f"{client['name']}: overgeslagen, geen geldige koppeling")
                continue
            reason = _due_client(conn, client, moment, slot)
            if not reason:
                continue
            key = f"client:{int(client['id'])}"
            try:
                result = fetch_client(int(client["id"])) or {}
                if result.get("error"):
                    raise RuntimeError(str(result["error"]))
                _save_state(conn, key, moment, "done", reason, True)
                fetched += 1
                notes.append(f"{client['name']}: posts en statistieken bijgewerkt")
            except Exception as exc:
                _save_state(conn, key, moment, "failed", str(exc), False)
                notes.append(f"{client['name']}: mislukt, volgende poging na 6 uur ({exc})")
        due_competitors = [
            (client_id, username)
            for client_id, username in _competitors(conn)
            if _due_competitor(conn, client_id, username, moment)
        ]
        due_competitors.sort(key=lambda item: (_state(conn, f"competitor:{item[0]}:{item[1]}") or {}).get("last_success_at") or "")
        if due_competitors:
            client_id, username = due_competitors[0]
            key = f"competitor:{client_id}:{username}"
            try:
                result = crawl_competitor(client_id, username) or {}
                if result.get("error"):
                    raise RuntimeError(str(result["error"]))
                _save_state(conn, key, moment, "done", "weekly", True)
                crawled += 1
                notes.append(f"@{username}: concurrent bijgewerkt")
            except Exception as exc:
                _save_state(conn, key, moment, "failed", str(exc), False)
                notes.append(f"@{username}: mislukt, volgende poging na 6 uur ({exc})")
        message = " · ".join(notes) if notes else "Niets verlopen"
        status = "done" if not any("mislukt" in note for note in notes) else "partial"
        conn.execute(
            "INSERT INTO sync_run_log (at, status, message, detail_json) VALUES (?, ?, ?, ?)",
            (moment.isoformat(timespec="seconds"), status, message[:500], json.dumps({"fetched": fetched, "crawled": crawled})),
        )
        view = describe_plan(conn, moment)
        view.update(
            {
                "accepted": True,
                "status": status,
                "message": message,
                "fetched_clients": fetched,
                "crawled_competitors": crawled,
                "meta_calls": fetched + crawled,
            }
        )
        return view
    finally:
        _release(conn)
