"""Simulated sync planning. No Meta and no paid AI."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from maaike.sync_schedule import describe_plan, run_due_sync

AMSTERDAM_SUNDAY = datetime.fromisoformat("2026-12-06T09:05:00+01:00")
BEFORE_SUNDAY = datetime.fromisoformat("2026-12-06T08:30:00+01:00")
WEDNESDAY_WORK = datetime.fromisoformat("2026-12-09T10:00:00+01:00")
WEDNESDAY_NIGHT = datetime.fromisoformat("2026-12-09T22:15:00+01:00")


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE clients (
            id INTEGER PRIMARY KEY,
            name TEXT,
            meta_status TEXT,
            meta_connected_at TEXT,
            meta_page_name TEXT,
            meta_page_id TEXT,
            meta_ig_user_id TEXT,
            last_fetch_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE client_meta_secrets (
            client_id INTEGER PRIMARY KEY,
            page_access_token TEXT,
            user_access_token TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE client_comparison_preferences (
            client_id INTEGER PRIMARY KEY,
            competitors_json TEXT
        )
        """
    )
    return conn


def _client(conn, client_id, name, *, linked=True, fetched=None):
    conn.execute(
        """
        INSERT INTO clients (
            id, name, meta_status, meta_connected_at, meta_page_name, meta_page_id, meta_ig_user_id, last_fetch_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            client_id,
            name,
            "connected" if linked else "not_connected",
            "2026-12-01T10:00:00+01:00" if linked else None,
            name if linked else None,
            f"page-{client_id}" if linked else None,
            f"ig-{client_id}" if linked else None,
            fetched,
        ),
    )
    if linked:
        conn.execute(
            "INSERT INTO client_meta_secrets (client_id, page_access_token, user_access_token) VALUES (?, 'pagetoken', 'usertoken')",
            (client_id,),
        )


def test_missing_page_token_is_not_retried(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 2, "BBQube")
    conn.execute("DELETE FROM client_meta_secrets WHERE client_id = 2")
    seen = []
    result = run_due_sync(
        conn,
        AMSTERDAM_SUNDAY,
        fetch_client=lambda cid: seen.append(cid) or {},
        crawl_competitor=lambda *_: {},
    )
    assert seen == []
    assert result["fetched_clients"] == 0


def test_disabled_scheduler_makes_no_calls(monkeypatch):
    monkeypatch.delenv("ENABLE_SCHEDULER", raising=False)
    conn = _db()
    _client(conn, 1, "BBQube")
    calls = {"fetch": 0, "crawl": 0}

    def fetch(_client_id):
        calls["fetch"] += 1
        return {}

    def crawl(_client_id, _username):
        calls["crawl"] += 1
        return {}

    result = run_due_sync(conn, AMSTERDAM_SUNDAY, fetch_client=fetch, crawl_competitor=crawl)
    assert result["accepted"] is False
    assert result["reason"] == "scheduler_disabled"
    assert calls == {"fetch": 0, "crawl": 0}


def test_sunday_fetches_linked_clients_once_and_skips_unlinked(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-11-01T00:00:00+01:00")
    _client(conn, 2, "ZolderIdee", linked=False)
    seen = []

    def fetch(client_id):
        seen.append(client_id)
        return {"ok": True}

    first = run_due_sync(conn, AMSTERDAM_SUNDAY, fetch_client=fetch, crawl_competitor=lambda *_: {})
    second = run_due_sync(conn, AMSTERDAM_SUNDAY.replace(minute=20), fetch_client=fetch, crawl_competitor=lambda *_: {})
    assert seen == [1]
    assert first["fetched_clients"] == 1
    assert second["fetched_clients"] == 0
    assert any("ZolderIdee" in note for note in first["message"].split(" · ") or [first["message"]])


def test_before_sunday_slot_does_not_run_weekly(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-11-29T10:00:00+01:00")
    seen = []
    run_due_sync(conn, BEFORE_SUNDAY, fetch_client=lambda cid: seen.append(cid) or {}, crawl_competitor=lambda *_: {})
    assert seen == []


def test_new_client_is_fetched_on_the_next_trigger(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 3, "Nieuw", fetched=None)
    day, night = [], []
    run_due_sync(conn, WEDNESDAY_WORK, fetch_client=lambda cid: day.append(cid) or {}, crawl_competitor=lambda *_: {})
    run_due_sync(conn, WEDNESDAY_NIGHT, fetch_client=lambda cid: night.append(cid) or {}, crawl_competitor=lambda *_: {})
    assert day == [3]
    assert night == []


def test_missed_sunday_is_caught_up(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-11-01T00:00:00+01:00")
    seen = []
    monday = datetime.fromisoformat("2026-12-07T07:20:00+01:00")
    run_due_sync(conn, monday, fetch_client=lambda cid: seen.append(cid) or {}, crawl_competitor=lambda *_: {})
    assert seen == [1]


def test_failed_sync_retries_after_gap_not_immediately(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-11-01T00:00:00+01:00")
    calls = {"n": 0}

    def fetch(_client_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("tijdelijk niet bereikbaar")
        return {}

    first = run_due_sync(conn, AMSTERDAM_SUNDAY, fetch_client=fetch, crawl_competitor=lambda *_: {})
    again = run_due_sync(
        conn,
        AMSTERDAM_SUNDAY.replace(hour=10),
        fetch_client=fetch,
        crawl_competitor=lambda *_: {},
    )
    later = run_due_sync(
        conn,
        AMSTERDAM_SUNDAY.replace(hour=16),
        fetch_client=fetch,
        crawl_competitor=lambda *_: {},
    )
    assert first["fetched_clients"] == 0
    assert "mislukt" in first["message"]
    assert again["fetched_clients"] == 0
    assert later["fetched_clients"] == 1
    assert calls["n"] == 2


def test_one_competitor_per_wake_and_new_one_is_included(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-12-06T09:10:00+01:00")
    conn.execute(
        "INSERT INTO client_comparison_preferences (client_id, competitors_json) VALUES (1, ?)",
        ('["alfa", "beta"]',),
    )
    crawled = []

    def crawl(client_id, username):
        crawled.append((client_id, username))
        return {}

    run_due_sync(conn, WEDNESDAY_NIGHT, fetch_client=lambda *_: {}, crawl_competitor=crawl)
    assert crawled == [(1, "alfa"), (1, "beta")]


def test_long_run_renews_the_lock(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-11-01T00:00:00+01:00")
    from maaike.sync_schedule import _parse

    def fetch(_client_id):
        row = conn.execute("SELECT held_until FROM sync_lock WHERE id = 1").fetchone()
        assert _parse(row["held_until"]) > datetime.now().astimezone()
        return {}

    result = run_due_sync(conn, AMSTERDAM_SUNDAY, fetch_client=fetch, crawl_competitor=lambda *_: {})
    assert result["accepted"] is True


def test_second_trigger_while_locked_does_not_fetch(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-11-01T00:00:00+01:00")
    from maaike.sync_schedule import _acquire, ensure_tables

    ensure_tables(conn)
    assert _acquire(conn, AMSTERDAM_SUNDAY, "other")
    seen = []
    result = run_due_sync(
        conn,
        AMSTERDAM_SUNDAY,
        fetch_client=lambda cid: seen.append(cid) or {},
        crawl_competitor=lambda *_: {},
    )
    assert result["reason"] == "already_running"
    assert seen == []


def test_capacity_covers_twenty_clients_in_summer_and_winter():
    from maaike.sync_schedule import weekly_wake_capacity

    for sample in (
        datetime.fromisoformat("2026-01-07T09:00:00+01:00"),
        datetime.fromisoformat("2026-07-08T09:00:00+02:00"),
    ):
        capacity = weekly_wake_capacity(sample)
        for clients, each in ((5, 6), (10, 6), (20, 6)):
            assert capacity["capacity"] >= clients * each, (sample, clients, capacity)


def test_client_chunk_resumes_after_interrupted_wake(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    for index in range(1, 7):
        _client(conn, index, f"Klant {index}", fetched="2026-11-01T00:00:00+01:00")
    seen = []
    run_due_sync(conn, AMSTERDAM_SUNDAY, fetch_client=lambda cid: seen.append(cid) or {}, crawl_competitor=lambda *_: {})
    run_due_sync(
        conn,
        AMSTERDAM_SUNDAY.replace(hour=22),
        fetch_client=lambda cid: seen.append(cid) or {},
        crawl_competitor=lambda *_: {},
    )
    assert seen == [1, 2, 3, 4, 5, 6]


def test_rate_limit_stops_the_rest_of_the_batch(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "1")
    conn = _db()
    _client(conn, 1, "Red Rock", fetched="2026-11-01T00:00:00+01:00")
    conn.execute(
        "INSERT INTO client_comparison_preferences (client_id, competitors_json) VALUES (1, ?)",
        ('["alfa", "beta", "gamma"]',),
    )
    crawled = []

    def crawl(_client_id, username):
        crawled.append(username)
        if username == "alfa":
            raise RuntimeError("Meta rate limit")
        return {}

    run_due_sync(conn, WEDNESDAY_NIGHT, fetch_client=lambda *_: {}, crawl_competitor=crawl)
    assert crawled == ["alfa"]


def test_custom_time_executes_on_the_following_wake(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "0")
    conn = _db()
    from maaike.sunday_fetch import ensure_tables, save_schedule

    ensure_tables(conn)
    view = save_schedule(conn, time_local="15:00", paused=False)
    assert view["planner_next"].startswith("2026-12-06T15:00") or "15:00" in view["time"]
    assert "wekker" in (view.get("execution_note") or "")
    assert view["next_run"] != view["planner_next"]


def test_boot_catchup_waits_until_after_office_hours() -> None:
    from maaike.competitor_scheduler import boot_catchup_should_run

    during = datetime.fromisoformat("2026-12-14T14:20:00+01:00")
    after = datetime.fromisoformat("2026-12-14T18:05:00+01:00")
    assert boot_catchup_should_run(during) is False
    assert boot_catchup_should_run(after) is True


def test_dashboard_plan_uses_saved_sunday_time(monkeypatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "0")
    conn = _db()
    from maaike.sunday_fetch import ensure_tables, save_schedule

    ensure_tables(conn)
    save_schedule(conn, time_local="10:30", paused=False)
    plan = describe_plan(conn, BEFORE_SUNDAY)
    assert plan["next_slot"].startswith("2026-12-06T10:30")
    assert plan["enabled"] is False
