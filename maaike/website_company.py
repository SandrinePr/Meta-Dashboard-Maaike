"""Read a client website and propose company facts that stay editable."""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
from concurrent.futures import Future
from html import unescape
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

COMPANY_ANSWER_KEYS = (
    "bedrijfsomschrijving",
    "sectoren",
    "geografische_regio",
    "producten_diensten",
)
COMPANY_FIELD_KEYS = ("contactpersonen",)
WEBSITE_PROVENANCE = "website"
WEBSITE_READ_CACHE = "website_read_cache"
_MAX_BYTES = 1_500_000
_MAX_PAGES = 3
_MAX_PROMPT_CHARS = 6_000
_AI_MAX_TOKENS = 700
_FATAL_AI_ERRORS = frozenset({"invalid_key", "insufficient_credits"})
_flight_guard = threading.Lock()
_flights: dict[tuple[int, str], Future] = {}
_LINK_HINTS = ("over", "about", "contact", "dienst", "service", "team", "bedrijf", "wie-zijn")
_NAV_LINES = frozenset(
    {
        "home",
        "menu",
        "contact",
        "over",
        "about",
        "privacy",
        "cookies",
        "login",
        "inloggen",
        "winkelwagen",
    }
)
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


def website_cache_key(url: str) -> str:
    """Same site and path, whether or not the address starts with www."""
    parsed = urlparse(url)
    return f"{_host_key(parsed.hostname or '')}{(parsed.path or '').rstrip('/')}"


def relevant_company_text(text: str) -> str:
    """Keep substantial sentences. Drop short menu lines before anything is sent to Claude."""
    lines: list[str] = []
    seen: set[str] = set()
    first = ""
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if not first:
            first = line
        if len(line) < 40:
            continue
        folded = line.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        lines.append(line)
    if first and first.casefold() not in seen and first.casefold() not in _NAV_LINES and len(first) >= 3:
        lines.insert(0, first)
    return "\n".join(lines).strip()[:_MAX_PROMPT_CHARS]


def _empty_extraction(*, ai_available: bool, cause: str, ai_error: str = "") -> dict[str, Any]:
    return {
        "start_answers": {},
        "strategy_fields": {},
        "ai_available": ai_available,
        "cause": cause,
        "ai_error": ai_error,
        "ai_called": False,
    }


def _scrub(text: str) -> str:
    cleaned = re.sub(r"sk-ant-[A-Za-z0-9_\-]+", "[key]", str(text or ""))
    return " ".join(cleaned.split())[:240]


def _ai_error_kind(status_code: int, body: Any) -> str:
    err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
    kind = str(err.get("type") or "").lower()
    message = str(err.get("message") or "").lower()
    if status_code in {401, 403} or "authentication" in kind or "permission" in kind or "api key" in message or "x-api-key" in message:
        return "invalid_key"
    if status_code == 402 or "credit" in message or "billing" in kind or "insufficient" in message:
        return "insufficient_credits"
    return "request_failed"


def suggest_company_fields(text: str, website: str) -> dict[str, Any]:
    """Ask Claude once for company facts. Drop anything the page text does not support.

    Does not retry. An invalid key or an empty credit balance stops after that single response.
    """
    from maaike.claude_analysis import claude_connection_status, resolve_claude_api_key
    from maaike.strategy_import import _active_claude_model

    excerpt = relevant_company_text(text)
    if len(excerpt) < 40:
        return _empty_extraction(ai_available=True, cause="website")
    status = claude_connection_status()
    if not status.get("configured"):
        return _empty_extraction(ai_available=False, cause="ai_config")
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
        f"WEBSITE: {website}\n\n{excerpt}"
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
            json={
                "model": _active_claude_model(status),
                "max_tokens": _AI_MAX_TOKENS,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=45,
        )
    except requests.RequestException:
        return {
            **_empty_extraction(ai_available=True, cause="ai_request", ai_error="request_failed"),
            "ai_called": True,
        }
    if response.status_code >= 400:
        try:
            error_body = response.json()
        except ValueError:
            error_body = {}
        return {
            **_empty_extraction(
                ai_available=True,
                cause="ai_request",
                ai_error=_ai_error_kind(response.status_code, error_body),
            ),
            "ai_called": True,
            "http_status": response.status_code,
        }
    try:
        body = response.json()
    except ValueError:
        return {
            **_empty_extraction(ai_available=True, cause="ai_request", ai_error="request_failed"),
            "ai_called": True,
        }
    raw = "".join(part.get("text", "") for part in body.get("content") or [] if isinstance(part, dict))
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return {
            **_empty_extraction(ai_available=True, cause="ai_request", ai_error="request_failed"),
            "ai_called": True,
        }
    try:
        parsed = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return {
            **_empty_extraction(ai_available=True, cause="ai_request", ai_error="request_failed"),
            "ai_called": True,
        }
    answers: dict[str, str] = {}
    fields: dict[str, str] = {}
    for key in COMPANY_ANSWER_KEYS:
        value = str(parsed.get(key) or "").strip()
        if value and _grounded(value, excerpt):
            answers[key] = value
    for key in COMPANY_FIELD_KEYS:
        value = str(parsed.get(key) or "").strip()
        if value and _grounded(value, excerpt):
            fields[key] = value
    return {
        "start_answers": answers,
        "strategy_fields": fields,
        "ai_available": True,
        "cause": "ok",
        "ai_error": "",
        "ai_called": True,
    }


