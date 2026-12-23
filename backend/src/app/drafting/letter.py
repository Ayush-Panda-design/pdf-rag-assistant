"""A letter written in chat as layout blocks for the Word export. The text is used exactly as it
was shown: only its layout is decided here."""

import re

from app.drafting.document import CourtDocument, Paragraph, Run

_SUBJECT = re.compile(r"^\s*(?:subject|sub)\s*[:\-\u2013]\s*(\S.*)$", re.IGNORECASE)
# The subject, the date and the salutation each stand apart from what is around them.
_STANDS_APART = re.compile(
    r"^(?:(?:subject|sub)\s*[:\-\u2013].*|(?:dear|respected)\b[^.]{0,60},|(?:sir|madam|sir/madam),"
    r"|(?:date\s*:\s*)?\d{1,2} [a-z]+ \d{4})$",
    re.IGNORECASE,
)
_BODY_CHARS = 90  # a line this long is running text, which is justified; addresses are not
_NOT_IN_A_FILE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")  # not allowed in a Word file
_NAME_CHARS = 80


def letter_document(text: str) -> CourtDocument:
    """One paragraph per line. A blank line in the letter becomes a gap after the line before it,
    and so does the edge of a block that stands apart."""
    lines = [line.strip() for line in _CONTROL.sub("", text).strip().splitlines()]
    blocks: list[Paragraph] = []
    for index, line in enumerate(lines):
        if not line:
            continue
        following = lines[index + 1] if index + 1 < len(lines) else None
        gap = following is not None and (
            not following
            or _STANDS_APART.match(line) is not None
            or _STANDS_APART.match(following) is not None
        )
        blocks.append(
            Paragraph(
                runs=(Run(line, bold=_SUBJECT.match(line) is not None),),
                align="justify" if len(line) >= _BODY_CHARS else "left",
                space_after=gap,
            )
        )
    return CourtDocument(title=subject_of(text) or "Letter", blocks=tuple(blocks))


def subject_of(text: str) -> str | None:
    """What the letter's subject line says, if it has one."""
    for line in _CONTROL.sub("", text).splitlines():
        if match := _SUBJECT.match(line):
            return match.group(1).strip().rstrip(".") or None
    return None


def letter_file_name(text: str) -> str:
    subject = _NOT_IN_A_FILE_NAME.sub(" ", subject_of(text) or "")
    subject = " ".join(subject.split())[:_NAME_CHARS].strip(" .")
    return f"Letter - {subject}.docx" if subject else "Letter.docx"
