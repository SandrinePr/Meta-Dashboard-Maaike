import json
import sqlite3

from maaike.data_transfer import SECRET_TABLES
from maaike.repository import Client, meta_access
from maaike.token_vault import apply_snapshot, decrypt_vault, encrypt_vault, snapshot, vault_failure_message, vault_is_durable


def test_link_is_confirmed_only_when_the_vault_upload_succeeds():
    assert vault_is_durable({"pushed": True})
    assert vault_is_durable({"pushed": False, "reason": "unchanged"})
    assert vault_is_durable({"pushed": False, "reason": "persist_disabled"})
    assert not vault_is_durable({"pushed": False, "reason": "upload_failed"})
    message = vault_failure_message({"reason": "vault_key_missing"})
    assert "niet bevestigd" in message
    assert "vault_key_missing" in message


def test_tokens_survive_restart_and_stay_out_of_export(monkeypatch, tmp_path):
    monkeypatch.setenv("MAAIKE_TOKEN_VAULT_KEY", "test-vault-key-not-a-real-secret")
    conn = sqlite3.connect(tmp_path / "one.db")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE clients (
            id INTEGER PRIMARY KEY, name TEXT, meta_status TEXT, meta_page_id TEXT,
            meta_ig_user_id TEXT, meta_page_name TEXT, meta_ig_username TEXT,
            meta_connected_at TEXT, meta_token_expires_at TEXT, meta_status_detail TEXT,
            meta_last_checked_at TEXT
        );
        CREATE TABLE client_meta_secrets (
            client_id INTEGER PRIMARY KEY, user_access_token TEXT,
            page_access_token TEXT, updated_at TEXT
        );
        CREATE TABLE content_formats (id INTEGER, client_id INTEGER, name TEXT);
        CREATE TABLE content_pillars (id INTEGER, client_id INTEGER, name TEXT);
        CREATE TABLE posts (id INTEGER, client_id INTEGER);
        CREATE TABLE post_editorial (post_id INTEGER, hook TEXT, format_id INTEGER, pillar_id INTEGER);
        INSERT INTO clients (id, name, meta_status, meta_page_id, meta_ig_user_id, meta_page_name, meta_ig_username, meta_connected_at, meta_token_expires_at)
        VALUES (2, 'BBQube', 'connected', 'page-1', 'ig-1', 'Bbqube', 'bb_qube', '2026-12-03T10:00:00+00:00', '2027-02-01T00:00:00+00:00');
        INSERT INTO client_meta_secrets (client_id, user_access_token, page_access_token, updated_at)
        VALUES (2, 'user-token-FICTIEF', 'page-token-FICTIEF', '2026-12-03');
        """
    )
    from maaike.token_vault import vault_key

    blob = encrypt_vault(snapshot(conn), vault_key())
    encoded = json.dumps(blob)
    assert "FICTIEF" not in encoded
    conn.execute("DELETE FROM client_meta_secrets")
    conn.execute("UPDATE clients SET meta_page_id = NULL, meta_connected_at = NULL, meta_status = 'not_connected'")
    conn.commit()
    conn.close()

    restarted = sqlite3.connect(tmp_path / "one.db")
    restarted.row_factory = sqlite3.Row
    apply_snapshot(restarted, decrypt_vault(json.loads(encoded), vault_key()))
    row = restarted.execute("SELECT page_access_token, user_access_token FROM client_meta_secrets WHERE client_id = 2").fetchone()
    assert row["page_access_token"] == "page-token-FICTIEF"
    assert row["user_access_token"] == "user-token-FICTIEF"
    client = restarted.execute("SELECT * FROM clients WHERE id = 2").fetchone()
    assert client["meta_status"] == "connected"
    assert client["meta_page_id"] == "page-1"
    public = {k: client[k] for k in client.keys() if "token" not in k.lower()}
    assert "FICTIEF" not in json.dumps(dict(public))
    access = meta_access(
        restarted,
        Client(
            client_id=2,
            name="BBQube",
            meta_status=client["meta_status"],
            meta_status_detail=None,
            meta_page_name=client["meta_page_name"],
            meta_ig_username=client["meta_ig_username"],
            meta_connected_at=client["meta_connected_at"],
            meta_token_expires_at=client["meta_token_expires_at"],
            meta_last_checked_at=None,
        ),
    )
    assert "client_meta_secrets" in SECRET_TABLES
    assert "canva_oauth_secrets" in SECRET_TABLES
    assert access["own_posts"] is True
    assert "FICTIEF" not in json.dumps(access)
    restarted.close()
