"""Read a client website and propose company facts that stay editable."""

from __future__ import annotations

import ipaddress
import re
import socket
from html import unescape
from typing import Any
from urllib.parse import urljoin, urlparse

COMPANY_ANSWER_KEYS = (
    "bedrijfsomschrijving",
    "sectoren",
    "geografische_regio",
    "producten_diensten",
)
COMPANY_FIELD_KEYS = ("contactpersonen",)
WEBSITE_PROVENANCE = "website"
_MAX_BYTES = 1_500_000
_MAX_PAGES = 3
_LINK_HINTS = ("over", "about", "contact", "dienst", "service", "team", "bedrijf", "wie-zijn")
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; HAMSTER/1.0; +https://redrockagency.nl)",
    "Accept": "text/html,application/xhtml+xml;q=0.9,text/plain;q=0.8",
}


def _website_candidate(raw: str) -> str:
    """Use the first public address, also when a source note follows it."""
    text = str(raw or "").strip()
    explicit = re.search(r"https?://[^\s<>\"')\]]+", text, flags=re.IGNORECASE)
    if explicit:
        return explicit.group(0).rstrip(".,;")
    bare = re.search(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/[^\s<>\"')\]]*)?", text, flags=re.IGNORECASE)
    if bare:
        return bare.group(0).rstrip(".,;")
    return text


def normalize_website_url(raw: str) -> str:
    """Accept a bare domain or an http(s) URL. Reject local and private targets."""
    text = _website_candidate(raw)
    if not text or any(char.isspace() for char in text):
        raise ValueError("Vul een geldig webadres in, bijvoorbeeld www.voorbeeld.nl.")
    if not re.match(r"^https?://", text, flags=re.IGNORECASE):
        text = f"https://{text}"
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
        raise ValueError("Vul een geldig webadres in, bijvoorbeeld www.voorbeeld.nl.")
    _assert_public_host(host)
    path = parsed.path or ""
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme}://{host}{path}{query}".rstrip("/") or f"{parsed.scheme}://{host}"


def _assert_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    ):
        raise ValueError("Dit webadres kan niet worden uitgelezen.")


