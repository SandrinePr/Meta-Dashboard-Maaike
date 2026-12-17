"""Onboarding must survive a Render restart: PDF file, confirmed data and a small backup."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

BACKUP_URL = "https://api.github.com/repos/example/persist/contents/backup.json"


class FakeGitHub:
    """In-memory stand-in for the GitHub Contents API."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.puts: list[str] = []
        self.cdn: dict[str, bytes] = {}
        self.raw_reads: list[str] = []
        self.refuse = ""

    class Response:
        def __init__(self, status: int, payload=None, content: bytes = b"") -> None:
            self.status_code = status
            self._payload = payload
            self.content = content
            self.text = ""

        def json(self):
            return self._payload

    @staticmethod
    def _name(url: str) -> str:
        return urlparse(url).path.split("/contents/")[-1]

    def get(self, url, headers=None, params=None, timeout=None):
        if "/git/blobs/" in url:
            wanted = url.rsplit("/", 1)[-1]
            for data in self.files.values():
                if hashlib.sha1(data).hexdigest() == wanted:
                    self.raw_reads.append(wanted)
                    return self.Response(200, content=data)
            return self.Response(404)
        name = self._name(url)
        if url.startswith("https://raw/"):
            # The CDN behind download_url keeps the first answer for 5 minutes.
            return self.Response(200, content=self.cdn.setdefault(name, self.files[name]))
        if name not in self.files:
            return self.Response(404)
        data = self.files[name]
        if "raw" in (headers or {}).get("Accept", ""):
            self.raw_reads.append(name)
            return self.Response(200, content=data)
        return self.Response(
            200,
            {
                "sha": hashlib.sha1(data).hexdigest(),
                "encoding": "none",
                "content": "",
                "download_url": f"https://raw/contents/{name}",
            },
        )

    def put(self, url, headers=None, data=None, timeout=None):
        name = self._name(url)
        if self.refuse and self.refuse in name:
            return self.Response(500)
        body = json.loads(data)
        if name in self.files and body.get("sha") != hashlib.sha1(self.files[name]).hexdigest():
            return self.Response(409)
        self.files[name] = base64.b64decode(body["content"])
        self.puts.append(name)
        return self.Response(201, {"content": {"sha": hashlib.sha1(self.files[name]).hexdigest()}})


def _pdf(extra: bytes = b"") -> bytes:
    import io

    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    page = canvas.Canvas(buf)
    page.drawString(72, 800, "Tone of voice")
    page.drawString(72, 780, "Warm en duidelijk.")
    page.save()
    return buf.getvalue() + extra


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    github = FakeGitHub()
    monkeypatch.setenv("MAAIKE_PERSIST_ENABLED", "1")
    monkeypatch.setenv("MAAIKE_PERSIST_BACKUP_URL", BACKUP_URL)
    monkeypatch.setenv("MAAIKE_PERSIST_TOKEN", "fake")
    monkeypatch.setenv("MAAIKE_PERSIST_PROVIDER", "github")
    monkeypatch.setenv("MAAIKE_BASIC_AUTH_PASSWORD", "")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr("maaike.persist_remote.requests.get", github.get)
    monkeypatch.setattr("maaike.persist_remote.requests.put", github.put)
    ai_calls = {"n": 0}

    def fake_ai(_text: str) -> dict:
        ai_calls["n"] += 1
        return {
            "start_answers": {"tone_of_voice": "Warm en duidelijk."},
            "strategy_fields": {"doelgroep": "Gasten uit de buurt"},
        }

    monkeypatch.setattr("maaike.strategy_import.suggest_fields_with_ai", fake_ai)
    boots = {"n": 0}

    def boot() -> None:
        """Empty disk, like a new Render instance, followed by the normal restore."""
        from maaike.db import initialize_database, transaction
        from maaike.persist_remote import restore_from_remote_if_needed

        boots["n"] += 1
        folder = tmp_path / f"instance{boots['n']}"
        folder.mkdir()
        monkeypatch.setenv("MAAIKE_DATABASE_PATH", str(folder / "app.db"))
        monkeypatch.setattr("maaike.strategy_files.strategy_pdf_dir", lambda _client_id: folder)
        initialize_database()
        with transaction() as conn:
            restore_from_remote_if_needed(conn)

    return github, boot, ai_calls


