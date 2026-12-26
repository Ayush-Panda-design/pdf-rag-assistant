"""An officer's chat message about a draft, applied to it: what the model is shown of the draft,
and which of the changes it understood may be made."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from app.drafting.document import CourtDocument, Part, line_of
from app.drafting.edits import (
    MAX_EDITS,
    Change,
    change_lines,
    change_paragraphs,
    new_wording_check,
    undo,
)
from app.drafting.evidence import tidy
from app.drafting.fields import Facts, FieldSpec, FieldState
from app.drafting.rules import Passage, Rule


@dataclass(frozen=True)
class Shown:
    """The draft as the model sees it, and what each id stands for."""

    fields: list[str]
    paragraphs: list[str]
    parts: Mapping[str, Part]
    lines: Mapping[str, tuple[str, int]]  # paragraphs that are a line of a field
    removed: Mapping[str, str]


def editable(part: Part, facts: Facts) -> bool:
    """Not a signature line, nor the place kept for a field that is still empty."""
    line = line_of(part.key)
    return not part.fixed and (line is None or bool(facts.value(line[0])))


def show(document: CourtDocument, facts: Facts, module: Any) -> Shown:
    """Fields written one paragraph per line are shown as paragraphs, to be changed singly."""
    by_line = set(module.PROPOSED)
    parts: dict[str, Part] = {}
    lines: dict[str, tuple[str, int]] = {}
    texts: list[str] = []
    number = 0
    rules = _RuleMarks(facts.rules)
    for i, part in enumerate(document.parts, start=1):
        number += part.numbered
        if not editable(part, facts):
            continue
        parts[f"P{i}"] = part
        if line := line_of(part.key):
            lines[f"P{i}"] = line
            by_line.add(line[0])
        where = f"paragraph {number}" if part.numbered else "not numbered"
        texts.append(f"P{i} ({where}{rules.mark(part.text)}): {part.text}")
    drawn = {field for field, _ in lines.values()}
    for name in sorted(by_line - drawn):  # its lines stand inside another paragraph
        label = f"\u201c{module.SPECS[name].label}\u201d"
        for i, text in enumerate((facts.value(name) or "").splitlines() or [""]):
            lines[f"L{len(lines) + 1}"] = (name, i)
            what = (
                f"line of {label}{rules.mark(text)}"
                if text
                else f"{label} is still empty: add its lines here"
            )
            texts.append(f"L{len(lines)} ({what}): {text}")
    removed = {
        f"X{i}": e.key
        for i, e in enumerate(facts.edits, start=1)
        if e.action in ("remove", "replace")
    }
    texts += [
        f"X{i} ({'removed' if e.action == 'remove' else 'reworded'}; its first wording): {e.was}"
        for i, e in enumerate(facts.edits, start=1)
        if f"X{i}" in removed
    ]
    return Shown(
        fields=[
            field_line(spec, facts.value(name))
            for name, spec in module.SPECS.items()
            if name not in by_line
        ],
        paragraphs=texts,
        parts=parts,
        lines=lines,
        removed=removed,
    )


class _RuleMarks:
    """Numbers the paragraphs that state a rule of the manual, as an officer counts them: "leave
    out the first rule"."""

    def __init__(self, rules: Sequence[Rule]) -> None:
        self._states = [tidy(r.states) for r in rules if r.states]
        self._count = 0

    def mark(self, text: str) -> str:
        if not any(states in tidy(text) for states in self._states):
            return ""
        self._count += 1
        return f"; states rule {self._count}"


def field_line(spec: FieldSpec, value: str | None) -> str:
    kind = f"choice: {' | '.join(spec.options)}" if spec.kind == "choice" else spec.kind
    line = f"{spec.name} ({kind}): {spec.group}, {spec.label}"
    return f"{line}. Present value: {tidy(value)[:200]}" if value else line


