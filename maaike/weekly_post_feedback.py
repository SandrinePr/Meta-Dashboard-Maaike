"""Weekly Claude insight and action for each client's own posts.

Runs Sunday 23:30 Europe/Amsterdam, after the Sunday post sync and the weekend
competitor crawls. If that sync is still running, the pass waits and a Monday
07:00 fallback tries once. Only posts from the previous 7 days that do not
already have an insight or action. Does not start when
MAAIKE_DISABLE_SCHEDULERS is set. Does not run on import.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
MAX_POSTS_PER_CLIENT = 12

_started = False
_start_lock = threading.Lock()
_job_lock = threading.Lock()
_last_event: dict[str, Any] = {
    "at": None,
    "action": "never",
    "detail": "Wekelijkse insight en actie is nog niet gestart.",
}


def _disabled() -> bool:
    return os.getenv("MAAIKE_DISABLE_SCHEDULERS", "0").strip().lower() in {"1", "true", "yes"}


def _ensure_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS weekly_post_feedback_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_key TEXT NOT NULL,
            client_id INTEGER NOT NULL,
            post_count INTEGER NOT NULL DEFAULT 0,
            error_text TEXT NOT NULL DEFAULT '',
            finished_at TEXT NOT NULL
        )
        """
    )


def _week_key(moment: datetime) -> str:
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


def posts_due(conn, client_id: int, *, now: datetime | None = None) -> list[int]:
    moment = now or datetime.now(tz=timezone.utc)
    since = (moment - timedelta(days=7)).isoformat()
    rows = conn.execute(
        """
        SELECT p.id
        FROM posts p
        WHERE p.client_id = ?
          AND p.published_at >= ?
          AND lower(COALESCE(p.source_origin, '')) NOT LIKE 'business_discovery:%'
          AND lower(COALESCE(p.source_origin, '')) NOT LIKE 'competitor:%'
          AND NOT EXISTS (
            SELECT 1 FROM post_ai_analyses a
            WHERE a.post_id = p.id
              AND a.status = 'completed'
              AND (COALESCE(a.insight_text, '') <> '' OR COALESCE(a.action_text, '') <> '')
          )
          AND NOT EXISTS (
            SELECT 1 FROM post_assessments s
            WHERE s.post_id = p.id
              AND (COALESCE(s.insight_text, '') <> '' OR COALESCE(s.action_text, '') <> '')
          )
        ORDER BY p.published_at DESC
        LIMIT ?
        """,
        (client_id, since, MAX_POSTS_PER_CLIENT),
    ).fetchall()
    return [int(row["id"]) for row in rows]


def _sunday_sync_busy(conn) -> bool:
    """True while the Sunday fetch still has to finish or resume."""
    try:
        row = conn.execute(
            "SELECT status FROM sunday_fetch_run ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except Exception:
        return False
    if row is None:
        return False
    return str(row["status"] or "") in {"running", "resume"}


def run_weekly_post_feedback(*, now: datetime | None = None) -> dict[str, Any]:
    """One pass over all clients. Safe to call again in the same ISO week: already recorded clients are skipped."""
    if _disabled():
        detail = "MAAIKE_DISABLE_SCHEDULERS actief. Er is geen insight of actie aangevraagd."
        _last_event.update({"at": datetime.now(tz=AMSTERDAM).isoformat(), "action": "disabled_by_env", "detail": detail})
        return {"ok": False, "skipped": True, "detail": detail}
    if not _job_lock.acquire(blocking=False):
        return {"ok": False, "skipped": True, "detail": "Er loopt al een wekelijkse ronde."}

    from maaike.claude_analysis import ensure_analysis_tables, run_claude_post_analysis
    from maaike.db import transaction
    from maaike.repository import list_clients

    moment = now or datetime.now(tz=AMSTERDAM)
    week = _week_key(moment)
    done: list[dict[str, Any]] = []
    try:
        with transaction() as conn:
            if _sunday_sync_busy(conn):
                detail = "Zondagse synchronisatie is nog niet klaar. De insight-ronde wacht."
                _last_event.update({"at": datetime.now(tz=AMSTERDAM).isoformat(), "action": "waiting_for_sync", "detail": detail})
                return {"ok": False, "skipped": True, "detail": detail}
        with transaction() as conn:
            _ensure_table(conn)
            ensure_analysis_tables(conn)
            clients = list_clients(conn)
        for client in clients:
            with transaction() as conn:
                _ensure_table(conn)
                already = conn.execute(
                    "SELECT 1 FROM weekly_post_feedback_runs WHERE week_key = ? AND client_id = ? AND error_text = ''",
                    (week, client.id),
                ).fetchone()
                if already:
                    continue
                due = posts_due(conn, client.id, now=moment)
            errors: list[str] = []
            written = 0
            for post_id in due:
                try:
                    with transaction() as conn:
                        run_claude_post_analysis(conn, client.id, post_id)
                    written += 1
                except Exception as exc:
                    errors.append(f"post {post_id}: {exc}")
                    logger.exception("weekly insight failed client=%s post=%s", client.id, post_id)
                    if len(errors) >= 3:
                        break
            with transaction() as conn:
                _ensure_table(conn)
                conn.execute(
                    """
                    INSERT INTO weekly_post_feedback_runs (week_key, client_id, post_count, error_text, finished_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (week, client.id, written, "; ".join(errors)[:500], datetime.now(tz=timezone.utc).isoformat()),
                )
            done.append({"client_id": client.id, "name": client.name, "written": written, "errors": errors})
        detail = f"Week {week}: {sum(item['written'] for item in done)} posts bij {len(done)} klanten."
        _last_event.update({"at": datetime.now(tz=AMSTERDAM).isoformat(), "action": "completed", "detail": detail})
        return {"ok": True, "week": week, "clients": done, "detail": detail}
    finally:
        _job_lock.release()


def start_weekly_post_feedback() -> None:
    """Register the Sunday job and a Monday fallback. Does not run a pass immediately."""
    global _started
    if _disabled():
        _last_event.update(
            {
                "at": datetime.now(tz=AMSTERDAM).isoformat(),
                "action": "disabled_by_env",
                "detail": "MAAIKE_DISABLE_SCHEDULERS actief.",
            }
        )
        return
    with _start_lock:
        if _started:
            return
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger

        sched = BackgroundScheduler(timezone=AMSTERDAM)
        sched.add_job(
            run_weekly_post_feedback,
            CronTrigger(day_of_week="sun", hour=23, minute=30, timezone=AMSTERDAM),
            id="weekly_post_insight_action",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        sched.add_job(
            run_weekly_post_feedback,
            CronTrigger(day_of_week="mon", hour=7, minute=0, timezone=AMSTERDAM),
            id="weekly_post_insight_action_fallback",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        sched.start()
        _started = True
        _last_event.update(
            {
                "at": datetime.now(tz=AMSTERDAM).isoformat(),
                "action": "scheduled",
                "detail": "Elke zondag om 23:30, na de synchronisatie. Maandag 07:00 alleen als de zondagse ronde nog niet klaar was. Er is nu geen ronde gestart.",
            }
        )
