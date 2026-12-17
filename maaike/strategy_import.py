"""Import client strategy from Canva URL (link-only) or PDF export — with preview.

Canva design pages are not scraped; Maaike pastes the design link and/or uploads the
PDF export. Preview never overwrites manual answers until she confirms save.
"""

from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from maaike.strategy import START_QUESTIONS, get_strategy, save_strategy

CANVA_HOSTS = {"canva.com", "www.canva.com"}

# Map Dutch/English headings in strategy PDFs → start_answers / strategy_fields keys
_FIELD_PATTERNS: list[tuple[str, str, str]] = [
    ("start_answers", "website", r"(?i)\bwebsite\b"),
    ("start_answers", "bedrijfsomschrijving", r"(?i)bedrijfsomschrijving|over (het )?bedrijf|wie zijn wij"),
    ("start_answers", "sectoren", r"(?i)\bsectoren?\b|branche"),
    ("start_answers", "geografische_regio", r"(?i)geografisch|werkgebied|regio"),
    ("start_answers", "producten_diensten", r"(?i)producten?\s*/?\s*diensten|aanbod"),
    ("start_answers", "onderscheidend_vermogen", r"(?i)onderscheid|usp|positionering"),
    ("start_answers", "gewenste_socialresultaten", r"(?i)social\s*doelen|gewenste social|doelstellingen|\bkpi"),
    ("start_answers", "platforms", r"(?i)\bplatforms?\b|kanalen"),
    ("start_answers", "tone_of_voice", r"(?i)tone of voice|huisstijl|schrijfstijl"),
    ("start_answers", "beschikbaar_beeld", r"(?i)beeldmateriaal|beschikbaar beeld|fotobank"),
    ("start_answers", "frequentie_beperkingen", r"(?i)frequentie|plaatsingsfrequentie|beperkingen"),
    ("strategy_fields", "doelgroep", r"(?i)doelgroepen|doelgroep|target audience"),
    ("strategy_fields", "concurrenten", r"(?i)concurrent"),
    ("strategy_fields", "korte_termijn_doelen", r"(?i)korte\s*termijn|short.?term"),
    ("strategy_fields", "lange_termijn_doelen", r"(?i)lange\s*termijn|long.?term"),
    ("strategy_fields", "contentkeuzes", r"(?i)content\s*strategie|contentstrategie|contentkeuzes"),
    ("strategy_fields", "contentpijlers", r"(?i)contentpijlers|content\s*pijlers|\bpillars\b"),
    ("strategy_fields", "contactpersonen", r"(?i)contactpersoon|contactpersonen"),
    ("strategy_fields", "tags_samenwerkingen", r"(?i)\btags?\b|samenwerking|collab"),
    ("strategy_fields", "reactiebeleid", r"(?i)reactie|community.?beheer|moderatie"),
]


def _is_canva_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in CANVA_HOSTS or host.endswith(".canva.com")


def _split_sections(text: str) -> dict[str, str]:
    """Heuristic: split PDF text on heading-like lines."""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    sections: dict[str, list[str]] = {"_preamble": []}
    current = "_preamble"
    for ln in lines:
        if not ln:
            continue
        if len(ln) < 80 and not ln.endswith(".") and re.match(r"^[A-Za-zÀ-ÿ0-9 /&\-]{3,}$", ln):
            current = ln
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(ln)
    return {k: "\n".join(v).strip() for k, v in sections.items() if v}


# Creative-brief scaffolding in Figma planning files — not strategy answers.
_CREATIVE_BRIEF_NOISE = re.compile(
    r"(?i)content\s*format|contentpijler|hook\s*/\s*tekst|beeldmateriaal\s*omschrijving|"
    r"inspiratie\s*/\s*voorbeeld|wat moet de gebruiker|caption\s*bij|insta\s*-\s*(post|reel)|"
    r"hier in te vullen|niet van toepassing|nvt\b"
)


def _is_creative_brief_noise(heading: str, body: str) -> bool:
    blob = f"{heading}\n{body}"
    hits = len(_CREATIVE_BRIEF_NOISE.findall(blob))
    return hits >= 2 or bool(_CREATIVE_BRIEF_NOISE.search(heading or ""))


def _trim_creative_tail(body: str) -> str:
    """Keep strategy prose; stop once creative-brief scaffolding starts."""
    lines: list[str] = []
    for ln in (body or "").splitlines():
        if _CREATIVE_BRIEF_NOISE.search(ln):
            break
        lines.append(ln)
    return "\n".join(lines).strip()


# Strict Figma strategy headings only — creatives often contain the word "website"/"regio"
# inside captions; those must not become strategy proposals.
_FIGMA_HEADING_ALIASES: dict[str, tuple[str, ...]] = {
    "website": (r"(?i)^website$", r"(?i)^onze website$"),
    "bedrijfsomschrijving": (r"(?i)^bedrijfsomschrijving$", r"(?i)^over (het )?bedrijf$"),
    "sectoren": (r"(?i)^sectoren?$", r"(?i)^branche$"),
    "geografische_regio": (r"(?i)^geografisch(e)? (werkgebied|regio)$", r"(?i)^werkgebied$", r"(?i)^regio$"),
    "producten_diensten": (r"(?i)^producten?\s*/?\s*diensten$", r"(?i)^aanbod$"),
    "onderscheidend_vermogen": (r"(?i)^onderscheidend vermogen$", r"(?i)^usp$", r"(?i)^positionering$"),
    "gewenste_socialresultaten": (r"(?i)^gewenste social(resultaten)?$", r"(?i)^social doelen$", r"(?i)^kpis?$"),
    "platforms": (r"(?i)^platforms?$", r"(?i)^kanalen$"),
    "tone_of_voice": (r"(?i)^tone of voice$", r"(?i)^huisstijl$", r"(?i)^schrijfstijl$"),
    "beschikbaar_beeld": (r"(?i)^beschikbaar beeld(-| )?materiaal$", r"(?i)^fotobank$"),
    "frequentie_beperkingen": (r"(?i)^plaatsingsfrequentie$", r"(?i)^frequentie$", r"(?i)^beperkingen$"),
    "doelgroep": (r"(?i)^doelgroep$", r"(?i)^target audience$"),
    "concurrenten": (r"(?i)^concurrenten$", r"(?i)^concurrentie$"),
    "korte_termijn_doelen": (r"(?i)^korte[- ]?termijn(s)?( doelen)?$",),
    "lange_termijn_doelen": (r"(?i)^lange[- ]?termijn(s)?( doelen)?$",),
    "contentkeuzes": (r"(?i)^content(pijlers|keuzes)$", r"(?i)^pillars$"),
    "contactpersonen": (r"(?i)^contactpersonen$", r"(?i)^contactpersoon$"),
    "tags_samenwerkingen": (r"(?i)^tags$", r"(?i)^samenwerkingen$"),
    "reactiebeleid": (r"(?i)^reactiebeleid$", r"(?i)^community.?beheer$"),
}


def _heading_is_field_label(heading: str, pattern: str, *, key: str = "", strict: bool = False) -> bool:
    """True when the heading is essentially the field label, not a caption fragment."""
    h = (heading or "").strip()
    if not h or len(h) > 48:
        return False
    if strict:
        aliases = _FIGMA_HEADING_ALIASES.get(key) or ()
        return any(re.fullmatch(alias, h) for alias in aliases)
    match = re.search(pattern, h)
    if not match:
        return False
    remainder = (h[: match.start()] + h[match.end() :]).strip(" \t:-–—|/&,.")
    return len(remainder) <= 12


