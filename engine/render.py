#!/usr/bin/env python3
"""Build ATS-safe .docx + .pdf resumes from the lane markdown files.
Usage: python build_resumes.py   (reads resume-*.md next to this script)
Constructs supported: '# ' H1, '## ' H2, '### ' H3, '**full line**', '*full line*',
'- ' bullets (inline **bold** supported), plain paragraphs (inline **bold**).
"""
import re
from pathlib import Path

from docx import Document
from docx.shared import Pt, Inches
from fpdf import FPDF

HERE = Path(__file__).resolve().parent
CP1252_SAFE = re.compile(r"[\u2010-\u2015\u2018-\u201f\u2022\u2190-\u21ff\u00ab\u00bb]")

def clean(t: str) -> str:
    return CP1252_SAFE.sub("-", t).encode("cp1252", "replace").decode("cp1252")

BOLD_RE = re.compile(r"\*\*(.+?)\*\*")

def segments(text: str):
    """Split text into (is_bold, chunk) runs."""
    parts, pos = [], 0
    for m in BOLD_RE.finditer(text):
        if m.start() > pos:
            parts.append((False, text[pos:m.start()]))
        parts.append((True, m.group(1)))
        pos = m.end()
    if pos < len(text):
        parts.append((False, text[pos:]))
    return [(b, seg) for b, seg in parts if seg]

def full_bold(line: str) -> bool:
    return bool(re.fullmatch(r"\*\*.+\*\*", line.strip()))

def full_italic(line: str) -> bool:
    s = line.strip()
    return bool(re.fullmatch(r"\*(?!\*).+\*", s, flags=re.S)) and not full_bold(s)

# ---------------- DOCX ----------------
def build_docx(md_lines, out: Path):
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = sec.bottom_margin = Inches(0.55)
        sec.left_margin = sec.right_margin = Inches(0.6)
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)

    for raw in md_lines:
        line = raw.rstrip("\n")
        s = line.strip()
        if not s:
            doc.add_paragraph("")
            continue
        if s.startswith("# "):
            p = doc.add_paragraph()
            r = p.add_run(s[2:])
            r.bold = True
            r.font.size = Pt(18)
            p.paragraph_format.space_after = Pt(2)
        elif s.startswith("## "):
            p = doc.add_paragraph()
            r = p.add_run(s[3:])
            r.bold = True
            r.font.size = Pt(13)
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(3)
        elif s.startswith("### "):
            p = doc.add_paragraph()
            for bold, seg in segments(s[4:]):
                r = p.add_run(seg)
                r.bold = True
                r.font.size = Pt(11.5)
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(2)
        elif s.startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            for bold, seg in segments(s[2:]):
                r = p.add_run(seg)
                r.bold = bold
                r.font.size = Pt(10.5)
            p.paragraph_format.space_after = Pt(2)
        elif full_bold(s):
            p = doc.add_paragraph()
            for bold, seg in segments(s):
                r = p.add_run(seg)
                r.bold = bold
                r.font.size = Pt(10.5)
            p.paragraph_format.space_after = Pt(2)
        elif full_italic(s):
            p = doc.add_paragraph()
            r = p.add_run(s.strip("*"))
            r.italic = True
            r.font.size = Pt(10.5)
            p.paragraph_format.space_after = Pt(2)
        else:
            p = doc.add_paragraph()
            for bold, seg in segments(s):
                r = p.add_run(seg)
                r.bold = bold
            p.paragraph_format.space_after = Pt(2)
    doc.save(out)

# ---------------- PDF ----------------
class Resume(FPDF):
    pass

def build_pdf(md_lines, out: Path):
    pdf = Resume(format="letter")
    pdf.core_fonts_encoding = "windows-1252"
    pdf.set_margins(0.6 * 25.4, 0.55 * 25.4, 0.6 * 25.4)
    pdf.set_auto_page_break(True, 0.55 * 25.4)
    pdf.add_page()

    def write_segs(size, text, base_style="", bold_segments=True):
        pdf.set_font("helvetica", base_style, size)
        for bold, seg in segments(text) if bold_segments else [(False, text)]:
            style = base_style + ("B" if bold else "")
            pdf.set_font("helvetica", style, size)
            pdf.write(4.8, clean(seg))
        pdf.ln(4.8)

    for raw in md_lines:
        line = raw.rstrip("\n")
        s = line.strip()
        if not s:
            pdf.ln(2.2)
            continue
        if s.startswith("# "):
            pdf.set_font("helvetica", "B", 17)
            pdf.write(6.5, clean(s[2:])); pdf.ln(6.5)
        elif s.startswith("## "):
            pdf.ln(2.5)
            pdf.set_font("helvetica", "BU", 12.5)
            pdf.write(6, clean(s[3:])); pdf.ln(6)
        elif s.startswith("### "):
            pdf.ln(1.8)
            write_segs(11.5, s[4:], base_style="B")
        elif s.startswith("- "):
            pdf.cell(4, 4.8, "\u2022 ")
            write_segs(10, s[2:])
        else:
            if full_italic(s):
                pdf.set_font("helvetica", "I", 10.5)
                pdf.cell(0, 4.8, clean(s.strip("*")))
                pdf.ln(4.8)
            else:
                write_segs(10.5, s)
    pdf.output(out)
