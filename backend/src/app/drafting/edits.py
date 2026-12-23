"""An officer's own changes to a format: paragraphs they removed, reworded or added.

The format stays the starting point and the changes are kept beside it, so that every other
paragraph is exactly the department's, each change can be undone, and each one is confirmed before
the document can be downloaded."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any, Literal

from app.drafting.document import Paragraph, Part, Run, para
from app.drafting.evidence import tidy

Action = Literal["remove", "replace", "add"]
MAX_EDITS = 40
MAX_TEXT = 3000
_START = ""  # an added paragraph with this anchor comes first
_NUMBERS = re.compile(r"\d+")
_GAP = re.compile(r"\[[^\]]+\]")  # "[W.A. number]": a value the draft still lacks


@dataclass(frozen=True)
class Edit:
    key: str  # the paragraph removed or reworded; for an added one, its own
    action: Action
    text: str = ""
    heading: str = ""
    after: str = _START  # where an added paragraph goes
    was: str = ""  # the format's wording, to show what changed
    status: Literal["check", "entered"] = "check"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Edit":
        return cls(**{name: data[name] for name in cls.__dataclass_fields__ if name in data})


@dataclass(frozen=True)
class Change:
    """What the model understood the officer to want; `target` is an id it was shown."""

    action: str
    target: str
    text: str = ""
    heading: str = ""
    source: str = ""  # the rule book passage the new wording states a rule from


def arrange(parts: Sequence[Part], edits: Sequence[Edit]) -> list[Part]:
    """The format's paragraphs with the officer's changes made."""
    out = list(parts)
    for edit in edits:
        keys = [p.key for p in out]
        if edit.action == "replace" and edit.key in keys:
            i = keys.index(edit.key)
            blocks = list(out[i].blocks)
            blocks[out[i].main] = replace(blocks[out[i].main], runs=(Run(edit.text),))
            out[i] = replace(out[i], blocks=tuple(blocks), heading=edit.heading)
        elif edit.action == "add":
            if edit.after == _START or not out:
                at, like = 0, next((p for p in out if not p.fixed), None)
            else:
                # The anchor is gone when the format was changed: end the numbered part.
                numbered = [i for i, p in enumerate(out) if p.numbered]
                i = keys.index(edit.after) if edit.after in keys else (numbered or [-1])[-1]
                at, like = i + 1, out[i]
            out.insert(at, _added(edit, like))
    removed = {e.key for e in edits if e.action == "remove"}
    return [_named(p) for p in out if p.key not in removed]


def _named(part: Part) -> Part:
    """Its main paragraph carries the part's key, so that the page can tell which one it is."""
    blocks = list(part.blocks)
    blocks[part.main] = replace(blocks[part.main], key=part.key)
    return replace(part, blocks=tuple(blocks))


def _added(edit: Edit, like: Part | None) -> Part:
    numbered = like is None or like.numbered
    return Part(
        key=edit.key,
        blocks=(para(edit.text, indent_first=not numbered),),
        numbered=numbered,
        # An affidavit must say what each paragraph rests on; the officer is told it says this.
        basis="records" if like is not None and like.basis else None,
        heading=edit.heading,
    )


def heading_of(part: Part) -> list[Paragraph]:
    if not part.heading:
        return []
    run = Run(part.heading, bold=True, underline=True)
    return [Paragraph(runs=(run,), align="center", style="heading")]


def undo(edits: Sequence[Edit], keys: Sequence[str]) -> list[Edit]:
    kept = list(edits)
    for key in keys:
        gone = next((e for e in kept if e.key == key), None)
        if gone is None:
            continue
        kept = [
            replace(e, after=gone.after) if gone.action == "add" and e.after == key else e
            for e in kept
            if e.key != key
        ]
    return kept


