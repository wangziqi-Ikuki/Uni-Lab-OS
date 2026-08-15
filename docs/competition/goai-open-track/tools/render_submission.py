#!/usr/bin/env python3
"""Render the GOAI submission Markdown into deterministic PDF/DOCX artifacts.

The preliminary source uses ``<!-- PAGE BREAK -->`` to pin the official four-page
structure.  This renderer intentionally supports only the small Markdown subset used
by the submission: headings, paragraphs, bullets, numbered steps, links and bold/code.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.text import WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
)


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
FONT_PATHS = (
    # WenQuanYi uses TrueType outlines and can be embedded by ReportLab.  The
    # Noto CJK files on Ubuntu commonly use CFF outlines, so keep them as
    # fallbacks for distributions that package a TrueType-flavoured build.
    Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
)
PRIMARY = colors.HexColor("#17253F")
ACCENT = colors.HexColor("#3157D5")
MUTED = colors.HexColor("#667085")


def find_font() -> Path:
    for candidate in FONT_PATHS:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No CJK font found; install Noto Sans CJK SC")


def register_fonts() -> str:
    font_path = find_font()
    pdfmetrics.registerFont(TTFont("GoaiCJK", str(font_path), subfontIndex=0))
    return font_path.name


def inline_markup(text: str) -> str:
    """Escape text and translate the submission's tiny inline Markdown subset."""

    escaped = html.escape(text.strip())
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"`(.+?)`", r'<font color="#2347B5">\1</font>', escaped)
    escaped = re.sub(
        r"\[([^]]+)]\((https?://[^)]+)\)",
        r'<link href="\2" color="#3157D5">\1</link>',
        escaped,
    )
    escaped = re.sub(
        r"&lt;(https?://[^&]+)&gt;",
        r'<link href="\1" color="#3157D5">\1</link>',
        escaped,
    )
    return escaped


def styles(*, compact: bool = False) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    body_size = 8.5 if compact else 9.1
    body_leading = 12.2 if compact else 13.0
    common = {
        "fontName": "GoaiCJK",
        "textColor": PRIMARY,
        "wordWrap": "CJK",
        "allowWidows": 0,
        "allowOrphans": 0,
    }
    return {
        "title": ParagraphStyle(
            "GoaiTitle",
            parent=base["Title"],
            fontSize=18 if compact else 20,
            leading=23,
            alignment=TA_CENTER,
            spaceAfter=4 * mm,
            **common,
        ),
        "subtitle": ParagraphStyle(
            "GoaiSubtitle",
            parent=base["Heading2"],
            fontSize=11.5,
            leading=16,
            alignment=TA_CENTER,
            textColor=ACCENT,
            spaceAfter=5 * mm,
            fontName="GoaiCJK",
            wordWrap="CJK",
        ),
        "h2": ParagraphStyle(
            "GoaiH2",
            parent=base["Heading2"],
            fontSize=13 if compact else 14,
            leading=18,
            textColor=ACCENT,
            spaceBefore=1.5 * mm,
            spaceAfter=2.5 * mm,
            fontName="GoaiCJK",
            wordWrap="CJK",
            keepWithNext=True,
        ),
        "h3": ParagraphStyle(
            "GoaiH3",
            parent=base["Heading3"],
            fontSize=10 if compact else 10.5,
            leading=14,
            textColor=PRIMARY,
            spaceBefore=1.6 * mm,
            spaceAfter=0.8 * mm,
            fontName="GoaiCJK",
            wordWrap="CJK",
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "GoaiBody",
            parent=base["BodyText"],
            fontSize=body_size,
            leading=body_leading,
            alignment=TA_LEFT,
            firstLineIndent=2 * body_size,
            spaceAfter=1.4 * mm,
            **common,
        ),
        "bullet": ParagraphStyle(
            "GoaiBullet",
            parent=base["BodyText"],
            fontSize=body_size,
            leading=body_leading,
            leftIndent=4 * mm,
            firstLineIndent=-3 * mm,
            bulletIndent=1 * mm,
            spaceAfter=0.8 * mm,
            **common,
        ),
        "small": ParagraphStyle(
            "GoaiSmall",
            parent=base["BodyText"],
            fontSize=7.2,
            leading=10,
            textColor=MUTED,
            fontName="GoaiCJK",
            wordWrap="CJK",
        ),
    }


def markdown_blocks(text: str, style_map: dict[str, ParagraphStyle]):
    blocks = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            value = " ".join(part.strip() for part in paragraph)
            blocks.append(Paragraph(inline_markup(value), style_map["body"]))
            paragraph.clear()

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line:
            flush()
            continue
        if line.startswith("# "):
            flush()
            blocks.append(Paragraph(inline_markup(line[2:]), style_map["title"]))
        elif line.startswith("## "):
            flush()
            blocks.append(Paragraph(inline_markup(line[3:]), style_map["subtitle"]))
        elif line.startswith("### "):
            flush()
            blocks.append(Paragraph(inline_markup(line[4:]), style_map["h2"]))
        elif re.match(r"^\d+\.\s+", line):
            flush()
            number, value = line.split(".", 1)
            blocks.append(
                Paragraph(
                    inline_markup(value),
                    style_map["bullet"],
                    bulletText=f"{number}.",
                )
            )
        elif line.startswith("- "):
            flush()
            blocks.append(
                Paragraph(inline_markup(line[2:]), style_map["bullet"], bulletText="•")
            )
        else:
            paragraph.append(line)
    flush()
    return blocks


