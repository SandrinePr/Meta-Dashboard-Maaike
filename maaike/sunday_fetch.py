"""Sunday fetch of own posts and competitor accounts.

One schedule row is created once. Later time changes are kept.
A run works in blocks of at most one hour and resumes from the saved cursor.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from maaike.meta_connect import MetaConnectError, MetaRateLimitError

AMSTERDAM = ZoneInfo("Europe/Amsterdam")


def _now_iso(moment: datetime | None = None) -> str:
    current = moment or datetime.now(AMSTERDAM)
    if current.tzinfo is None:
        current = current.replace(tzinfo=AMSTERDAM)
    return current.astimezone(AMSTERDAM).isoformat(timespec="minutes")


def ensure_tables(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sunday_fetch_schedule (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            time_local TEXT NOT NULL DEFAULT '09:00',
            paused INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sunday_fetch_extra (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            weekday INTEGER NOT NULL,
            time_local TEXT NOT NULL,
            paused INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sunday_fetch_run (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            status TEXT NOT NULL,
            cursor_json TEXT NOT NULL DEFAULT '{}',
            message TEXT NOT NULL DEFAULT '',
            new_posts INTEGER NOT NULL DEFAULT 0,
            updated_posts INTEGER NOT NULL DEFAULT 0,
            next_resume_at TEXT,
            finished_at TEXT,
            source TEXT NOT NULL DEFAULT ''
        )
        """
    )
    row = conn.execute("SELECT id FROM sunday_fetch_schedule WHERE id = 1").fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO sunday_fetch_schedule (id, time_local, paused, updated_at) VALUES (1, '09:00', 0, ?)",
            (_now_iso(),),
        )


def schedule_view(conn, *, now: datetime | None = None) -> dict:
    ensure_tables(conn)
    row = conn.execute("SELECT time_local, paused FROM sunday_fetch_schedule WHERE id = 1").fetchone()
    run = conn.execute(
        "SELECT * FROM sunday_fetch_run ORDER BY id DESC LIMIT 1"
    ).fetchone()
    extras = [
        dict(item)
        for item in conn.execute(
            "SELECT id, label, weekday, time_local, paused FROM sunday_fetch_extra ORDER BY id"
        )
    ]
    moment = now or datetime.now(AMSTERDAM)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=AMSTERDAM)
    message = "Nog nooit opgehaald"
    if run is not None:
        message = str(run["message"] or message)
    view = {
        "label": "Elke zondag ophalen",
        "time": str(row["time_local"] or "09:00"),
        "paused": bool(row["paused"]),
        "next_run": _next_sunday(moment, str(row["time_local"] or "09:00"), bool(row["paused"])),
        "message": message,
        "status": str(run["status"]) if run else "never",
        "new_posts": int(run["new_posts"]) if run else 0,
        "updated_posts": int(run["updated_posts"]) if run else 0,
        "source": str(run["source"]) if run else "",
        "next_resume_at": str(run["next_resume_at"] or "") if run else "",
        "extras": extras,
    }
    return _with_planner(conn, view, moment)


def _with_planner(conn, view: dict, moment: datetime) -> dict:
    try:
        from maaike.sync_schedule import describe_plan

        plan = describe_plan(conn, moment)
    except Exception:
        return view
    view["scheduler_enabled"] = plan.get("enabled")
    view["planner_next"] = plan.get("next_slot")
    view["next_wake"] = plan.get("next_wake")
    view["execution_note"] = plan.get("execution_note")
    view["items"] = {
        "clients": plan.get("clients") or [],
        "competitors": plan.get("competitors") or [],
    }
    view["last_sync"] = plan.get("last_run")
    view["due_clients"] = [item["name"] for item in plan.get("clients") or [] if item.get("due")]
    view["due_competitors"] = [
        item["username"] for item in plan.get("competitors") or [] if item.get("due")
    ]
    if plan.get("next_wake"):
        view["next_run"] = plan["next_wake"]
    return view


def save_schedule(conn, *, time_local: str | None = None, paused: bool | None = None) -> dict:
    ensure_tables(conn)
    current = conn.execute("SELECT time_local, paused FROM sunday_fetch_schedule WHERE id = 1").fetchone()
    new_time = str(time_local or current["time_local"] or "09:00")
    if len(new_time) == 4:
        new_time = f"0{new_time}"
    if not _valid_time(new_time):
        raise ValueError("Kies een tijd als uu:mm.")
    new_paused = int(current["paused"] if paused is None else bool(paused))
    if new_time != current["time_local"] or new_paused != int(current["paused"]):
        conn.execute(
            "UPDATE sunday_fetch_schedule SET time_local = ?, paused = ?, updated_at = ? WHERE id = 1",
            (new_time, new_paused, _now_iso()),
        )
    return schedule_view(conn)


