"""Encrypted copy of Meta and Canva tokens for Render Free.

The normal backup stays free of secrets. This vault is a separate file in the
same private persist location. Only ciphertext is uploaded. The key stays in
the Render environment and never goes into GitHub, logs, or API responses.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from typing import Any

from maaike.meta_connect import LOGIN_SCOPES

_VAULT_NAME = "hamster-token-vault.json"


def vault_key() -> bytes | None:
    raw = (os.getenv("MAAIKE_TOKEN_VAULT_KEY") or os.getenv("MAAIKE_SESSION_SECRET") or "").strip()
    if len(raw) < 16:
        return None
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_vault(payload: dict, key: bytes) -> dict[str, str]:
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    nonce = os.urandom(16)
    stream = _keystream(key, nonce, len(body))
    cipher = bytes(left ^ right for left, right in zip(body, stream))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return {
        "v": "1",
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(cipher).decode("ascii"),
        "mac": base64.b64encode(mac).decode("ascii"),
    }


def decrypt_vault(blob: dict, key: bytes) -> dict:
    nonce = base64.b64decode(blob["nonce"])
    cipher = base64.b64decode(blob["ciphertext"])
    mac = base64.b64decode(blob["mac"])
    expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise ValueError("Tokenkluis is niet te openen.")
    stream = _keystream(key, nonce, len(cipher))
    raw = bytes(left ^ right for left, right in zip(cipher, stream))
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Tokenkluis is ongeldig.")
    return data


def _keystream(key: bytes, nonce: bytes, size: int) -> bytes:
    chunks = []
    counter = 0
    while sum(len(part) for part in chunks) < size:
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        chunks.append(block)
        counter += 1
    return b"".join(chunks)[:size]


def snapshot(conn) -> dict[str, Any]:
    """Read secrets for the vault. Callers must not log the result."""
    clients: dict[str, Any] = {}
    rows = conn.execute(
        """
        SELECT c.id, c.meta_page_id, c.meta_ig_user_id, c.meta_page_name, c.meta_ig_username,
               c.meta_connected_at, c.meta_token_expires_at, c.meta_status,
               s.user_access_token, s.page_access_token
        FROM clients c
        JOIN client_meta_secrets s ON s.client_id = c.id
        """
    ).fetchall()
    for row in rows:
        page_token = str(row["page_access_token"] or "").strip()
        user_token = str(row["user_access_token"] or "").strip()
        if not page_token and not user_token:
            continue
        clients[str(row["id"])] = {
            "page_id": row["meta_page_id"],
            "ig_user_id": row["meta_ig_user_id"],
            "page_name": row["meta_page_name"],
            "ig_username": row["meta_ig_username"],
            "connected_at": row["meta_connected_at"],
            "expires_at": row["meta_token_expires_at"],
            "status": row["meta_status"],
            "user_token": user_token,
            "page_token": page_token,
            "scopes": list(LOGIN_SCOPES),
        }
    canva = None
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='canva_oauth_secrets'"
    ).fetchone():
        canva_row = conn.execute(
            "SELECT access_token, refresh_token, expires_at, scope FROM canva_oauth_secrets WHERE id = 1"
        ).fetchone()
        if canva_row and str(canva_row["access_token"] or "").strip():
            canva = {
                "access_token": canva_row["access_token"],
                "refresh_token": canva_row["refresh_token"],
                "expires_at": canva_row["expires_at"],
                "scope": canva_row["scope"],
            }
    return {"clients": clients, "canva": canva}


def apply_snapshot(conn, payload: dict) -> dict[str, int]:
    """Restore tokens onto existing clients. Does not delete posts or clients."""
    restored = 0
    for key, item in (payload.get("clients") or {}).items():
        client_id = int(key)
        if conn.execute("SELECT 1 FROM clients WHERE id = ?", (client_id,)).fetchone() is None:
            continue
        if not str(item.get("page_token") or "").strip():
            continue
        conn.execute(
            """
            UPDATE clients
            SET meta_status = COALESCE(NULLIF(?, ''), meta_status),
                meta_page_id = COALESCE(NULLIF(?, ''), meta_page_id),
                meta_ig_user_id = COALESCE(NULLIF(?, ''), meta_ig_user_id),
                meta_page_name = COALESCE(NULLIF(?, ''), meta_page_name),
                meta_ig_username = COALESCE(NULLIF(?, ''), meta_ig_username),
                meta_connected_at = COALESCE(meta_connected_at, ?),
                meta_token_expires_at = COALESCE(?, meta_token_expires_at)
            WHERE id = ?
            """,
            (
                item.get("status") or "connected",
                item.get("page_id") or "",
                item.get("ig_user_id") or "",
                item.get("page_name") or "",
                item.get("ig_username") or "",
                item.get("connected_at"),
                item.get("expires_at"),
                client_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO client_meta_secrets (client_id, user_access_token, page_access_token, updated_at)
            VALUES (?, ?, ?, datetime('now'))
            ON CONFLICT(client_id) DO UPDATE SET
                user_access_token = excluded.user_access_token,
                page_access_token = excluded.page_access_token,
                updated_at = excluded.updated_at
            """,
            (client_id, item.get("user_token") or "", item.get("page_token") or ""),
        )
        restored += 1
    canva = payload.get("canva") or None
    if isinstance(canva, dict) and str(canva.get("access_token") or "").strip():
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS canva_oauth_secrets (
                id INTEGER PRIMARY KEY,
                access_token TEXT,
                refresh_token TEXT,
                expires_at TEXT,
                scope TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO canva_oauth_secrets (id, access_token, refresh_token, expires_at, scope)
            VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                access_token = excluded.access_token,
                refresh_token = excluded.refresh_token,
                expires_at = excluded.expires_at,
                scope = excluded.scope
            """,
            (
                canva.get("access_token"),
                canva.get("refresh_token"),
                canva.get("expires_at"),
                canva.get("scope"),
            ),
        )
    return {"clients": restored}


def vault_url(backup_url: str) -> str:
    if "/" not in backup_url:
        return backup_url
    head, _, _name = backup_url.rpartition("/")
    return f"{head}/{_VAULT_NAME}"


def push_token_vault(conn) -> dict[str, Any]:
    """Upload ciphertext only when the secret snapshot changed."""
    key = vault_key()
    if key is None:
        return {"pushed": False, "reason": "vault_key_missing"}
    from maaike.persist_remote import _load_state, _put_github, _save_state, content_fingerprint, persist_config

    cfg = persist_config()
    if not cfg.get("enabled"):
        return {"pushed": False, "reason": "persist_disabled"}
    url = os.getenv("MAAIKE_PERSIST_BACKUP_URL", "").strip()
    target = vault_url(url)
    payload = snapshot(conn)
    raw_plain = json.dumps(payload, sort_keys=True).encode("utf-8")
    digest = content_fingerprint(raw_plain)
    state = _load_state()
    if state.get("last_vault_sha256") == digest:
        return {"pushed": False, "reason": "unchanged"}
    blob = encrypt_vault(payload, key)
    raw = json.dumps(blob, sort_keys=True).encode("utf-8")
    result = _put_github(target, raw)
    if result.get("ok"):
        state["last_vault_sha256"] = digest
        _save_state(state)
        return {"pushed": True, "clients": len(payload.get("clients") or {})}
    return {"pushed": False, "reason": result.get("reason") or "upload_failed"}


def restore_token_vault_if_missing(conn) -> dict[str, Any]:
    """Fill missing tokens after a restart. Never replaces a token that is already stored."""
    key = vault_key()
    if key is None:
        return {"restored": False, "reason": "vault_key_missing"}
    existing = 0
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='client_meta_secrets'"
    ).fetchone():
        existing = int(
            conn.execute(
                "SELECT COUNT(*) FROM client_meta_secrets WHERE length(trim(page_access_token)) > 0"
            ).fetchone()[0]
        )
    if existing:
        return {"restored": False, "reason": "local_tokens_present", "clients": existing}
    from maaike.persist_remote import _get_github, persist_config

    cfg = persist_config()
    if not cfg.get("enabled"):
        return {"restored": False, "reason": "persist_disabled"}
    url = os.getenv("MAAIKE_PERSIST_BACKUP_URL", "").strip()
    fetched = _get_github(vault_url(url))
    if not fetched.get("ok"):
        return {"restored": False, "reason": fetched.get("reason") or "download_failed"}
    try:
        payload = decrypt_vault(fetched["data"], key)
    except (ValueError, KeyError):
        return {"restored": False, "reason": "decrypt_failed"}
    applied = apply_snapshot(conn, payload)
    return {"restored": applied["clients"] > 0, "clients": applied["clients"]}


def vault_is_durable(result: dict[str, Any]) -> bool:
    """Local runs keep the token in SQLite. Production still requires the encrypted vault upload."""
    return bool(result.get("pushed") or result.get("reason") in {"unchanged", "persist_disabled"})


def vault_failure_message(result: dict[str, Any]) -> str:
    reason = str(result.get("reason") or "upload_failed")
    return (
        "De koppeling is niet bevestigd. De versleutelde tokenkluis is niet bijgewerkt "
        f"({reason}). Er is niets blijvend opgeslagen, zodat een herstart de koppeling "
        "niet ongemerkt laat verdwijnen. Probeer de koppeling opnieuw."
    )


def public_vault_status() -> dict[str, Any]:
    return {
        "configured": vault_key() is not None,
        "stores": "encrypted Meta page/user tokens, account ids, expiry, requested scopes, and Canva tokens",
        "plaintext_in_backup": False,
        "figma": "FIGMA_TOKEN blijft een omgevingsvariabele en overleeft een herstart al.",
    }