class NumberedDocTemplate(BaseDocTemplate):
    def __init__(self, filename: Path, *, title: str, expected_pages: int, compact: bool):
        self.document_title = title
        self.expected_pages = expected_pages
        self.compact = compact
        margin_x = 16 * mm
        margin_top = 15 * mm
        margin_bottom = 15 * mm
        super().__init__(
            str(filename),
            pagesize=A4,
            leftMargin=margin_x,
            rightMargin=margin_x,
            topMargin=margin_top,
            bottomMargin=margin_bottom,
            title=title,
            author="UniLabOS Agent Lab",
            subject="GOAI AI for Research Open Exploration Track",
        )
        frame = Frame(
            self.leftMargin,
            self.bottomMargin,
            self.width,
            self.height,
            leftPadding=0,
            rightPadding=0,
            topPadding=0,
            bottomPadding=0,
            id="content",
        )
        self.addPageTemplates(PageTemplate(id="submission", frames=[frame], onPage=self.draw_page))

    def draw_page(self, canvas, doc) -> None:
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#DDE3F4"))
        canvas.setLineWidth(0.6)
        canvas.line(16 * mm, 12 * mm, A4[0] - 16 * mm, 12 * mm)
        canvas.setFont("GoaiCJK", 7.1)
        canvas.setFillColor(MUTED)
        canvas.drawString(16 * mm, 8.2 * mm, "GOAI 开放探索赛题 · UniLabOS Agent Lab")
        canvas.drawRightString(
            A4[0] - 16 * mm,
            8.2 * mm,
            f"第 {doc.page} / {self.expected_pages} 页",
        )
        canvas.restoreState()


def build_pdf(source: Path, output: Path, *, expected_pages: int, compact: bool) -> None:
    raw = source.read_text(encoding="utf-8")
    pages = raw.split("<!-- PAGE BREAK -->")
    if len(pages) != expected_pages:
        raise ValueError(f"{source.name}: expected {expected_pages} source pages, got {len(pages)}")
    style_map = styles(compact=compact)
    story = []
    for index, page in enumerate(pages):
        story.extend(markdown_blocks(page.strip(), style_map))
        if index < len(pages) - 1:
            story.append(PageBreak())
    document = NumberedDocTemplate(
        output,
        title="UniLabOS Agent Lab",
        expected_pages=expected_pages,
        compact=compact,
    )
    document.build(story)


def set_run_font(run, size: float | None = None, *, bold: bool | None = None) -> None:
    run.font.name = "Noto Sans CJK SC"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Noto Sans CJK SC")
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold


def add_docx_markdown(document: Document, text: str) -> None:
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# "):
            paragraph = document.add_heading(line[2:], level=0)
        elif line.startswith("## "):
            paragraph = document.add_heading(line[3:], level=1)
        elif line.startswith("### "):
            paragraph = document.add_heading(line[4:], level=2)
        elif line.startswith("- "):
            paragraph = document.add_paragraph(line[2:], style="List Bullet")
        elif re.match(r"^\d+\.\s+", line):
            paragraph = document.add_paragraph(re.sub(r"^\d+\.\s+", "", line), style="List Number")
        else:
            paragraph = document.add_paragraph(line.replace("**", "").replace("`", ""))
        for run in paragraph.runs:
            set_run_font(run, 9.5)
        paragraph.paragraph_format.space_after = Pt(4)
        paragraph.paragraph_format.line_spacing = 1.08


def build_docx(source: Path, output: Path) -> None:
    raw = source.read_text(encoding="utf-8")
    pages = raw.split("<!-- PAGE BREAK -->")
    document = Document()
    section = document.sections[0]
    section.page_height = Mm(297)
    section.page_width = Mm(210)
    section.top_margin = Mm(15)
    section.bottom_margin = Mm(15)
    section.left_margin = Mm(16)
    section.right_margin = Mm(16)
    for index, page in enumerate(pages):
        add_docx_markdown(document, page.strip())
        if index < len(pages) - 1:
            document.add_page_break()
    document.core_properties.title = "UniLabOS Agent Lab"
    document.core_properties.subject = "GOAI 开放探索赛题"
    document.core_properties.author = "UniLabOS Agent Lab"
    document.save(output)


def write_manifest(outputs: list[Path]) -> None:
    entries = []
    for path in outputs:
        payload = path.read_bytes()
        entries.append(
            {
                "file": path.name,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    manifest = {
        "format": 1,
        "note": "Generated from committed Markdown sources; no credentials or private databases included.",
        "artifacts": entries,
    }
    (DIST / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> None:
    register_fonts()
    DIST.mkdir(parents=True, exist_ok=True)
    prelim = ROOT / "01-preliminary-problem-definition.md"
    summary = ROOT / "05-one-page-summary.md"
    outputs = [
        DIST / "GOAI-开放探索-初赛问题定义-UniLabOS-Agent-Lab.pdf",
        DIST / "GOAI-开放探索-初赛问题定义-UniLabOS-Agent-Lab.docx",
        DIST / "GOAI-UniLabOS-Agent-Lab-项目一页纸.pdf",
        DIST / "GOAI-UniLabOS-Agent-Lab-项目一页纸.docx",
    ]
    build_pdf(prelim, outputs[0], expected_pages=4, compact=False)
    build_docx(prelim, outputs[1])
    build_pdf(summary, outputs[2], expected_pages=1, compact=True)
    build_docx(summary, outputs[3])
    write_manifest(outputs)
    for output in outputs:
        print(output.relative_to(ROOT))


if __name__ == "__main__":
    main()
