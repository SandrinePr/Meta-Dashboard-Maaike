"""Website company fill: required URL, grounded AI facts, manual edits stay."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from maaike.website_company import html_to_text, normalize_website_url, suggest_company_fields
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