def _can_replace(current: str, provenance: str) -> bool:
    if not str(current or "").strip():
        return True
    return provenance == WEBSITE_PROVENANCE


def _website_key(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return website_cache_key(normalize_website_url(text))
    except ValueError:
        return ""


def forget_previous_website_company(
    answers: dict[str, Any],
    fields: dict[str, Any],
    *,
    previous_answers: dict[str, Any] | None = None,
    previous_fields: dict[str, Any] | None = None,
) -> None:
    """Drop company text that still belongs to a website this client no longer uses.

    A value the user changed in the same save is kept. Unchanged website-sourced
    text is removed so it cannot be shown as the new site's company information.
    """
    current_key = _website_key(str(answers.get("website") or ""))
    cache = fields.get(WEBSITE_READ_CACHE)
    previous_key = str(cache.get("key") or "") if isinstance(cache, dict) else ""
    if not current_key or not previous_key or previous_key == current_key:
        return
    previous_answers = previous_answers or {}
    previous_fields = previous_fields or {}
    provenance = dict(fields.get("answer_provenance") or {})
    field_provenance = dict(fields.get("field_provenance") or {})
    for key in COMPANY_ANSWER_KEYS:
        incoming = str(answers.get(key) or "").strip()
        previous = str(previous_answers.get(key) or "").strip()
        if provenance.get(key) == WEBSITE_PROVENANCE and incoming == previous:
            answers[key] = ""
            provenance.pop(key, None)
    for key in COMPANY_FIELD_KEYS:
        incoming = str(fields.get(key) or "").strip()
        previous = str(previous_fields.get(key) or "").strip()
        if field_provenance.get(key) == WEBSITE_PROVENANCE and incoming == previous:
            fields[key] = ""
            field_provenance.pop(key, None)
    fields["answer_provenance"] = provenance
    fields["field_provenance"] = field_provenance


def _cache_payload(fields: dict[str, Any]) -> dict[str, Any]:
    raw = fields.get(WEBSITE_READ_CACHE)
    return dict(raw) if isinstance(raw, dict) else {}


def _note_for(*, cause: str, ai_error: str, read_note: str, filled: list[str], kept_manual: list[str]) -> str:
    if cause == "website":
        detail = read_note or "De website is niet bereikbaar."
        return f"{detail} De website is wel opgeslagen. Vul de bedrijfsinformatie handmatig in."
    if cause == "ai_config":
        return (
            "De AI-koppeling is niet beschikbaar. "
            "De website is opgeslagen. Vul de bedrijfsinformatie handmatig in."
        )
    if cause == "ai_request" and ai_error == "invalid_key":
        return (
            "De AI-aanvraag is geweigerd: de sleutel is ongeldig. "
            "Er is niet automatisch opnieuw geprobeerd. "
            "De website is opgeslagen. Vul de bedrijfsinformatie handmatig in."
        )
    if cause == "ai_request" and ai_error == "insufficient_credits":
        return (
            "De AI-aanvraag is gestopt: onvoldoende credits. "
            "Er is niet automatisch opnieuw geprobeerd. "
            "De website is opgeslagen. Vul de bedrijfsinformatie handmatig in."
        )
    if cause == "ai_request":
        return (
            "De AI-aanvraag is mislukt. De website is opgeslagen. "
            "Vul de bedrijfsinformatie handmatig in."
        )
    if cause == "reused" and kept_manual:
        return (
            "Eerder uitgelezen bedrijfsinformatie is hergebruikt. Er is geen nieuwe AI-aanvraag gedaan. "
            "Handmatig aangepaste velden zijn blijven staan."
        )
    if cause == "reused":
        return "Eerder uitgelezen bedrijfsinformatie is hergebruikt. Er is geen nieuwe AI-aanvraag gedaan."
    if not filled and not kept_manual:
        return "De website is opgeslagen. Er is geen bedrijfsinformatie gevonden. Vul de velden handmatig in."
    if kept_manual:
        return "Bedrijfsinformatie bijgewerkt vanaf de website. Handmatig aangepaste velden zijn blijven staan."
    return "Bedrijfsinformatie ingevuld op basis van de website. Je kunt de velden nog aanpassen."


def _log_website_read(conn, client_id: int, *, cause: str, website: str, detail: str, is_error: bool) -> None:
    from maaike.activity_log import record_activity

    host = urlparse(website).hostname or website
    record_activity(
        conn,
        client_id=client_id,
        activity_type="website_company",
        status=cause,
        title="Website uitlezen",
        details=_scrub(f"oorzaak={cause}; website={host}; {detail}"),
        source_ref=host,
        is_error=is_error,
    )


def apply_website_company(
    conn,
    client_id: int,
    website: str,
    *,
    refresh: bool = False,
    seen_website: str | None = None,
) -> dict[str, Any]:
    """Store the website and fill empty company fields. Keep manual edits.

    A successful read for the same website is reused until the user asks to read it again.
    Claude is called only after the page yielded usable text, and only once per request.
    """
    from maaike.strategy import get_strategy, save_strategy
    from maaike.strategy_import import strategy_overview

    normalized = normalize_website_url(website)
    cache_key = website_cache_key(normalized)
    current = get_strategy(conn, client_id)
    answers = dict(current.get("start_answers") or {})
    fields = dict(current.get("strategy_fields") or {})
    stored_key = _website_key(str(answers.get("website") or ""))
    seen_key = _website_key(seen_website) if seen_website is not None else ""
    if stored_key and seen_key and stored_key != seen_key and stored_key != cache_key:
        overview = strategy_overview(conn, client_id)
        return {
            "website": str(answers.get("website") or ""),
            "filled": [],
            "kept_manual": [],
            "note": "",
            "cause": "stale",
            "ai_called": False,
            "ignored": True,
            "strategy": overview,
        }
    cache = _cache_payload(fields)
    extracted: dict[str, Any] = _empty_extraction(ai_available=True, cause="ok")
    read_note = ""
    cause = "ok"
    reused = False

    fatal = str(cache.get("ai_error") or "")
    if (
        not refresh
        and cache.get("key") == cache_key
        and cache.get("outcome") == "ok"
    ):
        extracted = {
            "start_answers": dict(cache.get("start_answers") or {}),
            "strategy_fields": dict(cache.get("strategy_fields") or {}),
            "ai_available": True,
            "cause": "reused",
            "ai_error": "",
            "ai_called": False,
        }
        cause = "reused"
        reused = True
    elif not refresh and cache.get("key") == cache_key and fatal in _FATAL_AI_ERRORS:
        extracted = _empty_extraction(ai_available=True, cause="ai_request", ai_error=fatal)
        cause = "ai_request"
    else:
        text = ""
        try:
            text = fetch_website_text(normalized)
        except ValueError as exc:
            read_note = str(exc)
            cause = "website"
        if cause != "website":
            excerpt = relevant_company_text(text)
            if len(excerpt) < 40:
                read_note = "Op deze website stond te weinig tekst om uit te lezen."
                cause = "website"
            else:
                extracted = suggest_company_fields(excerpt, normalized)
                cause = str(extracted.get("cause") or "ok")
                if cause == "website":
                    read_note = "Op deze website stond te weinig tekst om uit te lezen."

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

    ai_error = str(extracted.get("ai_error") or "")
    if cause == "ok":
        fields[WEBSITE_READ_CACHE] = {
            "key": cache_key,
            "website": normalized,
            "outcome": "ok",
            "ai_error": "",
            "start_answers": proposed_answers,
            "strategy_fields": proposed_fields,
        }
    elif cause == "ai_request" and ai_error in _FATAL_AI_ERRORS:
        fields[WEBSITE_READ_CACHE] = {
            "key": cache_key,
            "website": normalized,
            "outcome": "ai_request",
            "ai_error": ai_error,
            "start_answers": {},
            "strategy_fields": {},
        }

    note = _note_for(
        cause=cause,
        ai_error=ai_error,
        read_note=read_note,
        filled=filled,
        kept_manual=kept_manual,
    )
    if cause == "ai_config":
        detail = "CLAUDE_API_KEY of ANTHROPIC_API_KEY ontbreekt. Geen AI-aanvraag gedaan."
    elif cause == "website":
        detail = read_note or "website"
    elif cause == "ai_request":
        detail = f"fout={ai_error or 'request_failed'}; http={extracted.get('http_status') or '-'}; niet herhaald"
    elif reused:
        detail = "eerder resultaat hergebruikt; geen AI-aanvraag"
    else:
        detail = f"ai_aangeroepen={'ja' if extracted.get('ai_called') else 'nee'}; ingevuld={len(filled)}"
    _log_website_read(
        conn,
        client_id,
        cause=cause,
        website=normalized,
        detail=detail,
        is_error=cause in {"ai_config", "website", "ai_request"},
    )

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
        "cause": cause,
        "ai_called": bool(extracted.get("ai_called")),
        "strategy": overview,
    }


def run_website_company(
    client_id: int,
    website: str,
    refresh: bool,
    worker: Callable[[str, bool], dict[str, Any]],
) -> dict[str, Any]:
    """One in-flight read per client and website. A second click waits for that result."""
    normalized = normalize_website_url(website)
    flight_key = (int(client_id), website_cache_key(normalized))
    with _flight_guard:
        flight = _flights.get(flight_key)
        if flight is None:
            flight = Future()
            _flights[flight_key] = flight
            owner = True
        else:
            owner = False
    if not owner:
        return flight.result(timeout=120)
    try:
        result = worker(normalized, refresh)
    except BaseException as exc:
        flight.set_exception(exc)
        raise
    else:
        flight.set_result(result)
        return result
    finally:
        with _flight_guard:
            if _flights.get(flight_key) is flight:
                _flights.pop(flight_key, None)
