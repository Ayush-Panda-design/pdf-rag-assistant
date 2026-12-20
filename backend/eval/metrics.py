"""Retrieval metrics. Evidence is labelled as text snippets, not chunk IDs, so labels stay valid
when chunk size or the chunker changes."""

import statistics
from collections.abc import Sequence


def _normalise(text: str) -> str:
    return " ".join(text.lower().split())


def evidence_found(chunk_texts: Sequence[str], evidence: Sequence[str], k: int) -> int:
    """How many evidence snippets appear in at least one of the top-k chunks."""
    top = [_normalise(t) for t in chunk_texts[:k]]
    return sum(any(_normalise(e) in t for t in top) for e in evidence)


def recall_at_k(chunk_texts: Sequence[str], evidence: Sequence[str], k: int) -> float:
    """Share of the question's evidence snippets found in the top-k chunks."""
    if not evidence:
        raise ValueError("a question needs at least one evidence snippet")
    return evidence_found(chunk_texts, evidence, k) / len(evidence)


def reciprocal_rank(chunk_texts: Sequence[str], evidence: Sequence[str]) -> float:
    """1 / rank of the first chunk containing any evidence snippet, or 0 if none does."""
    needles = [_normalise(e) for e in evidence]
    for rank, text in enumerate(chunk_texts, start=1):
        if any(n in _normalise(text) for n in needles):
            return 1 / rank
    return 0.0


def page_hit(
    chunk_pages: Sequence[tuple[int, int]], expected_pages: Sequence[int], k: int
) -> float:
    """1.0 if any top-k chunk covers an expected page."""
    expected = set(expected_pages)
    return float(any(expected & set(range(s, e + 1)) for s, e in chunk_pages[:k]))


def percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def mean(values: Sequence[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def suggest_similarity_floor(
    answerable_top1: Sequence[float], unanswerable_top1: Sequence[float]
) -> tuple[float | None, str]:
    """Pick a floor between the lowest answerable top-1 similarity and the highest
    unanswerable one. Returns (floor, explanation); floor is None if the two groups overlap."""
    if not answerable_top1 or not unanswerable_top1:
        return None, "Need both answerable and no-answer questions to choose a floor."
    lowest_answerable = min(answerable_top1)
    highest_unanswerable = max(unanswerable_top1)
    if lowest_answerable > highest_unanswerable:
        floor = round((lowest_answerable + highest_unanswerable) / 2, 3)
        return floor, (
            f"Separable: answerable top-1 >= {lowest_answerable:.3f}, "
            f"no-answer top-1 <= {highest_unanswerable:.3f}."
        )
    return None, (
        f"Overlap: lowest answerable top-1 {lowest_answerable:.3f} is not above highest "
        f"no-answer top-1 {highest_unanswerable:.3f}. A single floor will misclassify some "
        "questions; rely on the model's `answerable` flag as well."
    )
