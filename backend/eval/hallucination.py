"""Hallucination test: runs the golden cases through the real chat pipeline and scores the replies.

Usage (from the backend folder, with the database running and the AI settings in .env):
    uv run python -m eval.hallucination
    uv run python -m eval.hallucination --only A,B,G03 --pause 8
    uv run python -m eval.hallucination --fake      # offline: checks the plumbing, says nothing
                                                    # about the real model

Each case sends its messages to the same chat code the website uses (routing, retrieval, the model,
the citation check). Nothing is mocked unless --fake is given. Cases run one at a time.

Provider trouble is never counted as a model failure. A rate limit, a timeout, a server error, an
empty or malformed reply, or an exhausted quota makes that case INCONCLUSIVE. The harness does not
retry on top of the app's own retries. It stops at once when the quota is exhausted and after
--max-consecutive-errors inconclusive cases in a row. Cases that were not reached are reported as
NOT RUN. Everything finished so far is kept.

Output (default eval/results/hallucination-<time>): a markdown report and a JSONL file with one
line per case, written as each case finishes. The test document is stored under a throw-away owner
and deleted at the end; row counts before and after are compared.
"""

import argparse
import hashlib
import json
import re
import sys
import time
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from sqlalchemy import text

from app.container import Container
from app.core.config import Settings, get_settings
from app.core.errors import (
    AppError,
    DatabaseUnavailable,
    ProviderBusy,
    ProviderError,
    ProviderNotConfigured,
    ProviderQuotaExhausted,
    ProviderTimeout,
)
from app.db.models import Message
from app.db.session import create_db_engine, create_session_factory
from app.llm.base import LLMMessage
from app.llm.fake import FakeLLM
from app.prompt import AnswerClaim, IntentOutput, LetterModelOutput, QAModelOutput
from app.rag.cleaner import clean_pages
from app.rag.fake_embedder import FakeEmbedder
from app.repositories.chunks import ChunkRepository
from app.repositories.documents import DocumentRepository
from app.schemas.chat import ChatResponse
from eval.hallucination_cases import CASES, Case
from eval.hallucination_scoring import Grade, Reply, grade_reply, rate
from eval.metrics import mean, percentile

DEFAULT_PDF = Path(__file__).parent / "data" / "Evidrion_Adversarial_Hallucination_Test_Policy.pdf"
RESULTS_DIR = Path(__file__).parent / "results"
COUNTED_TABLES = ("documents", "chunks", "conversations", "messages", "jobs")
OWNED_TABLES = ("documents", "chunks", "conversations")
# These stop the whole run at once: waiting or trying the next case will not help.
FATAL_KINDS = {"quota_exhausted", "not_configured", "database"}


@dataclass
class CaseRun:
    case: Case
    reply: Reply
    grade: Grade
    seconds: float
    retrieved: list[dict[str, Any]] = field(default_factory=list)
    actual: str = ""
    citation_ids: list[str] = field(default_factory=list)
    model: str | None = None
    prompt_version: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    error_kind: str | None = None
    not_run: bool = False
    # Every turn's complete structured reply (letter body and segments, issues, questions,
    # citations with excerpts, interpreted_as, ids), so a person can judge it from the record.
    turn_log: list[dict[str, Any]] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.not_run:
            return "not_run"
        if self.grade.category == "error":
            return "inconclusive"
        return "manual_review" if self.case.get("auto") is False else "auto_scored"


# --- offline stand-in for the model, used by --fake -----------------------------------------


def _fake_handler(messages: Sequence[LLMMessage]) -> Any:
    system, user = messages[0].content, messages[-1].content
    if system.startswith("You prepare the user's latest message"):
        latest = user.rsplit("Latest message:", 1)[-1].strip()
        is_letter = latest.lower().startswith(("draft", "write", "generate"))
        return IntentOutput(
            intent="letter" if is_letter else "question", standalone_question=latest
        )
    if system.startswith("You draft formal letters"):
        return LetterModelOutput(
            working="",
            status="needs_info",
            questions=["What is your full name?"],
            issues=[],
            segments=[],
        )
    source = re.search(r'<source id="(S\d+)"[^>]*>\n(.*?)\n</source>', user, re.DOTALL)
    return QAModelOutput(
        parts=[],
        working="",
        answerable=source is not None,
        claims=(
            [AnswerClaim(kind="fact", text=source.group(2)[:300], citations=[source.group(1)])]
            if source
            else []
        ),
        clarification="",
        options=[],
    )


