from maaike.strategy_import import _value_is_in_source, suggest_fields_with_ai


def test_ai_suggestion_drops_text_that_is_not_in_the_pdf(monkeypatch):
    source = "Doelgroep: gezinnen in Utrecht die buiten koken. Tone of voice: nuchter en kort."

    def fake_post(url, headers=None, json=None, timeout=None):
        class Response:
            status_code = 200

            def json(self):
                return {
                    "content": [
                        {
                            "text": (
                                '{"doelgroep": "gezinnen in Utrecht die buiten koken", '
                                '"tone_of_voice": "nuchter en kort", '
                                '"bedrijfsomschrijving": "een verzonnen bakkerij in Parijs"}'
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
    result = suggest_fields_with_ai(source)
    assert result["strategy_fields"]["doelgroep"] == "gezinnen in Utrecht die buiten koken"
    assert result["start_answers"]["tone_of_voice"] == "nuchter en kort"
    assert "bedrijfsomschrijving" not in result["start_answers"]
    assert _value_is_in_source("kort", source) is False
