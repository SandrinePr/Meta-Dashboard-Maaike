import pytest

from maaike.strategy_import import _merge_content_text, _value_is_in_source, suggest_fields_with_ai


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


def test_goal_extraction_keeps_every_platform_not_only_linkedin(monkeypatch):
    source = "\n".join(
        [
            "Doelen en KPI's",
            "LinkedIn",
            "Bereik 10.000 per maand",
            "Instagram",
            "Bereik 20.000 en 500 saves",
            "Facebook",
            "300 klikken naar de site",
            "Contentstrategie",
            "Post drie keer per week op Instagram",
        ]
    )

    def fake_post(url, headers=None, json=None, timeout=None):
        class Response:
            status_code = 200

            def json(self):
                return {
                    "content": [
                        {
                            "text": (
                                '{"gewenste_socialresultaten": "LinkedIn Bereik 10.000 per maand"}'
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
    goals = result["start_answers"]["gewenste_socialresultaten"].casefold()
    assert "linkedin" in goals
    assert "instagram" in goals
    assert "facebook" in goals
    assert "post drie keer" not in goals


def _fake_ai(monkeypatch, payload: str) -> None:
    def fake_post(url, headers=None, json=None, timeout=None):
        class Response:
            status_code = 200

            def json(self):
                return {"content": [{"text": payload}]}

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


@pytest.mark.parametrize(
    "heading",
    ["Contentstrategie", "Content strategie"],
)
def test_content_strategy_heading_with_or_without_space(monkeypatch, heading):
    source = "\n".join(
        [
            heading,
            "Drie vaste rubrieken per maand.",
            "Eerst een project, daarna een tip en een kijkje achter de schermen.",
            "Tone of voice",
            "Rustig en vakkundig.",
        ]
    )
    _fake_ai(monkeypatch, "{}")
    result = suggest_fields_with_ai(source)
    text = result["strategy_fields"]["contentkeuzes"].casefold()
    assert "drie vaste rubrieken" in text
    assert "kijkje achter de schermen" in text
    assert "rustig en vakkundig" not in text


def test_tone_of_voice_comes_from_its_own_slide_not_stories(monkeypatch):
    source = "\n".join(
        [
            "Stories",
            "Elke dag een story om achttien uur met een kijkje achter de schermen.",
            "Tone of voice",
            "Warm, nuchter en vakkundig, zonder verkooppraat.",
            "Contentstrategie",
            "Drie vaste rubrieken per maand.",
        ]
    )
    _fake_ai(
        monkeypatch,
        '{"tone_of_voice": "Elke dag een story om achttien uur met een kijkje achter de schermen."}',
    )
    result = suggest_fields_with_ai(source)
    text = result["start_answers"]["tone_of_voice"].casefold()
    assert "warm, nuchter en vakkundig" in text
    assert "elke dag een story" not in text
    assert "drie vaste rubrieken" not in text


@pytest.mark.parametrize("heading", ["Inzet & Frequentie", "Inzet en Frequentie"])
def test_platforms_come_from_inzet_frequentie_table(monkeypatch, heading):
    source = "\n".join(
        [
            "Stories",
            "Pinterest elke dag een story met een kijkje achter de schermen.",
            heading,
            "Platform",
            "Instagram",
            "Facebook",
            "LinkedIn",
            "TikTok",
            "Frequentie",
            "3 per week",
            "2 per week",
            "1 per week",
            "1 per week",
            "Tone of voice",
            "Warm, nuchter en vakkundig, zonder verkooppraat.",
        ]
    )
    _fake_ai(monkeypatch, '{"platforms": "Instagram 3 per week"}')
    result = suggest_fields_with_ai(source)
    text = result["start_answers"]["platforms"]
    assert text == "Instagram, Facebook, LinkedIn, TikTok"
    assert "Pinterest" not in text
    assert "per week" not in text
    assert "per week" not in result["start_answers"].get("frequentie_beperkingen", "")


def test_credit_distribution_comes_from_inzet_table(monkeypatch):
    source = "\n".join(
        [
            "Inzet & Frequentie",
            "Platform",
            "Instagram",
            "Facebook",
            "LinkedIn",
            "Creditverdeling",
            "50%",
            "30%",
            "20%",
            "Frequentie",
            "3 per week",
            "2 per week",
            "1 per week",
            "Tone of voice",
            "Warm, nuchter en vakkundig, zonder verkooppraat.",
        ]
    )
    _fake_ai(monkeypatch, '{"frequentie_beperkingen": "3 per week en 2 per week"}')
    result = suggest_fields_with_ai(source)
    text = result["start_answers"]["frequentie_beperkingen"]
    assert text == "Instagram: 50%\nFacebook: 30%\nLinkedIn: 20%"
    assert "per week" not in text


def test_credit_distribution_on_the_same_row_as_the_platform(monkeypatch):
    source = "\n".join(
        [
            "Inzet en Frequentie",
            "Instagram 4 credits",
            "Facebook 2 credits",
            "LinkedIn 1 credit",
        ]
    )
    _fake_ai(monkeypatch, "{}")
    result = suggest_fields_with_ai(source)
    assert result["start_answers"]["frequentie_beperkingen"] == (
        "Instagram: 4 credits\nFacebook: 2 credits\nLinkedIn: 1 credit"
    )


def test_inzet_table_keeps_a_single_short_channel(monkeypatch):
    source = "\n".join(
        [
            "Inzet & Frequentie",
            "Platform",
            "TikTok",
            "Frequentie",
            "1 per week",
        ]
    )
    _fake_ai(monkeypatch, "{}")
    result = suggest_fields_with_ai(source)
    assert result["start_answers"]["platforms"] == "TikTok"


@pytest.mark.parametrize("heading", ["Contentpijlers", "Content pijlers"])
def test_content_strategy_and_pillars_are_both_kept(monkeypatch, heading):
    source = "\n".join(
        [
            "Contentstrategie",
            "Drie vaste rubrieken per maand.",
            heading,
            "Projecten, tips en kijkjes achter de schermen.",
            "Tone of voice",
            "Rustig en vakkundig zonder verkooppraat.",
        ]
    )
    _fake_ai(monkeypatch, '{"contentkeuzes": "Drie vaste rubrieken per maand."}')
    result = suggest_fields_with_ai(source)
    fields = result["strategy_fields"]
    assert "drie vaste rubrieken" in fields["contentkeuzes"].casefold()
    assert "projecten" in fields["contentpijlers"].casefold()
    assert "kijkjes achter de schermen" in fields["contentpijlers"].casefold()
    assert "rustig" not in fields["contentpijlers"].casefold()
    assert "drie vaste rubrieken" not in fields["contentpijlers"].casefold()


def test_competitors_come_only_from_their_slide_with_dos_and_donts(monkeypatch):
    source = "\n".join(
        [
            "Doelgroep",
            "Gezinnen die Bureau X al kennen en vaker buiten koken.",
            "Concurrenten",
            "Naam",
            "Bureau X",
            "Bureau Y",
            "Do's",
            "Kort en beeldend",
            "Zakelijk blijven",
            "Don'ts",
            "Geen humor",
            "Geen verkooppraat",
            "Overig",
            "Actief op LinkedIn",
            "Weinig stories",
            "Tone of voice",
            "Warm, nuchter en vakkundig, zonder verkooppraat.",
        ]
    )
    _fake_ai(
        monkeypatch,
        '{"concurrenten": "Gezinnen die Bureau X al kennen en vaker buiten koken."}',
    )
    result = suggest_fields_with_ai(source)
    text = result["strategy_fields"]["concurrenten"]
    assert text == "\n\n".join(
        [
            "\n".join(
                [
                    "Bureau X",
                    "Do's: Kort en beeldend",
                    "Don'ts: Geen humor",
                    "Overig: Actief op LinkedIn",
                ]
            ),
            "\n".join(
                [
                    "Bureau Y",
                    "Do's: Zakelijk blijven",
                    "Don'ts: Geen verkooppraat",
                    "Overig: Weinig stories",
                ]
            ),
        ]
    )
    assert "gezinnen" not in text.casefold()
    assert "warm, nuchter" not in text.casefold()


def test_competitors_stay_with_their_own_dos_when_listed_per_name(monkeypatch):
    source = "\n".join(
        [
            "Concurrenten",
            "Bureau X",
            "Do's",
            "Kort en beeldend",
            "Don'ts",
            "Geen humor",
            "Bureau Y",
            "Do's",
            "Zakelijk blijven",
            "Don'ts",
            "Geen verkooppraat",
        ]
    )
    _fake_ai(monkeypatch, "{}")
    result = suggest_fields_with_ai(source)
    assert result["strategy_fields"]["concurrenten"] == "\n\n".join(
        [
            "Bureau X\nDo's: Kort en beeldend\nDon'ts: Geen humor",
            "Bureau Y\nDo's: Zakelijk blijven\nDon'ts: Geen verkooppraat",
        ]
    )


def test_saved_strategy_and_pillars_remain_in_the_merged_field():
    merged = _merge_content_text("Strategie blijft staan.", "Pijlers blijven staan.")
    assert merged == "Strategie blijft staan.\n\nPijlers blijven staan."
    assert _merge_content_text(merged, "Pijlers blijven staan.") == merged
