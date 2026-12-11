"""Render the daily shortlist to user/shortlists/YYYY-MM-DD-job-matches.pdf (reportlab).

Built from the same Shortlist data as the .md (src/shortlist.py), not by parsing
the markdown. Called by `python src/shortlist.py build YYYY-MM-DD`.
"""
from __future__ import annotations

import pathlib
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from shortlist import (Shortlist, fmt_breakdown, fmt_mode, fmt_pay, not_shortlisted_sections, run_notes,
                       run_summary, source_warnings)

LINK = "#0b57d0"
MUTED = "#555555"


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=base["BodyText"], fontName="Helvetica", fontSize=8.5, leading=10.5)
    return {
        "title": ParagraphStyle("title", parent=base["Title"], fontSize=16, leading=20, alignment=0, spaceAfter=4),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontSize=11, leading=14, spaceBefore=10, spaceAfter=4),
        "body": body,
        "muted": ParagraphStyle("muted", parent=body, textColor=colors.HexColor(MUTED)),
        "head": ParagraphStyle("head", parent=body, fontName="Helvetica-Bold", textColor=colors.HexColor(MUTED)),
        "score": ParagraphStyle("score", parent=body, fontName="Helvetica-Bold", fontSize=10, leading=12),
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(text, style)


def _jobs_table(sl: Shortlist, st: dict[str, ParagraphStyle]) -> LongTable:
    e_ = escape
    rows = [[_p(h, st["head"]) for h in ("#", "Score", "Role", "Location", "Pay", "Why")]]
    for i, e in enumerate(sl.shown, 1):
        j = e.job
        url = e_(j.url, {'"': "&quot;"})
        role = (f'<link href="{url}" color="{LINK}"><u>{e_(j.title)}</u></link><br/>'
                f'<font color="{MUTED}">{e_(j.company)} · posted {e_(j.posted or "unknown")}</font>')
        why = e_(e.reason) + f'<br/><font color="{MUTED}" size="7">{e_(fmt_breakdown(e))}</font>'
        if e.flags:
            why += f'<br/><font color="#a15c00" size="7.5">{e_(", ".join(e.flags))}</font>'
        rows.append([
            _p(str(i), st["body"]), _p(str(e.score), st["score"]), _p(role, st["body"]),
            _p(f'{e_(j.location or "not listed")}<br/><font color="{MUTED}">{e_(fmt_mode(j))}</font>', st["body"]),
            _p(e_(fmt_pay(j)), st["body"]), _p(why, st["body"]),
        ])
    widths = [0.3 * inch, 0.5 * inch, 2.9 * inch, 1.6 * inch, 1.0 * inch, 3.7 * inch]
    t = LongTable(rows, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, 0), 1.0, colors.HexColor("#333333")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#dddddd")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f7f7")]),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t


def render(sl: Shortlist, out_path: pathlib.Path) -> pathlib.Path:
    st = _styles()
    doc = SimpleDocTemplate(str(out_path), pagesize=landscape(letter), leftMargin=0.5 * inch,
                            rightMargin=0.5 * inch, topMargin=0.5 * inch, bottomMargin=0.5 * inch,
                            title=f"Job matches {sl.date}", author="job-pipeline")
    story = [_p(f"Job matches: {escape(sl.date)}", st["title"]), _p(escape(run_summary(sl)), st["muted"])]
    story += [_p(f'<font color="#a15c00"><b>Warning:</b> {escape(w)}</font>', st["body"]) for w in source_warnings(sl)]
    story.append(Spacer(1, 8))
    story.append(_jobs_table(sl, st) if sl.shown else _p("<b>No new matches today.</b>", st["body"]))

    sections = not_shortlisted_sections(sl)
    if any(items for _, items, _ in sections):
        story.append(_p("Not shortlisted", st["h2"]))
        for label, items, with_pay in sections:
            if not items:
                continue
            story.append(_p(f"<b>{escape(label)} ({len(items)}):</b>", st["body"]))
            for e in items:
                j = e.job
                title = escape(j.title)
                if j.url:
                    url = escape(j.url, {'"': "&quot;"})
                    title = f'<link href="{url}" color="{LINK}"><u>{title}</u></link>'
                pay = f", {escape(fmt_pay(j))}" if with_pay else ""
                flags = f" [{escape(', '.join(e.flags))}]" if e.flags else ""
                story.append(_p(f"{title} · {escape(j.company)} ({e.score}{pay}): {escape(e.reason)}{flags}",
                                st["muted"]))
            story.append(Spacer(1, 3))
    notes = run_notes(sl)
    if notes:
        story.append(_p("Run notes", st["h2"]))
        story += [_p(escape(n), st["muted"]) for n in notes]
    doc.build(story)
    return out_path
