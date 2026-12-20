"""Validation of a model's clarifying question. Pure: the model asks, our code decides if it counts.

A clarification is accepted only when the model really chose to ask (not answerable) and gave a
short question with a small set of distinct, short options. Anything else is treated as "no
clarification", so a malformed ask degrades to a normal refusal instead of confusing the user.
"""

from collections.abc import Sequence
from dataclasses import dataclass

MAX_QUESTION_CHARS = 200
MAX_OPTION_CHARS = 80
MIN_OPTIONS = 2
MAX_OPTIONS = 6  # a longer list is cut, not rejected: the user can always type another answer


@dataclass(frozen=True)
class Clarification:
    question: str
    options: list[str]


def check_clarification(
    *, answerable: bool, question: str, options: Sequence[str]
) -> Clarification | None:
    if answerable:
        return None
    question = question.strip()
    if not question or len(question) > MAX_QUESTION_CHARS:
        return None
    cleaned: list[str] = []
    for option in options:
        option = " ".join(option.split())
        if (
            option
            and len(option) <= MAX_OPTION_CHARS
            and option.casefold() not in {c.casefold() for c in cleaned}
        ):
            cleaned.append(option)
    if len(cleaned) < MIN_OPTIONS:
        return None
    return Clarification(question=question, options=cleaned[:MAX_OPTIONS])
