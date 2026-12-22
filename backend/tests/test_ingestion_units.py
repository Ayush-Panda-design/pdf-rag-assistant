from pathlib import Path
from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from app.core.errors import (
    EncryptedPdf,
    InvalidPdf,
    NoExtractableText,
    ProviderBusy,
    ProviderError,
    ProviderTimeout,
    TooManyPages,
)
from app.core.retry import retry_call
from app.rag.chunker import SectionChunker, is_heading
from app.rag.cleaner import clean_pages
from app.rag.fake_embedder import FakeEmbedder
from app.rag.gemini_embedder import GeminiEmbedder
from app.rag.gemini_keys import GeminiCredential, GeminiKeyManager
from app.rag.pdf_loader import PyMuPdfLoader
from app.rag.ports import ExtractedPage
from app.services.upload import safe_filename
from app.storage.local import LocalFileStorage
from tests.conftest import FAKE_KEY
from tests.pdf_fixtures import (
    LEAVE_POLICY,
    make_blank_pdf,
    make_encrypted_pdf,
    make_image_only_pdf,
    make_pdf,
)


def loader(max_pages: int = 300) -> PyMuPdfLoader:
    return PyMuPdfLoader(max_pages=max_pages, min_extracted_chars=100)


# --- loader -----------------------------------------------------------------------------------


def test_loader_extracts_text_per_page(tmp_path: Path) -> None:
    pages = loader().load(make_pdf(LEAVE_POLICY, tmp_path / "p.pdf"))
    assert [p.page_number for p in pages] == [1, 2, 3]
    assert "twenty days of paid annual leave" in pages[0].text
    assert "ten days of paid sick leave" in pages[1].text


def test_loader_rejects_encrypted_pdf(tmp_path: Path) -> None:
    with pytest.raises(EncryptedPdf):
        loader().load(make_encrypted_pdf(tmp_path / "e.pdf"))


def test_loader_rejects_image_only_pdf(tmp_path: Path) -> None:
    with pytest.raises(NoExtractableText):
        loader().load(make_image_only_pdf(tmp_path / "i.pdf"))


def test_loader_rejects_blank_pdf(tmp_path: Path) -> None:
    with pytest.raises(NoExtractableText):
        loader().load(make_blank_pdf(tmp_path / "b.pdf"))


def test_loader_rejects_too_many_pages(tmp_path: Path) -> None:
    with pytest.raises(TooManyPages):
        loader(max_pages=2).load(make_pdf(LEAVE_POLICY, tmp_path / "p.pdf"))


def test_loader_rejects_text_file_renamed_to_pdf(tmp_path: Path) -> None:
    fake = tmp_path / "fake.pdf"
    fake.write_text("just some plain text, not a pdf at all " * 10)
    with pytest.raises(InvalidPdf):
        loader().load(fake)


# --- cleaner ----------------------------------------------------------------------------------


def test_cleaner_drops_page_numbers_and_repeated_headers() -> None:
    topics = ["leave", "travel", "expenses", "security", "conduct"]
    pages = [
        ExtractedPage(
            i,
            f"ACME Policy Manual\n\nThis page covers {topic} rules in detail.\n\n"
            f"More about {topic}.\n\nACME Confidential - page {i}\n\nPage {i} of 5",
        )
        for i, topic in enumerate(topics, start=1)
    ]
    cleaned = clean_pages(pages)
    for page, topic in zip(cleaned, topics, strict=True):
        assert "ACME Policy Manual" not in page.text
        assert "ACME Confidential" not in page.text
        assert "of 5" not in page.text
        assert f"covers {topic} rules" in page.text
        assert f"More about {topic}." in page.text


def test_cleaner_keeps_repeated_text_in_short_documents() -> None:
    pages = [ExtractedPage(i, "Header\n\nBody") for i in (1, 2)]
    assert all("Header" in p.text for p in clean_pages(pages))


# --- chunker ----------------------------------------------------------------------------------


def test_heading_detection() -> None:
    assert is_heading("1. Annual Leave")
    assert is_heading("Section 4 Appeals")
    assert is_heading("DEFINITIONS")
    assert not is_heading("Employees may take leave when they have accrued it.")
    assert not is_heading("3.2 Employees must submit requests two weeks before leave begins.")


def test_chunks_carry_pages_sections_and_context_prefix(tmp_path: Path) -> None:
    pages = clean_pages(loader().load(make_pdf(LEAVE_POLICY, tmp_path / "p.pdf")))
    chunks = SectionChunker(chunk_size=400, overlap=60).chunk(pages, title="leave-policy")

    assert len(chunks) >= 3
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    annual = next(c for c in chunks if "annual leave in each" in c.raw_text)
    assert annual.page_start == 1
    assert annual.section == "1. Annual Leave"
    assert annual.indexed_text.startswith("leave-policy > 1. Annual Leave > p1\n")
    assert annual.raw_text in annual.indexed_text
    parental = next(c for c in chunks if "parental leave" in c.raw_text.lower())
    assert parental.page_start == 2