def new_wording_check(
    message: str, document: str, passages: Mapping[str, str]
) -> Callable[[Change], bool]:
    """New wording may use only figures the officer wrote, the draft already has or the rule it
    cites shows. It may not carry over a gap the draft still has."""
    known = set(_NUMBERS.findall(message)) | set(_NUMBERS.findall(document))

    def allowed(change: Change) -> bool:
        text = f"{change.heading} {change.text}"
        if change.source and change.source not in passages:
            return False
        figures = known | set(_NUMBERS.findall(passages.get(change.source, "")))
        return set(_NUMBERS.findall(text)) <= figures and not _GAP.search(text)

    return allowed


def change_paragraphs(
    edits: Sequence[Edit],
    changes: Sequence[Change],
    shown: Mapping[str, Part],
    removed: Mapping[str, str],
    allowed: Callable[[Change], bool],
) -> tuple[list[Edit], list[str]]:
    """Apply `changes` to the paragraphs of a draft. `shown` is each paragraph by the id the
    model saw, `removed` the key of each removed one that can be put back. Returns the edits and,
    for the officer, what was done."""
    out, done = list(edits), []
    placed: dict[str, str] = {}  # several paragraphs added at one place keep their order
    for change in changes:
        text, heading = tidy(change.text)[:MAX_TEXT], tidy(change.heading)[:200]
        if change.action == "restore" and change.target in removed:
            key = removed[change.target]
            was = next((e.was for e in out if e.key == key), "")
            out = undo(out, [key])
            done.append(f"put back {_short(was)}")
            continue
        part = shown.get(change.target)
        mine = next((e for e in out if part and e.key == part.key), None)
        if change.action == "remove" and part:
            if mine and mine.action == "add":
                out = undo(out, [part.key])
            else:
                was = mine.was if mine else part.text
                out = [e for e in out if e.key != part.key]
                out.append(Edit(part.key, "remove", was=was))
            done.append(f"removed {_short(part.text)}")
        elif change.action == "replace" and part and text and allowed(change):
            if text == part.text and heading in ("", part.heading):
                continue
            heading = heading or part.heading
            if mine:
                new = replace(mine, text=text, heading=heading, status="check")
                out = [new if e is mine else e for e in out]
            else:
                out.append(Edit(part.key, "replace", text, heading, was=part.text))
            done.append(f"changed {_short(part.text)} to \u201c{text}\u201d")
        elif change.action == "add" and text and allowed(change):
            if part is None and change.target.upper() != "START":
                continue
            anchor = part.key if part else _START
            key = _new_key(out)
            out.append(Edit(key, "add", text, heading, after=placed.get(anchor, anchor)))
            placed[anchor] = key
            done.append(f"added \u201c{f'{heading}: ' if heading else ''}{text}\u201d")
    return (out, done) if len(out) <= MAX_EDITS else (list(edits), [])


def change_lines(
    lines: Sequence[str],
    changes: Sequence[tuple[int, Change]],
    allowed: Callable[[Change], bool],
) -> tuple[list[str], list[str]]:
    """The same for a field with one paragraph per line, such as the reasons of an order."""
    lines = lines or [""]  # nothing yet: the first line is added
    out: list[list[str]] = [[line] for line in lines]
    done = []
    for index, change in changes:
        text = tidy(change.text)[:MAX_TEXT]
        if change.action == "remove":
            out[index] = out[index][1:]
            done.append(f"removed {_short(lines[index])}")
        elif text and allowed(change):
            if change.action == "replace" and text != lines[index]:
                out[index] = [text, *out[index][1:]]
                done.append(f"changed {_short(lines[index])} to \u201c{text}\u201d")
            elif change.action == "add":
                out[index].append(text)
                done.append(f"added \u201c{text}\u201d")
    return [line for group in out for line in group if line], done


def _new_key(edits: Sequence[Edit]) -> str:
    used = [int(e.key.removeprefix("added-")) for e in edits if e.key.startswith("added-")]
    return f"added-{max(used, default=0) + 1}"


def _short(text: str) -> str:
    if len(text) > 90:
        text = text[:85].rsplit(" ", 1)[0] + "\u2026"
    return f"\u201c{text}\u201d"
