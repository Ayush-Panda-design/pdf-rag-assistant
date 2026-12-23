"""An officer's chat message about a draft, applied to it: what the model is shown of the draft,
and which of the changes it understood may be made."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from app.drafting.document import CourtDocument, Part, line_of
from app.drafting.edits import Change, change_lines, change_paragraphs, new_wording_check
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
        line = line_of(part.key)
        if part.fixed or (line and not facts.value(line[0])):
            continue
        parts[f"P{i}"] = part
        if line:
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
            _field_line(spec, facts.value(name))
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


def _field_line(spec: FieldSpec, value: str | None) -> str:
    kind = f"choice: {' | '.join(spec.options)}" if spec.kind == "choice" else spec.kind
    line = f"{spec.name} ({kind}): {spec.group}, {spec.label}"
    return f"{line}. Present value: {tidy(value)[:200]}" if value else line


def without_repeats(changes: Sequence[Change], values: Sequence[str]) -> list[Change]:
    """The model sometimes adds as a paragraph what it also gave as a fact: the format already
    writes that fact in its own place."""
    given = [set(re.findall(r"\w+", value.lower())) for value in values if len(value) > 20]

    def repeats(change: Change) -> bool:
        words = set(re.findall(r"\w+", change.text.lower()))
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
            updates[name] = FieldState("\n".join(lines) or None, "check")
            done += did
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
    changed = replace(facts, edits=edits, rules=[*facts.rules, *rules]).with_fields(updates)
    return changed, done, unclear