def test_a_sentence_that_introduces_a_list_is_not_a_heading() -> None:
    assert not is_heading("13.1 Every student must follow these eight rules:")
    assert is_heading("Section 4 Appeals:")


def test_a_table_row_that_starts_with_a_count_is_not_a_heading() -> None:
    assert not is_heading("16 to 30 days after classes begin 50%")
    assert not is_heading("8 Hours")
    assert is_heading("3 Leave and medical absence")


@pytest.mark.parametrize(
    "line",
    [
        "Annexure A. Network hospitals",
        "Annexure-B Fee table",
        "Annexure B. Values for 2025-26 (expired, for reference only)",
        "Appendix 2",
        "Schedule III: Fees",
    ],
)
def test_annexures_and_appendices_are_headings(line: str) -> None:
    assert is_heading(line)


@pytest.mark.parametrize(
    "line",
    ["Schedule of fees for the year", "Attachment to the claim form", "Annexure A lists them."],
)
def test_words_that_only_look_like_an_annexure_heading_are_not(line: str) -> None:
    assert not is_heading(line)


def test_text_in_an_annexure_is_not_cited_as_the_section_before_it() -> None:
    """Regression: the hospital table was cited as "16. Frequently asked questions"."""
    pages = [
        ExtractedPage(8, "16. Frequently asked questions\n\nYou pay the difference."),
        ExtractedPage(9, "Annexure A. Network hospitals\n\nKH-130 Iris Hospital Nagpur No"),
    ]
    chunks = SectionChunker(chunk_size=60, overlap=0).chunk(pages, title="d")
    assert next(c for c in chunks if "KH-130" in c.raw_text).section == (
        "Annexure A. Network hospitals"
    )


def test_a_chunk_that_spans_sections_names_all_of_them() -> None:
    """Regression: the hostel curfew was cited as "6. Laboratories", the section before it."""
    page = "6. Laboratories\n\nSign the register.\n\n7. Hostel\n\nResidents return by 9:30 pm."
    [chunk] = SectionChunker(chunk_size=800, overlap=0).chunk([ExtractedPage(3, page)], title="d")
    assert chunk.section == "6. Laboratories; 7. Hostel"

    many = "\n\n".join(f"{n}. Topic {n}\n\nText." for n in range(1, 6))
    [chunk] = SectionChunker(chunk_size=800, overlap=0).chunk([ExtractedPage(1, many)], title="d")
    assert chunk.section == "1. Topic 1; 2. Topic 2; 3. Topic 3; ..."


def test_chunks_respect_size_and_overlap_text() -> None:
    sentence = "The committee reviews every application carefully. "
    pages = [ExtractedPage(1, "1. Review\n\n" + sentence * 40)]
    chunks = SectionChunker(chunk_size=300, overlap=60).chunk(pages, title="doc")

    assert len(chunks) > 3
    assert all(len(c.raw_text) <= 300 + 60 + 4 for c in chunks)
    # Overlap: each chunk begins with text that ends the previous chunk.
    for previous, current in zip(chunks, chunks[1:], strict=False):
        head = current.raw_text[:20]
        assert head in previous.raw_text


def test_heading_is_never_orphaned_at_chunk_end() -> None:
    body = "Employees must follow the procedure described below in every case. " * 3
    pages = [ExtractedPage(1, f"{body}\n\n2. Next Topic\n\n{body}")]
    for chunk in SectionChunker(chunk_size=len(body) + 5, overlap=0).chunk(pages, title="d"):
        assert not chunk.raw_text.rstrip().endswith("2. Next Topic")


def test_chunker_rejects_overlap_not_smaller_than_size() -> None:
    with pytest.raises(ValueError, match="overlap"):
        SectionChunker(chunk_size=100, overlap=100)


def test_empty_pages_produce_no_chunks() -> None:
    assert SectionChunker(chunk_size=100, overlap=10).chunk([ExtractedPage(1, "")], title="d") == []


# --- retry ------------------------------------------------------------------------------------


def test_retry_succeeds_after_transient_failures_with_bounded_jittered_sleep() -> None:
    calls, sleeps = [], []

    def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise ProviderBusy()
        return "ok"

    result = retry_call(
        flaky,
        retries=3,
        is_retryable=lambda e: isinstance(e, ProviderBusy),
        base_delay=1.0,
        max_delay=4.0,
        sleep=sleeps.append,
        rng=lambda: 0.5,
    )
    assert result == "ok" and len(calls) == 3
    assert sleeps == [0.5, 1.0]  # 0.5 * min(4, 1 * 2**attempt)


def test_retry_gives_up_after_max_and_never_retries_non_retryable() -> None:
    attempts: list[int] = []

    def always_busy() -> None:
        attempts.append(1)
        raise ProviderBusy()

    with pytest.raises(ProviderBusy):
        retry_call(always_busy, retries=2, is_retryable=lambda e: True, sleep=lambda _: None)
    assert len(attempts) == 3

    attempts.clear()

    def bad_request() -> None:
        attempts.append(1)
        raise ProviderError()

    with pytest.raises(ProviderError):
        retry_call(bad_request, retries=5, is_retryable=lambda e: False, sleep=lambda _: None)
    assert len(attempts) == 1


