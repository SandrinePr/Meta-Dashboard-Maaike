"""Website company fill: required URL, grounded AI facts, manual edits stay."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from maaike.activity_log import list_activity_events
from maaike.db import connect
from maaike.website_company import (
    html_to_text,
    normalize_website_url,
    relevant_company_text,
    run_website_company,
    suggest_company_fields,
)
from maaike_web.app import create_app
from maaike_web.session import clear_store

PAGE = (
    "Bakkerij Veld bakt zuurdesembrood in Deventer. "
    "Het werkgebied is Overijssel. Contactpersoon is Sanne Veld."
)


def _public_dns(host, *_args, **_kwargs):
    private = {"intranet.evil.test": "10.1.1.1", "localhost": "127.0.0.1"}
    ip = private.get(host, "93.184.216.34")
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clear_store()
    monkeypatch.setenv("MAAIKE_DATABASE_PATH", str(tmp_path / "maaike.db"))
    monkeypatch.setenv("MAAIKE_SESSION_SECRET", "test-session-secret")
    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
    with TestClient(create_app()) as client:
        yield client
    clear_store()


def test_html_to_text_keeps_visible_copy() -> None:
    html = "<html><head><style>body{color:red}</style><title>Bakkerij Veld</title></head><body><p>Zuurdesembrood in Deventer.</p><script>secret()</script></body></html>"
    text = html_to_text(html)
    assert "Bakkerij Veld" in text
    assert "Zuurdesembrood in Deventer." in text
    assert "secret" not in text
    assert "color:red" not in text


def test_normalize_rejects_local_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
    assert normalize_website_url("www.example.com/over") == "https://www.example.com/over"
    assert (
        normalize_website_url("https://redrockagency.nl/ (bron: https://redrockagency.nl/)")
        == "https://redrockagency.nl"
    )
    with pytest.raises(ValueError):
        normalize_website_url("http://127.0.0.1/admin")
    with pytest.raises(ValueError):
        normalize_website_url("http://localhost/secret")
    with pytest.raises(ValueError):
        normalize_website_url("https://intranet.evil.test/over")
    with pytest.raises(ValueError):
        normalize_website_url("not a website")


def test_ai_company_facts_must_come_from_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_post(url, headers=None, json=None, timeout=None):
        class Response:
            status_code = 200

            def json(self):
                return {
                    "content": [
                        {
                            "text": (
                                '{"bedrijfsomschrijving": "Bakkerij Veld bakt zuurdesembrood in Deventer.", '
                                '"sectoren": "bakkerij", '
                                '"geografische_regio": "Overijssel", '
                                '"producten_diensten": "zuurdesembrood", '
                                '"contactpersonen": "Sanne Veld", '
                                '"tone_of_voice": "verzonnen vrolijk"}'
                            )
                        }
                    ]
                }

        return Response()

    monkeypatch.setattr(
        "maaike.claude_analysis.claude_connection_status",
        lambda: {"configured": True, "model": "test"},
    )
    monkeypatch.setattr(
        "maaike.claude_analysis.resolve_claude_api_key",
        lambda: {"key": "test-key", "variable": "CLAUDE_API_KEY", "source": "test"},
    )
    monkeypatch.setattr("requests.post", fake_post)
    result = suggest_company_fields(PAGE, "https://www.example.com")
    assert result["start_answers"]["bedrijfsomschrijving"].startswith("Bakkerij Veld")
    assert result["start_answers"]["geografische_regio"] == "Overijssel"
    assert result["strategy_fields"]["contactpersonen"] == "Sanne Veld"
    assert "tone_of_voice" not in result["start_answers"]


def test_website_fill_keeps_manual_company_edits(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("maaike.website_company.fetch_website_text", lambda url: PAGE)

    def suggest(text, website):
        return {
            "start_answers": {
                "bedrijfsomschrijving": "Bakkerij Veld bakt zuurdesembrood in Deventer.",
                "sectoren": "bakkerij",
                "geografische_regio": "Overijssel",
                "producten_diensten": "zuurdesembrood",
            },
            "strategy_fields": {"contactpersonen": "Sanne Veld"},
            "ai_available": True,
        }

    monkeypatch.setattr("maaike.website_company.suggest_company_fields", suggest)
    created = api.post("/api/clients", json={"name": "Website Test"}).json()
    client_id = created["id"]
    blocked = api.post(f"/api/clients/{client_id}/strategy/website-company", json={"website": "http://127.0.0.1"})
    assert blocked.status_code == 400

    first = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    assert first.status_code == 200
    body = first.json()
    assert body["website"] == "https://www.example.com"
    assert body["strategy"]["start_answers"]["bedrijfsomschrijving"].startswith("Bakkerij Veld")
    assert body["strategy"]["strategy_fields"]["contactpersonen"] == "Sanne Veld"
    assert "aanpassen" in body["note"]

    current = body["strategy"]
    edited = "Handmatig aangepaste omschrijving van de bakkerij."
    saved = api.put(
        f"/api/clients/{client_id}/strategy",
        json={
            "account_info": current["account_info"],
            "start_answers": {**current["start_answers"], "bedrijfsomschrijving": edited},
            "strategy_fields": {
                **current["strategy_fields"],
                "contactpersonen": "Handmatige contactpersoon",
                "field_provenance": {"contactpersonen": "editor"},
            },
            "source_notes": current["source_notes"],
            "mark_complete": False,
        },
    )
    assert saved.status_code == 200

    second = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "https://www.example.com/over"},
    )
    assert second.status_code == 200
    again = second.json()
    assert "bedrijfsomschrijving" in again["kept_manual"]
    assert "contactpersonen" in again["kept_manual"]
    assert again["strategy"]["start_answers"]["bedrijfsomschrijving"] == edited
    assert again["strategy"]["strategy_fields"]["contactpersonen"] == "Handmatige contactpersoon"
    assert again["strategy"]["start_answers"]["website"] == "https://www.example.com/over"
    assert again["strategy"]["start_answers"]["sectoren"] == "bakkerij"
    assert "website_read_cache" not in again["strategy"]["strategy_fields"]


def _claude_ready(monkeypatch: pytest.MonkeyPatch, post) -> None:
    monkeypatch.setattr(
        "maaike.claude_analysis.claude_connection_status",
        lambda: {"configured": True, "model": "test-model"},
    )
    monkeypatch.setattr(
        "maaike.claude_analysis.resolve_claude_api_key",
        lambda: {"key": "test-key", "variable": "CLAUDE_API_KEY", "source": "test"},
    )
    monkeypatch.setattr("requests.post", post)


def _ai_response(payload: str, status_code: int = 200):
    class Response:
        def __init__(self) -> None:
            self.status_code = status_code

        def json(self):
            if status_code >= 400:
                return {"error": {"type": "error", "message": payload}}
            return {"content": [{"text": payload}]}

    return Response()


_FACTS = (
    '{"bedrijfsomschrijving": "Bakkerij Veld bakt zuurdesembrood in Deventer.", '
    '"sectoren": "bakkerij", '
    '"geografische_regio": "Overijssel", '
    '"producten_diensten": "zuurdesembrood", '
    '"contactpersonen": "Sanne Veld"}'
)


def test_relevant_text_drops_navigation() -> None:
    text = "\n".join(
        [
            "Home",
            "Menu",
            "Bakkerij Veld bakt zuurdesembrood in Deventer voor klanten in Overijssel.",
            "Bakkerij Veld bakt zuurdesembrood in Deventer voor klanten in Overijssel.",
            "Contactpersoon is Sanne Veld en het werkgebied is Overijssel.",
        ]
    )
    excerpt = relevant_company_text(text)
    assert "Home" not in excerpt
    assert "Menu" not in excerpt
    assert excerpt.count("zuurdesembrood") == 1
    assert "Sanne Veld" in excerpt


def test_prompt_sends_only_relevant_text_and_no_thinking(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["body"] = json
        captured["prompt"] = json["messages"][0]["content"]
        return _ai_response(_FACTS)

    _claude_ready(monkeypatch, fake_post)
    text = "\n".join(
        [
            "Home",
            "Privacy",
            "Bakkerij Veld bakt zuurdesembrood in Deventer.",
            "Het werkgebied is Overijssel. Contactpersoon is Sanne Veld.",
        ]
    )
    result = suggest_company_fields(text, "https://www.example.com")
    assert result["ai_called"] is True
    assert result["start_answers"]["geografische_regio"] == "Overijssel"
    assert "Home" not in captured["prompt"]
    assert "Privacy" not in captured["prompt"]
    assert "zuurdesembrood" in captured["prompt"]
    assert captured["body"]["max_tokens"] == 700
    assert "thinking" not in captured["body"]


def test_missing_ai_config_is_logged_and_does_not_call_claude(
    api: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("maaike.website_company.fetch_website_text", lambda url: PAGE)

    def boom(*_args, **_kwargs):
        raise AssertionError("Claude should not be called")

    monkeypatch.setattr("requests.post", boom)
    monkeypatch.setattr(
        "maaike.claude_analysis.claude_connection_status",
        lambda: {"configured": False, "model": "test", "missing_setting": "CLAUDE_API_KEY"},
    )
    created = api.post("/api/clients", json={"name": "Zonder sleutel"}).json()
    response = api.post(
        f"/api/clients/{created['id']}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["cause"] == "ai_config"
    assert body["ai_called"] is False
    assert "De AI-koppeling is niet beschikbaar." in body["note"]
    assert body["strategy"]["start_answers"]["website"] == "https://www.example.com"
    conn = connect(tmp_path / "maaike.db")
    try:
        events = list_activity_events(conn, client_id=created["id"], activity_type="website_company")
    finally:
        conn.close()
    assert events["events"][0]["status"] == "ai_config"
    assert events["events"][0]["is_error"] is True
    assert "CLAUDE_API_KEY" in events["events"][0]["details"]
    assert "sk-" not in events["events"][0]["details"]


def test_website_failure_does_not_call_claude(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fetch(_url: str) -> str:
        raise ValueError("De website is niet bereikbaar.")

    monkeypatch.setattr("maaike.website_company.fetch_website_text", fetch)

    def boom(*_args, **_kwargs):
        raise AssertionError("Claude should not be called")

    monkeypatch.setattr("requests.post", boom)
    created = api.post("/api/clients", json={"name": "Site stuk"}).json()
    response = api.post(
        f"/api/clients/{created['id']}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    body = response.json()
    assert body["cause"] == "website"
    assert body["ai_called"] is False
    assert "niet bereikbaar" in body["note"]
    assert "opgeslagen" in body["note"]


def test_short_page_does_not_call_claude(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("maaike.website_company.fetch_website_text", lambda url: "Home\nMenu\nContact")

    def boom(*_args, **_kwargs):
        raise AssertionError("Claude should not be called")

    monkeypatch.setattr("requests.post", boom)
    created = api.post("/api/clients", json={"name": "Korte site"}).json()
    response = api.post(
        f"/api/clients/{created['id']}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    body = response.json()
    assert body["cause"] == "website"
    assert "te weinig tekst" in body["note"]


def test_same_website_reuses_result_until_refresh(
    api: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        return _ai_response(_FACTS)

    monkeypatch.setattr("maaike.website_company.fetch_website_text", lambda url: PAGE)
    _claude_ready(monkeypatch, fake_post)
    created = api.post("/api/clients", json={"name": "Hergebruik"}).json()
    client_id = created["id"]
    first = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    assert first.status_code == 200
    assert first.json()["ai_called"] is True
    current = first.json()["strategy"]
    edited = "Handmatig aangepaste omschrijving van de bakkerij."
    saved = api.put(
        f"/api/clients/{client_id}/strategy",
        json={
            "account_info": current["account_info"],
            "start_answers": {**current["start_answers"], "bedrijfsomschrijving": edited},
            "strategy_fields": current["strategy_fields"],
            "source_notes": current["source_notes"],
            "mark_complete": False,
        },
    )
    assert saved.status_code == 200

    second = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "https://example.com"},
    )
    assert second.status_code == 200
    again = second.json()
    assert calls["n"] == 1
    assert again["cause"] == "reused"
    assert again["ai_called"] is False
    assert "hergebruikt" in again["note"]
    assert again["strategy"]["start_answers"]["bedrijfsomschrijving"] == edited
    assert "bedrijfsomschrijving" in again["kept_manual"]
    assert again["strategy"]["strategy_fields"]["contactpersonen"] == "Sanne Veld"

    third = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "https://www.example.com", "refresh": True},
    )
    assert third.status_code == 200
    assert calls["n"] == 2
    assert third.json()["ai_called"] is True
    assert third.json()["strategy"]["start_answers"]["bedrijfsomschrijving"] == edited

    conn = connect(tmp_path / "maaike.db")
    try:
        events = list_activity_events(conn, client_id=client_id, activity_type="website_company")
    finally:
        conn.close()
    statuses = {event["status"] for event in events["events"]}
    assert "ok" in statuses
    assert "reused" in statuses


def test_invalid_key_and_empty_credits_are_not_retried(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _ai_response("invalid x-api-key", status_code=401)
        return _ai_response("credit balance is too low", status_code=400)

    monkeypatch.setattr("maaike.website_company.fetch_website_text", lambda url: PAGE)
    _claude_ready(monkeypatch, fake_post)
    created = api.post("/api/clients", json={"name": "Geen credits"}).json()
    client_id = created["id"]
    blocked = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    assert blocked.json()["cause"] == "ai_request"
    assert "ongeldig" in blocked.json()["note"]
    skipped = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "https://www.example.com"},
    )
    assert calls["n"] == 1
    assert skipped.json()["ai_called"] is False
    assert "niet automatisch" in skipped.json()["note"]

    other = api.post("/api/clients", json={"name": "Credits op"}).json()
    credits = api.post(
        f"/api/clients/{other['id']}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    assert credits.json()["cause"] == "ai_request"
    assert "onvoldoende credits" in credits.json()["note"]
    again = api.post(
        f"/api/clients/{other['id']}/strategy/website-company",
        json={"website": "www.example.com"},
    )
    assert calls["n"] == 2
    assert again.json()["ai_called"] is False


def test_overlapping_requests_share_one_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
    started = threading.Event()
    calls = {"n": 0}

    def worker(normalized: str, refresh: bool) -> dict:
        calls["n"] += 1
        started.set()
        time.sleep(0.4)
        return {"website": normalized, "refresh": refresh, "note": "een keer"}

    holder: dict = {}

    def first() -> None:
        holder["result"] = run_website_company(4, "www.example.com", True, worker)

    thread = threading.Thread(target=first)
    thread.start()
    assert started.wait(2)
    joined = run_website_company(4, "https://example.com", True, worker)
    thread.join(3)
    assert calls["n"] == 1
    assert joined["note"] == "een keer"
    assert holder["result"]["website"] == joined["website"]


def _fill_example(api: TestClient, monkeypatch: pytest.MonkeyPatch, name: str) -> dict:
    monkeypatch.setattr("maaike.website_company.fetch_website_text", lambda url: PAGE)

    def suggest(text, website):
        return {
            "start_answers": {
                "bedrijfsomschrijving": "Bakkerij Veld bakt zuurdesembrood in Deventer.",
                "sectoren": "bakkerij",
                "geografische_regio": "Overijssel",
                "producten_diensten": "zuurdesembrood",
            },
            "strategy_fields": {"contactpersonen": "Sanne Veld"},
            "ai_available": True,
            "cause": "ok",
            "ai_called": False,
        }

    monkeypatch.setattr("maaike.website_company.suggest_company_fields", suggest)
    created = api.post("/api/clients", json={"name": name}).json()
    filled = api.post(
        f"/api/clients/{created['id']}/strategy/website-company",
        json={"website": "https://www.example.com"},
    )
    assert filled.status_code == 200
    return created


def test_other_website_drops_previous_company_text(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    created = _fill_example(api, monkeypatch, "BBQube test")
    client_id = created["id"]
    current = api.get(f"/api/clients/{client_id}/strategy").json()
    manual = "Tekst die de gebruiker zelf heeft geschreven voor deze klant."
    saved = api.put(
        f"/api/clients/{client_id}/strategy",
        json={
            "account_info": current["account_info"],
            "start_answers": {
                **current["start_answers"],
                "website": "https://bistrot.example",
                "bedrijfsomschrijving": manual,
            },
            "strategy_fields": current["strategy_fields"],
            "source_notes": current["source_notes"],
        },
    )
    assert saved.status_code == 200
    answers = saved.json()["start_answers"]
    assert answers["website"] == "https://bistrot.example"
    assert answers["bedrijfsomschrijving"] == manual
    assert "bakkerij" not in str(answers.get("sectoren") or "").lower()
    assert "Overijssel" not in str(answers.get("geografische_regio") or "")
    assert "zuurdesembrood" not in str(answers.get("producten_diensten") or "").lower()


def test_stale_website_read_does_not_overwrite_a_newer_site(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _fill_example(api, monkeypatch, "Laat antwoord")
    client_id = created["id"]
    current = api.get(f"/api/clients/{client_id}/strategy").json()
    api.put(
        f"/api/clients/{client_id}/strategy",
        json={
            "account_info": current["account_info"],
            "start_answers": {**current["start_answers"], "website": "https://bistrot.example"},
            "strategy_fields": current["strategy_fields"],
            "source_notes": current["source_notes"],
        },
    )
    late = api.post(
        f"/api/clients/{client_id}/strategy/website-company",
        json={"website": "https://www.example.com", "seen_website": "https://www.example.com"},
    )
    assert late.status_code == 200
    body = late.json()
    assert body["ignored"] is True
    assert body["ai_called"] is False
    kept = api.get(f"/api/clients/{client_id}/strategy").json()
    assert kept["start_answers"]["website"] == "https://bistrot.example"
    assert "Bakkerij" not in str(kept["start_answers"].get("bedrijfsomschrijving") or "")


def test_fast_switch_and_delete_keep_each_client(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    first = _fill_example(api, monkeypatch, "Klant A")
    second = api.post("/api/clients", json={"name": "Klant B"}).json()
    own = api.put(
        f"/api/clients/{second['id']}/strategy",
        json={
            "start_answers": {
                "website": "https://klant-b.example",
                "bedrijfsomschrijving": "Alleen de tekst van klant B.",
            },
            "strategy_fields": {},
            "source_notes": [],
        },
    )
    assert own.status_code == 200
    again = api.get(f"/api/clients/{first['id']}/strategy").json()
    other = api.get(f"/api/clients/{second['id']}/strategy").json()
    assert "Bakkerij" in again["start_answers"]["bedrijfsomschrijving"]
    assert "Bakkerij" not in other["start_answers"]["bedrijfsomschrijving"]
    assert other["start_answers"]["bedrijfsomschrijving"] == "Alleen de tekst van klant B."

    failed = api.put(
        f"/api/clients/{second['id']}/strategy",
        json={
            "start_answers": other["start_answers"],
            "strategy_fields": {},
            "source_notes": [],
            "mark_complete": True,
        },
    )
    assert failed.status_code == 400
    after_fail = api.get(f"/api/clients/{second['id']}/strategy").json()
    assert after_fail["start_answers"]["bedrijfsomschrijving"] == "Alleen de tekst van klant B."

    removed = api.delete(f"/api/clients/{second['id']}")
    assert removed.status_code == 200
    surviving = api.get(f"/api/clients/{first['id']}/strategy")
    assert surviving.status_code == 200
    assert "Bakkerij" in surviving.json()["start_answers"]["bedrijfsomschrijving"]
    missing = api.get(f"/api/clients/{second['id']}/strategy")
    assert missing.status_code == 404
