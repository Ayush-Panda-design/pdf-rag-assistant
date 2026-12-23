"""Rules from the department's rule book that a draft cites. The model points at passages; code
keeps only a rule whose words and figures really are in the passage it names. A rule that may not
fit the case is a doubt: it stays out of the document until the officer has read its page and
answered. The officer confirms every rule before the document can be downloaded."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from difflib import SequenceMatcher
from typing import Any, Literal

from app.drafting.evidence import tidy

MAX_RULES = 4
MAX_DOUBTS = 3
_MAX_QUESTION = 300
_MIN_QUOTE_LETTERS = 25
# The rule book is a scan with reading errors, so the quote is compared letter by letter and may
# differ a little: the model tends to correct "Maternlty" while copying it.
_ALIKE = 0.75
_NUMBERS = re.compile(r"\d+")
_REPEALED = " [Repealed]"
_WAS_IN_FORCE = "This law has since been repealed. Was it in force for the period of this case?"
_PENSION = re.compile(r"pension|retire|retiral|superannuat|gratuity", re.IGNORECASE)

# A number the scan or the model left without the word before it: "5(1)", "24-B (2)".
_BARE_NUMBER = re.compile(r"^\d+(?:\s*-?\s*[A-Z])?(?:\s*\(\w{1,4}\))*$")
_PROVIDES = re.compile(r"^(?:the \w+ )?(?:provides )?that ", re.IGNORECASE)
_KINDS = (("Act", "Section"), ("Regulations", "Regulation"), ("Order", "Paragraph"))
_PLURAL = re.compile(r"\b(?:Rules|Orders|Regulations|Statutes|Guidelines|Circulars)\b")

# "Higher Secondary" schools are junior colleges, so they are on neither side.
_SCHOOL = re.compile(
    r"(?<!higher secondary )\bschools?\b|\bprimary\b|\belementary\b|\bhead ?(?:master|mistress)",
    re.IGNORECASE,
)
_COLLEGE = re.compile(
    r"\bcolleges?\b|\buniversit(?:y|ies)\b|\blecturers?\b|\bprofessors?\b|\bhigher secondary\b",
    re.IGNORECASE,
)

Origin = Literal["claim", "usual", "edit", "doubt"]


@dataclass(frozen=True)
class Passage:
    """A piece of the rule book given to the model, under a short id."""

    id: str
    book: str
    law: str
    page: int
    text: str
    position: int | None = None  # where it stands in the book, to find what follows it


@dataclass(frozen=True)
class RuleProposal:
    source: str
    provision: str
    states: str
    quote: str
    question: str = ""  # what the officer must settle before the rule can be used


@dataclass(frozen=True)
class Rule:
    book: str
    law: str
    provision: str  # "Rule 5(1)"; empty when the passage does not show its number
    states: str  # completes "Rule 5(1) of the ... Rules, 1981 provides that ___"
    page: int
    excerpt: str
    # "claim": found for this claim; "usual": a law the department's standard wording names;
    # "edit": the officer's own new wording states it; "doubt": it may not fit, see `question`.
    origin: Origin = "claim"
    question: str = ""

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

    @property
    def key(self) -> str:
        """Names the rule to the officer and in their answer."""
        return f"{self.provision or self.law}, page {self.page}"

    def sentence(self) -> str:
        if self.provision:
            return f"{self.provision} of the {self.law_name} provides that {self.states}."
        # "Orders under the ... Rules": what the title begins with decides.
        many = _PLURAL.search(self.law.split(" under ")[0])
        return f"The {self.law_name} {'provide' if many else 'provides'} that {self.states}."


def for_another_kind(law: str, case: str) -> bool:
    """True when the law's title is about schools only and the case about a college only, or the
    other way round. When either names both or neither, the model and the officer decide."""
    law_side = bool(_SCHOOL.search(law)), bool(_COLLEGE.search(law))
    case_side = bool(_SCHOOL.search(case)), bool(_COLLEGE.search(case))
    return any(law_side) and any(case_side) and law_side == case_side[::-1] != case_side


def about_pension(claim: str, rules: Sequence[Rule]) -> bool:
    """The department's standard wording on rules is about retirement benefits only."""
    return bool(_PENSION.search(claim)) or any(
        "Retirement Benefit" in r.law for r in rules if r.origin != "doubt"
    )