def add_extra(conn, *, label: str, weekday: int, time_local: str) -> dict:
    ensure_tables(conn)
    if not _valid_time(time_local):
        raise ValueError("Kies een tijd als uu:mm.")
    conn.execute(
        "INSERT INTO sunday_fetch_extra (label, weekday, time_local, paused) VALUES (?, ?, ?, 0)",
        (label.strip() or "Eigen planning", int(weekday) % 7, time_local),
    )
    return schedule_view(conn)


def run_fetch(
    conn,
    *,
    now: datetime | None = None,
    block_seconds: int = 3600,
    page_budget: int | None = None,
    local_pages: dict | None = None,
    force: bool = False,
) -> dict:
    """Run one block. local_pages is only for the local test clock, not a live Meta call."""
    ensure_tables(conn)
    moment = now or datetime.now(AMSTERDAM)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=AMSTERDAM)
    moment = moment.astimezone(AMSTERDAM)
    plan = conn.execute("SELECT time_local, paused FROM sunday_fetch_schedule WHERE id = 1").fetchone()
    active = conn.execute(
        "SELECT * FROM sunday_fetch_run WHERE status = 'running' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if active is not None and not force:
        return {**schedule_view(conn, now=moment), "accepted": False, "message": str(active["message"])}

    waiting = conn.execute(
        """
        SELECT * FROM sunday_fetch_run
        WHERE status = 'resume' AND next_resume_at IS NOT NULL
        ORDER BY id DESC LIMIT 1
        """
    ).fetchone()
    resume_ready = False
    if waiting is not None:
        resume_at = datetime.fromisoformat(str(waiting["next_resume_at"]))
        if resume_at.tzinfo is None:
            resume_at = resume_at.replace(tzinfo=AMSTERDAM)
        resume_ready = force or moment >= resume_at
        if not resume_ready:
            view = schedule_view(conn, now=moment)
            view["message"] = f"Wachttijd · verder om {resume_at.strftime('%H:%M')}"
            view["accepted"] = False
            return view

    source = "lokale simulatie" if local_pages is not None else "Meta"
    cursor = {}
    run_id = None
    if waiting is not None and resume_ready:
        run_id = int(waiting["id"])
        cursor = json.loads(waiting["cursor_json"] or "{}")
    if run_id is None:
        if plan["paused"] and not force:
            view = schedule_view(conn, now=moment)
            view["accepted"] = False
            return view
        cursor = {"index": 0, "phase": "own", "page": 0, "done_clients": []}
        cur = conn.execute(
            """
            INSERT INTO sunday_fetch_run
                (started_at, status, cursor_json, message, source)
            VALUES (?, 'running', ?, 'Bezig met starten', ?)
            """,
            (_now_iso(moment), json.dumps(cursor), source),
        )
        run_id = int(cur.lastrowid)

    clients = [dict(row) for row in conn.execute("SELECT id, name FROM clients ORDER BY id")]
    started = datetime.now(AMSTERDAM)
    pages_used = 0
    new_posts = int(cursor.get("new_posts") or 0)
    updated_posts = int(cursor.get("updated_posts") or 0)
    notes: list[str] = list(cursor.get("notes") or [])
    index = int(cursor.get("index") or 0)

    while index < len(clients):
        if (datetime.now(AMSTERDAM) - started).total_seconds() >= block_seconds:
            break
        if page_budget is not None and pages_used >= page_budget:
            break
        client = clients[index]
        client_id = int(client["id"])
        name = str(client["name"])
        _write_run(conn, run_id, "running", cursor | {"index": index}, f"Bezig met {name} · Instagram", new_posts, updated_posts, None, source)
        try:
            if local_pages is not None:
                pages = local_pages.get(str(client_id)) or local_pages.get(client_id) or []
                page_index = int(cursor.get("page") or 0)
                if page_index < len(pages):
                    page = pages[page_index]
                    if page.get("error"):
                        notes.append(f"{name}: {page['error']}")
                        page_index = len(pages)
                    else:
                        new_posts += int(page.get("new") or 0)
                        updated_posts += int(page.get("updated") or 0)
                        page_index += 1
                        pages_used += 1
                    cursor["page"] = page_index
                    if page_index < len(pages) and page_budget is not None and pages_used >= page_budget:
                        break
                    if page_index < len(pages):
                        continue
                notes.append(f"{name}: lokale simulatie, geen Meta-oproep")
            else:
                before = _post_count(conn, client_id)
                from maaike.post_fetch import fetch_client_posts

                fetch_client_posts(client_id)
                after = _post_count(conn, client_id)
                added = max(0, after - before)
                new_posts += added
                updated_posts += 0 if added else 1
                note = f"{name}: {added} nieuwe posts"
                from maaike.competitor_scheduler import refresh_client_competitors

                try:
                    refresh_client_competitors(conn, client_id)
                except Exception as exc:
                    notes.append(f"{name} concurrenten: {exc}")
        except MetaRateLimitError as exc:
            resume = moment + timedelta(hours=1)
            cursor.update({"index": index, "new_posts": new_posts, "updated_posts": updated_posts, "notes": notes})
            _write_run(
                conn,
                run_id,
                "resume",
                cursor,
                f"Wachttijd van de bron · verder om {resume.strftime('%H:%M')}",
                new_posts,
                updated_posts,
                resume.isoformat(timespec="minutes"),
                source,
            )
            view = schedule_view(conn, now=moment)
            view["accepted"] = True
            return view
        except MetaConnectError as exc:
            notes.append(f"{name}: {exc}")
        except Exception as exc:
            notes.append(f"{name}: {exc}")
        index += 1
        cursor["page"] = 0

    cursor.update({"index": index, "new_posts": new_posts, "updated_posts": updated_posts, "notes": notes})
    if index < len(clients):
        resume = moment + timedelta(hours=1)
        message = f"Volgend uur verder bij {clients[index]['name']}"
        _write_run(conn, run_id, "resume", cursor, message, new_posts, updated_posts, resume.isoformat(timespec="minutes"), source)
    else:
        if source == "lokale simulatie":
            detail = "Klaar · lokale simulatie, geen posts opgeslagen"
        else:
            detail = f"Klaar · {new_posts} nieuwe posts"
            if updated_posts:
                detail += f" · {updated_posts} keer cijfers bijgewerkt"
        errors = [note for note in notes if "ontbreekt" in note.lower() or "niet gelukt" in note.lower()]
        if errors:
            detail += " · " + errors[-1]
        _write_run(conn, run_id, "done", cursor, detail, new_posts, updated_posts, None, source, finished=_now_iso(moment))
    view = schedule_view(conn, now=moment)
    view["accepted"] = True
    view["notes"] = notes
    return view


def maybe_due(conn, *, now: datetime | None = None) -> dict:
    moment = now or datetime.now(AMSTERDAM)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=AMSTERDAM)
    view = schedule_view(conn, now=moment)
    if view["status"] == "resume" and view["next_resume_at"]:
        return run_fetch(conn, now=moment, force=False)
    if view["paused"]:
        return view
    if moment.weekday() != 6:
        return view
    hour, minute = view["time"].split(":")
    start = moment.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    if moment < start:
        return view
    latest = conn.execute("SELECT started_at, status FROM sunday_fetch_run ORDER BY id DESC LIMIT 1").fetchone()
    if latest and str(latest["started_at"])[:10] == moment.date().isoformat() and latest["status"] == "done":
        return view
    return run_fetch(conn, now=moment, force=False)