def without_repeats(changes: Sequence[Change], values: Sequence[str]) -> list[Change]:
    """The model sometimes adds as a paragraph what it also gave as a fact: the format already
    writes that fact in its own place."""
    given = [_words(value) for value in values if len(value) > 20]

    def repeats(change: Change) -> bool:
        words = _words(change.text)
        return any(len(words & value) >= 0.8 * min(len(words), len(value)) for value in given)

    return [c for c in changes if not (c.action == "add" and c.text and repeats(c))]


def apply_changes(
    facts: Facts,
    shown: Shown,
    changes: Sequence[Change],
    *,
    message: str,
    document: CourtDocument,
    order: str,
    passages: Sequence[Passage],
) -> tuple[Facts, list[str], list[str]]:
    """The facts with the changes made, and what was done in words for the officer. `order` is
    the court paper's text, whose facts new wording may use. Last, the rules (law and page) whose
    wording was refused because it had a figure the page does not clearly show."""
    allowed = new_wording_check(
        f"{message}\n{order}", document.plain_text(), {p.id: p.text for p in passages}
    )
    by_id = {p.id: p for p in passages}
    unclear = [
        f"{by_id[c.source].law}, page {by_id[c.source].page}"
        for c in changes
        if c.source in by_id and c.text and not allowed(c)
    ]
    changed, done = _carry_out(facts, shown, changes, allowed)
    if not done:
        return facts, [], unclear
    used = {c.source for c in changes if c.source and allowed(c)}
    known = {(r.law, r.page) for r in facts.rules}
    # The officer compares a rule in new wording with its page, like the rules found at first.
    rules = [
        Rule(
            book=p.book,
            law=p.law,
            provision="",
            states="",
            page=p.page,
            excerpt=p.text,
            origin="edit",
        )
        for p in passages
        if p.id in used and (p.law, p.page) not in known
    ]
    return replace(changed, rules=[*facts.rules, *rules]), done, unclear


def _carry_out(
    facts: Facts,
    shown: Shown,
    changes: Sequence[Change],
    allowed: Callable[[Change], bool],
    *,
    typed: bool = False,
) -> tuple[Facts, list[str]]:
    """Make the changes where each paragraph is kept: in a field, one per line, or beside the
    format. A line the officer `typed` settles only itself: while the field's other lines are
    still to be checked, the whole field is."""
    in_fields: dict[str, list[tuple[int, Change]]] = {}
    in_paragraphs: list[Change] = []
    for change in changes:
        line = shown.lines.get(change.target)
        if line and change.action in ("remove", "replace", "add"):
            in_fields.setdefault(line[0], []).append((line[1], change))
        else:
            in_paragraphs.append(change)

    edits, done = change_paragraphs(facts.edits, in_paragraphs, shown.parts, shown.removed, allowed)
    updates: dict[str, FieldState] = {}
    for name, own in in_fields.items():
        lines, did = change_lines((facts.value(name) or "").splitlines(), own, allowed)
        if did:
            old = facts.fields.get(name)
            settled = typed and (old is None or old.status != "check")
            updates[name] = FieldState("\n".join(lines) or None, "entered" if settled else "check")
            done += did
    return replace(facts, edits=edits).with_fields(updates), done