# --- embedders --------------------------------------------------------------------------------


def test_fake_embedder_is_deterministic_normalised_and_meaningful() -> None:
    fake = FakeEmbedder(dimension=64)
    a1, a2 = fake.embed_documents(["annual leave policy", "annual leave policy"])
    assert a1 == a2 and len(a1) == 64
    assert abs(sum(v * v for v in a1) - 1.0) < 1e-9

    def cosine(x: list[float], y: list[float]) -> float:
        return sum(i * j for i, j in zip(x, y, strict=True))

    related = fake.embed_query("how much annual leave")
    unrelated = fake.embed_query("parking garage fees")
    assert cosine(related, a1) > cosine(unrelated, a1)


class _StubModels:
    def __init__(self, outcomes: list[object], dimension: int) -> None:
        self.outcomes = outcomes
        self.dimension = dimension
        self.requests: list[dict[str, object]] = []

    def embed_content(self, *, model: str, contents: list[str], config: object) -> object:
        self.requests.append({"model": model, "n": len(contents), "task": config.task_type})  # type: ignore[attr-defined]
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        vectors = [SimpleNamespace(values=[0.1] * self.dimension) for _ in contents]
        return SimpleNamespace(embeddings=vectors)


def gemini(outcomes: list[object], *, batch_size: int = 2, retries: int = 2) -> GeminiEmbedder:
    embedder = GeminiEmbedder(
        keys=GeminiKeyManager(
            [GeminiCredential(name="GEMINI_API_KEY", project="default", api_key=FAKE_KEY)],
            texts_per_minute=0,
            daily_cooldown_seconds=3600,
            sleep=lambda _: None,
        ),
        model="test-embedding-model",
        dimension=4,
        batch_size=batch_size,
        timeout_seconds=5,
        max_retries=retries,
    )
    embedder._clients = {"GEMINI_API_KEY": SimpleNamespace(models=_StubModels(outcomes, 4))}  # type: ignore[dict-item]
    return embedder


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.retry.time.sleep", lambda _: None)


def test_gemini_embedder_batches_and_uses_document_and_query_task_types() -> None:
    embedder = gemini([None, None, None])
    assert len(embedder.embed_documents(["a", "b", "c"])) == 3  # two batches: 2 + 1
    embedder.embed_query("q")
    stub = embedder._clients["GEMINI_API_KEY"].models  # type: ignore[attr-defined]
    assert [r["n"] for r in stub.requests] == [2, 1, 1]
    assert [r["task"] for r in stub.requests] == [
        "RETRIEVAL_DOCUMENT",
        "RETRIEVAL_DOCUMENT",
        "RETRIEVAL_QUERY",
    ]


def test_gemini_embedder_retries_429_then_succeeds() -> None:
    embedder = gemini([genai_errors.APIError(429, {}), None])
    assert len(embedder.embed_documents(["a"])) == 1


def test_gemini_embedder_raises_busy_when_429_persists() -> None:
    embedder = gemini([genai_errors.APIError(429, {})] * 3, retries=2)
    with pytest.raises(ProviderBusy):
        embedder.embed_documents(["a"])


def test_gemini_embedder_does_not_retry_client_errors() -> None:
    embedder = gemini([genai_errors.APIError(400, {}), None])
    with pytest.raises(ProviderError):
        embedder.embed_documents(["a"])
    assert len(embedder._clients["GEMINI_API_KEY"].models.requests) == 1  # type: ignore[attr-defined]


def test_gemini_embedder_maps_timeouts() -> None:
    import httpx

    embedder = gemini([httpx.ReadTimeout("slow")] * 3, retries=2)
    with pytest.raises(ProviderTimeout):
        embedder.embed_documents(["a"])


def test_gemini_embedder_rejects_wrong_dimension() -> None:
    embedder = gemini([None])
    embedder._clients["GEMINI_API_KEY"].models.dimension = 3  # type: ignore[attr-defined]
    with pytest.raises(ProviderError, match="unexpected shape"):
        embedder.embed_documents(["a"])


# --- storage and filenames --------------------------------------------------------------------


def test_storage_saves_and_refuses_paths_outside_base(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path / "uploads")
    with (tmp_path / "x.pdf").open("wb") as f:
        f.write(b"%PDF-1.4 hello")
    with (tmp_path / "x.pdf").open("rb") as stream:
        key = storage.save(owner_id="o", document_id="d1", stream=stream)
    assert storage.local_path(key).read_bytes() == b"%PDF-1.4 hello"
    storage.delete(key)
    assert not storage.local_path(key).exists()
    with pytest.raises(ValueError, match="escapes"):
        storage.local_path("../../outside.pdf")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\leave policy.pdf", "leave policy.pdf"),
        ("bad<>name|.pdf", "bad__name_.pdf"),
        ("", "document.pdf"),
        (None, "document.pdf"),
    ],
)
def test_safe_filename(raw: str | None, expected: str) -> None:
    assert safe_filename(raw) == expected
