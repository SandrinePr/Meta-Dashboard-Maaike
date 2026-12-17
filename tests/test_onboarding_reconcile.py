"""Lost responses must not run PDF AI or confirmation twice."""

from __future__ import annotations

import io
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _pdf(text: str = "Tone of voice\nWarm en duidelijk.") -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for index, line in enumerate(text.split("\n")):
        c.drawString(72, 800 - index * 18, line)
    c.save()
    return buf.getvalue()


def _app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "reconcile.db"
    monkeypatch.setenv("MAAIKE_DATABASE_PATH", str(db_path))
    monkeypatch.setenv("MAAIKE_PERSIST_ENABLED", "0")
    monkeypatch.setenv("MAAIKE_BASIC_AUTH_PASSWORD", "")
    monkeypatch.setenv("APP_ENV", "test")
    from maaike.db import initialize_database, transaction
    from maaike.repository import add_client
    from maaike_web.app import create_app

    initialize_database(db_path)
    with transaction(db_path) as conn:
        client_id = add_client(conn, "Test Onboarding")
    return create_app(), client_id


def test_same_pdf_does_not_call_ai_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, client_id = _app(tmp_path, monkeypatch)
    calls = {"n": 0}
    started = threading.Event()
    release = threading.Event()

    def fake_ai(_text: str) -> dict:
        calls["n"] += 1
        if calls["n"] == 1:
            started.set()
            assert release.wait(5)
        return {
            "start_answers": {"tone_of_voice": "Warm en duidelijk."},
            "strategy_fields": {"doelgroep": "Gasten uit de buurt"},
        }

    monkeypatch.setattr("maaike.strategy_import.suggest_fields_with_ai", fake_ai)
    pdf = _pdf()
    results: list[dict] = []

    def upload() -> None:
        with TestClient(app) as http:
            response = http.post(
                f"/api/clients/{client_id}/strategy/import/pdf-preview",
                files={"file": ("onboarding.pdf", pdf, "application/pdf")},
            )
            results.append({"status": response.status_code, "body": response.json()})

    worker = threading.Thread(target=upload)
    worker.start()
    assert started.wait(5)
    with TestClient(app) as http:
        again = http.post(
            f"/api/clients/{client_id}/strategy/import/pdf-preview",
            files={"file": ("onboarding.pdf", pdf, "application/pdf")},
        )
    assert again.status_code == 200
    assert again.json()["status"] == "processing"
    assert calls["n"] == 1
    release.set()
    worker.join(5)
    assert calls["n"] == 1
    assert results[0]["status"] == 200
    assert results[0]["body"]["status"] == "ready"

    with TestClient(app) as http:
        third = http.post(
            f"/api/clients/{client_id}/strategy/import/pdf-preview",
            files={"file": ("onboarding.pdf", pdf, "application/pdf")},
        )
        stored = http.get(f"/api/clients/{client_id}/strategy")
    assert third.status_code == 200
    assert third.json()["status"] == "ready"
    assert calls["n"] == 1
    pending = stored.json()["pending_proposal"]
    assert pending["strategy_fields"]["doelgroep"] == "Gasten uit de buurt"


def test_confirm_and_stale_save_keep_one_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, client_id = _app(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "maaike.strategy_import.suggest_fields_with_ai",
        lambda _text: {
            "start_answers": {"tone_of_voice": "Warm en duidelijk."},
            "strategy_fields": {"doelgroep": "Gasten uit de buurt"},
        },
    )
    pdf = _pdf()
    with TestClient(app) as http:
        preview = http.post(
            f"/api/clients/{client_id}/strategy/import/pdf-preview",
            files={"file": ("onboarding.pdf", pdf, "application/pdf")},
        )
        assert preview.status_code == 200
        current = http.get(f"/api/clients/{client_id}/strategy").json()
        stale_fields = {
            key: value
            for key, value in (current["strategy_fields"] or {}).items()
            if key != "pending_proposal"
        }
        stale = http.put(
            f"/api/clients/{client_id}/strategy",
            json={
                "start_answers": current["start_answers"],
                "strategy_fields": stale_fields,
                "source_notes": current["source_notes"],
                "mark_complete": False,
            },
        )
        assert stale.status_code == 200
        assert stale.json()["pending_proposal"]["strategy_fields"]["doelgroep"] == "Gasten uit de buurt"

        approved = http.post(
            f"/api/clients/{client_id}/strategy/proposal/approve",
            json={"proposal": stale.json()["pending_proposal"]},
        )
        assert approved.status_code == 200
        body = approved.json()
        assert body["pending_proposal"] is None
        assert body["strategy_fields"]["doelgroep"] == "Gasten uit de buurt"
        assert body["strategy_fields"]["proposal_confirmed_at"]
        again = http.post(
            f"/api/clients/{client_id}/strategy/proposal/approve",
            json={"proposal": stale.json()["pending_proposal"]},
        )
        assert again.status_code == 200
        assert again.json()["strategy_fields"]["doelgroep"] == "Gasten uit de buurt"
        assert again.json()["pending_proposal"] is None

        bad = http.post(
            f"/api/clients/{client_id}/strategy/import/pdf-preview",
            files={"file": ("not-a-pdf.txt", b"hello", "text/plain")},
        )
        assert bad.status_code == 400
        after = http.get(f"/api/clients/{client_id}/strategy").json()
        assert after["strategy_fields"]["doelgroep"] == "Gasten uit de buurt"


def test_empty_posts_payload_is_a_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, client_id = _app(tmp_path, monkeypatch)
    with TestClient(app) as http:
        payload = http.get(f"/api/clients/{client_id}/posts")
    assert payload.status_code == 200
    body = payload.json()
    assert body["posts"] == []
    assert body["client_name"] == "Test Onboarding"
    assert "access" in body