def _http() -> TestClient:
    from maaike_web.app import create_app

    return TestClient(create_app())


def _client_id(http: TestClient, name: str = "Testklant Onboarding") -> int:
    return next(c["id"] for c in http.get("/api/clients").json()["clients"] if c["name"] == name)


def _upload(http: TestClient, cid: int, pdf: bytes, path: str = "strategy/import/pdf-preview"):
    return http.post(
        f"/api/clients/{cid}/{path}", files={"file": ("onboarding.pdf", pdf, "application/pdf")}
    )


def _onboard(http: TestClient, pdf: bytes) -> tuple[int, dict]:
    http.post("/api/clients", json={"name": "Testklant Onboarding"})
    cid = _client_id(http)
    uploaded = _upload(http, cid, pdf)
    assert uploaded.status_code == 200
    concept = http.get(f"/api/clients/{cid}/strategy").json()["pending_proposal"]
    approved = http.post(f"/api/clients/{cid}/strategy/proposal/approve", json={"proposal": concept})
    assert approved.status_code == 200
    return cid, uploaded.json()


@pytest.mark.parametrize("extra", [b"", b"\n%" + b"x" * (21 * 1024 * 1024)], ids=["klein", "boven-20MB"])
def test_new_pdf_is_still_there_after_restart(env, extra: bytes) -> None:
    github, boot, _ai = env
    pdf = _pdf(extra)
    boot()
    with _http() as http:
        _cid, uploaded = _onboard(http, pdf)
    assert uploaded["persist"]["durable"] is True
    assert uploaded["persist"]["unsaved_files"] == []
    stored = [name for name in github.puts if name.startswith("strategy-pdfs/")]
    assert len(stored) == 1, "a PDF is sent once, not with every save"
    listed = json.loads(github.files["backup.json"])["client_strategy_files"]
    assert [(item["stored_remote"], item["content_b64"]) for item in listed] == [(True, "")]

    for _ in range(2):
        boot()
        with _http() as http:
            cid = _client_id(http)
            strategy = http.get(f"/api/clients/{cid}/strategy").json()
            assert strategy["strategy_pdf"]["available"] is True
            assert strategy["strategy_fields"]["proposal_confirmed_at"]
            assert http.get(f"/api/clients/{cid}/strategy/pdf").content == pdf
            http.patch(f"/api/clients/{cid}", json={"name": "Testklant Onboarding"})


@pytest.mark.parametrize("path", ["strategy/pdf", "strategy/import/pdf-preview"])
def test_lost_pdf_can_be_replaced_without_changing_confirmed_data(env, path: str) -> None:
    """The situation of Cosy Me Interiors: name and confirmation are stored, the file is not."""
    github, boot, ai_calls = env
    pdf = _pdf()
    boot()
    with _http() as http:
        _onboard(http, pdf)
    backup = json.loads(github.files["backup.json"])
    backup["client_strategy_files"] = []
    github.files = {"backup.json": json.dumps(backup).encode()}

    boot()
    with _http() as http:
        cid = _client_id(http)
        before = http.get(f"/api/clients/{cid}/strategy").json()
        assert before["strategy_pdf"]["available"] is False
        assert before["strategy_pdf"]["needs_reupload"] is True
        assert before["strategy_pdf"]["filename"] == "onboarding.pdf"
        assert _upload(http, cid, pdf, path).status_code == 200
        after = http.get(f"/api/clients/{cid}/strategy").json()
    assert after["strategy_pdf"]["available"] is True
    assert after["pending_proposal"] is None
    assert after["start_answers"] == before["start_answers"]
    for key in ("doelgroep", "proposal_confirmed_at"):
        assert after["strategy_fields"][key] == before["strategy_fields"][key]
    assert ai_calls["n"] == 1

    boot()
    with _http() as http:
        assert http.get(f"/api/clients/{_client_id(http)}/strategy/pdf").content == pdf


