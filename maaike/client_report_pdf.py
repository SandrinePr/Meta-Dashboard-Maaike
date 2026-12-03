"""Client-report PDF export from saved presentation data. No AI calls."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    PageBreak,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from maaike.client_report_view import build_client_report_presentation

DARK = colors.Color(0.12, 0.14, 0.18)
MUTED = colors.Color(0.35, 0.38, 0.42)
LINE = colors.Color(0.85, 0.86, 0.88)
ACCENT = colors.Color(0.72, 0.47, 0.27)
HEADER_BG = colors.Color(0.96, 0.95, 0.93)
STATUS_BG = colors.Color(0.93, 0.90, 0.85)
WARN_BG = colors.Color(0.97, 0.93, 0.86)

_FONT_REG = "RroSans"
_FONT_BOLD = "RroSans-Bold"
_FONTS_READY = False


def _register_fonts() -> None:
    global _FONTS_READY, _FONT_REG, _FONT_BOLD
    if _FONTS_READY:
        return
    arial = Path(r"C:\Windows\Fonts\arial.ttf")
    arial_bd = Path(r"C:\Windows\Fonts\arialbd.ttf")
    if arial.exists() and arial_bd.exists():
        pdfmetrics.registerFont(TTFont(_FONT_REG, str(arial)))
        pdfmetrics.registerFont(TTFont(_FONT_BOLD, str(arial_bd)))
    else:
        _FONT_REG = "Helvetica"
        _FONT_BOLD = "Helvetica-Bold"
    _FONTS_READY = True


def _esc(text: Any) -> str:
    raw = str(text or "")
    raw = raw.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    raw = re.sub(r"\r\n?", "\n", raw)
    raw = raw.replace("\n", "<br/>")
    return raw


def _styles() -> dict[str, ParagraphStyle]:
    _register_fonts()
    return {
        "brand": ParagraphStyle(
            "CrBrandNl",
            fontName=_FONT_BOLD,
            fontSize=9,
            textColor=ACCENT,
            spaceAfter=2,
        ),
        "title": ParagraphStyle(
            "CrTitleNl",
            fontName=_FONT_BOLD,
            fontSize=15,
            textColor=DARK,
            leading=18,
            spaceAfter=4,
        ),
        "meta": ParagraphStyle(
            "CrMetaNl",
            fontName=_FONT_REG,
            fontSize=8.5,
            textColor=MUTED,
            leading=11,
            spaceAfter=2,
        ),
        "status": ParagraphStyle(
            "CrStatusNl",
            fontName=_FONT_BOLD,
            fontSize=9.5,
            textColor=DARK,
            alignment=TA_LEFT,
            leading=12,
        ),
        "h2": ParagraphStyle(
            "CrH2Nl",
            fontName=_FONT_BOLD,
            fontSize=10.5,
            textColor=DARK,
            spaceBefore=5,
            spaceAfter=2,
            leading=13,
        ),
        "h3": ParagraphStyle(
            "CrH3Nl",
            fontName=_FONT_BOLD,
            fontSize=9,
            textColor=DARK,
            spaceBefore=3,
            spaceAfter=1,
            leading=11,
        ),
        "body": ParagraphStyle(
            "CrBodyNl",
            fontName=_FONT_REG,
            fontSize=8.5,
            textColor=DARK,
            leading=10.5,
            spaceAfter=2,
        ),
        "note": ParagraphStyle(
            "CrNoteNl",
            fontName=_FONT_REG,
            fontSize=7.5,
            textColor=MUTED,
            leading=9.5,
            spaceAfter=2,
        ),
        "warn": ParagraphStyle(
            "CrWarnNl",
            fontName=_FONT_REG,
            fontSize=7.5,
            textColor=DARK,
            leading=9.5,
            spaceAfter=1,
        ),
        "th": ParagraphStyle(
            "CrThNl",
            fontName=_FONT_BOLD,
            fontSize=7.5,
            textColor=DARK,
            leading=9,
        ),
        "td": ParagraphStyle(
            "CrTdNl",
            fontName=_FONT_REG,
            fontSize=7.5,
            textColor=DARK,
            leading=9,
        ),
    }


def _box(paragraph: Paragraph, width: float, bg=STATUS_BG) -> Table:
    tbl = Table([[paragraph]], colWidths=[width])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), bg),
                ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return tbl


def _metrics_table(rows: list[dict[str, str]], styles: dict[str, ParagraphStyle], width: float) -> Table:
    data = [[Paragraph("Kengetal", styles["th"]), Paragraph("Waarde", styles["th"])]]
    for row in rows:
        data.append(
            [
                Paragraph(_esc(row.get("label")), styles["td"]),
                Paragraph(_esc(row.get("value")), styles["td"]),
            ]
        )
    tbl = Table(data, colWidths=[width * 0.40, width * 0.60], repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
                ("GRID", (0, 0), (-1, -1), 0.35, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return tbl


def build_client_report_pdf_bytes(presentation: dict[str, Any]) -> bytes:
    """Same layout for preview and download. Skips empty parts."""
    styles = _styles()
    styles["title"].textColor = DARK
    styles["body"].textColor = DARK
    styles["h2"].textColor = colors.Color(0.10, 0.15, 0.22)
    styles["h3"].textColor = colors.Color(0.10, 0.15, 0.22)
    styles["note"].textColor = MUTED
    styles["td"].textColor = colors.Color(0.12, 0.16, 0.22)
    styles["th"].textColor = colors.Color(0.12, 0.16, 0.22)
    navy = colors.Color(0.10, 0.15, 0.22)
    card = colors.Color(0.16, 0.21, 0.28)
    orange = colors.Color(0.72, 0.45, 0.25)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=22 * mm,
        bottomMargin=16 * mm,
        title=str(presentation.get("title") or "Rapportage"),
        author="Red Rock Agency",
    )
    usable = A4[0] - doc.leftMargin - doc.rightMargin
    client = str(presentation.get("client_name") or "Klant")
    period = str(presentation.get("period_label_nl") or presentation.get("period_label") or "")
    month_title = period or str(presentation.get("title") or "Rapportage")
    status = presentation.get("status") or {}
    story: list[Any] = [PageBreak()]

    metrics = [row for row in (presentation.get("headline_metrics") or presentation.get("key_metrics") or []) if str(row.get("value") or "").strip()]
    if metrics:
        story.append(Paragraph("OVERZICHT", styles["h2"]))
        story.append(Paragraph("Kerncijfers", styles["h3"]))
        cards = []
        for row in metrics[:6]:
            cards.append(
                _box(
                    Paragraph(f"<b>{_esc(row.get('label'))}</b><br/>{_esc(row.get('value'))}", styles["td"]),
                    usable / 2 - 4,
                    colors.Color(0.95, 0.93, 0.89),
                )
            )
        pairs = [cards[i : i + 2] for i in range(0, len(cards), 2)]
        for pair in pairs:
            if len(pair) == 1:
                pair.append("")
            story.append(Table([pair], colWidths=[usable / 2, usable / 2]))
            story.append(Spacer(1, 2 * mm))

    channels = presentation.get("channel_rows") or []
    if len(channels) >= 2:
        story.append(Paragraph("Bereik per kanaal, opgeteld per post", styles["h3"]))
        max_value = max((float(row.get("value") or 0) for row in channels), default=1) or 1
        data = []
        for row in channels:
            width = max(8, (float(row.get("value") or 0) / max_value) * (usable * 0.45))
            bar = Table([[""]], colWidths=[width])
            bar.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), orange), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
            data.append([Paragraph(_esc(row.get("label")), styles["td"]), bar, Paragraph(_esc(row.get("display")), styles["td"])])
        chart = Table(data, colWidths=[usable * 0.28, usable * 0.48, usable * 0.24])
        chart.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.Color(0.95, 0.93, 0.89)), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 4)]))
        story.append(chart)

    text_parts: list[Any] = []
    if presentation.get("content_source") == "approved_final" and presentation.get("approved_final_text"):
        text_parts.append(Paragraph("Goedgekeurde tekst", styles["h2"]))
        text_parts.append(Paragraph(_esc(presentation.get("approved_final_text")), styles["body"]))
    else:
        bits = []
        if presentation.get("show_summary") and presentation.get("summary"):
            bits.append(("Korte samenvatting", presentation.get("summary")))
        for item in presentation.get("six_answers") or []:
            value = item.get("text_display") or item.get("text")
            if str(value or "").strip():
                bits.append((item.get("label_nl") or "Analyse", value))
        for item in presentation.get("chapters") or []:
            value = item.get("text_display") or item.get("text")
            if str(value or "").strip():
                bits.append((item.get("label_nl") or "Toelichting", value))
        if bits:
            text_parts.append(Paragraph("Zes analysevragen" if presentation.get("six_answers") else "Tekst", styles["h2"]))
            for label, value in bits:
                text_parts.append(Paragraph(_esc(label), styles["h3"]))
                text_parts.append(Paragraph(_esc(value), styles["body"]))
        status_line = status.get("label_pdf_nl") or status.get("label_nl") or "Concept"
        if presentation.get("content_source") != "approved_final":
            text_parts.insert(0, Paragraph(f"Draft · {status_line} · niet goedgekeurd", styles["note"]))
    if text_parts:
        story.extend(text_parts)

    posts = presentation.get("pdf_posts") or []
    if posts:
        story.append(Paragraph("POSTS", styles["h2"]))
        header = [Paragraph(label, styles["th"]) for label in ("Datum", "Kanaal", "Post", "Bereik", "Interacties")]
        data = [header]
        for post in posts[:12]:
            data.append([Paragraph(_esc(post.get(key) or "–"), styles["td"]) for key in ("date", "channel", "text", "reach", "interactions")])
        table = Table(data, colWidths=[usable * 0.16, usable * 0.16, usable * 0.36, usable * 0.16, usable * 0.16], repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.90, 0.86, 0.78)),
                    ("BACKGROUND", (0, 1), (-1, -1), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.3, LINE),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(table)

    missing = [str(item) for item in (presentation.get("missing_data") or []) if str(item).strip()]
    if missing and presentation.get("content_source") != "approved_final":
        story.append(Paragraph("Ontbrekende gegevens", styles["h3"]))
        for item in missing[:6]:
            story.append(Paragraph(f"• {_esc(item)}", styles["note"]))

    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph("Persoonlijke feedback en technische details staan niet in deze klant-PDF.", styles["note"]))

    def _cover(canvas, _doc) -> None:
        canvas.saveState()
        canvas.setFillColor(navy)
        canvas.rect(0, 0, A4[0], A4[1], fill=1, stroke=0)
        canvas.setFillColor(colors.Color(0.22, 0.30, 0.40))
        path = canvas.beginPath()
        path.moveTo(0, 90 * mm)
        path.curveTo(70 * mm, 130 * mm, 120 * mm, 40 * mm, A4[0], 80 * mm)
        path.lineTo(A4[0], 0)
        path.lineTo(0, 0)
        path.close()
        canvas.drawPath(path, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont(_FONT_BOLD, 28)
        canvas.drawString(18 * mm, A4[1] - 42 * mm, "Rapportage")
        canvas.setFont(_FONT_REG, 18)
        canvas.drawString(18 * mm, A4[1] - 54 * mm, month_title[:48])
        canvas.setFont(_FONT_REG, 11)
        canvas.drawString(18 * mm, A4[1] - 78 * mm, client[:48])
        canvas.setFillColor(colors.Color(0.93, 0.94, 0.96))
        canvas.setFont(_FONT_BOLD, 16)
        canvas.drawCentredString(A4[0] / 2, 18 * mm, "RED ROCK")
        canvas.restoreState()

    def _page(canvas, _doc) -> None:
        canvas.saveState()
        canvas.setFillColor(navy)
        canvas.rect(0, A4[1] - 14 * mm, A4[0], 14 * mm, fill=1, stroke=0)
        canvas.rect(0, 0, A4[0], 12 * mm, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont(_FONT_BOLD, 8)
        canvas.drawString(14 * mm, A4[1] - 9 * mm, "RED ROCK")
        canvas.setFont(_FONT_REG, 8)
        canvas.drawCentredString(A4[0] / 2, A4[1] - 9 * mm, "KLANT RAPPORT")
        canvas.drawRightString(A4[0] - 14 * mm, A4[1] - 9 * mm, client[:28])
        canvas.setFont(_FONT_BOLD, 9)
        canvas.drawCentredString(A4[0] / 2, 4 * mm, "RED ROCK")
        canvas.restoreState()

    doc.build(story, onFirstPage=_cover, onLaterPages=_page)
    return buffer.getvalue()


def _num(value: Any) -> str:
    if value is None or value == "":
        return "–"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "–"
    if number.is_integer():
        return str(int(number))
    return f"{number:.1f}"


def _pdf_posts(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for post in snapshot.get("posts") or []:
        if not isinstance(post, dict):
            continue
        numbers = []
        for key in ("likes", "comments", "shares", "saves"):
            raw = post.get(key)
            if raw is None or raw == "":
                continue
            try:
                numbers.append(float(raw))
            except (TypeError, ValueError):
                continue
        text = str(post.get("caption") or post.get("text") or "").replace("\n", " ").strip()
        rows.append(
            {
                "date": str(post.get("published_at") or "")[:10] or "–",
                "channel": str(post.get("platform_label") or post.get("platform") or "–"),
                "text": text[:90] or "–",
                "reach": _num(post.get("reach")),
                "interactions": _num(sum(numbers) if numbers else None),
            }
        )
    return rows


def _channel_rows(posts: list[dict[str, str]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[float]] = {}
    for post in posts:
        if post.get("reach") in (None, "", "–"):
            continue
        grouped.setdefault(post.get("channel") or "–", []).append(float(post["reach"]))
    rows = []
    for label, values in grouped.items():
        total = sum(values)
        rows.append({"label": label, "value": total, "display": f"{int(total) if total.is_integer() else total} bereikte accounts"})
    return rows


def render_client_report_pdf(
    conn,
    client_id: int,
    report_id: int,
) -> tuple[bytes, dict[str, Any]]:
    from maaike.reports import get_report

    payload = get_report(conn, client_id, report_id)
    report = payload["report"]
    if report.get("report_type") != "client":
        raise ValueError("PDF export is currently available for client reports.")
    presentation = build_client_report_presentation(
        conn, client_id, report, review=payload.get("review") or {}
    )
    if not presentation.get("has_readable_content") and presentation.get("content_source") != "approved_final":
        presentation["summary"] = presentation.get("summary") or (
            report.get("error_text") or "Geen leesbare concepttekst beschikbaar voor dit rapport."
        )
        presentation["show_summary"] = True
    presentation["pdf_posts"] = _pdf_posts(report.get("input_snapshot") or {})
    presentation["channel_rows"] = _channel_rows(presentation["pdf_posts"])
    pdf = build_client_report_pdf_bytes(presentation)
    return pdf, presentation


def write_client_report_pdf(
    conn,
    client_id: int,
    report_id: int,
    dest: Path | str,
) -> dict[str, Any]:
    pdf, presentation = render_client_report_pdf(conn, client_id, report_id)
    path = Path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdf)
    return {
        "path": str(path.resolve()),
        "bytes": len(pdf),
        "report_id": report_id,
        "status": presentation.get("status"),
        "content_source": presentation.get("content_source"),
        "title": presentation.get("title"),
        "paid_ai": False,
    }