def _map_sections_to_fields(
    sections: dict[str, str],
    *,
    heading_only: bool = False,
    allow_preamble_fallback: bool = True,
) -> dict[str, dict[str, str]]:
    start: dict[str, str] = {}
    fields: dict[str, str] = {}
    for heading, body in sections.items():
        if heading == "_preamble":
            continue
        clean_body = _trim_creative_tail(body) if heading_only else (body or "").strip()
        if not clean_body:
            continue
        if _is_creative_brief_noise(heading, clean_body):
            continue
        heading_keys = [
            key
            for _bucket, key, pattern in _FIELD_PATTERNS
            if re.search(pattern, heading)
        ]
        for bucket, key, pattern in _FIELD_PATTERNS:
            if heading_only:
                heading_hit = _heading_is_field_label(
                    heading, pattern, key=key, strict=True
                )
                body_hit = False
            else:
                heading_hit = key in heading_keys
                # If the heading already names a field, do not also mine its body
                # for unrelated keys (e.g. "regio" inside a Doelgroep answer).
                body_hit = (not heading_keys) and bool(
                    re.search(pattern, clean_body[:200])
                )
            if heading_hit or body_hit:
                target = start if bucket == "start_answers" else fields
                if key not in target:
                    target[key] = normalize_extracted_text(clean_body)[:4000]
    # Fallback: put preamble into bedrijfsomschrijving if empty (PDF strategy docs).
    if allow_preamble_fallback and "_preamble" in sections and "bedrijfsomschrijving" not in start:
        pre = sections["_preamble"].strip()
        if len(pre) > 40 and not _is_creative_brief_noise("_preamble", pre):
            start["bedrijfsomschrijving"] = pre[:4000]
    return {"start_answers": start, "strategy_fields": fields}


def extract_pdf_text(file_bytes: bytes) -> str:
    return _read_pdf(io.BytesIO(file_bytes))["text"]


def _shrink_image(raw: bytes) -> bytes | None:
    """Keep one small JPEG for pages that have no text. Skip if Pillow is unavailable."""
    if not raw or len(raw) > 8_000_000:
        return None
    try:
        from io import BytesIO

        from PIL import Image
    except Exception:
        return raw if len(raw) <= 200_000 else None
    try:
        image = Image.open(BytesIO(raw))
        image.thumbnail((1024, 1024))
        out = BytesIO()
        image.convert("RGB").save(out, format="JPEG", quality=60)
    except Exception:
        return None
    data = out.getvalue()
    return data if len(data) <= 250_000 else None


def _read_pdf(source) -> dict[str, Any]:
    """Read text page by page. Keep at most four small images from pages without text."""
    from pypdf import PdfReader

    reader = PdfReader(source)
    parts: list[str] = []
    images: list[bytes] = []
    for page in reader.pages:
        text = page.extract_text() or ""
        parts.append(text)
        if len(text.strip()) >= 40 or len(images) >= 4:
            continue
        for image in list(getattr(page, "images", []) or [])[:1]:
            small = _shrink_image(getattr(image, "data", b"") or b"")
            if small:
                images.append(small)
            break
    return {"text": "\n".join(parts).strip(), "images": images}


def preview_canva_link(
    url: str,
    *,
    conn=None,
    pdf_bytes: bytes | None = None,
    access_token: str | None = None,
) -> dict[str, Any]:
    """Preview strategy proposals from a Canva design URL.

    Uses Canva Connect OAuth tokens (with refresh) or an explicit access_token /
    pdf_bytes override. Without access, returns clear admin steps and keeps PDF upload.
    """
    from maaike.canva_connect import (
        CanvaAccessError,
        canva_connect_status,
        export_design_pdf_bytes,
        extract_design_id,
        get_valid_access_token,
    )

    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Plak een Canva-link.")
    if not cleaned.startswith("http"):
        cleaned = "https://" + cleaned
    if not _is_canva_url(cleaned):
        raise ValueError("Dit lijkt geen Canva-link (canva.com).")

    design_id = extract_design_id(cleaned)
    status = canva_connect_status(conn)
    token = ""
    token_error = ""
    if pdf_bytes is None:
        try:
            token = get_valid_access_token(conn, access_token=access_token)
        except CanvaAccessError as exc:
            token_error = str(exc)
    else:
        token = (access_token or "").strip()

    base_meta = {
        "source_kind": "canva",
        "canva_url": cleaned,
        "design_id": design_id,
        "link_import_available": bool(token) or pdf_bytes is not None or status.get("link_import_available"),
        "access": status,
        "proposed": {
            "start_answers": {},
            "strategy_fields": {"canva_strategy_url": cleaned},
            "source_notes": [f"Canva-strategie: {cleaned}"],
            "field_sources": {},
        },
        "missing": [q["label"] for q in START_QUESTIONS],
        "filled_keys": [],
    }

    if pdf_bytes is None and not token:
        note = token_error or status.get("requirements_nl") or "Canva-koppeling ontbreekt."
        return {
            **base_meta,
            "readable": False,
            "content_extracted": False,
            "note": note,
            "open_questions": [
                note,
                "PDF-route blijft beschikbaar: exporteer het ontwerp als tekst-PDF en gebruik ‘Voorstellen ophalen via PDF’.",
            ],
        }

    try:
        raw = (
            pdf_bytes
            if pdf_bytes is not None
            else export_design_pdf_bytes(design_id, token=token)
        )
    except CanvaAccessError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CanvaAccessError(f"Canva-export mislukt: {exc}") from exc

    try:
        pdf_preview = preview_strategy_pdf(raw, filename=f"canva-{design_id}.pdf")
    except ValueError as exc:
        # Export worked but no extractable text (scan/image-only).
        return {
            **base_meta,
            "readable": True,
            "content_extracted": False,
            "note": (
                f"Canva-ontwerp geëxporteerd, maar geen tekst gelezen ({exc}). "
                "Gebruik een tekst-PDF-export of vul handmatig in."
            ),
            "open_questions": [
                "PDF-route blijft beschikbaar als de Connect-export geen tekst oplevert."
            ],
        }

    start = dict(pdf_preview.get("proposed", {}).get("start_answers") or {})
    fields = dict(pdf_preview.get("proposed", {}).get("strategy_fields") or {})
    fields["canva_strategy_url"] = cleaned
    field_sources = {
        key: f"Canva Connect · {design_id}"
        for key in list(start.keys()) + [k for k in fields if k != "canva_strategy_url"]
    }
    filled = {**start, **{k: v for k, v in fields.items() if k != "canva_strategy_url"}}
    return {
        **base_meta,
        "readable": True,
        "content_extracted": bool(filled),
        "char_count": pdf_preview.get("char_count") or 0,
        "section_headings": pdf_preview.get("section_headings") or [],
        "excerpt": pdf_preview.get("excerpt") or "",
        "filename": f"canva-{design_id}.pdf",
        "proposed": {
            "start_answers": start,
            "strategy_fields": fields,
            "source_notes": [
                f"Canva Connect-export: {cleaned}",
                f"Design-id {design_id}",
            ],
            "field_sources": field_sources,
        },
        "missing": [q["label"] for q in START_QUESTIONS if not start.get(q["key"])],
        "open_questions": [
            "Controleer de voorstellen. Alleen lege velden worden gevuld na goedkeuring.",
        ],
        "filled_keys": sorted(filled.keys()),
        "note": (
            "Voorstellen komen uit tekst die via Canva Connect uit het ontwerp is geëxporteerd."
            if filled
            else "Canva-ontwerp gelezen, maar geen strategievelden gevonden. PDF-route blijft beschikbaar."
        ),
    }


def _platform_label(hint: str) -> str:
    raw = str(hint or "").strip().lower()
    if not raw:
        return ""
    if "insta" in raw:
        return "Instagram"
    if "face" in raw or raw == "fb":
        return "Facebook"
    if "linked" in raw:
        return "LinkedIn"
    if "tiktok" in raw:
        return "TikTok"
    return str(hint).strip()[:80]