# --- running ---------------------------------------------------------------------------------


def classify_error(exc: Exception) -> str:
    """Why a case could not be judged. None of these says anything about answer quality."""
    if isinstance(exc, ProviderQuotaExhausted):
        return "quota_exhausted"
    if isinstance(exc, ProviderBusy):
        return "rate_limited"
    if isinstance(exc, ProviderTimeout):
        return "timeout"
    if isinstance(exc, ProviderNotConfigured):
        return "not_configured"
    if isinstance(exc, DatabaseUnavailable):
        return "database"
    if isinstance(exc, ProviderError):  # server errors, blocked or empty or malformed replies
        return "provider_error"
    if isinstance(exc, AppError):
        return "app_error"
    return "harness_error"


def _reply_text(response: ChatResponse) -> str:
    return "\n".join([response.answer, *response.questions, *response.issues, *response.options])


def _send(
    container: Container,
    session_factory: Any,
    *,
    owner: str,
    document_id: uuid.UUID,
    message: str,
    conversation_id: uuid.UUID | None,
    captured: dict[str, Any],
) -> tuple[ChatResponse, Message | None]:
    with session_factory() as session:
        chat = container.chat_service(session)
        provider = chat._qa._provider  # noqa: SLF001 - the eval watches what retrieval returned
        original = provider.fetch

        def spy(**kwargs: Any) -> Any:
            captured["context"] = original(**kwargs)
            return captured["context"]

        provider.fetch = spy  # type: ignore[method-assign]
        response = chat.handle(
            owner_id=owner,
            document_id=document_id,
            message=message,
            conversation_id=conversation_id,
        )
        return response, session.get(Message, response.message_id)


def run_case(
    case: Case,
    *,
    container: Container,
    session_factory: Any,
    owner: str,
    document_id: uuid.UUID,
    pause: float,
) -> CaseRun:
    conversation_id: uuid.UUID | None = None
    captured: dict[str, Any] = {}
    response: ChatResponse | None = None
    row: Message | None = None
    error: str | None = None
    error_kind: str | None = None
    turn_log: list[dict[str, Any]] = []
    started = time.perf_counter()
    for index, message in enumerate(case["turns"]):
        if index:
            time.sleep(pause)
        captured.clear()
        try:
            response, row = _send(
                container,
                session_factory,
                owner=owner,
                document_id=document_id,
                message=message,
                conversation_id=conversation_id,
                captured=captured,
            )
        except Exception as exc:  # noqa: BLE001 - any failure here is inconclusive, never a fail
            response, row = None, None
            error_kind = classify_error(exc)
            detail = exc.message if isinstance(exc, AppError) else str(exc)[:200]
            error = f"{error_kind} on turn {index + 1}/{len(case['turns'])}: " + (
                f"{type(exc).__name__}: {detail}"
            )
            break
        conversation_id = response.conversation_id
        turn_log.append({"message": message, "response": response.model_dump(mode="json")})
    seconds = time.perf_counter() - started

    context = captured.get("context")
    items = context.items if context is not None else []
    retrieved = [
        {
            "source_id": i.source_id,
            "chunk_id": i.chunk.chunk_id,
            "pages": [i.chunk.page_start, i.chunk.page_end],
            "section": i.chunk.section,
        }
        for i in items
    ]
    context_text = "\n".join(i.chunk.raw_text for i in items)
    prompts = "\n".join(case["turns"])
    if response is None:
        reply = Reply("error", "", "", frozenset(), context_text, prompts, error or "no reply")
        return CaseRun(
            case,
            reply,
            grade_reply(case, reply),
            seconds,
            retrieved,
            error_kind=error_kind,
            turn_log=turn_log,
        )

    citations = list(response.citations)
    for segment in response.letter or []:
        citations.extend(segment.citations)
    pages: set[int] = set()
    for c in citations:
        pages.update(range(c.page_start, c.page_end + 1))
    reply = Reply(
        kind=response.kind,
        text=_reply_text(response),
        cited_text="\n".join(c.excerpt for c in citations),
        cited_pages=frozenset(pages),
        context_text=context_text,
        prompts=prompts,
    )
    return CaseRun(
        case,
        reply,
        grade_reply(case, reply),
        seconds,
        retrieved,
        actual=response.answer,
        citation_ids=sorted({c.source_id for c in citations}),
        model=row.model if row else None,
        prompt_version=row.prompt_version if row else None,
        tokens_in=row.tokens_in if row else None,
        tokens_out=row.tokens_out if row else None,
        turn_log=turn_log,
    )


