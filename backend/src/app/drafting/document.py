"""A rendered court document as layout blocks: what both the on-screen preview and the Word
export draw. Templates produce it; nothing here knows about any particular template."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

Align = Literal["left", "center", "right", "justify"]
Style = Literal["body", "quote", "heading", "caption"]


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    underline: bool = False
    italic: bool = False


@dataclass(frozen=True)
class Paragraph:
    runs: tuple[Run, ...]
    align: Align = "justify"
    style: Style = "body"
    number: int | None = None  # a numbered paragraph of the affidavit ("1.")
    space_after: bool = True
    indent_first: bool = False  # indent the first line (the deponent's opening paragraph)
    key: str | None = None  # the part this is the main paragraph of

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


@dataclass(frozen=True)
class Table:
    rows: tuple[tuple[str, ...], ...]  # the first row is the header
    widths: tuple[float, ...] = ()  # relative column widths


@dataclass(frozen=True)
class PageBreak:
    pass


Block = Paragraph | Table | PageBreak

# What a deponent swears a paragraph of an affidavit on.
Basis = Literal["knowledge", "records", "submission"]


def line_key(field: str, index: int) -> str:
    """The key of a paragraph that is one line of a field, and is changed there."""
    return f"{field}#{index}"


def line_of(key: str) -> tuple[str, int] | None:
    field, found, index = key.partition("#")
    return (field, int(index)) if found else None


@dataclass(frozen=True)
class Part:
    """One paragraph of a document's body with what belongs to it (a quotation, an annexure
    line). Its key names it whatever the case, so that an officer's change stays on it."""

    key: str
    blocks: tuple[Paragraph, ...]
    numbered: bool = True
    basis: Basis | None = None
    main: int = 0  # which block holds the paragraph itself
    heading: str = ""
    fixed: bool = False  # a signature line, not a paragraph to change

    @property
    def text(self) -> str:
        return self.blocks[self.main].text


def para(text: str, **kwargs: Any) -> Paragraph:
    return Paragraph(runs=(Run(text),), **kwargs)


@dataclass(frozen=True)
class CourtDocument:
    title: str
    blocks: Sequence[Block] = field(default_factory=tuple)
    parts: Sequence[Part] = ()  # the body's paragraphs, in order, after the officer's changes

    def plain_text(self) -> str:
        """The whole document as text, for tests and for search."""
        lines: list[str] = []
        for block in self.blocks:
            if isinstance(block, Paragraph):
                prefix = f"{block.number}. " if block.number is not None else ""
                lines.append(prefix + block.text)
            elif isinstance(block, Table):
                lines.extend(" | ".join(row) for row in block.rows)
            else:
                lines.append("\f")
        return "\n".join(lines)

    def to_json(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for block in self.blocks:
            if isinstance(block, Paragraph):
                out.append(
                    {
                        "type": "paragraph",
                        "align": block.align,
                        "style": block.style,
                        "number": block.number,
                        "indent_first": block.indent_first,
                        "key": block.key,
                        "runs": [
                            {
                                "text": r.text,
                                "bold": r.bold,
                                "underline": r.underline,
                                "italic": r.italic,
                            }
                            for r in block.runs
                        ],
                        "rows": [],
                    }
                )
            elif isinstance(block, Table):
                out.append(
                    {
                        "type": "table",
                        "align": None,
                        "style": None,
                        "number": None,
                        "indent_first": False,
                        "runs": [],
                        "rows": [list(row) for row in block.rows],
                    }
                )
            else:
                out.append(
                    {
                        "type": "page_break",
                        "align": None,
                        "style": None,
                        "number": None,
                        "indent_first": False,
                        "runs": [],
                        "rows": [],
                    }
                )
        return out
