"""Word (.docx) export of a CourtDocument on A4 in Times New Roman. By default it is laid out as
the department's affidavits are: 14 pt, 1.5 line spacing, justified, 5 cm side margins."""

import io
from dataclasses import dataclass

from docx import Document as new_document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from app.drafting.document import CourtDocument, PageBreak, Paragraph, Table

FONT = "Times New Roman"
SIZE = Pt(14)


@dataclass(frozen=True)
class PageStyle:
    size_pt: float = 14
    line_spacing: float = 1.5
    side_margin_cm: float = 5.0
    bottom_margin_cm: float = 3.0
    font: str = FONT
    heading_font: str | None = None  # the text font when None
    heading_size_pt: float | None = None


AFFIDAVIT = PageStyle()
LETTER = PageStyle(size_pt=12, line_spacing=1.15, side_margin_cm=2.54, bottom_margin_cm=2.5)

_ALIGN = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


def _set_font(style_or_run: object, *, size: Pt = SIZE, name: str = FONT) -> None:
    font = style_or_run.font  # type: ignore[attr-defined]
    font.name = name
    font.size = size
    # Word picks the font per script; set every slot so Odia or symbols do not fall back.
    rpr = style_or_run.element.get_or_add_rPr()  # type: ignore[attr-defined]
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(fonts)
    for slot in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(slot), name)


def to_docx(document: CourtDocument, style: PageStyle = AFFIDAVIT) -> bytes:
    doc = new_document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.top_margin, section.bottom_margin = Cm(2.5), Cm(style.bottom_margin_cm)
    section.left_margin = section.right_margin = Cm(style.side_margin_cm)
    doc.core_properties.title = document.title
    doc.core_properties.author = ""  # no personal names in the file's properties
    doc.core_properties.comments = ""

    normal = doc.styles["Normal"]
    _set_font(normal, size=Pt(style.size_pt), name=style.font)
    normal.paragraph_format.line_spacing = style.line_spacing
    normal.paragraph_format.space_after = Pt(0)
    _page_numbers(section, style.font)

    for block in document.blocks:
        if isinstance(block, PageBreak):
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        elif isinstance(block, Table):
            _table(doc, block)
        else:
            _paragraph(doc, block, style)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _page_numbers(section: object, font: str) -> None:
    """A centred page number at the top of every page but the first, as the samples have."""
    section.different_first_page_header_footer = True  # type: ignore[attr-defined]
    p = section.header.paragraphs[0]  # type: ignore[attr-defined]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run()
    _set_font(run, size=Pt(12), name=font)
    for tag, attrs in (
        ("w:fldChar", {"w:fldCharType": "begin"}),
        ("w:instrText", {"xml:space": "preserve"}),
        ("w:fldChar", {"w:fldCharType": "end"}),
    ):
        element = OxmlElement(tag)
        for key, value in attrs.items():
            element.set(qn(key), value)
        if tag == "w:instrText":
            element.text = "PAGE"
        run._r.append(element)


def _paragraph(doc: object, block: Paragraph, style: PageStyle) -> None:
    size, font = Pt(style.size_pt), style.font
    if block.style == "heading":
        size, font = Pt(style.heading_size_pt or style.size_pt), style.heading_font or font
    p = doc.add_paragraph()  # type: ignore[attr-defined]
    p.alignment = _ALIGN[block.align]
    fmt = p.paragraph_format
    # As the department's affidavits do: the numbered paragraphs run on without a gap; the cause
    # title and headings are single-spaced, with a gap after each part.
    numbered = block.number is not None
    fmt.space_after = Pt(10) if block.space_after and not numbered else Pt(0)
    if block.style in ("heading", "caption"):
        fmt.line_spacing = 1.0
    if block.style == "quote":
        # The order's own words: indented, bold italic, first line indented again.
        fmt.left_indent = Cm(0.8)
        fmt.first_line_indent = Cm(1.0)
    if block.style == "heading":
        fmt.keep_with_next = True
    if block.indent_first:
        fmt.first_line_indent = Cm(1.27)
    if numbered:
        # A bold number and a tab; the paragraph's other lines return to the margin.
        lead = p.add_run(f"{block.number}.\t")
        _set_font(lead, size=size, name=font)
        lead.bold = True
        fmt.tab_stops.add_tab_stop(Cm(1.27))
    for run in block.runs:
        r = p.add_run(run.text)
        _set_font(r, size=size, name=font)
        r.bold = run.bold or block.style == "heading"
        r.underline = run.underline
        r.italic = run.italic or block.style == "quote"


def _table(doc: object, block: Table) -> None:
    rows, cols = len(block.rows), len(block.rows[0])
    table = doc.add_table(rows=rows, cols=cols)  # type: ignore[attr-defined]
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    total = sum(block.widths) if block.widths else cols
    width = 11.0  # cm between the margins
    for r, values in enumerate(block.rows):
        for c, value in enumerate(values):
            cell = table.cell(r, c)
            if block.widths:
                cell.width = Cm(width * block.widths[c] / total)
            cell.text = ""
            lines = value.split("\n")
            for i, line in enumerate(lines):
                p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
                p.paragraph_format.line_spacing = 1.15
                if r == 0 or c != 1:  # the header and the number and page columns
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = p.add_run(line)
                _set_font(run)
                run.bold = r == 0 or (c == 1 and i == 0 and line.startswith("Annexure"))
                run.underline = c == 1 and i == 0 and line.startswith("Annexure")
    doc.add_paragraph()  # type: ignore[attr-defined]
