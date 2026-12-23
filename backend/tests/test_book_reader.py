"""Reading a rule book: the laws the model names are searched on their own, a provision is read
with what follows it, and a section of the Act that a rule points to is read too."""

import uuid
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from app.llm.base import LLMMessage
from app.llm.fake import FakeLLM
from app.prompt import BOOK_SKIM_SYSTEM_PROMPT, BookSearch, BookSkim
from app.rag.library import write_book
from app.rag.ports import Chunk, ExtractedPage, RetrievedChunk
from app.services.book_reader import Book, BookReader

ACT, RULES = "Example Education Act, 1969", "Example Recognition Rules, 1991"
TEXTS = [
    (ACT, "1. Short title - (1) This Act may be called the Example Education Act."),
    (ACT, "6. Recognition - (1) An application shall be made."),
    (ACT, "6-A. Condition for recognition - (1) No institution shall be recognised unless"),
    (ACT, "(a) it has land and a building of its own;\n6. Substituted by Act No. 13 of 1994."),
    (ACT, "7. Managing Committee - There shall be a committee."),
    (RULES, "9. The order shall say that the school fulfils the conditions in Section 6-A."),
    (RULES, "10. The fee is payable in advance."),
]


def passage(index: int, score: float = 1.0) -> RetrievedChunk:
    law, text = TEXTS[index]
    return RetrievedChunk(
        chunk_id=f"c{index}",
        document_id=str(uuid.uuid4()),
        page_start=index + 1,
        page_end=index + 1,
        section=law,
        raw_text=text,
        score=score,
        chunk_index=index,
    )


class Shelf:
    """Finds the passages given for a law, or for the whole book under None."""

    def __init__(self, found: dict[str | None, list[int]]) -> None:
        self.found, self.asked = found, []  # type: ignore[var-annotated]

    def retrieve(self, *, query: str, section: str | None = None, **_: object):  # type: ignore[no-untyped-def]
        self.asked.append((query, section))
        return [passage(i) for i in self.found.get(section, [])]

    def fetch_by_index(self, *, indices: Sequence[int], **_: object) -> list[RetrievedChunk]:
        return [passage(i, 0.0) for i in indices if 0 <= i < len(TEXTS)]


def reader(
    shelf: Shelf,
    plan: BookSearch,
    provisions: dict[tuple[str, str], range],
    picked: Sequence[int] = (),
    shown: list[str] | None = None,
) -> BookReader:
    def answer(messages: Sequence[LLMMessage]) -> BaseModel:
        if messages[0].content != BOOK_SKIM_SYSTEM_PROMPT:
            return plan
        if shown is not None:
            shown.append(messages[-1].content)
        return BookSkim(passages=list(picked))

    spans = {ACT: range(0, 5), RULES: range(5, 7)}
    book = Book(uuid.uuid4(), "Manual", (ACT, RULES), provisions, spans)
    return BookReader(
        retriever=shelf,  # type: ignore[arg-type]
        neighbours=shelf,  # type: ignore[arg-type]
        llm=FakeLLM(answer),
        books=[book],
        owner_id="library",
        max_tokens=4000,
    )


def pages(read: BookReader) -> list[int]:
    [book] = read.books
    return [i.chunk.page_start for i in read.read(book, "What is needed for recognition?").items]


def test_a_named_law_is_searched_on_its_own_and_kept() -> None:
    shelf = Shelf({None: [6], RULES: [5]})
    found = pages(reader(shelf, BookSearch(laws=["L2", "L9"], searches=["The order shall"]), {}))
    assert {law for _, law in shelf.asked} == {None, RULES}
    assert ("The order shall", RULES) in shelf.asked
    assert 6 in found and 7 in found


def test_the_section_a_rule_points_to_is_read_from_the_act() -> None:
    plan = BookSearch(laws=["L2", "L1"], searches=[])
    shelf = Shelf({None: [5], RULES: [5]})
    assert 3 not in pages(reader(shelf, plan, {}))
    assert {3, 4} <= set(pages(reader(shelf, plan, {(ACT, "6-A"): range(2, 4)})))
    # Only from an Act that the plan named: another Act has a Section 6-A of its own.
    only_rules = BookSearch(laws=["L2"], searches=[])
    assert 3 not in pages(reader(shelf, only_rules, {(ACT, "6-A"): range(2, 4)}))


def test_a_passage_the_search_missed_is_found_by_leafing_through_the_law() -> None:
    shown: list[str] = []
    plan = BookSearch(laws=["L2"], searches=[])
    read = reader(Shelf({None: [4]}), plan, {}, picked=[6, 99, 0], shown=shown)
    [book] = read.books
    reading = read.read(book, "What is the fee?")
    assert "6: 10. The fee is payable in advance." in shown[0]
    assert "Short title" not in shown[0]  # only the laws the plan named are leafed through
    pages = [i.chunk.page_start for i in reading.items]
    assert 7 in pages and 1 not in pages  # a number that was not shown is ignored
    assert [g.kind for g in reading.generations] == ["book_search", "book_skim"]


def test_the_sections_of_an_act_are_found_by_their_headings(tmp_path: Path) -> None:
    chunks = [Chunk(i, i + 1, i + 1, law, words, words) for i, (law, words) in enumerate(TEXTS)]
    book = write_book(
        tmp_path,
        slug="manual",
        filename="Manual",
        pages=[ExtractedPage(i + 1, words) for i, (_, words) in enumerate(TEXTS)],
        chunks=chunks,
        vectors=[[0.0, 1.0] for _ in chunks],
        embedding_model="fake",
        topics=["Recognition"],
    )
    assert book.passages() == {ACT: range(0, 5), RULES: range(5, 7)}
    assert book.provisions() == {
        (ACT, "1"): range(0, 1),
        (ACT, "6"): range(1, 2),  # not the footnote "6. Substituted by"
        (ACT, "6-A"): range(2, 4),
        (ACT, "7"): range(4, 5),
    }