def add_points(
    facts: Facts,
    document: CourtDocument,
    points: Sequence[str],
    module: Any,
    *,
    request: str,
    given: Sequence[str],
) -> Facts:
    """The facts with the reasons and points from the officer's `request` as paragraphs of their
    own, where the format has a place for them (`OWN_POINTS`: a field with one paragraph per line,
    or a paragraph). The model put them into words, so the officer confirms them; a point with a
    figure that nobody wrote is left out, and so is one that only repeats what was `given` or, in an
    affidavit, what one of its sentences already says. A reason for a decision is not compared with
    the draft: one too many is better than one lost."""
    known = [_words(value) for value in given]
    place = module.OWN_POINTS
    said = [] if place in module.SPECS else [s for p in document.parts for s in _sentences(p.text)]

    def repeats(text: str) -> bool:
        words = _words(text)
        return any(words <= sentence for sentence in said) or any(
            len(words & value) >= 0.8 * max(len(words), len(value)) for value in known
        )

    lines: dict[str, tuple[str, int]] = {}
    parts = {p.key: p for p in document.parts if p.key == place}
    if place in module.SPECS:
        lines = {place: (place, max(len((facts.value(place) or "").splitlines()) - 1, 0))}
    shown = Shown(fields=[], paragraphs=[], parts=parts, lines=lines, removed={})
    changes = [Change("add", place, text) for text in points if not repeats(text)]
    allowed = new_wording_check(request, document.plain_text(), {})
    return _carry_out(facts, shown, changes, allowed)[0]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def _sentences(text: str) -> list[set[str]]:
    """The words of each sentence. Whole paragraphs would not do: a long one holds enough small
    words, "not" among them, to cover a sentence that says the opposite."""
    text = text.replace("W.P.(C)", "writ petition").replace("W.A.", "writ appeal")
    return [_words(sentence) for sentence in re.split(r"(?<=[.?!])\s+(?=[A-Z])", text)]


def keep_own_lines(
    present: Mapping[str, str | None], was: Mapping[str, str], now: Mapping[str, str]
) -> dict[str, str]:
    """New proposals for the fields with one paragraph per line, with the lines that the officer's
    own words had added to the old ones."""
    kept: dict[str, str] = {}
    for name, value in now.items():
        proposed = [*(was.get(name) or "").splitlines(), *value.splitlines()]
        own = [line for line in (present.get(name) or "").splitlines() if line not in proposed]
        kept[name] = "\n".join([value, *own])
    return kept


@dataclass(frozen=True)
class TypedChange:
    """A paragraph the officer reworded, removed or added on the page, in their own words."""

    action: Literal["replace", "remove", "add"]
    key: str  # the paragraph; for add, the one the new one follows
    text: str = ""


def apply_typed(
    facts: Facts, document: CourtDocument, typed: Sequence[TypedChange], module: Any
) -> Facts:
    """The facts with what the officer typed on the page. There is nothing to understand or to
    check against a source, so it needs no confirming. Each line typed is a paragraph.

    Raises ValueError for a paragraph that is not there, for empty wording, and for wording that
    still has a gap of the draft in it: a filled-in value would never reach it."""
    parts = {p.key: p for p in document.parts if editable(p, facts)}
    lines = {key: line for key in parts if (line := line_of(key))}
    gaps = [f"[{spec.label}]" for spec in module.SPECS.values()]
    changes: list[Change] = []
    for change in typed:
        texts = [tidy(line) for line in change.text.splitlines() if line.strip()]
        if change.key not in parts:
            raise ValueError("This paragraph is no longer in the draft.")
        if change.action == "remove":
            changes.append(Change("remove", change.key))
            continue
        if not texts:
            raise ValueError("Type some text, or remove the paragraph.")
        if gap := next((gap for gap in gaps for text in texts if gap in text), None):
            raise ValueError(f"Fill in {gap} first: write it here, or in the details of the case.")
        first = "replace" if change.action == "replace" else "add"
        changes.append(Change(first, change.key, texts[0]))
        changes += [Change("add", change.key, text) for text in texts[1:]]

    shown = Shown(fields=[], paragraphs=[], parts=parts, lines=lines, removed={})
    before = {e.key: (e.action, e.text) for e in facts.edits}
    changed, done = _carry_out(facts, shown, changes, lambda _change: True, typed=True)
    if len(facts.edits) + len(changes) > MAX_EDITS and not done:
        raise ValueError("Too many paragraphs of this draft were changed. Undo some first.")
    edits = [
        e if before.get(e.key) == (e.action, e.text) else replace(e, status="entered")
        for e in changed.edits
    ]
    # The format's own words typed back are no change any more.
    same = [e.key for e in edits if e.action == "replace" and e.text == tidy(e.was)]
    return replace(changed, edits=undo(edits, same))