def _write_run(conn, run_id, status, cursor, message, new_posts, updated_posts, resume, source, finished=None) -> None:
    current = conn.execute("SELECT status, message, cursor_json FROM sunday_fetch_run WHERE id = ?", (run_id,)).fetchone()
    payload = json.dumps(cursor)
    if current and current["status"] == status and current["message"] == message and current["cursor_json"] == payload:
        return
    conn.execute(
        """
        UPDATE sunday_fetch_run
        SET status = ?, cursor_json = ?, message = ?, new_posts = ?, updated_posts = ?,
            next_resume_at = ?, source = ?, finished_at = COALESCE(?, finished_at)
        WHERE id = ?
        """,
        (status, payload, message, new_posts, updated_posts, resume, source, finished, run_id),
    )


def _post_count(conn, client_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM posts WHERE client_id = ?", (client_id,)).fetchone()
    return int(row["n"])


def _local_pages(pages, start_page, used, budget):
    added = 0
    changed = 0
    index = start_page
    while index < len(pages):
        if budget is not None and used >= budget:
            break
        page = pages[index]
        added += int(page.get("new") or 0)
        changed += int(page.get("updated") or 0)
        used += 1
        index += 1
        if budget is not None:
            break
    return added, changed, used


def _next_sunday(moment: datetime, time_local: str, paused: bool) -> str:
    if paused:
        return "Gepauzeerd"
    hour, minute = time_local.split(":")
    days = (6 - moment.weekday()) % 7
    target = (moment + timedelta(days=days)).replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    if target <= moment:
        target += timedelta(days=7)
    return target.strftime("%A %d-%m-%Y %H:%M").replace("Sunday", "zondag")


def _valid_time(value: str) -> bool:
    parts = str(value or "").split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return False
    hour, minute = int(parts[0]), int(parts[1])
    return 0 <= hour <= 23 and 0 <= minute <= 59
