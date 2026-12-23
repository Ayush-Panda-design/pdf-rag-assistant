"""Scanned books: two facing pages on one PDF page, and many laws in one book."""

from pathlib import Path

import pymupdf
import pytest

from app.prompt import ContextBlock, build_letter_messages, build_qa_messages
from app.rag.chunker import SectionChunker
from app.rag.outline import OutlineMismatch, Part, chunk_by_outline, split_by_outline
from app.rag.pdf_loader import PyMuPdfLoader
from app.rag.ports import ExtractedPage

WIDTH, HEIGHT = 880, 660
LEFT = [
    "20. Suspension of an employee by the Managing Committee may",
    "last for a period of thirty days while the approval of the",
    "Inspector is awaited and it shall not be extended any more",
    "by the Committee without the leave of the Director himself.",
]
RIGHT = [
    "21. Appeal against an order of punishment shall be made in",
    "writing to the Director within sixty days from the date on",
    "which the employee received the order and shall be decided",
    "by the Director after hearing both sides of the case fully.",
]


def scanned_book(path: Path, *, pages: int = 4, turned: tuple[int, ...] = ()) -> Path:
    document = pymupdf.open()
    for number in range(pages):
        page = document.new_page(width=WIDTH, height=HEIGHT)
        upside_down = number in turned
        for x, lines in ((50, LEFT), (490, RIGHT)):
            header = "EXAMPLE EDUCATION MANUAL" if x == 50 else f"The Example Rules, 1974 {number}"
            for row, line in enumerate([header, "", *lines]):
                at = pymupdf.Point(x, 60 + 16 * row)
                if upside_down:
                    at = pymupdf.Point(WIDTH - at.x, HEIGHT - at.y)
                page.insert_text(at, line, fontsize=12, rotate=180 if upside_down else 0)
    document.save(path)
    document.close()
    return path


def load(path: Path) -> list[str]:
    loader = PyMuPdfLoader(max_pages=50, min_extracted_chars=10)
    return [" ".join(page.text.split()) for page in loader.load(path)]


@pytest.mark.parametrize("turned", [(), (1,)])
def test_the_left_page_is_read_before_the_right_one(
    tmp_path: Path, turned: tuple[int, ...]
) -> None:
    texts = load(scanned_book(tmp_path / "book.pdf", turned=turned))
    assert len(texts) == 4
    for text in texts:
        assert " ".join(LEFT) in text
        assert " ".join(RIGHT) in text
        assert text.index("20. Suspension") < text.index("21. Appeal")


def test_the_books_title_on_every_page_is_left_out(tmp_path: Path) -> None:
    texts = load(scanned_book(tmp_path / "book.pdf"))
    assert not any("EXAMPLE EDUCATION MANUAL" in text for text in texts)
    assert all("The Example Rules, 1974" in text for text in texts)


def test_a_wide_table_is_still_read_across(tmp_path: Path) -> None:
    document = pymupdf.open()
    for _ in range(4):
        page = document.new_page(width=WIDTH, height=HEIGHT)
        for row in range(12):
            page.insert_text((60, 80 + 20 * row), f"Employee {row}")
            page.insert_text((600, 80 + 20 * row), f"Salary {row}")
    document.save(tmp_path / "table.pdf")
    document.close()
    text = load(tmp_path / "table.pdf")[0]
    assert text.index("Salary 1") < text.index("Employee 2")


def test_an_upright_page_is_never_split(tmp_path: Path) -> None:
    document = pymupdf.open()
    for _ in range(4):
        page = document.new_page()
        for row, (left, right) in enumerate(zip(LEFT, RIGHT, strict=True)):
            page.insert_text((40, 80 + 16 * row), left[:30], fontsize=9)
            page.insert_text((330, 80 + 16 * row), right[:30], fontsize=9)
    document.save(tmp_path / "upright.pdf")
    document.close()
    text = load(tmp_path / "upright.pdf")[0]
    assert text.index("21. Appeal") < text.index("last for a period")


PAGES = [
    ExtractedPage(1, "Contents"),
    ExtractedPage(
        2, "The First Act\n\nMeet every month.\n\nThe Second Rules\n\nMeet twice a year."
    ),
    ExtractedPage(3, "Give seven days of notice."),
]
OUTLINE = [
    Part(1, "", "Contents"),
    Part(2, "", "First Act, 1969"),
    Part(2, "The Second Rules", "Second Rules, 1991"),
]


def test_every_passage_carries_its_own_law() -> None:
    chunks = chunk_by_outline(SectionChunker(chunk_size=800, overlap=120), PAGES, OUTLINE)
    assert [c.chunk_index for c in chunks] == [0, 1, 2]
    assert [c.section for c in chunks] == [part.title for part in OUTLINE]
    assert "every month" in chunks[1].raw_text and "twice" not in chunks[1].raw_text
    assert (chunks[2].page_start, chunks[2].page_end) == (2, 3)
    assert chunks[2].indexed_text.startswith("Second Rules, 1991 >")


@pytest.mark.parametrize(
    "outline",
    [
        [],
        OUTLINE[1:],  # the first page would belong to no law
        [OUTLINE[0], OUTLINE[2], OUTLINE[1]],
        [OUTLINE[0], Part(2, "The Third Rules", "Third")],
        [OUTLINE[0], Part(9, "", "Beyond the end")],
    ],
)
def test_an_outline_that_does_not_fit_stops_the_build(outline: list[Part]) -> None:
    with pytest.raises(OutlineMismatch):
        split_by_outline(PAGES, outline)


def test_the_model_sees_which_law_a_source_is_from_but_letters_do_not_change() -> None:
    block = ContextBlock("S1", 2, 2, "Meet every month.", section='First "Act" <1969>')
    [_, question] = build_qa_messages("How often?", [block])
    assert """<source id="S1" pages="2" section="First 'Act' (1969)">""" in question.content
    [_, letter] = build_letter_messages([], [block])
    assert '<source id="S1" pages="2">' in letter.content