def test_failed_pdf_storage_is_reported_and_retried(env) -> None:
    github, boot, _ai = env
    big = _pdf(b"\n%" + b"x" * (21 * 1024 * 1024))
    boot()
    github.refuse = "strategy-pdfs/"
    with _http() as http:
        cid, uploaded = _onboard(http, big)
        assert len(uploaded["persist"]["unsaved_files"]) == 1
        github.refuse = ""
        http.patch(f"/api/clients/{cid}", json={"name": "Testklant Onboarding"})
    boot()
    with _http() as http:
        assert http.get(f"/api/clients/{_client_id(http)}/strategy/pdf").content == big


def test_row_without_file_is_not_called_available(env) -> None:
    _github, boot, _ai = env
    boot()
    from maaike.db import transaction

    with _http() as http:
        cid, _ = _onboard(http, _pdf())
        with transaction() as conn:
            conn.execute("UPDATE client_strategy_files SET content = x'', stored_remote = 0")
        for path in Path(os.environ["MAAIKE_DATABASE_PATH"]).parent.glob("*.pdf"):
            path.unlink()
        status = http.get(f"/api/clients/{cid}/strategy").json()["strategy_pdf"]
    assert status["available"] is False
    assert status["needs_reupload"] is True


def test_restarts_do_not_multiply_the_activity_log(env) -> None:
    github, boot, _ai = env
    from maaike.activity_log import record_activity
    from maaike.db import transaction
    from maaike.persist_remote import push_if_changed

    def count() -> int:
        with transaction() as conn:
            return conn.execute("SELECT COUNT(*) FROM dashboard_activity_events").fetchone()[0]

    boot()
    with transaction() as conn:
        for index in range(5):
            record_activity(conn, client_id=1, activity_type="meta_sync", status="ok", title=f"Sync {index}")
        conn.commit()
        push_if_changed(conn)
    # An existing backup that already contains the duplicates is cleaned up as well.
    backup = json.loads(github.files["backup.json"])
    backup["activity_events"] = backup["activity_events"] * 40
    github.files["backup.json"] = json.dumps(backup).encode()
    for _ in range(3):
        boot()
        assert count() == 5
        with transaction() as conn:
            conn.execute("UPDATE clients SET updated_at = datetime('now') WHERE id = 1")
            conn.commit()
            push_if_changed(conn)
    assert len(json.loads(github.files["backup.json"])["activity_events"]) == 5


def test_two_restarts_within_five_minutes_restore_the_latest_save(env) -> None:
    _github, boot, _ai = env
    boot()
    with _http() as http:
        http.post("/api/clients", json={"name": "Testklant A"})
    boot()
    with _http() as http:
        http.post("/api/clients", json={"name": "Testklant B"})
    boot()
    with _http() as http:
        names = [c["name"] for c in http.get("/api/clients").json()["clients"]]
    assert {"Testklant A", "Testklant B"} <= set(names)


def test_save_does_not_download_the_backup_again_unless_someone_else_wrote(env) -> None:
    github, boot, _ai = env
    boot()
    with _http() as http:
        http.post("/api/clients", json={"name": "Testklant A"})
        github.raw_reads.clear()
        http.post("/api/clients", json={"name": "Testklant B"})
        assert github.raw_reads == []
        other = json.loads(github.files["backup.json"])
        other["revision"] = 50
        github.files["backup.json"] = json.dumps(other).encode()
        http.post("/api/clients", json={"name": "Testklant C"})
    assert json.loads(github.files["backup.json"])["revision"] == 51


def test_action_is_kept_when_the_backup_upload_breaks(env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulates an instance that stops during the upload: no later commit happens."""
    _github, boot, _ai = env
    boot()
    from maaike.db import connect

    seen = {}

    def broken(_conn):
        other = connect()
        seen["names"] = [row["name"] for row in other.execute("SELECT name FROM clients")]
        other.close()
        raise MemoryError

    monkeypatch.setattr("maaike.persist_remote.push_if_changed", broken)
    with _http() as http:
        assert http.post("/api/clients", json={"name": "Testklant"}).status_code == 201
        again = http.post("/api/clients", json={"name": "testklant"}).json()
        assert again["already_exists"] is True
    assert "Testklant" in seen["names"]
