"""Topics to offer as buttons, taken from the document's own section headings. Pure, no database."""

import re
from collections.abc import Iterable

_NUMBERED = re.compile(r"^\d+\.\s+(\S.*)$")  # "3. Parking", but not "3.1 Visitors"
_MAX_CHARS = 60
# Headings every document has, or that make a poor question on their own.
_SKIP = re.compile(
    r"\b(purpose|scope|introduction|definitions?|contacts?|how to read|frequently asked|"
    r"worked examples?|references?|contents|what|writing to|matters not)\b",
    re.IGNORECASE,
)


def suggest_topics(labels: Iterable[str | None], *, limit: int = 3) -> list[str]:
    """The first few top-level headings worth asking about, in document order.

    A chunk that covers several sections has a label such as "2. Residents; 3. Parking".
    """
    topics: list[str] = []
    for label in labels:
        for part in (label or "").split("; "):
            match = _NUMBERED.match(part.strip())
            if match is None:
                continue
            topic = match.group(1).strip()
            if len(topic) > _MAX_CHARS or _SKIP.search(topic) or topic in topics:
                continue
            topics.append(topic)
            if len(topics) == limit:
                return topics
    return topics
