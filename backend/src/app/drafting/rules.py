"""Rules from the department's rule book that a draft cites. The model points at passages; code
keeps only a rule whose words and figures really are in the passage it names. The officer
confirms every one before the document can be downloaded."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from typing import Any, Literal

from app.drafting.evidence import tidy

MAX_RULES = 4
_MIN_QUOTE_LETTERS = 25
# The rule book is a scan with reading errors, so the quote is compared letter by letter and may
# differ a little: the model tends to correct "Maternlty" while copying it.
_ALIKE = 0.75
_NUMBERS = re.compile(r"\d+")
_REPEALED = " [Repealed]"
_PENSION = re.compile(r"pension|retire|retiral|superannuat|gratuity", re.IGNORECASE)

Origin = Literal["claim", "usual", "edit"]


@dataclass(frozen=True)
class Passage:
    """A piece of the rule book given to the model, under a short id."""

    id: str
    book: str
    law: str
    page: int
    text: str


@dataclass(frozen=True)
class RuleProposal:
    source: str
    provision: str
    states: str
    quote: str


@dataclass(frozen=True)
class Rule:
    book: str
    law: str
    provision: str  # "Rule 5(1)"; empty when the passage does not show its number
    states: str  # completes "Rule 5(1) of the ... Rules, 1981 provides that ___"
    page: int
    excerpt: str
    # "claim": found for this claim; "usual": a law the department's standard wording names;
    # "edit": the officer's own new wording states it.
    origin: Origin = "claim"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Rule":
        return cls(**{name: data[name] for name in cls.__dataclass_fields__ if name in data})

    @property
    def law_name(self) -> str:
        """As it reads in a sentence."""
        name = self.law.removesuffix(_REPEALED)
        return f"{name} (since repealed)" if name != self.law else name

    def sentence(self) -> str:
        subject = f"{self.provision} of the {self.law_name}" if self.provision else self.law_name
        article = "" if self.provision else "The "
        return f"{article}{subject} provides that {self.states}."


def about_pension(claim: str, rules: Sequence[Rule]) -> bool:
    """The department's standard wording on rules is about retirement benefits only."""
    return bool(_PENSION.search(claim)) or any("Retirement Benefit" in r.law for r in rules)


def _letters(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalpha())


def _quoted_from(quote: str, text: str) -> bool:
    wanted, source = _letters(quote), _letters(text)
    if len(wanted) < _MIN_QUOTE_LETTERS:
        return False
    blocks = SequenceMatcher(None, source, wanted, autojunk=False).get_matching_blocks()
    # Short matches are chance: any long passage holds every pair of letters.
    return sum(b.size for b in blocks if b.size >= 4) >= _ALIKE * len(wanted)


def _numbers(text: str) -> set[str]:
    return set(_NUMBERS.findall(text))


def accept_rules(proposals: Sequence[RuleProposal], passages: Sequence[Passage]) -> list[Rule]:
    by_id = {p.id: p for p in passages}
    accepted: list[Rule] = []
    for proposal in proposals:
        passage = by_id.get(proposal.source)
        states = tidy(proposal.states).rstrip(". ")
        states = re.sub(r"^(?:provides )?that ", "", states, flags=re.IGNORECASE)
        if passage is None or not states or not _quoted_from(proposal.quote, passage.text):
            continue
        if not _numbers(states) <= _numbers(passage.text):
            continue  # a figure the passage does not show
        provision = tidy(proposal.provision)
        if not _numbers(provision) or not _numbers(provision) <= _numbers(passage.text):
            provision = ""
        rule = Rule(
            book=passage.book,
            law=passage.law,
            provision=provision,
            states=states,
            page=passage.page,
            excerpt=passage.text,
        )
        if (rule.law, rule.provision, rule.page) not in [
            (r.law, r.provision, r.page) for r in accepted
        ]:
            accepted.append(rule)
    return accepted[:MAX_RULES]