def doubts(rules: Sequence[Rule]) -> list[Rule]:
    return [r for r in rules if r.origin == "doubt"]


def settle(rules: Sequence[Rule], answers: Mapping[str, bool]) -> list[Rule]:
    """`answers` says, for a rule's key, whether the officer wants it used. The answer holds for
    every rule that raised the same question: it is not asked twice."""
    answered = {r.question: answers[r.key] for r in doubts(rules) if r.key in answers}
    settled: list[Rule] = []
    for rule in rules:
        use = answers.get(rule.key, answered.get(rule.question)) if rule.origin == "doubt" else None
        if use is None:
            settled.append(rule)
        elif use:
            settled.append(replace(rule, origin="claim", question=""))
    return settled


def _letters(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalpha())


def _quoted_from(quote: str, text: str) -> bool:
    wanted, source = _letters(quote), _letters(text)
    if len(wanted) < _MIN_QUOTE_LETTERS:
        return False
    matcher = SequenceMatcher(None, source, wanted, autojunk=False)
    # Short matches are chance: any long passage holds every pair of letters.
    if sum(b.size for b in matcher.get_matching_blocks() if b.size >= 4) >= _ALIKE * len(wanted):
        return True
    # A badly scanned line is broken into short pieces ("Pensl,?n sanctl~mng Aut.honty"), so the
    # stretch of the passage around the longest match is compared as a whole.
    longest = matcher.find_longest_match()
    start = max(0, longest.a - longest.b)
    stretch = source[start : start + len(wanted)]
    return SequenceMatcher(None, stretch, wanted, autojunk=False).ratio() >= _ALIKE


def _numbers(text: str) -> set[str]:
    return set(_NUMBERS.findall(text))


def _with_next(passage: Passage, passages: Sequence[Passage]) -> str:
    """A provision can run on into the next passage of the same law."""
    if passage.position is None:
        return passage.text
    near = {
        p.position: p.text
        for p in passages
        if p.position is not None and p.law == passage.law and p.book == passage.book
    }
    here = passage.position
    return " ".join(near[i] for i in (here - 1, here, here + 1) if i in near)


def _provision(raw: str, law: str, text: str) -> str:
    provision = re.sub(r"^(\d+(?:-[A-Z])?)\s*[.,]\s*", r"\1", tidy(raw))  # "4.(1)" is 4(1)
    if not _numbers(provision) or not _numbers(provision) <= _numbers(text):
        return ""
    if not _BARE_NUMBER.match(provision):
        return provision
    name = law.removesuffix(_REPEALED)
    kind = next((word for title, word in _KINDS if re.search(rf"\b{title}\b", name)), "Rule")
    return f"{kind} {provision}"


def accept_rules(
    proposals: Sequence[RuleProposal],
    passages: Sequence[Passage],
    *,
    most: int | None = MAX_RULES,
) -> list[Rule]:
    """At most `most` rules that fit, then those in doubt."""
    by_id = {p.id: p for p in passages}
    accepted: list[Rule] = []
    for proposal in proposals:
        passage = by_id.get(proposal.source)
        states = tidy(proposal.states).rstrip(". ")
        states = _PROVIDES.sub("", states)
        if passage is None or not states:
            continue
        text = _with_next(passage, passages)
        if not _quoted_from(proposal.quote, text):
            continue
        if not _numbers(states) <= _numbers(text):
            continue  # a figure the passage does not show
        question = tidy(proposal.question)[:_MAX_QUESTION]
        if not question and passage.law.endswith(_REPEALED):
            question = _WAS_IN_FORCE
        rule = Rule(
            book=passage.book,
            law=passage.law,
            provision=_provision(proposal.provision, passage.law, text),
            states=states,
            page=passage.page,
            excerpt=passage.text,
            origin="doubt" if question else "claim",
            question=question,
        )
        if (rule.law, rule.provision, rule.page) not in [
            (r.law, r.provision, r.page) for r in accepted
        ]:
            accepted.append(rule)
    sure = [r for r in accepted if r.origin == "claim"]
    return [*sure[:most], *doubts(accepted)[:MAX_DOUBTS]]