def preview_figma_strategy(
    conn,
    client_id: int,
    *,
    document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Propose strategy fills only from text/planning that is demonstrably in Figma.

    Creatives-only files may yield contentkeuzes/platforms from briefs, never invented
    doelgroep or bedrijfsdoelen.
    """
    from maaike.figma_planning import (
        collect_all_text_from_figma_document,
        extract_items_from_figma_document,
        fetch_figma_file,
        get_figma_connection,
        is_usable_classification,
    )

    link = get_figma_connection(conn, client_id)
    if not link.get("linked"):
        raise ValueError("Koppel eerst een Figma-bestand bij deze klant.")
    file_key = str(link.get("file_key") or "").strip()
    doc = document if isinstance(document, dict) else fetch_figma_file(file_key)

    text = collect_all_text_from_figma_document(doc)
    sections = _split_sections(text) if text else {}
    # Figma creatives are noisy: only map clear strategy headings, never brief scaffolding.
    mapped = (
        _map_sections_to_fields(
            sections,
            heading_only=True,
            allow_preamble_fallback=False,
        )
        if sections
        else {"start_answers": {}, "strategy_fields": {}}
    )
    start = dict(mapped["start_answers"])
    fields = dict(mapped["strategy_fields"])
    field_sources: dict[str, str] = {
        key: "Figma-tekst (strategie-kop in het bestand)"
        for key in list(start.keys()) + list(fields.keys())
    }

    items = extract_items_from_figma_document(doc, file_key)
    pillars = sorted(
        {
            str(item.get("pillar_raw") or "").strip()
            for item in items
            if item.get("pillar_usable") and is_usable_classification(item.get("pillar_raw"))
        }
    )
    platforms = sorted(
        {
            label
            for item in items
            if (label := _platform_label(item.get("platform_hint") or ""))
        }
    )
    if pillars and not str(fields.get("contentkeuzes") or "").strip():
        fields["contentkeuzes"] = "Contentpijlers uit Figma-planning: " + ", ".join(pillars)
        field_sources["contentkeuzes"] = "Figma-planning · Contentpijler"
    if platforms and not str(start.get("platforms") or "").strip():
        start["platforms"] = ", ".join(platforms)
        field_sources["platforms"] = "Figma-planning · platform in brief"

    filled = {**start, **fields}
    missing = [q["label"] for q in START_QUESTIONS if not start.get(q["key"])]
    notes = [
        f"Figma-bron: {link.get('source_url') or file_key}",
        f"{len(items)} planning-item(s) gelezen; {len(text)} tekens platte tekst.",
    ]
    if not filled:
        notes.append(
            "Geen strategievelden gevonden. Een Figma met alleen creatives levert "
            "geen doelgroep of bedrijfsdoelen op."
        )
    return {
        "source_kind": "figma",
        "file_key": file_key,
        "source_url": link.get("source_url") or "",
        "readable": True,
        "content_extracted": bool(text or items),
        "char_count": len(text),
        "planning_item_count": len(items),
        "section_headings": [k for k in sections if k != "_preamble"][:20],
        "excerpt": text[:1200],
        "proposed": {
            "start_answers": start,
            "strategy_fields": fields,
            "source_notes": notes,
            "field_sources": field_sources,
        },
        "missing": missing,
        "open_questions": [
            "Controleer de voorstellen. Alleen lege velden worden gevuld na goedkeuring.",
            "Velden die niet in Figma staan (bijv. doelgroep) blijven leeg.",
        ],
        "filled_keys": sorted(filled.keys()),
        "note": (
            "Voorstellen komen alleen uit tekst en planninglabels die in Figma staan."
            if filled
            else "Geen bruikbare strategie-informatie in dit Figma-bestand."
        ),
    }


_AI_ANSWER_KEYS = (
    "website",
    "bedrijfsomschrijving",
    "sectoren",
    "geografische_regio",
    "producten_diensten",
    "onderscheidend_vermogen",
    "gewenste_socialresultaten",
    "platforms",
    "tone_of_voice",
    "beschikbaar_beeld",
    "frequentie_beperkingen",
)
_AI_FIELD_KEYS = (
    "doelgroep",
    "concurrenten",
    "korte_termijn_doelen",
    "lange_termijn_doelen",
    "contentkeuzes",
    "contentpijlers",
    "contactpersonen",
    "tags_samenwerkingen",
    "reactiebeleid",
)


def normalize_extracted_text(value: str) -> str:
    """Join visual line wraps from a PDF. Keep paragraphs, lists and short headings."""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = re.split(r"\n\s*\n", text)
    cleaned: list[str] = []
    for paragraph in paragraphs:
        lines = [line.strip() for line in paragraph.splitlines() if line.strip()]
        if not lines:
            continue
        blocks: list[str] = []
        buffer = ""
        for line in lines:
            starts_item = bool(re.match(r"^(?:[-•*]|\d+[.)])\s+\S", line))
            starts_heading = len(line) <= 48 and line.endswith(":")
            if not buffer or starts_item or starts_heading:
                if buffer:
                    blocks.append(buffer)
                buffer = line
                continue
            if buffer.endswith("-") and line[:1].islower():
                buffer = buffer[:-1] + line
            else:
                buffer = f"{buffer} {line}"
        if buffer:
            blocks.append(buffer)
        cleaned.append("\n".join(blocks))
    return "\n\n".join(cleaned).strip()


_PLATFORM_NAMES = (
    "linkedin",
    "instagram",
    "facebook",
    "tiktok",
    "pinterest",
    "youtube",
    "threads",
)
_GOAL_HEADING = re.compile(
    r"(?i)^(?:\d+[.)]\s*)?(?:doelen(?:\s+en\s+kpi['’]?s)?|kpi['’]?s?|"
    r"gewenste social(?:resultaten)?|social doelen|doelstellingen)\b"
)
_GOAL_SECTION_STOP = re.compile(
    r"(?i)^(?:\d+[.)]\s*)?(?:content\s*strategie|contentkeuzes|content\s*pijlers|tone of voice|"
    r"schrijfstijl|stories?|doelgroep|bedrijfsomschrijving|over het bedrijf|concurrenten|"
    r"inzet\s*(?:&|en)\s*frequentie|platforms?|"
    r"kanalen|beschikbaar beeld|beeldmateriaal|frequentie|samenwerkingen|contactpersonen|"
    r"reactiebeleid|onderscheidend|website|sectoren|werkgebied|producten)\b"
)
_CONTENT_HEADING = re.compile(r"(?i)^(?:\d+[.)]\s*)?content\s*strategie\b")
_PILLAR_HEADING = re.compile(r"(?i)^(?:\d+[.)]\s*)?content\s*pijlers\b")
_TONE_HEADING = re.compile(r"(?i)^(?:\d+[.)]\s*)?tone of voice\b")
_COMPETITOR_HEADING = re.compile(r"(?i)^(?:\d+[.)]\s*)?concurrenten\b")
_COMP_NAME_HEADER = re.compile(r"(?i)^(?:naam|concurrent(?:en)?)\b")
_COMP_LABELS = (
    ("Don'ts", re.compile(r"(?i)^don['’]?ts\b|^donts\b")),
    ("Do's", re.compile(r"(?i)^do['’]?s\b")),
    ("Overig", re.compile(r"(?i)^overig(?:e informatie)?\b|^toelichting\b|^opmerking\b")),
)
_INZET_HEADING = re.compile(r"(?i)^(?:\d+[.)]\s*)?inzet\s*(?:&|en)\s*frequentie\b")
_INZET_COLUMN = re.compile(
    r"(?i)^(?:platform|platforms|kanaal|kanalen|frequentie|inzet|opmerking|toelichting|type|"
    r"credit\s*verdeling|creditverdeling|credits?)\b"
)
_CREDIT_HEADER = re.compile(r"(?i)^(?:credit\s*verdeling|creditverdeling|credits?)\b")
_CREDIT_VALUE = re.compile(r"(?i)(\d+(?:[.,]\d+)?\s*%|\d+(?:[.,]\d+)?\s*credits?)")
_FREQUENCY_LINE = re.compile(r"(?i)\bper\s+(?:week|maand|dag)|wekelijks|maandelijks|\d+\s*x\b")
_CHANNEL_PATTERNS = (
    ("LinkedIn", re.compile(r"(?i)\blinked\s*in\b")),
    ("Instagram", re.compile(r"(?i)\binsta(?:gram)?\b")),
    ("Facebook", re.compile(r"(?i)\bfacebook\b|\bfb\b")),
    ("TikTok", re.compile(r"(?i)\btik\s*tok\b")),
    ("Pinterest", re.compile(r"(?i)\bpinterest\b")),
    ("YouTube", re.compile(r"(?i)\byou\s*tube\b")),
    ("Threads", re.compile(r"(?i)\bthreads\b")),
    ("Twitter", re.compile(r"(?i)\btwitter\b")),
    ("Snapchat", re.compile(r"(?i)\bsnapchat\b")),
    ("WhatsApp", re.compile(r"(?i)\bwhats\s*app\b")),
    ("Google Business", re.compile(r"(?i)\bgoogle\s+business\b")),
    ("Nieuwsbrief", re.compile(r"(?i)\bnieuwsbrief\b|\bnewsletter\b")),
)
_PLATFORM_BLOCK = re.compile(
    r"(?im)(?:^|(?<=[.!?;]\s))(linkedin|instagram|facebook|tiktok|pinterest|youtube|threads)\b"
)


def _platform_labels(text: str) -> set[str]:
    return {name for name in _PLATFORM_NAMES if name in str(text or "").casefold()}


def _goals_section(source: str) -> str:
    """Text under a doelen/KPI heading, until the next other section."""
    lines = str(source or "").splitlines()
    start = None
    for index, line in enumerate(lines):
        if _GOAL_HEADING.search(line.strip()):
            start = index + 1
            break
    if start is None:
        return ""
    chunk: list[str] = []
    for line in lines[start:]:
        if chunk and _GOAL_SECTION_STOP.search(line.strip()):
            break
        chunk.append(line)
    return "\n".join(chunk).strip()


def _platform_blocks(pool: str, wanted: set[str]) -> list[str]:
    """Slices that start at a platform name and belong to the missing set."""
    text = str(pool or "").strip()
    if not text or not wanted:
        return []
    matches = list(_PLATFORM_BLOCK.finditer(text))
    blocks: list[str] = []
    for index, match in enumerate(matches):
        name = match.group(1).casefold()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        if name in wanted:
            block = text[match.start() : end].strip()
            if block:
                blocks.append(block)
    return blocks


def _complete_platform_goals(
    answers: dict[str, str],
    fields: dict[str, str],
    source_text: str,
) -> None:
    """Keep every platform's goals and KPIs, not only the first or LinkedIn."""
    section = _goals_section(source_text)
    if not section:
        return
    covered = _platform_labels(
        "\n".join(
            [
                answers.get("gewenste_socialresultaten", ""),
                fields.get("korte_termijn_doelen", ""),
                fields.get("lange_termijn_doelen", ""),
            ]
        )
    )
    missing = _platform_labels(section) - covered
    if not missing:
        return
    kept: list[str] = []
    for block in _platform_blocks(section, missing):
        cleaned = normalize_extracted_text(block)
        if cleaned and _value_is_in_source(cleaned, source_text):
            kept.append(cleaned)
    if not kept:
        return
    extra = "\n\n".join(kept)
    current = str(answers.get("gewenste_socialresultaten") or "").strip()
    answers["gewenste_socialresultaten"] = f"{current}\n\n{extra}".strip() if current else extra


def _section_body(source: str, heading: re.Pattern[str]) -> str:
    """Body under the first matching heading, until the next other section."""
    lines = str(source or "").splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        match = heading.search(stripped)
        if not match:
            continue
        rest = stripped[match.end() :].strip(" :–—-")
        chunk = [rest] if rest else []
        for follow in lines[index + 1 :]:
            follow_stripped = follow.strip()
            if follow_stripped and _GOAL_SECTION_STOP.search(follow_stripped) and not heading.search(follow_stripped):
                break
            chunk.append(follow)
        return "\n".join(chunk).strip()
    return ""


def _complete_content_strategy(fields: dict[str, str], source_text: str) -> None:
    """Fill contentkeuzes from either 'Contentstrategie' or 'Content strategie'."""
    section = _section_body(source_text, _CONTENT_HEADING)
    if not section:
        return
    cleaned = normalize_extracted_text(section)
    if not cleaned or not _value_is_in_source(cleaned, source_text):
        return
    current = str(fields.get("contentkeuzes") or "").strip()
    if not current or (len(cleaned) > len(current) + 40 and not _value_is_in_source(cleaned, current)):
        fields["contentkeuzes"] = cleaned


def _merge_content_text(strategy: str, pillars: str) -> str:
    """Show both saved parts once. Neither part is dropped."""
    left = str(strategy or "").strip()
    right = str(pillars or "").strip()
    if not right or right in left:
        return left
    if not left or left in right:
        return right
    return f"{left}\n\n{right}"


def _complete_content_pillars(fields: dict[str, str], source_text: str) -> None:
    """Fill contentpijlers from Contentpijlers or Content pijlers, without dropping strategy text."""
    section = _section_body(source_text, _PILLAR_HEADING)
    if not section:
        return
    cleaned = normalize_extracted_text(section)
    if not cleaned or not _value_is_in_source(cleaned, source_text):
        return
    strategy = str(fields.get("contentkeuzes") or "")
    if strategy.strip() and cleaned in strategy:
        return
    current = str(fields.get("contentpijlers") or "").strip()
    if not current or (len(cleaned) > len(current) + 40 and cleaned not in current):
        fields["contentpijlers"] = cleaned


def _complete_tone_of_voice(answers: dict[str, str], source_text: str) -> None:
    """Fill tone of voice from the slide titled Tone of voice, not from other slides."""
    section = _section_body(source_text, _TONE_HEADING)
    if not section:
        return
    cleaned = normalize_extracted_text(section)
    if not cleaned or not _value_is_in_source(cleaned, source_text):
        return
    current = str(answers.get("tone_of_voice") or "").strip()
    if current and _value_is_in_source(current, cleaned) and len(cleaned) <= len(current) + 40:
        return
    answers["tone_of_voice"] = cleaned


def _inzet_section(source: str) -> str:
    """Table under Inzet & Frequentie. Column headers are not the next slide."""
    lines = str(source or "").splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        match = _INZET_HEADING.search(stripped)
        if not match:
            continue
        rest = stripped[match.end() :].strip(" :–—-&")
        chunk = [rest] if rest else []
        for follow in lines[index + 1 :]:
            follow_stripped = follow.strip()
            if (
                follow_stripped
                and _GOAL_SECTION_STOP.search(follow_stripped)
                and not _INZET_HEADING.search(follow_stripped)
                and not _INZET_COLUMN.search(follow_stripped)
            ):
                break
            chunk.append(follow)
        return "\n".join(chunk).strip()
    return ""


def _channels_in_order(text: str) -> list[str]:
    found: list[tuple[int, str]] = []
    for label, pattern in _CHANNEL_PATTERNS:
        match = pattern.search(text)
        if match:
            found.append((match.start(), label))
    found.sort(key=lambda item: item[0])
    return [label for _, label in found]


def _complete_inzet_platforms(answers: dict[str, str], source_text: str) -> None:
    """Fill platforms with every channel from the Inzet & Frequentie table."""
    section = _inzet_section(source_text)
    if not section:
        return
    found = _channels_in_order(section)
    if not found:
        return
    listed = ", ".join(found)
    current = str(answers.get("platforms") or "")
    missing = [name for name in found if name.casefold() not in current.casefold()]
    if not current.strip() or missing or not _value_is_in_source(current, section):
        answers["platforms"] = listed


def _is_inzet_header(line: str) -> bool:
    text = str(line or "").strip()
    if not text or _channels_in_order(text):
        return False
    return bool(_INZET_COLUMN.search(text) or _CREDIT_HEADER.search(text))


def _credit_pairs(section: str) -> list[tuple[str, str]]:
    """Pair each platform with its credit from the Inzet & Frequentie table."""
    lines = [line.strip() for line in str(section or "").splitlines() if line.strip()]
    header_at = next(
        (
            index
            for index, line in enumerate(lines)
            if _CREDIT_HEADER.search(line) and not _channels_in_order(line)
        ),
        None,
    )
    if header_at is not None:
        values: list[str] = []
        for follow in lines[header_at + 1 :]:
            if _is_inzet_header(follow):
                break
            if _FREQUENCY_LINE.search(follow) and not _CREDIT_VALUE.search(follow):
                break
            match = _CREDIT_VALUE.search(follow)
            if match:
                values.append(match.group(1).strip())
        names = _channels_in_order("\n".join(lines))
        if names and values and len(names) == len(values):
            return list(zip(names, values))
    pairs: list[tuple[str, str]] = []
    pending = ""
    for line in lines:
        if _is_inzet_header(line):
            continue
        names = _channels_in_order(line)
        match = _CREDIT_VALUE.search(line)
        if names:
            pending = names[0]
            if match and not _FREQUENCY_LINE.search(line):
                pairs.append((pending, match.group(1).strip()))
                pending = ""
            continue
        if pending and match and not (_FREQUENCY_LINE.search(line) and "%" not in line and "credit" not in line.casefold()):
            pairs.append((pending, match.group(1).strip()))
            pending = ""
    return pairs


def _complete_inzet_credits(answers: dict[str, str], source_text: str) -> None:
    """Fill credit verdeling with each platform's credits from the Inzet table."""
    section = _inzet_section(source_text)
    pairs = _credit_pairs(section)
    if not pairs:
        return
    rendered = "\n".join(f"{name}: {value}" for name, value in pairs)
    current = str(answers.get("frequentie_beperkingen") or "")
    missing = [
        name
        for name, value in pairs
        if name.casefold() not in current.casefold() or value.casefold() not in current.casefold()
    ]
    if not current.strip() or missing:
        answers["frequentie_beperkingen"] = rendered


def _competitor_label(line: str) -> tuple[str, str]:
    """Return (label, remainder). Remainder is empty when the line is only the label."""
    text = str(line or "").strip()
    for label, pattern in _COMP_LABELS:
        match = pattern.search(text)
        if match:
            return label, text[match.end() :].strip(" :–—-")
    return "", ""


def _render_competitors(blocks: list[dict[str, object]]) -> str:
    chunks: list[str] = []
    for block in blocks:
        rows: list[str] = []
        name = str(block.get("name") or "").strip()
        if name:
            rows.append(name)
        grouped: list[tuple[str, list[str]]] = []
        for label, text in block.get("parts") or []:
            piece = str(text or "").strip()
            if not piece:
                continue
            if grouped and grouped[-1][0] == label:
                grouped[-1][1].append(piece)
            else:
                grouped.append((str(label), [piece]))
        for label, pieces in grouped:
            rows.append(f"{label}: " + " ".join(pieces))
        if rows:
            chunks.append("\n".join(rows))
    return "\n\n".join(chunks)


def _column_competitors(lines: list[str]) -> str:
    headers = [(index, _competitor_label(lines[index])[0]) for index in range(len(lines)) if _competitor_label(lines[index]) == (_competitor_label(lines[index])[0], "")]
    headers = [(index, label) for index, label in headers if label]
    labels = [label for _, label in headers]
    if len(labels) < 1 or len(labels) != len(set(labels)):
        return ""
    if not any(label in {"Do's", "Don'ts"} for label in labels):
        return ""
    names = [
        line
        for line in lines[: headers[0][0]]
        if not _COMP_NAME_HEADER.search(line)
    ]
    columns: dict[str, list[str]] = {}
    for index, (start, label) in enumerate(headers):
        end = headers[index + 1][0] if index + 1 < len(headers) else len(lines)
        columns[label] = lines[start + 1 : end]
    if not names or any(len(values) != len(names) for values in columns.values()):
        return ""
    blocks = [
        {"name": name, "parts": [(label, columns[label][row]) for _, label in headers]}
        for row, name in enumerate(names)
    ]
    return _render_competitors(blocks)


def _row_competitors(lines: list[str]) -> str:
    blocks: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    bucket = ""

    def next_line(index: int) -> str:
        for follow in lines[index + 1 :]:
            if follow.strip():
                return follow
        return ""

    for index, line in enumerate(lines):
        if _COMP_NAME_HEADER.search(line) and not _competitor_label(line)[0]:
            continue
        label, rest = _competitor_label(line)
        if label and not rest:
            if current is None:
                current = {"name": "", "parts": []}
                blocks.append(current)
            bucket = label
            continue
        if label and rest:
            if current is None:
                current = {"name": "", "parts": []}
                blocks.append(current)
            current["parts"].append((label, rest))
            bucket = label
            continue
        if _competitor_label(next_line(index))[0] == "Do's":
            current = {"name": line, "parts": []}
            blocks.append(current)
            bucket = ""
            continue
        if current is None:
            current = {"name": line, "parts": []}
            blocks.append(current)
            continue
        current["parts"].append((bucket or "Overig", line))
    return _render_competitors(blocks)


def _format_competitors(section: str) -> str:
    lines = [line.strip() for line in str(section or "").splitlines() if line.strip()]
    if not lines:
        return ""
    return _column_competitors(lines) or _row_competitors(lines)


def _complete_competitors(fields: dict[str, str], source_text: str) -> None:
    """Fill concurrenten only from the Concurrenten slide, one competitor per block."""
    section = _section_body(source_text, _COMPETITOR_HEADING)
    if not section:
        return
    rendered = _format_competitors(section)
    if not rendered:
        return
    current = str(fields.get("concurrenten") or "").strip()
    if current and _value_is_in_source(current, rendered) and len(rendered) <= len(current) + 40:
        return
    fields["concurrenten"] = rendered


def _value_is_in_source(value: str, source: str) -> bool:
    folded = " ".join(source.casefold().split())
    snippet = " ".join(str(value or "").casefold().split())
    if len(snippet) < 12:
        return False
    words = re.findall(r"[a-zà-ÿ0-9]{5,}", snippet)
    if len(words) < 3:
        return snippet[:80] in folded
    hits = sum(1 for word in words if word in folded)
    return hits / len(words) >= 0.7


_RETIRED_CLAUDE_MODELS = {
    "claude-sonnet-4-5",
    "claude-sonnet-4-5-20250929",
    "claude-sonnet-4-20250514",
}


def _active_claude_model(status: dict[str, Any]) -> str:
    model = str(status.get("model") or "").strip() or "claude-sonnet-5-5"
    if model in _RETIRED_CLAUDE_MODELS:
        return "claude-sonnet-5-5"
    return model


def _claude_message_body(status: dict[str, Any], content: Any) -> dict[str, Any]:
    model = _active_claude_model(status)
    body: dict[str, Any] = {
        "model": model,
        "max_tokens": 4000,
        "messages": [{"role": "user", "content": content}],
    }
    if model == "claude-sonnet-5-5":
        body["thinking"] = {"type": "between_tools"}
    return body


def suggest_fields_with_ai(text: str) -> dict[str, dict[str, str]]:
    """Ask the existing Claude connection. Drop anything not literally present in the PDF text."""
    from maaike.claude_analysis import claude_connection_status, resolve_claude_api_key

    status = claude_connection_status()
    if not status.get("configured"):
        return {"start_answers": {}, "strategy_fields": {}}
    resolved = resolve_claude_api_key()
    import os
    import requests

    base = os.getenv("CLAUDE_API_BASE", "").strip() or "https://api.anthropic.com"
    keys = list(_AI_ANSWER_KEYS) + list(_AI_FIELD_KEYS)
    prompt = (
        "Je deelt een Canva-onboarding in. De tekst kan door kolommen door elkaar staan. "
        "Kies per sleutel de tekst die inhoudelijk bij dat onderwerp hoort, niet het dichtstbijzijnde fragment. "
        "Antwoord met één JSON-object en alleen deze sleutels: "
        + ", ".join(keys)
        + ". Betekenis: website = url; bedrijfsomschrijving = wie het bedrijf is; "
        "sectoren = branche; geografische_regio = werkgebied; producten_diensten = aanbod; "
        "onderscheidend_vermogen = waarom dit merk anders is, geen locatielijst; "
        "doelgroep = voor wie; gewenste_socialresultaten, korte_termijn_doelen en lange_termijn_doelen = doelen en KPI's. "
        "Neem bij doelen en KPI's elk platform uit de PDF over, met de doelen en KPI's die bij dat platform horen. "
        "Niet alleen LinkedIn en niet alleen het eerste kanaal. Instagram, Facebook, TikTok en andere kanalen horen er net zo bij. "
        "Zet een termijn alleen in korte_termijn_doelen of lange_termijn_doelen als de PDF die termijn expliciet noemt. "
        "contentkeuzes = de tekst onder Contentstrategie of Content strategie, beide schrijfwijzen; "
        "contentpijlers = de tekst onder Contentpijlers of Content pijlers; "
        "beide horen bij het veld Contentstrategie en contentpijlers en blijven allebei bewaard; "
        "tone_of_voice = alleen de tekst van de slide met de titel Tone of voice, niet uit Stories of andere onderdelen; "
        "platforms = alle kanalen uit de tabel op de slide Inzet & Frequentie, ook als de titel Inzet en Frequentie is; "
        "beschikbaar_beeld = beeldmateriaal; "
        "frequentie_beperkingen = de creditverdeling per platform uit de tabel op de slide Inzet & Frequentie, niet de plaatsingsfrequentie; "
        "concurrenten = alleen de slide Concurrenten, elke concurrent onder elkaar met de bijbehorende do's, don'ts en overige informatie, niet uit andere slides; tags_samenwerkingen = samenwerkingen; "
        "contactpersonen = contact; reactiebeleid = reacties op comments. "
        "Kopieer de zinnen uit de PDF. Zet een lege string als het onderwerp ontbreekt. Verzin niets.\n\n"
        + text[:20000]
    )
    response = requests.post(
        f"{str(base).rstrip('/')}/v1/messages",
        headers={
            "content-type": "application/json",
            "x-api-key": resolved["key"],
            "anthropic-version": "2023-06-01",
        },
        json=_claude_message_body(status, prompt),
        timeout=45,
    )
    if response.status_code >= 400:
        return {"start_answers": {}, "strategy_fields": {}}
    body = response.json()
    raw = "".join(part.get("text", "") for part in body.get("content") or [] if isinstance(part, dict))
    return _parse_ai_fields(raw, source_text=text)


def suggest_fields_from_document(file_bytes: bytes) -> dict[str, dict[str, str]]:
    """Read a PDF without a text layer through the existing Claude connection."""
    import base64

    import requests

    from maaike.claude_analysis import claude_connection_status, resolve_claude_api_key

    status = claude_connection_status()
    if not status.get("configured"):
        raise ValueError(
            "Deze PDF heeft geen leesbare tekstlaag en de AI-koppeling is niet beschikbaar."
        )
    resolved = resolve_claude_api_key()
    keys = list(_AI_ANSWER_KEYS) + list(_AI_FIELD_KEYS)
    prompt = (
        "Lees alleen deze PDF. Antwoord met één JSON-object. Sleutels: "
        + ", ".join(keys)
        + ". Bij doelen en KPI's neem je elk platform over met zijn eigen doelen en KPI's, niet alleen LinkedIn. "
        "Contentstrategie en Content strategie zijn hetzelfde onderdeel. "
        "Neem ook Contentpijlers of Content pijlers apart over in contentpijlers. "
        "tone_of_voice komt alleen van de slide met de titel Tone of voice, niet van Stories. "
        "platforms = alle kanalen uit de tabel op de slide Inzet & Frequentie. "
        "frequentie_beperkingen = de creditverdeling per platform uit diezelfde tabel, niet de plaatsingsfrequentie. "
        "concurrenten komt alleen van de slide Concurrenten, met elke concurrent onder elkaar. "
        "Zet een sleutel op een lege string als die informatie niet in de PDF staat. Verzin niets."
    )
    base = __import__("os").getenv("CLAUDE_API_BASE", "").strip() or "https://api.anthropic.com"
    response = requests.post(
        f"{base.rstrip('/')}/v1/messages",
        headers={
            "content-type": "application/json",
            "x-api-key": resolved["key"],
            "anthropic-version": "2023-06-01",
        },
        json=_claude_message_body(
            status,
            [
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": base64.b64encode(file_bytes).decode("ascii"),
                    },
                },
                {"type": "text", "text": prompt},
            ],
        ),
        timeout=90,
    )
    if response.status_code >= 400:
        raise ValueError("De AI-koppeling kon deze PDF niet lezen. Probeer het opnieuw.")
    body = response.json()
    raw = "".join(part.get("text", "") for part in body.get("content") or [] if isinstance(part, dict))
    return _parse_ai_fields(raw, source_text=None)


