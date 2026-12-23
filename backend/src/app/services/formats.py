"""Works out which of the department's formats an officer is asking for, from their request and the
uploaded court paper, so that nobody has to choose one from a list.

The model proposes a format with the words that show it. The proposal counts only if those words
really are in the request or the paper and fit the format; otherwise the officer is asked one
short question. A wrong format would have them swear to something untrue."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.core.timing import StageTimer
from app.drafting.evidence import PageText, find_quote, tidy
from app.drafting.templates import TEMPLATES
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    APPEAL_QUESTION,
    FORMAT_PICK_PROMPT_VERSION,
    FORMAT_QUESTION,
    ORDINARY_LETTER_OPTION,
    FormatPick,
    build_format_pick_messages,
)
from app.services.turn import GenerationRecord, generation_record

Outcome = Literal["draft", "ask", "letter", "other"]

# The start of the paper is enough to tell what it is; a contempt petition can run to many pages.
MAX_SOURCE_CHARS = 30_000
FIRST_PAGES = 3  # these show whether a paper is from a court
_MAX_BECAUSE = 200

# What the officer can answer with, in the order offered.
APPEAL_OPTIONS = {
    "The writ appeal is still pending": "show_cause_wa_pending",
    "The writ appeal is pending, because the order goes against the Rules": (
        "show_cause_wa_pending_rules"
    ),
    "The order was set aside and the writ petition is pending again": "show_cause_order_set_aside",
}
FORMAT_OPTIONS = {
    "Show cause affidavit: writ appeal still pending": "show_cause_wa_pending",
    "Show cause affidavit: appeal pending, order goes against the Rules": (
        "show_cause_wa_pending_rules"
    ),
    "Show cause affidavit: order already set aside": "show_cause_order_set_aside",
    "Speaking order on the petitioner\u2019s claim": "speaking_order",
    ORDINARY_LETTER_OPTION: None,
}
_QUESTIONS: dict[str, dict[str, str | None]] = {
    FORMAT_QUESTION: FORMAT_OPTIONS,
    APPEAL_QUESTION: dict(APPEAL_OPTIONS),
}

_APPEAL = r"appeal|\bw\.?\s*a\b|division bench"
# What the evidence must mention for a format to be taken without asking.
_FITS = {
    "show_cause_wa_pending": re.compile(_APPEAL, re.IGNORECASE),
    "show_cause_wa_pending_rules": re.compile(r"\brules?\b|\bact\b", re.IGNORECASE),
    "show_cause_order_set_aside": re.compile(
        r"set(?:ting)?[\s-]+aside|remand|restor|sent back|quash", re.IGNORECASE
    ),
    "speaking_order": re.compile(
        r"order|decision|decide|compl(?:y|iance)|dispos|consider", re.IGNORECASE
    ),
}
_COURT = re.compile(r"high\s+court", re.IGNORECASE)
_CASE_NUMBER = re.compile(
    r"\bW\.?\s*P\.?\s*\(?\s*C\s*\)?|\bCONTC\b|\bcontempt\b|\bwrit\s+(?:petition|appeal)\b",
    re.IGNORECASE,
)
# A request that names one of these documents, even if it was not recognised as a letter.
_NAMES_A_FORMAT = re.compile(
    r"\b(?:write|draft|make|prepare|create|generate|give|need|want|file)\b.{0,80}"
    r"\b(?:affidavit|show[\s-]*cause|speaking\s+order)\b",
    re.IGNORECASE | re.DOTALL,
)
# Words that make a letter one about a court case, when no court paper is open.
_ABOUT_A_CASE = re.compile(
    r"\b(?:court|contempt|writ|affidavit|show[\s-]*cause|speaking\s+order|appeal)\b"
    r"|\bW\.?\s*[AP]\b|\bCONTC\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FormatChoice:
    outcome: Outcome
    template: str | None = None
    because: str | None = None  # the words that settled it
    said_by_officer: bool = False  # they are the officer's words, not the order's
    question: str | None = None
    generation: GenerationRecord | None = None

    @property
    def options(self) -> list[str]:
        return list(_QUESTIONS[self.question]) if self.question else []


def looks_like_court_paper(pages: Sequence[PageText]) -> bool:
    """A paper from a High Court case. Checked first, so that a letter from any other PDF never
    costs an extra model call."""
    start = "\n".join(p.text for p in pages[:FIRST_PAGES])
    return bool(_COURT.search(start) and _CASE_NUMBER.search(start))


def names_a_format(message: str) -> bool:
    return bool(_NAMES_A_FORMAT.search(message))


def about_a_case(message: str) -> bool:
    return bool(_ABOUT_A_CASE.search(message))


def chosen_option(question: str, reply: str) -> FormatChoice | None:
    """The format an officer picked by clicking an option; None if they typed something else."""
    options = _QUESTIONS[question]
    if reply not in options:
        return None
    template = options[reply]
    return FormatChoice("draft", template) if template else FormatChoice("letter")


class FormatPicker:
    def __init__(self, *, llm: LLMClient) -> None:
        self._llm = llm

    def pick(self, request: Sequence[str], pages: Sequence[PageText]) -> FormatChoice:
        """`request` is what the officer wrote, oldest first."""
        read: list[PageText] = []
        used = 0
        for page in pages:
            if read and used + len(page.text) > MAX_SOURCE_CHARS:
                break
            read.append(page)
            used += len(page.text)
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_format_pick_messages(request, [(p.number, p.text) for p in read])
        ]
        timer = StageTimer()
        with timer.stage("llm"):
            response = self._llm.generate_structured(
                messages=messages, schema=FormatPick, temperature=0.0
            )
        record = generation_record(
            kind="format_pick",
            prompt_version=FORMAT_PICK_PROMPT_VERSION,
            messages=messages,
            schema=FormatPick,
            response=response,
            temperature=0.0,
            latency_ms=timer.timings_ms.get("llm"),
        )
        return self._accept(response.parsed, request, read, record)

    @staticmethod
    def _accept(
        pick: FormatPick,
        request: Sequence[str],
        pages: Sequence[PageText],
        record: GenerationRecord,
    ) -> FormatChoice:
        if pick.format == "not_a_request":
            return FormatChoice("other", generation=record)
        if pick.format == "ordinary_letter":
            return FormatChoice("letter", generation=record)
        if pick.format in TEMPLATES:
            quote = tidy(pick.evidence)
            asked = find_quote(quote, [PageText(1, text) for text in request], None) is not None
            in_paper = (
                pick.format != "speaking_order" and find_quote(quote, pages, None) is not None
            )
            if (asked or in_paper) and _FITS[pick.format].search(quote):
                return FormatChoice(
                    "draft",
                    pick.format,
                    because=quote[:_MAX_BECAUSE],
                    said_by_officer=asked,
                    generation=record,
                )
        affidavit = pick.format.startswith(("show_cause", "affidavit"))
        return FormatChoice(
            "ask", question=APPEAL_QUESTION if affidavit else FORMAT_QUESTION, generation=record
        )