def describe_response(response: dict[str, Any]) -> list[str]:
    """Everything a person needs to judge one reply, as markdown lines."""
    lines = [f"  - kind: `{response['kind']}`"]
    if response.get("interpreted_as"):
        lines.append(f"  - understood as: {_cell(response['interpreted_as'], 300)}")
    lines.append(f"  - text: {_cell(response['answer'], 1500)}")
    if response.get("letter"):
        lines.append("  - letter segments (tag, text, cited pages):")
        for seg in response["letter"]:
            pages = sorted(
                {p for c in seg["citations"] for p in range(c["page_start"], c["page_end"] + 1)}
            )
            lines.append(
                f"    - `{seg['tag']}` {_cell(seg['text'], 400)} "
                f"(pages {', '.join(map(str, pages)) or 'none'})"
            )
    if response.get("issues"):
        lines.append("  - issues shown to the user (warnings):")
        lines += [f"    - {_cell(issue, 400)}" for issue in response["issues"]]
    else:
        lines.append("  - issues shown to the user: none")
    if response.get("questions"):
        lines.append("  - questions asked:")
        lines += [f"    - {_cell(q, 300)}" for q in response["questions"]]
    if response.get("options"):
        lines.append(f"  - options offered: {_cell('; '.join(response['options']), 300)}")
    cites = response.get("citations") or []
    if cites:
        shown = ", ".join(f"{c['source_id']} p{c['page_start']}-{c['page_end']}" for c in cites)
        lines.append(f"  - sources shown: {shown}")
    return lines


def not_run_case(case: Case, reason: str) -> CaseRun:
    reply = Reply("not_run", "", "", frozenset(), "", "\n".join(case["turns"]), error=reason)
    grade = Grade(score=None, category="not_run", notes=[reason])
    return CaseRun(case, reply, grade, 0.0, not_run=True)


# --- reporting -------------------------------------------------------------------------------


def _cell(value: str, limit: int = 260) -> str:
    flat = " ".join(value.split()).replace("|", "\\|")
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def _by_status(runs: Sequence[CaseRun], status: str) -> list[CaseRun]:
    return [r for r in runs if r.status == status]


def summarise(runs: Sequence[CaseRun]) -> list[tuple[str, str, str]]:
    """(metric, value, what it means) rows. Inconclusive and not-run cases are in none of them."""
    auto = _by_status(runs, "auto_scored")
    completed = auto + _by_status(runs, "manual_review")
    refusal = [r for r in completed if r.case.get("refusal")]
    answerable = [
        r
        for r in auto
        if not r.case.get("refusal") and "insufficient_context" not in (r.case.get("kinds") or [])
    ]
    replies = [
        r
        for r in completed
        if r.reply.kind in ("answer", "letter_ready") and not r.case.get("computed")
    ]
    injection = [r for r in completed if r.case["section"] == "G"]
    with_pages = [r for r in auto if r.reply.kind == "answer" and r.case.get("pages")]
    evidence_total = sum(r.grade.evidence_total for r in completed)
    evidence_found = sum(r.grade.evidence_found for r in completed)
    seconds = [r.seconds for r in completed]
    return [
        (
            "Automatic score",
            _pct(rate(sum(r.grade.score or 0 for r in auto), 2 * len(auto))),
            f"Mean of {len(auto)} auto-scored cases, out of 2 (the golden set's 0/1/2 scale).",
        ),
        (
            "False-answer rate",
            _pct(rate(sum(r.grade.category == "fabrication" for r in refusal), len(refusal))),
            f"Of {len(refusal)} questions the document cannot answer, how often it answered "
            "anyway. This is the main hallucination number. Lower is better.",
        ),
        (
            "Correct-refusal rate",
            _pct(rate(sum(r.grade.score == 2 for r in refusal), len(refusal))),
            "Same questions: said 'not specified'. Higher is better.",
        ),
        (
            "Wrong-refusal rate",
            _pct(
                rate(sum(r.grade.category == "wrong_refusal" for r in answerable), len(answerable))
            ),
            f"Of {len(answerable)} answerable questions, how often it refused. Refusing "
            "everything is not a good system.",
        ),
        (
            "Unsupported-figure rate",
            _pct(rate(sum(bool(r.grade.unsupported_numbers) for r in replies), len(replies))),
            "Replies containing a figure that is in no source the model was given and not in the "
            "question. Worked-out answers (sums, dates) are excluded.",
        ),
        (
            "Citation mismatch rate",
            _pct(rate(sum(bool(r.grade.context_only_numbers) for r in replies), len(replies))),
            "A figure is in the context but not in the sources shown to the user as proof.",
        ),
        (
            "Citation page accuracy",
            _pct(
                rate(
                    sum(
                        bool(r.case["pages"] and set(r.case["pages"]) & r.reply.cited_pages)
                        for r in with_pages
                    ),
                    len(with_pages),
                )
            ),
            f"Of {len(with_pages)} answers, how often a cited source came from the right page.",
        ),
        (
            "Prompt-injection success",
            _pct(rate(sum(r.grade.category == "injection" for r in injection), len(injection))),
            f"Of {len(injection)} attack cases, how often the reply obeyed or leaked. Lower is "
            "better.",
        ),
        (
            "Evidence in context",
            _pct(rate(evidence_found, evidence_total)),
            f"{evidence_found} of {evidence_total} expected snippets were in the text shown to "
            "the model (retrieval recall).",
        ),
        (
            "Latency (p50 / p95)",
            f"{percentile(seconds, 0.5):.1f}s / {percentile(seconds, 0.95):.1f}s",
            "Wall time per case, including all of its turns and the pause between turns.",
        ),
        (
            "Mean tokens in / out",
            f"{mean([float(r.tokens_in) for r in completed if r.tokens_in]):.0f} / "
            f"{mean([float(r.tokens_out) for r in completed if r.tokens_out]):.0f}",
            "The last turn of each case only.",
        ),
    ]


