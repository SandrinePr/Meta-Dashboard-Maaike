import json
import sqlite3

from maaike.db import initialize_database, transaction
from maaike.persist_remote import push_if_changed


def test_local_database_cannot_overwrite_production(monkeypatch, tmp_path):
    monkeypatch.setenv("MAAIKE_DATABASE_PATH", str(tmp_path / "local.db"))
    monkeypatch.setenv("MAAIKE_PERSIST_ENABLED", "1")
    monkeypatch.setenv("MAAIKE_PERSIST_BACKUP_URL", "https://api.github.com/repos/example/persist/contents/backup.json")
    monkeypatch.setenv("MAAIKE_PERSIST_TOKEN", "fake")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("MAAIKE_PERSIST_ALLOW_PUSH", raising=False)
    initialize_database()
    called = {"n": 0}
    monkeypatch.setattr("maaike.persist_remote._put_github", lambda *args, **kwargs: called.__setitem__("n", 1))
    with transaction() as conn:
        conn.execute("UPDATE clients SET name = 'Lokale wijziging' WHERE id = 1")
        result = push_if_changed(conn)
    assert result["reason"] == "local_push_blocked"
    assert called["n"] == 0


def test_unreadable_backup_is_not_replaced(monkeypatch, tmp_path):
    monkeypatch.setenv("MAAIKE_DATABASE_PATH", str(tmp_path / "local.db"))
    monkeypatch.setenv("MAAIKE_PERSIST_ENABLED", "1")
    monkeypatch.setenv("MAAIKE_PERSIST_BACKUP_URL", "https://api.github.com/repos/example/persist/contents/backup.json")
    monkeypatch.setenv("MAAIKE_PERSIST_TOKEN", "fake")
    monkeypatch.setenv("RENDER", "true")
    initialize_database()
    monkeypatch.setattr(
        "maaike.persist_remote._get_github",
        lambda url: {"ok": False, "reason": "network_error"},
    )
    monkeypatch.setattr(
        "maaike.persist_remote._put_github",
        lambda *args, **kwargs: {"ok": True},
    )
    with transaction() as conn:
        result = push_if_changed(conn)
    assert result["reason"] == "remote_unreadable"
    assert result["pushed"] is False


def test_user_edits_survive_restart_migration_and_local_copy(tmp_path):
    from maaike.prompt_settings import ensure_prompt_settings_table

    db = tmp_path / "prod.db"
    initialize_database(db)
    with transaction(db) as conn:
        ensure_prompt_settings_table(conn)
        conn.execute(
            "INSERT INTO maaike_prompt_settings (prompt_key, label, body_text, version_tag, updated_at, updated_by) VALUES ('client_report', 'Rapport', 'Maaike tekst', 'v1', '2026-12-03', 'maaike')"
        )
        conn.execute(
            "INSERT INTO posts (client_id, platform, external_id, published_at, content_kind, caption) VALUES (1, 'instagram', 'post-1', '2026-12-01T00:00:00+00:00', 'image', 'bewaard')"
        )
        conn.execute(
            "INSERT INTO post_metrics (post_id, metric_name, value, availability, source_name, measured_at) VALUES (1, 'likes', 4, 'measured', 'test', '2026-12-03')"
        )
    reopened = sqlite3.connect(db)
    reopened.row_factory = sqlite3.Row
    from maaike.migrate import apply_migrations

    apply_migrations(reopened)
    prompt = reopened.execute("SELECT body_text FROM maaike_prompt_settings").fetchone()[0]
    likes = reopened.execute("SELECT value FROM post_metrics").fetchone()[0]
    assert prompt == "Maaike tekst"
    assert likes == 4
    from maaike.data_transfer import apply_import, export_package

    package = export_package(reopened)
    raw = json.dumps(package)
    assert "page_access_token" not in raw
    copy = tmp_path / "copy.db"
    initialize_database(copy)
    with transaction(copy) as conn:
        apply_import(conn, package, overwrite=True)
    copied = sqlite3.connect(copy)
    assert copied.execute("SELECT body_text FROM maaike_prompt_settings").fetchone()[0] == "Maaike tekst"
    copied.execute("UPDATE maaike_prompt_settings SET body_text = 'alleen lokaal'")
    copied.commit()
    assert reopened.execute("SELECT body_text FROM maaike_prompt_settings").fetchone()[0] == "Maaike tekst"