def _parse_ai_fields(raw: str, source_text: str | None) -> dict[str, dict[str, str]]:
    import json

    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return {"start_answers": {}, "strategy_fields": {}}
    parsed = json.loads(raw[start : end + 1])
    answers: dict[str, str] = {}
    fields: dict[str, str] = {}
    for key in _AI_ANSWER_KEYS:
        value = str(parsed.get(key) or "").strip()
        if value and (source_text is None or _value_is_in_source(value, source_text)):
            answers[key] = normalize_extracted_text(value)
    for key in _AI_FIELD_KEYS:
        value = str(parsed.get(key) or "").strip()
        if value and (source_text is None or _value_is_in_source(value, source_text)):
            fields[key] = normalize_extracted_text(value)
    if source_text:
        _complete_platform_goals(answers, fields, source_text)
        _complete_content_strategy(fields, source_text)
        _complete_content_pillars(fields, source_text)
        _complete_tone_of_voice(answers, source_text)
        _complete_inzet_platforms(answers, source_text)
        _complete_inzet_credits(answers, source_text)
        _complete_competitors(fields, source_text)
    return {"start_answers": answers, "strategy_fields": fields}


def suggest_fields_with_images(images: list[bytes]) -> dict[str, dict[str, str]]:
    """Send a few small page images, never the original PDF."""
    import base64

    import requests

    from maaike.claude_analysis import claude_connection_status, resolve_claude_api_key

    status = claude_connection_status()
    if not status.get("configured") or not images:
        return {"start_answers": {}, "strategy_fields": {}}
    resolved = resolve_claude_api_key()
    keys = list(_AI_ANSWER_KEYS) + list(_AI_FIELD_KEYS)
    content: list[dict[str, Any]] = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(image).decode("ascii")},
        }
        for image in images[:4]
    ]
    content.append(
        {
            "type": "text",
            "text": (
                "Lees alleen deze pagina-afbeeldingen. Antwoord met één JSON-object. Sleutels: "
                + ", ".join(keys)
                + ". Bij doelen en KPI's neem je elk platform over met zijn eigen doelen en KPI's, niet alleen LinkedIn. "
                "Contentstrategie en Content strategie zijn hetzelfde onderdeel. "
                "Neem ook Contentpijlers of Content pijlers apart over in contentpijlers. "
                "tone_of_voice komt alleen van de slide met de titel Tone of voice, niet van Stories. "
                "platforms = alle kanalen uit de tabel op de slide Inzet & Frequentie. "
                "frequentie_beperkingen = de creditverdeling per platform uit diezelfde tabel, niet de plaatsingsfrequentie. "
                "concurrenten komt alleen van de slide Concurrenten, met elke concurrent onder elkaar. "
                "Lege string als het er niet staat. Verzin niets."
            ),
        }
    )
    base = __import__("os").getenv("CLAUDE_API_BASE", "").strip() or "https://api.anthropic.com"
    response = requests.post(
        f"{base.rstrip('/')}/v1/messages",
        headers={
            "content-type": "application/json",
            "x-api-key": resolved["key"],
            "anthropic-version": "2023-06-01",
        },
        json=_claude_message_body(status, content),
        timeout=90,
    )
    if response.status_code >= 400:
        return {"start_answers": {}, "strategy_fields": {}}
    body = response.json()
    raw = "".join(part.get("text", "") for part in body.get("content") or [] if isinstance(part, dict))
    return _parse_ai_fields(raw, source_text=None)