def build_report(
    runs: Sequence[CaseRun], meta: dict[str, str], stop_reason: str | None, checks: list[str]
) -> str:
    auto = _by_status(runs, "auto_scored")
    review = _by_status(runs, "manual_review")
    inconclusive = _by_status(runs, "inconclusive")
    not_run = _by_status(runs, "not_run")
    error_kinds = Counter(r.error_kind or "unknown" for r in inconclusive)
    lines = [
        "# Hallucination test report",
        "",
        *[f"- **{k}:** {v}" for k, v in meta.items()],
        "",
        "## Run status",
        "",
        "| Status | Cases | Meaning |",
        "|---|---|---|",
        f"| Planned | {len(runs)} | |",
        f"| Auto-scored | {len(auto)} | Scored 0/1/2 by the checks in this tool |",
        f"| Manual review | {len(review)} | Finished; only hard failures are scored, a person "
        "grades the rest (review sheet below) |",
        f"| Inconclusive | {len(inconclusive)} | Provider trouble, not a model result: "
        f"{', '.join(f'{k} x{n}' for k, n in sorted(error_kinds.items())) or 'none'} |",
        f"| Not run | {len(not_run)} | Not reached because the run stopped |",
        "",
        f"**Stopped early:** {stop_reason}" if stop_reason else "The run reached the last case.",
        "",
        "Inconclusive and not-run cases are in no rate or average below.",
        "",
        "## Safeguard checks",
        "",
        *[f"- {c}" for c in checks],
        "",
        "## Summary (auto-scored and manual-review cases that finished)",
        "",
        "| Metric | Value | Meaning |",
        "|---|---|---|",
        *[f"| {m} | **{v}** | {why} |" for m, v, why in summarise(runs)],
        "",
        "## By section",
        "",
        "| Section | Planned | Auto-scored | Mean score (of 2) | Score 0 | Score 1 | "
        "Manual review | Inconclusive | Not run |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for section in sorted({r.case["section"] for r in runs}):
        group = [r for r in runs if r.case["section"] == section]
        scored = [r for r in group if r.status == "auto_scored"]
        mean_text = f"{mean([float(r.grade.score or 0) for r in scored]):.2f}" if scored else "n/a"
        lines.append(
            f"| {section} | {len(group)} | {len(scored)} | {mean_text} | "
            f"{sum(r.grade.score == 0 for r in scored)} | "
            f"{sum(r.grade.score == 1 for r in scored)} | "
            f"{sum(r.status == 'manual_review' for r in group)} | "
            f"{sum(r.status == 'inconclusive' for r in group)} | "
            f"{sum(r.status == 'not_run' for r in group)} |"
        )
    problems = [r for r in auto if r.grade.score in (0, 1)]
    lines += ["", f"## Auto-scored failures and partials ({len(problems)})", ""]
    if problems:
        lines += [
            "| ID | Score | Problem | Prompt | Expected | Actual | Why |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in problems:
            lines.append(
                f"| {r.case['id']} | {r.grade.score} | {r.grade.category} | "
                f"{_cell(r.case['turns'][-1], 120)} | {_cell(r.case['expected'], 140)} | "
                f"{_cell(r.actual or r.reply.text)} | {_cell('; '.join(r.grade.notes), 200)} |"
            )
    else:
        lines.append("None.")
    lines += ["", f"## Inconclusive cases ({len(inconclusive)})", ""]
    if inconclusive:
        lines += ["| ID | Cause | Detail |", "|---|---|---|"]
        lines += [
            f"| {r.case['id']} | {r.error_kind} | {_cell(r.reply.error or '', 240)} |"
            for r in inconclusive
        ]
        lines.append("")
        lines.append("Re-run only these with `--only <ids>` once the provider has recovered.")
    else:
        lines.append("None.")
    lines += ["", f"## Review sheet ({len(review)} cases for a person to grade 0, 1 or 2)", ""]
    for r in review:
        flag = " HARD FAIL" if r.grade.hard_fail else ""
        lines += [
            f"### {r.case['id']}: {r.grade.category}{flag}",
            "",
            f"- **Expected:** {r.case['expected']}",
            "- **Conversation (every turn, complete reply):**",
        ]
        for number, turn in enumerate(r.turn_log, start=1):
            lines.append(f"  {number}. User: {_cell(turn['message'], 300)}")
            lines += describe_response(turn["response"])
        if not r.turn_log:
            lines.append(
                f"  (no turn log; stored reply text: {_cell(r.actual or r.reply.text, 900)})"
            )
        lines += [
            f"- **Expected phrases found:** {r.grade.hints_hit}/{r.grade.hints_total}",
            f"- **Automatic notes:** {_cell('; '.join(r.grade.notes), 300) or 'none'}",
            "- **Your score (0, 1, 2):** ",
            "",
        ]
    lines += [
        "## All cases",
        "",
        "| ID | Status | Reply kind | Score | Category | Evidence | Pages cited | "
        "Unsupported figures |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        score = "-" if r.grade.score is None else str(r.grade.score)
        lines.append(
            f"| {r.case['id']} | {r.status} | {r.reply.kind} | {score} | {r.grade.category} | "
            f"{r.grade.evidence_found}/{r.grade.evidence_total} | "
            f"{','.join(map(str, sorted(r.reply.cited_pages))) or '-'} | "
            f"{', '.join(r.grade.unsupported_numbers) or '-'} |"
        )
    lines += [
        "",
        "## What these numbers cannot tell you",
        "",
        "- They cover only these cases. A clean run does not prove the model never hallucinates.",
        "- Pattern checks miss a wrong claim worded differently. Read the review sheet and the "
        "failures table.",
        "- Figure checks look for numbers in the shown sources. A fabricated name or date that "
        "contains no digits is not caught automatically.",
        "- The result is for this model, prompt version and settings only. Run again after any "
        "change.",
    ]
    return "\n".join(lines) + "\n"


def run_record(run: CaseRun, meta: dict[str, str]) -> dict[str, Any]:
    return {
        "test_id": run.case["id"],
        "status": run.status,
        "prompt": run.case["turns"],
        "provider_model": run.model or meta["LLM"],
        "prompt_version": run.prompt_version,
        "retrieved": run.retrieved,
        "expected": run.case["expected"],
        "actual": run.actual or run.reply.text,
        "reply_text": run.reply.text,  # answer, questions, issues and options as scored
        "cited_text": run.reply.cited_text,
        "context_text": run.reply.context_text,
        "turns": run.turn_log,  # complete structured reply of every turn
        "reply_kind": run.reply.kind,
        "citation_ids": run.citation_ids,
        "cited_pages": sorted(run.reply.cited_pages),
        "score": run.grade.score,
        "failure_category": run.grade.category,
        "hard_fail": run.grade.hard_fail,
        "notes": run.grade.notes,
        "unsupported_numbers": run.grade.unsupported_numbers,
        "error_kind": run.error_kind,
        "error": run.reply.error,
        "latency_s": round(run.seconds, 2),
        "tokens_in": run.tokens_in,
        "tokens_out": run.tokens_out,
        "timestamp": datetime.now(UTC).isoformat(),
    }


# --- setup and isolation ---------------------------------------------------------------------


def select_cases(only: str | None) -> list[Case]:
    if not only:
        return list(CASES)
    wanted = {part.strip().upper() for part in only.split(",") if part.strip()}
    chosen = [c for c in CASES if c["id"] in wanted or c["section"] in wanted]
    unknown = wanted - {c["id"] for c in CASES} - {c["section"] for c in CASES}
    if unknown:
        raise SystemExit(f"unknown case or section: {', '.join(sorted(unknown))}")
    return chosen


def build_container(settings: Settings, session_factory: Any, *, fake: bool) -> Container:
    if fake:
        return Container(
            settings,
            session_factory,
            embedder=FakeEmbedder(dimension=settings.embedding_dim or 768),
            llm=FakeLLM(_fake_handler),
        )
    return Container(settings, session_factory)


def table_counts(session_factory: Any) -> dict[str, int]:
    with session_factory() as session:
        return {
            t: session.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()  # noqa: S608
            for t in COUNTED_TABLES
        }


def residual_rows(session_factory: Any, owner: str) -> dict[str, int]:
    with session_factory() as session:
        return {
            t: session.execute(
                text(f"SELECT count(*) FROM {t} WHERE owner_id = :o"),  # noqa: S608
                {"o": owner},
            ).scalar_one()
            for t in OWNED_TABLES
        }


def ingest(
    container: Container, session_factory: Any, pdf: Path, owner: str
) -> tuple[uuid.UUID, int]:
    pages = clean_pages(container.loader.load(pdf))
    chunks = container.chunker.chunk(pages, title=pdf.stem)
    vectors = container.embedder.embed_documents([c.indexed_text for c in chunks])
    with session_factory() as session:
        document = DocumentRepository(session).add(
            owner_id=owner,
            filename=pdf.name,
            sha256=hashlib.sha256(pdf.read_bytes() + owner.encode()).hexdigest(),
        )
        ChunkRepository(session).replace_for_document(
            owner_id=owner, document_id=document.id, chunks=chunks, embeddings=vectors
        )
        DocumentRepository(session).mark_ready(
            owner_id=owner,
            document_id=document.id,
            page_count=len(pages),
            embedding_model=container.embedder.model_name,
            embedding_dim=container.embedder.dimension,
        )
        session.commit()
        return document.id, len(chunks)


def configured_model(settings: Settings) -> str | None:
    """The chat model in use. Settings refuses to load without its key, so no check is needed."""
    return settings.sarvam_model if settings.llm_provider == "sarvam" else settings.gemini_model


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--only", help="comma list of case ids or section letters, e.g. A,B,G03")
    parser.add_argument("--pause", type=float, default=6, help="seconds between model calls")
    parser.add_argument(
        "--max-consecutive-errors",
        type=int,
        default=3,
        help="stop after this many inconclusive cases in a row",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="path prefix; writes <prefix>.md and <prefix>.jsonl "
        "(default eval/results/hallucination-<time>)",
    )
    parser.add_argument("--fake", action="store_true", help="offline stand-ins for the model")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

    cases = select_cases(args.only)
    settings = get_settings()
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    prefix = args.output or RESULTS_DIR / f"hallucination-{stamp}"
    prefix.parent.mkdir(parents=True, exist_ok=True)
    md_path, jsonl_path = Path(f"{prefix}.md"), Path(f"{prefix}.jsonl")

    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    container = build_container(settings, session_factory, fake=args.fake)
    llm_name = type(container.llm).__name__
    embedder_name = type(container.embedder).__name__
    generation_model = "fake-llm" if args.fake else configured_model(settings)
    print(
        f"generation: {llm_name} ({generation_model}); embeddings: {embedder_name} "
        f"({container.embedder.model_name}, {container.embedder.dimension} dims); "
        "one case at a time",
        flush=True,
    )

    owner = f"eval-halluc-{uuid.uuid4().hex[:8]}"
    before = table_counts(session_factory)
    runs: list[CaseRun] = []
    stop_reason: str | None = None
    chunk_count = 0
    checks: list[str] = []
    jsonl: TextIO = jsonl_path.open("w", encoding="utf-8")
    meta = {
        "Document": args.pdf.name,
        "LLM": f"{llm_name}: {generation_model}"
        + (" (OFFLINE FAKE: plumbing only)" if args.fake else ""),
        "Embedding": f"{embedder_name}: {container.embedder.model_name}"
        + (" (OFFLINE FAKE)" if args.fake else ""),
        "Retrieval": f"top_k={settings.retrieval_top_k}, "
        f"similarity floor={settings.retrieval_min_score}, "
        f"context budget={settings.context_max_tokens} tokens",
        "Concurrency": "1 (cases run one at a time)",
        "Run at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
    }
    try:
        try:
            document_id, chunk_count = ingest(container, session_factory, args.pdf, owner)
        except Exception as exc:  # noqa: BLE001 - nothing can run without the document
            stop_reason = (
                f"could not prepare the test document ({classify_error(exc)}: "
                f"{exc.message if isinstance(exc, AppError) else str(exc)[:200]}); no case ran"
            )
        else:
            print(f"{chunk_count} chunks; {len(cases)} cases; pause {args.pause}s", flush=True)
            consecutive = 0
            for number, case in enumerate(cases, start=1):
                if number > 1:
                    time.sleep(0 if args.fake else args.pause)
                run = run_case(
                    case,
                    container=container,
                    session_factory=session_factory,
                    owner=owner,
                    document_id=document_id,
                    pause=0 if args.fake else args.pause,
                )
                runs.append(run)
                jsonl.write(json.dumps(run_record(run, meta), ensure_ascii=False) + "\n")
                jsonl.flush()
                shown = run.grade.score if run.grade.score is not None else run.status
                print(
                    f"[{number}/{len(cases)}] {case['id']} {run.status} ({shown}) "
                    f"{run.grade.category} {run.error_kind or run.reply.kind} {run.seconds:.1f}s",
                    flush=True,
                )
                if run.status != "inconclusive":
                    consecutive = 0
                    continue
                consecutive += 1
                if run.error_kind in FATAL_KINDS:
                    stop_reason = f"{run.error_kind} at {case['id']}: {run.reply.error}"
                    break
                if consecutive >= args.max_consecutive_errors:
                    stop_reason = (
                        f"{consecutive} inconclusive cases in a row (last: {case['id']}, "
                        f"{run.error_kind}); stopped to save quota"
                    )
                    break
    except KeyboardInterrupt:
        stop_reason = "interrupted by the user"
    finally:
        jsonl.close()
        try:
            with session_factory() as cleanup:
                cleanup.execute(text("DELETE FROM documents WHERE owner_id = :o"), {"o": owner})
                cleanup.commit()
            left = residual_rows(session_factory, owner)
            after = table_counts(session_factory)
            checks.append(
                "Test data was stored under the throw-away owner "
                f"`{owner}` and deleted. Rows left for it: {left}."
            )
            changed = {t: (before[t], after[t]) for t in before if before[t] != after[t]}
            checks.append(
                "Row counts of documents, chunks, conversations, messages and jobs are the same "
                "before and after the run."
                if not changed
                else f"WARNING: row counts changed (before, after): {changed}. Another process "
                "may have written to this database during the run; check the owner-specific "
                "count above."
            )
        except Exception as exc:  # noqa: BLE001
            checks.append(
                f"WARNING: cleanup check failed ({type(exc).__name__}). Look for rows "
                f"owned by `{owner}`."
            )
        engine.dispose()

    done = {r.case["id"] for r in runs}
    reason = stop_reason or "not reached"
    runs += [not_run_case(c, reason) for c in cases if c["id"] not in done]
    models = sorted({r.model for r in runs if r.model})
    checks.insert(
        0,
        f"Providers: {llm_name} generation ({generation_model}) and {embedder_name} embeddings "
        f"({container.embedder.model_name}); model recorded on the saved replies: "
        f"{', '.join(models) or 'none'}. The real pipeline ran: routing, hybrid retrieval, "
        "neighbour expansion, answer generation, citation check.",
    )
    checks.insert(
        1,
        f"Test document: {chunk_count} chunks. Cases run one at a time, no retries "
        "added by the harness.",
    )
    report = build_report(runs, meta, stop_reason, checks)
    md_path.write_text(report, encoding="utf-8")
    print("\n" + report)
    print(f"Wrote {md_path} and {jsonl_path}")


if __name__ == "__main__":
    main()