def _assert_public_host(hostname: str) -> None:
    host = hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Dit webadres kan niet worden uitgelezen.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _assert_public_ip(literal)
        return
    if "." not in host:
        raise ValueError("Vul een geldig webadres in, bijvoorbeeld www.voorbeeld.nl.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError("De website is niet bereikbaar.") from exc
    if not infos:
        raise ValueError("De website is niet bereikbaar.")
    for info in infos:
        _assert_public_ip(ipaddress.ip_address(info[4][0]))


def _host_key(hostname: str) -> str:
    host = hostname.lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def html_to_text(html: str) -> str:
    """Drop scripts and tags. Keep visible words for the company summary."""
    without = re.sub(r"(?is)<(script|style|noscript|svg)\b[^>]*>.*?</\1>", " ", html or "")
    title = ""
    title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", without)
    if title_match:
        title = re.sub(r"(?is)<[^>]+>", " ", title_match.group(1))
    description = ""
    for match in re.finditer(r"(?is)<meta\b[^>]*>", without):
        tag = match.group(0)
        if not re.search(r"(?is)\bname\s*=\s*['\"]description['\"]", tag) and not re.search(
            r"(?is)\bproperty\s*=\s*['\"]og:description['\"]", tag
        ):
            continue
        content = re.search(r"(?is)\bcontent\s*=\s*['\"](.*?)['\"]", tag)
        if content:
            description = content.group(1)
            break
    without = re.sub(r"(?is)<br\s*/?>", "\n", without)
    without = re.sub(r"(?is)</(p|div|li|tr|h[1-6]|section|article)>", "\n", without)
    without = re.sub(r"(?is)<[^>]+>", " ", without)
    text = unescape(without)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    body = "\n".join(line for line in lines if line)
    parts = [part.strip() for part in (unescape(title), unescape(description), body) if part and part.strip()]
    return "\n".join(parts).strip()


def _same_site(origin: str, candidate: str) -> bool:
    base = urlparse(origin)
    other = urlparse(candidate)
    if other.scheme not in {"http", "https"}:
        return False
    return _host_key(base.hostname or "") == _host_key(other.hostname or "")


def _interesting_links(page_url: str, html: str) -> list[str]:
    found: list[str] = []
    for match in re.finditer(r"(?is)<a\b[^>]*href\s*=\s*['\"]([^'\"]+)['\"][^>]*>(.*?)</a>", html or ""):
        href = unescape(match.group(1)).strip()
        label = re.sub(r"(?is)<[^>]+>", " ", match.group(2))
        blob = f"{href} {label}".casefold()
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        if not any(hint in blob for hint in _LINK_HINTS):
            continue
        absolute = urljoin(page_url, href)
        if not _same_site(page_url, absolute):
            continue
        cleaned = absolute.split("#", 1)[0]
        if cleaned not in found and cleaned.rstrip("/") != page_url.rstrip("/"):
            found.append(cleaned)
        if len(found) >= _MAX_PAGES - 1:
            break
    return found


def _read_response_text(response: Any) -> str:
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_content(8192):
        if not chunk:
            continue
        size += len(chunk)
        chunks.append(chunk)
        if size >= _MAX_BYTES:
            break
    raw = b"".join(chunks)
    encoding = response.encoding or "utf-8"
    return raw.decode(encoding, errors="replace")


def _fetch_document(url: str) -> tuple[str, str]:
    import requests

    current = url
    response = None
    try:
        for _ in range(5):
            normalize_website_url(current)
            response = requests.get(
                current,
                headers=_HEADERS,
                timeout=(5, 12),
                allow_redirects=False,
                stream=True,
            )
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location") or ""
                response.close()
                response = None
                if not location:
                    raise ValueError("De website is niet bereikbaar.")
                current = urljoin(current, location)
                continue
            if response.status_code >= 400:
                raise ValueError("De website is niet bereikbaar.")
            content_type = (response.headers.get("Content-Type") or "").lower()
            if "html" not in content_type and "text" not in content_type and content_type:
                raise ValueError("Deze website leverde geen leesbare tekst.")
            return current, _read_response_text(response)
        raise ValueError("De website is niet bereikbaar.")
    finally:
        if response is not None:
            response.close()


def fetch_website_text(url: str) -> str:
    """Download the public page and a few same-site about/contact links."""
    final_url, first_html = _fetch_document(url)
    pages = [html_to_text(first_html)]
    for link in _interesting_links(final_url, first_html):
        try:
            _ignored, html = _fetch_document(link)
        except ValueError:
            continue
        pages.append(html_to_text(html))
        if len(pages) >= _MAX_PAGES:
            break
    text = "\n\n".join(part for part in pages if part).strip()
    if len(text) < 40:
        raise ValueError("Op deze website stond te weinig tekst om uit te lezen.")
    return text[:20000]


def _grounded(value: str, source: str) -> bool:
    folded = " ".join(source.casefold().split())
    snippet = " ".join(str(value or "").casefold().split())
    if not snippet or not folded:
        return False
    if snippet in folded:
        return True
    words = re.findall(r"[a-zà-ÿ0-9]{4,}", snippet)
    if not words:
        return False
    hits = sum(1 for word in words if word in folded)
    return hits / len(words) >= 0.6


def suggest_company_fields(text: str, website: str) -> dict[str, Any]:
    """Ask Claude for company facts. Drop anything that is not supported by the page text."""
    from maaike.claude_analysis import claude_connection_status, resolve_claude_api_key
    from maaike.strategy_import import _claude_message_body

    status = claude_connection_status()
    if not status.get("configured"):
        return {"start_answers": {}, "strategy_fields": {}, "ai_available": False}
    resolved = resolve_claude_api_key()
    import json
    import os

    import requests

    keys = list(COMPANY_ANSWER_KEYS) + list(COMPANY_FIELD_KEYS)
    prompt = (
        "Je leest de tekst van een bedrijfswebsite. Antwoord met één JSON-object en alleen deze sleutels: "
        + ", ".join(keys)
        + ". Betekenis: bedrijfsomschrijving = wie het bedrijf is, kort; sectoren = branche; "
        "geografische_regio = werkgebied alleen als dat op de site staat; "
        "producten_diensten = het aanbod; contactpersonen = namen of functies alleen als die op de site staan. "
        "Gebruik alleen feiten uit de tekst. Verzin niets. Zet een lege string als het onderwerp ontbreekt.\n\n"
        f"WEBSITE: {website}\n\n{text[:20000]}"
    )
    base = os.getenv("CLAUDE_API_BASE", "").strip() or "https://api.anthropic.com"
    try:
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
    except requests.RequestException:
        return {"start_answers": {}, "strategy_fields": {}, "ai_available": True}
    if response.status_code >= 400:
        return {"start_answers": {}, "strategy_fields": {}, "ai_available": True}
    body = response.json()
    raw = "".join(part.get("text", "") for part in body.get("content") or [] if isinstance(part, dict))
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return {"start_answers": {}, "strategy_fields": {}, "ai_available": True}
    try:
        parsed = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return {"start_answers": {}, "strategy_fields": {}, "ai_available": True}
    answers: dict[str, str] = {}
    fields: dict[str, str] = {}
    for key in COMPANY_ANSWER_KEYS:
        value = str(parsed.get(key) or "").strip()
        if value and _grounded(value, text):
            answers[key] = value
    for key in COMPANY_FIELD_KEYS:
        value = str(parsed.get(key) or "").strip()
        if value and _grounded(value, text):
            fields[key] = value
    return {"start_answers": answers, "strategy_fields": fields, "ai_available": True}


def _can_replace(current: str, provenance: str) -> bool:
    if not str(current or "").strip():
        return True
    return provenance == WEBSITE_PROVENANCE


def apply_website_company(conn, client_id: int, website: str) -> dict[str, Any]:
    """Store the website and fill empty company fields. Keep manual edits."""
    from maaike.strategy import get_strategy, save_strategy
    from maaike.strategy_import import strategy_overview

    normalized = normalize_website_url(website)
    extracted: dict[str, Any] = {"start_answers": {}, "strategy_fields": {}, "ai_available": False}
    read_note = ""
    try:
        text = fetch_website_text(normalized)
        extracted = suggest_company_fields(text, normalized)
    except ValueError as exc:
        read_note = str(exc)

    current = get_strategy(conn, client_id)
    answers = dict(current.get("start_answers") or {})
    fields = dict(current.get("strategy_fields") or {})
    provenance = dict(fields.get("answer_provenance") or {})
    field_provenance = dict(fields.get("field_provenance") or {})
    answers["website"] = normalized

    filled: list[str] = []
    kept_manual: list[str] = []
    proposed_answers = dict(extracted.get("start_answers") or {})
    proposed_fields = dict(extracted.get("strategy_fields") or {})
    for key in COMPANY_ANSWER_KEYS:
        proposal = str(proposed_answers.get(key) or "").strip()
        if not proposal:
            continue
        if _can_replace(str(answers.get(key) or ""), str(provenance.get(key) or "")):
            answers[key] = proposal
            filled.append(key)
        else:
            kept_manual.append(key)
    for key in COMPANY_FIELD_KEYS:
        proposal = str(proposed_fields.get(key) or "").strip()
        if not proposal:
            continue
        if _can_replace(str(fields.get(key) or ""), str(field_provenance.get(key) or "")):
            fields[key] = proposal
            field_provenance[key] = WEBSITE_PROVENANCE
            filled.append(key)
        else:
            kept_manual.append(key)
    fields["field_provenance"] = field_provenance

    if read_note:
        note = f"{read_note} De website is wel opgeslagen. Vul de bedrijfsinformatie handmatig in."
    elif not extracted.get("ai_available", True):
        note = "De AI-koppeling is niet beschikbaar. Vul de bedrijfsinformatie handmatig in."
    elif not filled and not kept_manual:
        note = "De website is opgeslagen. Er is geen bedrijfsinformatie gevonden. Vul de velden handmatig in."
    elif kept_manual:
        note = (
            "Bedrijfsinformatie bijgewerkt vanaf de website. "
            "Handmatig aangepaste velden zijn blijven staan."
        )
    else:
        note = "Bedrijfsinformatie ingevuld op basis van de website. Je kunt de velden nog aanpassen."

    save_strategy(
        conn,
        client_id,
        account_info=current.get("account_info") or {},
        start_answers=answers,
        strategy_fields=fields,
        source_notes=current.get("source_notes") or [],
        mark_complete=False,
        provenance_updates={key: WEBSITE_PROVENANCE for key in filled if key in COMPANY_ANSWER_KEYS},
    )
    overview = strategy_overview(conn, client_id)
    return {
        "website": normalized,
        "filled": filled,
        "kept_manual": kept_manual,
        "note": note,
        "strategy": overview,
    }