_PDF_JOB_STALE_SECONDS = 180


def pdf_digest(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def _parse_job_time(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def claim_pdf_import_job(conn, client_id: int, digest: str, filename: str) -> dict[str, Any]:
    """Start one PDF read per file hash. A repeat while it runs does not start another."""
    current = get_strategy(conn, client_id)
    fields = dict(current.get("strategy_fields") or {})
    job = fields.get("pdf_import_job") if isinstance(fields.get("pdf_import_job"), dict) else {}
    now = datetime.now(timezone.utc)
    if (
        job.get("sha256") == digest
        and job.get("status") == "ready"
        and isinstance(job.get("preview"), dict)
    ):
        return {"action": "ready", "preview": dict(job["preview"])}
    if job.get("sha256") == digest and job.get("status") == "processing":
        started = _parse_job_time(str(job.get("started_at") or ""))
        age = (now - started).total_seconds() if started else _PDF_JOB_STALE_SECONDS
        if age < _PDF_JOB_STALE_SECONDS:
            return {"action": "processing", "token": job.get("token")}
    token = now.isoformat()
    fields["pdf_import_job"] = {
        "sha256": digest,
        "filename": filename or "strategie.pdf",
        "status": "processing",
        "token": token,
        "started_at": token,
        "error": "",
    }
    save_strategy(
        conn,
        client_id,
        account_info=current.get("account_info"),
        start_answers=current.get("start_answers"),
        strategy_fields=fields,
        source_notes=current.get("source_notes"),
        mark_complete=False,
    )
    return {"action": "start", "token": token}


def complete_pdf_import_job(
    conn,
    client_id: int,
    digest: str,
    token: str,
    preview: dict[str, Any],
) -> bool:
    """Store the preview only for the job that claimed this file."""
    current = get_strategy(conn, client_id)
    fields = dict(current.get("strategy_fields") or {})
    job = fields.get("pdf_import_job") if isinstance(fields.get("pdf_import_job"), dict) else {}
    if job.get("sha256") != digest or job.get("token") != token:
        return False
    fields["pdf_import_job"] = {
        **job,
        "status": "ready",
        "error": "",
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "preview": preview,
    }
    save_strategy(
        conn,
        client_id,
        account_info=current.get("account_info"),
        start_answers=current.get("start_answers"),
        strategy_fields=fields,
        source_notes=current.get("source_notes"),
        mark_complete=False,
    )
    return True


def fail_pdf_import_job(conn, client_id: int, digest: str, token: str, message: str) -> None:
    current = get_strategy(conn, client_id)
    fields = dict(current.get("strategy_fields") or {})
    job = fields.get("pdf_import_job") if isinstance(fields.get("pdf_import_job"), dict) else {}
    if job.get("sha256") != digest or job.get("token") != token or job.get("status") == "ready":
        return
    fields["pdf_import_job"] = {
        **job,
        "status": "failed",
        "error": str(message or "De PDF kon niet worden verwerkt.")[:400],
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }
    save_strategy(
        conn,
        client_id,
        account_info=current.get("account_info"),
        start_answers=current.get("start_answers"),
        strategy_fields=fields,
        source_notes=current.get("source_notes"),
        mark_complete=False,
    )


def preview_strategy_pdf(
    file_bytes: bytes,
    *,
    filename: str = "",
    simulate: bool = False,
) -> dict[str, Any]:
    if not file_bytes:
        raise ValueError("Leeg PDF-bestand.")
    if len(file_bytes) > 100_000_000:
        raise ValueError("Deze PDF is groter dan 100 MB.")
    if not file_bytes.startswith(b"%PDF"):
        raise ValueError("Dit bestand is geen PDF. Kies een .pdf-bestand.")
    read = _read_pdf(io.BytesIO(file_bytes))
    text = read["text"]
    sections: dict[str, str] = {}
    if not text:
        ai = suggest_fields_with_images(read["images"]) if read["images"] else {"start_answers": {}, "strategy_fields": {}}
        mapped = {
            "start_answers": dict(ai.get("start_answers") or {}),
            "strategy_fields": dict(ai.get("strategy_fields") or {}),
        }
        if not mapped["start_answers"] and not mapped["strategy_fields"]:
            raise ValueError(
                "Deze PDF bevat geen leesbare tekst. Exporteer hem vanuit Canva opnieuw als PDF met tekst."
            )
    else:
        sections = _split_sections(text)
        ai = {"start_answers": {}, "strategy_fields": {}}
        if not simulate:
            try:
                ai = suggest_fields_with_ai(text)
            except Exception:
                ai = {"start_answers": {}, "strategy_fields": {}}
        if ai.get("start_answers") or ai.get("strategy_fields"):
            mapped = {
                "start_answers": dict(ai.get("start_answers") or {}),
                "strategy_fields": dict(ai.get("strategy_fields") or {}),
            }
        else:
            mapped = _map_sections_to_fields(sections)
    filled = {**mapped["start_answers"], **mapped["strategy_fields"]}
    missing = [q["label"] for q in START_QUESTIONS if not mapped["start_answers"].get(q["key"])]
    field_sources = {
        key: f"PDF-strategie ({filename or 'upload'})" for key in filled
    }
    return {
        "source_kind": "strategy_pdf",
        "filename": filename or "strategie.pdf",
        "readable": True,
        "content_extracted": True,
        "char_count": len(text),
        "section_headings": [k for k in sections if k != "_preamble"][:20],
        "excerpt": text[:1200],
        "proposed": {
            "start_answers": mapped["start_answers"],
            "strategy_fields": mapped["strategy_fields"],
            "source_notes": [f"PDF-strategie import: {filename or 'upload'}"],
            "field_sources": field_sources,
        },
        "missing": missing,
        "open_questions": [
            "Controleer de preview. Handmatige antwoorden blijven behouden bij opslaan."
        ],
        "filled_keys": sorted(filled.keys()),
    }


def _same_proposal(existing: Any, staged: dict[str, Any]) -> bool:
    if not isinstance(existing, dict):
        return False

    def norm(block: Any) -> dict[str, str]:
        return {
            str(key): str(value).strip()
            for key, value in dict(block or {}).items()
            if str(value or "").strip()
        }

    return (
        norm(existing.get("start_answers")) == norm(staged.get("start_answers"))
        and norm(existing.get("strategy_fields")) == norm(staged.get("strategy_fields"))
        and str(existing.get("source_kind") or "") == str(staged.get("source_kind") or "")
        and str(existing.get("filename") or "") == str(staged.get("filename") or "")
    )


def apply_strategy_import(
    conn,
    client_id: int,
    *,
    proposed: dict[str, Any],
    preserve_manual: bool = True,
    stage_only: bool = True,
    source_kind: str = "",
    filename: str = "",
    file_ref: str = "",
) -> dict[str, Any]:
    """Stage or merge a preview. Default: stage as proposal until the editor approves.

    Manual answers stay untouched. Canva URL may be saved immediately (optional link only).
    """
    current = get_strategy(conn, client_id)
    answers = dict(current["start_answers"] or {})
    fields = dict(current["strategy_fields"] or {})
    notes = list(current["source_notes"] or [])

    proposed_answers = {
        k: str(v).strip()
        for k, v in (proposed.get("start_answers") or {}).items()
        if str(v or "").strip()
    }
    proposed_fields = {
        k: str(v).strip()
        for k, v in (proposed.get("strategy_fields") or {}).items()
        if str(v or "").strip()
    }

    # Optional Canva link is not a content proposal — store immediately.
    canva = str(proposed_fields.pop("canva_strategy_url", "") or proposed_fields.pop("canva_url", "") or "").strip()
    if canva:
        fields["canva_strategy_url"] = canva

    activated_pdf: dict[str, Any] | None = None
    if file_ref:
        from maaike.strategy_files import activate_strategy_pdf

        activated_pdf = activate_strategy_pdf(conn, client_id, file_ref, filename=filename)

    if activated_pdf is not None:
        fields["strategy_pdf_ref"] = activated_pdf["file_ref"]
        fields["last_pdf_meta"] = {
            "filename": activated_pdf["filename"],
            "source_kind": source_kind or "strategy_pdf",
            "file_ref": activated_pdf["file_ref"],
            "byte_size": activated_pdf["byte_size"],
            "updated_at": activated_pdf["updated_at"],
        }
    elif filename or source_kind == "strategy_pdf":
        existing_meta = dict(fields.get("last_pdf_meta") or {})
        fields["last_pdf_meta"] = {
            **existing_meta,
            "filename": filename or existing_meta.get("filename") or "strategie.pdf",
            "source_kind": source_kind or existing_meta.get("source_kind") or "strategy_pdf",
        }

    if stage_only:
        # Drop keys the editor already filled manually when preserve_manual.
        if preserve_manual:
            proposed_answers = {
                k: v
                for k, v in proposed_answers.items()
                if not str(answers.get(k) or "").strip()
            }
            proposed_fields = {
                k: v
                for k, v in proposed_fields.items()
                if not str(fields.get(k) or "").strip()
            }
        has_proposal_content = bool(proposed_answers or proposed_fields)
        staged = {
            "start_answers": proposed_answers,
            "strategy_fields": proposed_fields,
            "source_notes": list(proposed.get("source_notes") or []),
            "field_sources": dict(proposed.get("field_sources") or {}),
            "source_kind": source_kind or "import",
            "filename": filename or "",
            "preserve_manual": bool(preserve_manual),
        }
        existing_pending = fields.get("pending_proposal")
        current_ref = str((current.get("strategy_fields") or {}).get("strategy_pdf_ref") or "")
        new_ref = str(fields.get("strategy_pdf_ref") or "")
        if has_proposal_content and _same_proposal(existing_pending, staged) and current_ref == new_ref:
            return get_strategy(conn, client_id)
        if has_proposal_content:
            fields["pending_proposal"] = staged
            fields["proposal_confirmed_at"] = None
            fields["review_status"] = "te_controleren"
        else:
            # PDF/Canva meta may still be stored; no empty proposal that blocks afronden.
            fields["pending_proposal"] = None
            if fields.get("review_status") == "te_controleren":
                fields["review_status"] = "concept"
        return save_strategy(
            conn,
            client_id,
            account_info=current["account_info"],
            start_answers=answers,
            strategy_fields=fields,
            source_notes=notes,
            mark_complete=False,
        )

    # Legacy immediate merge path (still never overwrites filled answers when preserve_manual).
    provenance_updates: dict[str, str] = {}
    for key, text in proposed_answers.items():
        if preserve_manual and str(answers.get(key) or "").strip():
            continue
        answers[key] = text
        provenance_updates[key] = "hamster"
    for key, text in proposed_fields.items():
        if preserve_manual and str(fields.get(key) or "").strip():
            continue
        fields[key] = text
    for note in proposed.get("source_notes") or []:
        if note and note not in notes:
            notes.append(note)
    return save_strategy(
        conn,
        client_id,
        account_info=current["account_info"],
        start_answers=answers,
        strategy_fields=fields,
        source_notes=notes,
        mark_complete=False,
        provenance_updates=provenance_updates,
    )


def approve_strategy_proposal(
    conn,
    client_id: int,
    *,
    edited_proposal: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge staged proposal into the saved strategy after editor approval."""
    current = get_strategy(conn, client_id)
    fields = dict(current["strategy_fields"] or {})
    stored = fields.get("pending_proposal")
    has_stored = isinstance(stored, dict) and (
        stored.get("start_answers") or stored.get("strategy_fields")
    )
    if not has_stored:
        # A repeated confirm after a lost response must not fail or apply twice.
        if fields.get("proposal_confirmed_at"):
            return current
        raise ValueError("Er is geen voorstel om goed te keuren.")
    pending = edited_proposal or stored
    if not isinstance(pending, dict):
        raise ValueError("Er is geen voorstel om goed te keuren.")
    answers = dict(current["start_answers"] or {})
    notes = list(current["source_notes"] or [])
    preserve_manual = bool(pending.get("preserve_manual", True))
    provenance_updates: dict[str, str] = {}

    for key, value in (pending.get("start_answers") or {}).items():
        text = str(value or "").strip()
        if not text:
            continue
        if preserve_manual and str(answers.get(key) or "").strip():
            continue
        answers[key] = text
        provenance_updates[key] = "approved"
    for key, value in (pending.get("strategy_fields") or {}).items():
        text = str(value or "").strip()
        if not text or key in {"canva_strategy_url", "canva_url"}:
            continue
        if preserve_manual and str(fields.get(key) or "").strip():
            continue
        fields[key] = text
    for note in pending.get("source_notes") or []:
        if note and note not in notes:
            notes.append(note)

    fields["pending_proposal"] = None
    fields["proposal_confirmed_at"] = datetime.now(timezone.utc).isoformat()
    fields["review_status"] = "concept"
    competitor_text = str(fields.get("concurrenten") or "").strip()
    if competitor_text:
        from maaike.comparison_service import remember_brand_competitors

        names = [
            " ".join(part.split()).strip(" .,;")
            for part in re.split(r"[,;\n•]+", competitor_text)
            if part.strip()
        ]
        remember_brand_competitors(conn, client_id, names)
    return save_strategy(
        conn,
        client_id,
        account_info=current["account_info"],
        start_answers=answers,
        strategy_fields=fields,
        source_notes=notes,
        mark_complete=False,
        provenance_updates=provenance_updates,
    )


def discard_strategy_proposal(conn, client_id: int) -> dict[str, Any]:
    """Drop staged proposal without changing saved answers."""
    current = get_strategy(conn, client_id)
    fields = dict(current["strategy_fields"] or {})
    if "pending_proposal" not in fields:
        return current
    fields["pending_proposal"] = None
    fields["proposal_confirmed_at"] = None
    fields["review_status"] = "concept"
    return save_strategy(
        conn,
        client_id,
        account_info=current["account_info"],
        start_answers=current["start_answers"],
        strategy_fields=fields,
        source_notes=current["source_notes"],
        mark_complete=False,
    )


def strategy_overview(conn, client_id: int) -> dict[str, Any]:
    """Structured overview for Targets & Strategy (what Maaike sees at a glance)."""
    data = get_strategy(conn, client_id)
    answers = data["start_answers"] or {}
    fields = data["strategy_fields"] or {}
    sections = [
        {
            "id": "bedrijfscontext",
            "title": "Bedrijfscontext",
            "items": [
                {"label": "Website", "value": answers.get("website") or ""},
                {"label": "Omschrijving", "value": answers.get("bedrijfsomschrijving") or ""},
                {"label": "Sectoren", "value": answers.get("sectoren") or ""},
                {"label": "Regio", "value": answers.get("geografische_regio") or ""},
                {"label": "Producten/diensten", "value": answers.get("producten_diensten") or ""},
            ],
        },
        {
            "id": "doelgroep_onderscheid",
            "title": "Doelgroep, onderscheid & concurrenten",
            "items": [
                {"label": "Doelgroep", "value": fields.get("doelgroep") or ""},
                {"label": "Onderscheid", "value": answers.get("onderscheidend_vermogen") or ""},
                {"label": "Concurrenten", "value": fields.get("concurrenten") or ""},
            ],
        },
        {
            "id": "doelen",
            "title": "Doelen",
            "items": [
                {"label": "Korte termijn", "value": fields.get("korte_termijn_doelen") or ""},
                {"label": "Lange termijn", "value": fields.get("lange_termijn_doelen") or ""},
                {"label": "Socialdoelen", "value": answers.get("gewenste_socialresultaten") or ""},
            ],
        },
        {
            "id": "content_platforms",
            "title": "Content, platforms & frequentie",
            "items": [
                {
                    "label": "Contentstrategie en contentpijlers",
                    "value": _merge_content_text(
                        fields.get("contentkeuzes") or "",
                        fields.get("contentpijlers") or "",
                    ),
                },
                {"label": "Platforms", "value": answers.get("platforms") or ""},
                {"label": "Credit verdeling", "value": answers.get("frequentie_beperkingen") or ""},
            ],
        },
        {
            "id": "stijl_beeld",
            "title": "Huisstijl, tone of voice & beeld",
            "items": [
                {"label": "Tone of voice", "value": answers.get("tone_of_voice") or fields.get("tone_of_voice") or ""},
                {"label": "Beschikbaar beeld", "value": answers.get("beschikbaar_beeld") or ""},
                {"label": "Nieuw materiaal", "value": answers.get("nieuw_materiaal") or ""},
            ],
        },
        {
            "id": "afspraken",
            "title": "Contact, tags, samenwerkingen & reacties",
            "items": [
                {"label": "Contactpersonen", "value": fields.get("contactpersonen") or ""},
                {"label": "Tags/samenwerkingen", "value": fields.get("tags_samenwerkingen") or ""},
                {"label": "Reactiebeleid", "value": fields.get("reactiebeleid") or ""},
                {"label": "Canva-bron", "value": fields.get("canva_strategy_url") or ""},
            ],
        },
    ]
    missing = []
    for section in sections:
        for item in section["items"]:
            if not str(item["value"] or "").strip():
                missing.append(f"{section['title']}: {item['label']}")
    visible_fields = {key: value for key, value in fields.items() if key != "website_read_cache"}
    return {
        **data,
        "strategy_fields": visible_fields,
        "overview_sections": sections,
        "missing_overview": missing,
        "canva_url": data.get("canva_url") or fields.get("canva_strategy_url") or "",
    }
